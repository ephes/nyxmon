import json
import shutil
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WHEEL = "nyxmon-1.2.3-py3-none-any.whl"
SDIST = "nyxmon-1.2.3.tar.gz"


@pytest.fixture
def release_checkout(tmp_path, monkeypatch):
    if shutil.which("just") is None:
        pytest.skip("just is required to test release recipes")
    shutil.copy(ROOT / "justfile", tmp_path)
    script = ROOT / "scripts/python_distribution.py"
    if script.exists():
        (tmp_path / "scripts").mkdir()
        shutil.copy(script, tmp_path / "scripts")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "nyxmon"\nversion = "1.2.3"\n'
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        f"#!{sys.executable}\n"
        """
import json
import os
import sys
from pathlib import Path

command, *args = sys.argv[1:]
if command == "run":
    # The recipes run the helper with the project interpreter via uv.
    script_args = args[args.index("python") + 1 :]
    os.execv(sys.executable, [sys.executable, *script_args])
if command == "publish":
    Path("publish.json").write_text(json.dumps(args))
    sys.exit(0)
assert command == "build"
out = Path(args[args.index("--out-dir") + 1] if "--out-dir" in args else "dist")
out.mkdir(exist_ok=True)
if "--wheel" in args:
    (out / "nyxmon-1.2.3-py3-none-any.whl").touch()
else:
    mode = os.environ.get("FAKE_SDIST")
    if mode == "fail":
        sys.exit(23)
    version = "9.9.9" if mode == "mismatch" else "1.2.3"
    (out / f"nyxmon-{version}.tar.gz").touch()
"""
    )
    fake_uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    return tmp_path


def run_recipe(checkout, recipe):
    return subprocess.run(
        ["just", recipe], cwd=checkout, capture_output=True, text=True
    )


@pytest.mark.parametrize("failure", ["fail", "mismatch"])
def test_build_keeps_previous_pair_until_retry_succeeds(
    release_checkout, monkeypatch, failure
):
    dist = release_checkout / "dist"
    previous = dist / "build-previous"
    previous.mkdir(parents=True)
    (previous / "nyxmon-1.2.2-py3-none-any.whl").touch()
    (previous / "nyxmon-1.2.2.tar.gz").touch()
    previous_names = set(previous.iterdir())

    monkeypatch.setenv("FAKE_SDIST", failure)
    failed = run_recipe(release_checkout, "build")
    assert failed.returncode != 0
    assert set(dist.iterdir()) == {previous}
    assert set(previous.iterdir()) == previous_names

    monkeypatch.delenv("FAKE_SDIST")
    retried = run_recipe(release_checkout, "build")
    assert retried.returncode == 0, retried.stderr
    (new_pair,) = set(dist.iterdir()) - {previous}
    assert {
        path.name for path in new_pair.glob("*") if not path.name.startswith(".")
    } == {
        WHEEL,
        SDIST,
    }
    assert set(previous.iterdir()) == previous_names


def test_publish_passes_only_the_pair_from_its_own_build(release_checkout):
    dist = release_checkout / "dist"
    dist.mkdir()
    for name in ("other-1.2.3-py3-none-any.whl", WHEEL, SDIST):
        (dist / name).touch()

    published = run_recipe(release_checkout, "publish")

    assert published.returncode == 0, published.stderr
    wheel, sdist = map(
        Path, json.loads((release_checkout / "publish.json").read_text())
    )
    assert (wheel.name, sdist.name) == (WHEEL, SDIST)
    assert wheel.parent == sdist.parent
    pair = release_checkout / wheel.parent
    assert pair.parent == dist and pair.name.startswith("build-")
    assert (release_checkout / wheel).is_file()
    assert (release_checkout / sdist).is_file()


def test_publish_refuses_mismatched_artifacts(release_checkout, monkeypatch):
    monkeypatch.setenv("FAKE_SDIST", "mismatch")

    assert run_recipe(release_checkout, "publish").returncode != 0
    assert not (release_checkout / "publish.json").exists()
