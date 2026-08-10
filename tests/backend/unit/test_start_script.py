from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import os
import subprocess
import tempfile
import threading
import time
from typing import Iterator, Type

import pytest


ROOT_DIR = Path(__file__).resolve().parents[3]
START_SCRIPT = ROOT_DIR / "start.bat"
HEALTH_URL = "http://127.0.0.1:8001/api/health"


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True


class _HealthyHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


class _NoResponseHandler(BaseHTTPRequestHandler):
    request_received = threading.Event()
    release = threading.Event()

    def do_GET(self) -> None:
        type(self).request_received.set()
        type(self).release.wait(timeout=5)

    def log_message(self, format: str, *args: object) -> None:
        pass


def _script_text() -> str:
    return START_SCRIPT.read_text(encoding="utf-8")


def _powershell_probe_line() -> str:
    return next(
        line
        for line in _script_text().splitlines()
        if line.strip().startswith("powershell -NoProfile -Command")
    )


@contextmanager
def _http_stub(handler: Type[BaseHTTPRequestHandler]) -> Iterator[int]:
    server = _ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def _run_probe(port: int, deadline_ms: int) -> subprocess.CompletedProcess[str]:
    command = _powershell_probe_line()
    command = command.replace(HEALTH_URL, f"http://127.0.0.1:{port}/api/health")
    command = command.replace("AddSeconds(60)", f"AddMilliseconds({deadline_ms})")
    with tempfile.TemporaryDirectory() as directory:
        probe_script = Path(directory) / "readiness-probe.cmd"
        probe_script.write_text(
            f"@echo off\r\n{command}\r\nexit /b %errorlevel%\r\n",
            encoding="utf-8",
        )
        return subprocess.run(
            ["cmd.exe", "/d", "/c", str(probe_script)],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )


def test_frontend_starts_after_backend_readiness_gate() -> None:
    script = _script_text()

    backend_index = script.index('start "vsummary-backend"')
    gate_index = script.index("Waiting for backend readiness")
    frontend_index = script.index('start "vsummary-frontend"')

    assert backend_index < gate_index < frontend_index
    assert HEALTH_URL in script[gate_index:frontend_index]


def test_readiness_probe_bounds_each_wait_and_only_retries_web_failures() -> None:
    command = _powershell_probe_line()

    assert "$request.Timeout = [Math]::Min(2000, $remainingMs)" in command
    assert "Start-Sleep -Milliseconds ([Math]::Min(500, $remainingMs))" in command
    assert "catch [System.Net.WebException]" in command
    assert "catch {}" not in command
    assert "[Console]::Error.WriteLine($_.Exception.ToString())" in command


@pytest.mark.skipif(os.name != "nt", reason="requires Windows cmd.exe and PowerShell")
def test_readiness_probe_exits_zero_for_http_200() -> None:
    with _http_stub(_HealthyHandler) as port:
        result = _run_probe(port, deadline_ms=500)

    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(os.name != "nt", reason="requires Windows cmd.exe and PowerShell")
def test_readiness_probe_honors_short_hard_deadline_for_unresponsive_server() -> None:
    _NoResponseHandler.request_received = threading.Event()
    _NoResponseHandler.release = threading.Event()
    with _http_stub(_NoResponseHandler) as port:
        started_at = time.monotonic()
        result = _run_probe(port, deadline_ms=800)
        elapsed = time.monotonic() - started_at
        assert _NoResponseHandler.request_received.is_set()

    _NoResponseHandler.release.set()
    assert result.returncode != 0
    assert elapsed < 1.75, f"probe exceeded its short hard deadline: {elapsed:.3f}s"
