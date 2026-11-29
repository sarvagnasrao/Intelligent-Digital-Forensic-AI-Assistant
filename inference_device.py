"""Device detection and inference placement policy for IDFA.

Shared by the PySide6 GUI (``app.ai.embeddings``) and the FastAPI worker
(``worker.main``). It is deliberately stdlib-only so importing it cannot pull in
torch, PySide6 or the application config.

Placement policy
----------------
``auto``  prefer a dedicated GPU (NVIDIA CUDA / AMD ROCm / discrete Vulkan),
          then an integrated GPU (Intel or AMD APU via Vulkan), then CPU.
``gpu``   same as auto but never silently falls back unless the device is absent.
``igpu``  explicitly enable integrated GPUs.
``cpu``   CPU only; every GPU backend is hidden from Ollama at server startup.

``num_gpu = -1`` lets Ollama/llama.cpp auto-fit as many layers as VRAM allows,
which is the only way to use a GPU and CPU together for one model: layers that
fit run on the GPU, the rest run on CPU threads. ``num_gpu = 0`` is CPU-only and
also stops Ollama loading GPU libraries at all.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from functools import lru_cache

DEVICE_MODES = ("auto", "cpu", "gpu", "igpu")


@dataclass(frozen=True)
class DeviceInfo:
    name: str
    kind: str            # nvidia | amd | intel_igpu | amd_igpu | other_gpu
    vram_gb: float | None
    integrated: bool


@dataclass(frozen=True)
class InferencePlan:
    num_gpu: int
    num_thread: int
    backend: str
    devices: tuple[DeviceInfo, ...]

    def options(self) -> dict[str, int]:
        options: dict[str, int] = {"num_gpu": self.num_gpu}
        if self.num_thread > 0:
            options["num_thread"] = self.num_thread
        return options


@lru_cache(maxsize=1)
def detect_devices() -> tuple[DeviceInfo, ...]:
    """Enumerate display adapters. Returns () when detection is unavailable."""
    if os.name != "nt":
        return ()
    ps = (
        "Get-CimInstance Win32_VideoController | "
        "Select-Object Name,AdapterRAM,VideoProcessor | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=15,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return ()
        raw = json.loads(proc.stdout)
    except Exception:
        return ()
    if isinstance(raw, dict):
        raw = [raw]

    out: list[DeviceInfo] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        name = str(row.get("Name") or "").strip()
        if not name or "basic render" in name.lower():
            continue
        ram = row.get("AdapterRAM")
        try:
            vram = round(float(ram) / 2**30, 1) if ram else None
        except (TypeError, ValueError):
            vram = None
        low = name.lower()
        integrated = (
            "integrated" in low
            or ("intel" in low and ("hd graphics" in low or "uhd graphics" in low or "iris" in low))
            or ("amd" in low and ("vega" in low or "radeon graphics" in low))
        )
        if "nvidia" in low or "geforce" in low or "quadro" in low:
            kind = "nvidia"
        elif "amd" in low or "radeon" in low:
            kind = "amd_igpu" if integrated else "amd"
        elif integrated:
            kind = "intel_igpu"
        else:
            kind = "other_gpu"
        out.append(DeviceInfo(name, kind, vram, integrated))
    return tuple(out)


def _normalise_mode(mode: str | None) -> str:
    value = (mode or "auto").strip().lower()
    return value if value in DEVICE_MODES else "auto"


def _cpu_threads(requested: int, mode: str) -> int:
    if requested and requested > 0:
        return requested
    if mode == "cpu":
        return max(1, min(os.cpu_count() or 1, 8))
    # GPU offload leaves some layers on the CPU; a few threads keep them busy
    # without oversubscribing the cores that feed the GPU.
    return max(1, min(os.cpu_count() or 1, 4))


def resolve(
    device: str | None = "auto",
    num_gpu_layers: int | None = -1,
    num_threads: int = 0,
) -> InferencePlan:
    """Return the per-request Ollama options for ``device``."""
    mode = _normalise_mode(device)
    devices = detect_devices()
    dedicated = [d for d in devices if not d.integrated]
    integrated = [d for d in devices if d.integrated]
    threads = _cpu_threads(int(num_threads or 0), mode)

    if mode == "cpu":
        return InferencePlan(0, threads, "cpu", devices)
    if mode == "gpu" and not devices:
        # Detection may fail on an unusual driver. Let Ollama decide; it will
        # fall back to CPU itself if no usable GPU is present.
        return InferencePlan(-1 if num_gpu_layers is None else int(num_gpu_layers),
                             threads, "auto (detection unavailable)", devices)
    if dedicated:
        label = "+".join(sorted({d.kind for d in dedicated}))
        layers = -1 if num_gpu_layers is None else int(num_gpu_layers)
        return InferencePlan(layers, threads, label, devices)
    if integrated:
        layers = -1 if num_gpu_layers is None else int(num_gpu_layers)
        return InferencePlan(layers, threads, "+".join(sorted({d.kind for d in integrated})), devices)
    return InferencePlan(0, threads, "cpu (no GPU detected)", devices)


def ollama_env(device: str | None = "auto") -> dict[str, str]:
    """Env vars to apply *before* starting ``ollama serve``.

    Empty strings are never used: Ollama treats an empty visible-device list as
    "all devices", and ``-1`` as "hide all devices".
    """
    mode = _normalise_mode(device)
    env: dict[str, str] = {}
    if mode == "cpu":
        env.update({
            "OLLAMA_VULKAN": "0",
            "OLLAMA_IGPU_ENABLE": "0",
            "CUDA_VISIBLE_DEVICES": "-1",
            "GGML_VK_VISIBLE_DEVICES": "-1",
            "HIP_VISIBLE_DEVICES": "-1",
            "ROCR_VISIBLE_DEVICES": "-1",
        })
        return env
    env["OLLAMA_VULKAN"] = "1"
    devices = detect_devices()
    if not any(not d.integrated for d in devices):
        # No dedicated GPU: allow integrated adapters (Vulkan) if present.
        env["OLLAMA_IGPU_ENABLE"] = "1"
    elif mode == "igpu":
        env["OLLAMA_IGPU_ENABLE"] = "1"
    return env


_DEVICE_ERROR_MARKERS = (
    "video_memory_management",
    "video memory",
    "no usable gpu",
    "cuda error",
    "cuda failure",
    "vulkan",
    "rocm",
    "gpu",
    "illegal memory access",
    "device not found",
)


def is_device_error(text: str | None) -> bool:
    """True for failures that justify retrying the same request on CPU."""
    if not text:
        return False
    low = str(text).lower()
    if "out of memory" in low or "kv cache" in low:
        # Handled by the context-window retry, not the device retry.
        return False
    return any(marker in low for marker in _DEVICE_ERROR_MARKERS)


def describe() -> str:
    parts = []
    for d in detect_devices():
        vram = f"{d.vram_gb} GB" if d.vram_gb is not None else "unknown VRAM"
        parts.append(f"{d.name} ({d.kind}, {vram}, {'integrated' if d.integrated else 'discrete'})")
    return "; ".join(parts) if parts else "no GPU detected"
