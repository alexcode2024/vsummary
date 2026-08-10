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
    failure_start_index = next(
        index
        for index in range(powershell_index + 1, len(lines))
        if lines[index].strip()
    )
    failure_start = lines[failure_start_index].strip()
    frontend_index = next(
        index
        for index, line in enumerate(lines)
        if line.strip().startswith('start "vsummary-frontend"')
    )
    failure_depth = 0
    failure_exit_index = None
    failure_end_index = None
    for index in range(failure_start_index, frontend_index):
        line = lines[index].strip()
        if not line:
            continue
        if line == "exit /b 1":
            assert failure_depth == 1
            failure_exit_index = index
        if line == ")":
            assert failure_depth == 1
            failure_depth -= 1
            failure_end_index = index
            continue
        failure_depth += line.count("(") - line.count(")")

    assert "AddSeconds(60)" in powershell_line
    assert "-TimeoutSec 2" in powershell_line
    assert "Start-Sleep -Milliseconds 500" in powershell_line
    assert "http://127.0.0.1:8001/api/health" in powershell_line
    assert failure_start == "if errorlevel 1 ("
    assert failure_depth == 0
    assert failure_exit_index is not None
    assert failure_end_index is not None
    assert failure_start_index < failure_exit_index < failure_end_index < frontend_index
    next_non_empty_after_end = next(
        index
        for index in range(failure_end_index + 1, len(lines))
        if lines[index].strip()
    )
    assert next_non_empty_after_end == frontend_index
