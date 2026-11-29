"""P00-02 — repeatable, isolated IDFA runtime and test-collection probe.

Run with the interpreter intended for pytest, for example:

    python scripts/verify_environment.py --collect

The script creates temporary config/data roots and a distinct Qdrant collection
prefix before importing any application module. It never opens the configured
user data folder or an existing case database.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
REQUIRED = (
    "PySide6", "sqlalchemy", "fastapi", "httpx", "reportlab", "pytest",
    "pytsk3", "qdrant_client", "yaml",
)


def module_status(name: str) -> dict:
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        spec = None
    return {"module": name, "available": spec is not None}


def build_isolated_env() -> tuple[dict[str, str], Path, Path]:
    holder = Path(tempfile.mkdtemp(prefix="idfa_p0002_"))
    config_dir = holder / "config"
    data_dir = holder / "data"
    config_dir.mkdir()
    data_dir.mkdir()
    (config_dir / "config.yaml").write_text(
        "\n".join((
            "app:",
            f"  data_dir: {data_dir.as_posix()}",
            "  logs_dir: ''",
            "auth:",
            "  secret_key: p0002-verification-only-not-production",
            "qdrant:",
            "  collection_prefix: idfa_p0002_verify_",
            "worker:",
            "  url: http://127.0.0.1:8000",
        )) + "\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["IDFA_CONFIG_DIR"] = str(config_dir)
    env["APP__DATA_DIR"] = str(data_dir)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env.pop("DATABASE__URL", None)
    env.pop("QDRANT__URL", None)
    return env, config_dir, data_dir


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--collect", action="store_true",
                        help="also run pytest --collect-only with this interpreter")
    args = parser.parse_args()
    env, config_dir, data_dir = build_isolated_env()
    os.environ.update({k: env[k] for k in
                       ("IDFA_CONFIG_DIR", "APP__DATA_DIR", "QT_QPA_PLATFORM")})

    modules = [module_status(name) for name in REQUIRED]
    for name in ("pyewf",):
        try:
            importlib.import_module(name)
            modules.append({"module": name, "available": True})
        except Exception:
            modules.append({"module": name, "available": False})

    from app.config import get_config
    cfg = get_config()
    assert Path(cfg.app.data_dir).resolve() == data_dir.resolve()
    assert cfg.qdrant.collection_prefix == "idfa_p0002_verify_"

    result = {
        "python": sys.executable,
        "python_version": sys.version.split()[0],
        "config_dir": str(config_dir),
        "data_dir": str(data_dir),
        "collection_prefix": cfg.qdrant.collection_prefix,
        "modules": modules,
        "real_config_used": False,
    }
    if args.collect:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "tests"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=300,
        )
        tail = [line for line in proc.stdout.splitlines() if line.strip()][-6:]
        result["collect"] = {
            "exit_code": proc.returncode,
            "stdout_tail": tail,
            "stderr_tail": proc.stderr.splitlines()[-6:],
        }
        if proc.returncode != 0:
            print(json.dumps(result, indent=2))
            return proc.returncode
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
