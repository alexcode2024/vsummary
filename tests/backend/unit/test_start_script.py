from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[3]
START_SCRIPT = ROOT_DIR / "start.bat"


def _script_text() -> str:
    return START_SCRIPT.read_text(encoding="utf-8")


def _script_lines() -> list[str]:
    return START_SCRIPT.read_text(encoding="utf-8").splitlines()


def test_frontend_starts_after_backend_readiness_gate() -> None:
    script = _script_text()

    backend_index = script.index('start "vsummary-backend"')
    gate_index = script.index("Waiting for backend readiness")
    frontend_index = script.index('start "vsummary-frontend"')

    assert backend_index < gate_index < frontend_index
    assert "http://127.0.0.1:8001/api/health" in script[gate_index:frontend_index]


def test_backend_readiness_timeout_stops_before_frontend_launch() -> None:
    lines = _script_lines()
    powershell_index = next(
        index
        for index, line in enumerate(lines)
        if line.strip().startswith("powershell -NoProfile -Command")
    )
    powershell_line = lines[powershell_index]
    next_non_empty_index = next(
        index
        for index in range(powershell_index + 1, len(lines))
        if lines[index].strip()
    )
    failure_start_index = next_non_empty_index
    failure_start = lines[failure_start_index].strip()
    frontend_index = next(
        index
        for index, line in enumerate(lines)
        if line.strip().startswith('start "vsummary-frontend"')
    )
    failure_exit_index = next(
        index
        for index in range(failure_start_index + 1, frontend_index)
        if lines[index].strip() == "exit /b 1"
    )
    failure_end_index = next(
        index
        for index in range(failure_exit_index + 1, frontend_index)
        if lines[index].strip() == ")"
    )

    assert "AddSeconds(60)" in powershell_line
    assert "-TimeoutSec 2" in powershell_line
    assert "Start-Sleep -Milliseconds 500" in powershell_line
    assert "http://127.0.0.1:8001/api/health" in powershell_line
    assert failure_start == "if errorlevel 1 ("
    assert failure_start_index == next_non_empty_index
    assert failure_start_index < failure_exit_index < failure_end_index < frontend_index
