import importlib.util
import os
import shutil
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


def test_mypy_checks_the_configured_files(commands, child):
    calls, _ = child

    assert CliRunner().invoke(commands.cli, ["mypy"]).exit_code == 0

    # A path argument would override `files` in pyproject.toml.
    assert calls == [([sys.executable, "-m", "mypy"], {"cwd": ROOT})]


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


@pytest.mark.parametrize(
    "retired", ["recreate-resume-tables", "switch-to-dev-environment"]
)
def test_foreign_mutations_are_absent_from_help_and_dispatch(
    commands, child, monkeypatch, tmp_path, retired
):
    project = tmp_path / "nyxmon"
    project.mkdir()
    monkeypatch.setattr(commands, "get_project_root", lambda: project)
    for name in ("homepage", "django-cast", "cast-vue", "cast-bootstrap5"):
        (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path / "homepage")
    calls, _ = child

    runner = CliRunner()
    help_result = runner.invoke(commands.cli, ["--help"])
    dispatch = runner.invoke(commands.cli, [retired])

    assert help_result.exit_code == 0
    assert retired not in help_result.output
    assert dispatch.exit_code == 2
    assert "No such command" in dispatch.output
    assert calls == []


@pytest.mark.parametrize("build_status", [0, 17])
def test_docs_builds_nyxmon_from_another_checkout(
    commands, monkeypatch, tmp_path, build_status
):
    if shutil.which("just") is None:
        pytest.skip("just is required to test the documentation recipe")
    project = tmp_path / "nyxmon"
    project.mkdir()
    shutil.copy(ROOT / "justfile", project)
    monkeypatch.setattr(commands, "get_project_root", lambda: project)
    foreign_docs = tmp_path / "other" / "docs"
    foreign_docs.mkdir(parents=True)
    foreign_rst = foreign_docs / "modules.rst"
    foreign_rst.write_text("unrelated docs")
    monkeypatch.chdir(foreign_docs.parent)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\n[ "$1" = run ] || exit 89\nshift\nexec "$@"\n')
    uv.chmod(0o755)
    sphinx = bin_dir / "sphinx-build"
    sphinx.write_text(
        "#!/bin/sh\n"
        '[ "$*" = "-b html docs docs/_build/html" ] || exit 90\n'
        "pwd -P > sphinx.cwd\n"
        '[ "$SPHINX_STATUS" = 0 ] || exit "$SPHINX_STATUS"\n'
        'mkdir -p "$4" && touch "$4/index.html"\n'
    )
    sphinx.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SPHINX_STATUS", str(build_status))

    opened = []
    monkeypatch.setattr(commands.webbrowser, "open_new_tab", opened.append)
    result = CliRunner().invoke(commands.cli, ["docs"])

    assert result.exit_code == build_status, result.exception
    assert (project / "sphinx.cwd").read_text().strip() == str(project.resolve())
    assert foreign_rst.read_text() == "unrelated docs"
    index = project / "docs/_build/html/index.html"
    if build_status == 0:
        assert index.is_file()
        assert opened == [index.as_uri()]
    else:
        assert opened == []
