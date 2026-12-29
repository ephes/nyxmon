import os
import platform
import subprocess
import sys
import webbrowser
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory


def get_project_root():
    return Path(__file__).parent.resolve()


def bootstrap():
    """
    Called when first non-standard lib import fails.

    Given uv is installed, we need Typer to use this script.
    """
    if not (Path.cwd() / ".venv").exists():
        print("No .venv found, creating one using uv...")
        subprocess.run(["uv", "venv", ".venv"], check=True)
        print("Please activate the virtual environment and run the script again.")
        sys.exit(1)

    print("Sync requirements via uv...")
    subprocess.run(["uv", "sync"], check=True)


try:
    import typer
except ImportError:
    bootstrap()
    import typer

cli = typer.Typer()


def get_pythonpath():
    """Add project root and model directory to string"""
    project_root = str(get_project_root())
    model_root = str(Path(__file__).parent / "model")
    return f"{project_root}:{model_root}"


def env_with_pythonpath():
    """Get en environment dict with includes PYTHONPATH"""
    env = os.environ.copy()
    env["PYTHONPATH"] = get_pythonpath()
    return env


def run_checked(argv, **kwargs):
    result = subprocess.run(argv, **kwargs)
    if result.returncode:
        raise typer.Exit(result.returncode)


@cli.command()
def mypy():
    """Run Mypy on the files configured in pyproject.toml."""
    run_checked([sys.executable, "-m", "mypy"], cwd=get_project_root())


@cli.command()
def test():
    run_checked([sys.executable, "-m", "pytest"], env=env_with_pythonpath())


@cli.command()
def coverage():
    """Run tests under coverage and show the new HTML report."""
    command = [sys.executable, "-m", "coverage"]
    env = env_with_pythonpath()
    with TemporaryDirectory() as data_dir:
        env["COVERAGE_FILE"] = str(Path(data_dir) / ".coverage")
        run_checked([*command, "run", "-m", "pytest"], env=env)

        htmlcov = Path.cwd() / "htmlcov"
        htmlcov.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=htmlcov, prefix=".run-") as report_dir:
            run_checked([*command, "html", "-d", report_dir], env=env)
            staging = Path(report_dir)
            if not (staging / "index.html").is_file():
                print("Coverage did not generate index.html", file=sys.stderr)
                raise typer.Exit(1)
            index = staging.rename(htmlcov / staging.name[1:]) / "index.html"

    if platform.system() == "Darwin":
        subprocess.run(["open", str(index)])
    elif platform.system() == "Linux" and "Microsoft" in platform.release():
        windows_path = PureWindowsPath(index.relative_to(Path.cwd()))
        subprocess.run(["explorer.exe", str(windows_path)])


@cli.command()
def jupyterlab():
    """
    Start a jupyterlab server.
    """
    project_root = get_project_root()
    notebook_dir = project_root / "notebooks"
    notebook_dir.mkdir(exist_ok=True)
    env = env_with_pythonpath()
    subprocess.call(
        [sys.executable, "-m", "jupyterlab", "--notebook-dir", "notebooks/"], env=env
    )


@cli.command()
def update(upgrade: bool = typer.Option(True, "--upgrade/--no-upgrade")):
    """
    Update the requirements using uv.
    """
    print("Updating requirements via uv...")
    args = ["uv", "lock"]
    if upgrade:
        args.append("--upgrade")
    run_checked(args, cwd=get_project_root())


@cli.command()
def clean_build():
    commands = [
        ["rm", "-fr", "build/"],
        ["rm", "-fr", "dist/"],
        ["rm", "-fr", "*.egg-info"],
        ["rm", "-fr", "__pycache__"],
    ]
    for command in commands:
        subprocess.call(*command)


@cli.command()
def clean_pyc():
    commands = [
        ["find", ".", "-name", "*.pyc", "-exec", "rm -f {} +"],
        ["find", ".", "-name", "*.pyo", "-exec", "rm -f {} +"],
        ["find", ".", "-name", "*~", "-exec", "rm -f {} +"],
    ]
    for command in commands:
        subprocess.call(*command)


@cli.command()
def clean():
    clean_build()
    clean_pyc()


@cli.command()
def docs():
    """Build the NyxMon documentation and open the generated index."""
    root = get_project_root()
    run_checked(["just", "docs-build"], cwd=root)
    index = root / "docs/_build/html/index.html"
    if not index.is_file():
        print(f"Documentation build did not generate {index}", file=sys.stderr)
        raise typer.Exit(1)
    webbrowser.open_new_tab(index.as_uri())


if __name__ == "__main__":
    cli()
