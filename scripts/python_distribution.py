"""Build a complete NyxMon wheel and source distribution in isolation."""

import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def build_distributions() -> tuple[Path, Path]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    name = re.sub(r"[-_.]+", "_", project["project"]["name"]).lower()
    identity = f"{name}-{project['project']['version']}"
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)

    with TemporaryDirectory(dir=dist, prefix=".build-") as staging:
        output = Path(staging)
        for kind in ("wheel", "sdist"):
            subprocess.run(
                ["uv", "build", f"--{kind}", "--out-dir", staging],
                cwd=ROOT,
                check=True,
            )
        wheels = sorted(output.glob("*.whl"))
        sdists = sorted(output.glob("*.tar.gz"))
        if (
            len(wheels) != 1
            or not wheels[0].is_file()
            or wheels[0].name.rsplit("-", 3)[0] != identity
            or len(sdists) != 1
            or not sdists[0].is_file()
            or sdists[0].name != f"{identity}.tar.gz"
        ):
            found = ", ".join(path.name for path in wheels + sdists)
            raise ValueError(
                f"Expected one wheel and sdist for {identity}; found {found}"
            )

        # Publish the complete pair to the filesystem in one rename.
        completed = output.rename(dist / output.name[1:])
    return completed / wheels[0].name, completed / sdists[0].name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true", help="Upload the new pair")
    args = parser.parse_args()
    try:
        wheel, sdist = build_distributions()
        if args.publish:
            subprocess.run(["uv", "publish", wheel, sdist], cwd=ROOT, check=True)
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(wheel.relative_to(ROOT), sdist.relative_to(ROOT), sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
