from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[3]
START_SCRIPT = ROOT_DIR / "start.bat"


def _script_text() -> str:
    return START_SCRIPT.read_text(encoding="utf-8")


def test_frontend_starts_after_backend_readiness_gate() -> None:
    script = _script_text()

    backend_index = script.index('start "vsummary-backend"')
    gate_index = script.index("Waiting for backend readiness")
    frontend_index = script.index('start "vsummary-frontend"')

    assert backend_index < gate_index < frontend_index
    assert "http://127.0.0.1:8001/api/health" in script[gate_index:frontend_index]


def test_backend_readiness_timeout_stops_before_frontend_launch() -> None:
    script = _script_text()
    gate_index = script.index("Waiting for backend readiness")
    frontend_index = script.index('start "vsummary-frontend"')
    gate = script[gate_index:frontend_index]

    assert "AddSeconds(60)" in gate
    assert "-TimeoutSec 2" in gate
    assert "Start-Sleep -Milliseconds 500" in gate
    assert "if errorlevel 1" in gate
    assert "exit /b 1" in gate
