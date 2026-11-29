"""Windows launcher identity regression using a disposable profile."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows batch entry point")


@pytest.mark.parametrize("pid_state", ["missing", "stale", "live_nonowner"])
@pytest.mark.parametrize("startup", [False, True], ids=["status", "startup"])
def test_unknown_401_listener_is_not_trusted_with_missing_pid(tmp_path, pid_state, startup):
    """A plausible foreign listener must not become an authenticated worker."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = tmp_path / "foreign.py"
    leak = tmp_path / "credential_seen"
    server.write_text(
        "from http.server import BaseHTTPRequestHandler,HTTPServer\n"
        "from pathlib import Path\n"
        "class H(BaseHTTPRequestHandler):\n"
        " def do_GET(self):\n"
        f"  if self.headers.get('X-IDFA-Worker-Token'): Path({str(leak)!r}).touch()\n"
        "  b=b'{\"pytsk3\":true,\"pyewf\":true}' if self.path=='/health' else b'{}'\n"
        "  self.send_response(200 if self.path in ('/health','/healthz','/api/tags') else 401)\n"
        "  self.end_headers(); self.wfile.write(b)\n"
        " def log_message(self,*a): pass\n"
        f"HTTPServer(('127.0.0.1',{port}),H).serve_forever()\n",
        encoding="utf-8",
    )
    local = tmp_path / "local"
    run = local / "IDFA" / "run"
    run.mkdir(parents=True)
    (run / "worker.token").write_text("synthetic-test-token", encoding="ascii")
    if pid_state != "missing":
        (run / "worker.pid").write_text(
            str(2147483647 if pid_state == "stale" else os.getpid()), encoding="ascii"
        )
    data = tmp_path / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update(
        APPDATA=str(tmp_path / "roaming"),
        LOCALAPPDATA=str(local),
        IDFA_CONFIG_DIR=str(tmp_path / "config"),
        APP__DATA_DIR=str(data),
        WORKER__URL=f"http://127.0.0.1:{port}",
        OLLAMA__HOST=f"http://127.0.0.1:{port}",
        QDRANT__URL=f"http://127.0.0.1:{port}",
    )
    process = subprocess.Popen([sys.executable, str(server)])
    try:
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            pytest.fail("foreign listener did not start")
        args = ["cmd.exe", "/d", "/c", str(ROOT / "START_IDFA.bat"),
                "-NoGui", "-NoSetup", "-NonInteractive"]
        if not startup:
            args.append("-Status")
        result = subprocess.run(
            args,
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=45,
        )
        assert process.poll() is None, "launcher stopped the unrelated process"
        assert not leak.exists(), "launcher disclosed a token to an unverified listener"
        if startup:
            assert result.returncode != 0, (result.stdout, result.stderr)
            assert "not the IDFA forensic worker" in result.stderr
            assert "left running" in result.stderr
            assert "change the worker URL" in result.stderr
        else:
            assert result.returncode == 0, (result.stdout, result.stderr)
            assert "Worker       DOWN" in result.stdout, (result.stdout, result.stderr)
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_real_worker_is_reused_by_two_batch_launches(tmp_path):
    """Exercise the genuine worker without using the user's data or services."""
    import psutil
    import httpx

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    local = tmp_path / "local"
    run = local / "IDFA" / "run"
    run.mkdir(parents=True)
    data = tmp_path / "data"
    data.mkdir()
    env = os.environ.copy()
    env.update(
        APPDATA=str(tmp_path / "roaming"),
        LOCALAPPDATA=str(local),
        IDFA_CONFIG_DIR=str(tmp_path / "config"),
        APP__DATA_DIR=str(data),
        WORKER__URL=f"http://127.0.0.1:{port}",
        OLLAMA__HOST="http://127.0.0.1:1",
        QDRANT__URL="http://127.0.0.1:1",
    )
    args = ["cmd.exe", "/d", "/c", str(ROOT / "START_IDFA.bat"),
            "-NoGui", "-NoSetup", "-NonInteractive"]
    owned = None
    try:
        first = subprocess.run(args, cwd=ROOT, env=env, capture_output=True,
                               text=True, timeout=120)
        pid_file = run / "worker.pid"
        if pid_file.exists():
            owned = psutil.Process(int(pid_file.read_text().strip()))
        assert first.returncode == 0, (first.stdout, first.stderr)
        assert owned is not None
        created = owned.create_time()
        token = (run / "worker.token").read_text(encoding="ascii").strip()
        probe = httpx.get(
            f"http://127.0.0.1:{port}/examine/__idfa_token_probe__/progress",
            headers={"X-IDFA-Worker-Token": token}, timeout=5,
        )
        assert probe.status_code == 200
        second = subprocess.run(args, cwd=ROOT, env=env, capture_output=True,
                                text=True, timeout=120)
        assert second.returncode == 0, (second.stdout, second.stderr)
        assert int(pid_file.read_text().strip()) == owned.pid
        assert psutil.Process(owned.pid).create_time() == created
        assert "already running" in second.stdout.lower()
        print(f"isolated worker PID {owned.pid}; launch exits {first.returncode}, {second.returncode}")
    finally:
        # Only the process started by this isolated launch and its children.
        if owned is None:
            pid_file = run / "worker.pid"
            if pid_file.exists():
                try:
                    candidate = psutil.Process(int(pid_file.read_text().strip()))
                    # This profile was freshly created by this test. Require
                    # a matching worker command before any cleanup.
                    if "worker\\main.py" in " ".join(candidate.cmdline()).lower():
                        owned = candidate
                except (OSError, ValueError, psutil.Error):
                    pass
        if owned is not None and owned.is_running():
            children = owned.children(recursive=True)
            for child in children:
                child.terminate()
            owned.terminate()
            psutil.wait_procs(children + [owned], timeout=10)
