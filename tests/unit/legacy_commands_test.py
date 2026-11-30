import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def commands():
    spec = importlib.util.spec_from_file_location(
        "nyxmon_legacy_commands", ROOT / "commands.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def child(commands, monkeypatch):
    calls = []
    responses = {}

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        returncode = 0
        for operand, status in responses.items():
            if operand in argv:
                returncode = status
                break
        return subprocess.CompletedProcess(argv, returncode)

    monkeypatch.setattr(commands.subprocess, "run", run)
    monkeypatch.setattr(
        commands.subprocess, "call", lambda *a, **kw: run(a[0], **kw).returncode
    )
    return calls, responses


@pytest.mark.parametrize(("command", "module"), [("test", "pytest"), ("mypy", "mypy")])
def test_quality_command_propagates_child_status(commands, child, command, module):
    calls, responses = child
    responses[module] = 7

    result = CliRunner().invoke(commands.cli, [command])

    assert result.exit_code == 7
    assert len(calls) == 1
    assert calls[0][0][:3] == [sys.executable, "-m", module]


@pytest.mark.parametrize(
    ("failure", "steps"), [("run", ["run"]), ("html", ["run", "html"])]
)
def test_coverage_stops_after_a_failed_step(
    commands, child, monkeypatch, tmp_path, failure, steps
):
    calls, responses = child
    responses[failure] = 6
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(commands.platform, "system", lambda: "Darwin")
    old_index = tmp_path / "htmlcov/index.html"
    old_index.parent.mkdir()
    old_index.write_text("old")

    result = CliRunner().invoke(commands.cli, ["coverage"])

    assert result.exit_code == 6
    assert len(calls) == len(steps)
    for (argv, _), step in zip(calls, steps, strict=True):
        assert argv[:4] == [sys.executable, "-m", "coverage", step]
    assert old_index.read_text() == "old"


def test_coverage_opens_only_the_report_generated_now(commands, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(commands.platform, "system", lambda: "Darwin")
    old_index = tmp_path / "htmlcov/index.html"
    old_index.parent.mkdir()
    old_index.write_text("old")
    reports = []
    opened = []

    def run(argv, **kwargs):
        if "html" in argv:
            report = Path(argv[argv.index("-d") + 1]) / "index.html"
            report.write_text("current")
            reports.append(report)
        if argv[0] == "open":
            opened.append(Path(argv[1]))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(commands.subprocess, "run", run)
    monkeypatch.setattr(
        commands.subprocess, "call", lambda *a, **kw: run(a[0], **kw).returncode
    )

    result = CliRunner().invoke(commands.cli, ["coverage"])

    assert result.exit_code == 0, result.exception
    assert len(reports) == 1
    assert len(opened) == 1
    assert opened[0].read_text() == "current"
    assert old_index.read_text() == "old"


@pytest.mark.parametrize(
    ("flags", "lock_flags"),
    [([], ["--upgrade"]), (["--upgrade"], ["--upgrade"]), (["--no-upgrade"], [])],
)
def test_update_uses_requested_lock_mode(commands, child, flags, lock_flags):
    calls, _ = child

    assert CliRunner().invoke(commands.cli, ["update", *flags]).exit_code == 0
    assert [argv for argv, _ in calls] == [["uv", "lock", *lock_flags]]


def test_update_propagates_lock_failure(commands, child):
    _, responses = child
    responses["lock"] = 12

    assert CliRunner().invoke(commands.cli, ["update", "--no-upgrade"]).exit_code == 12
