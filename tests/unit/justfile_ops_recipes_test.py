"""The justfile has no recipe that changes a production host.

Deploys run from ops-control (``just deploy-one nyxmon``); the old Ansible
recipes called deleted playbooks and ``push`` rsynced into a path that is not
the live layout.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    shutil.which("just") is None, reason="just is required to read the justfile"
)


def just(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["just", "--justfile", str(ROOT / "justfile"), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )


def test_no_recipe_deploys_or_reaches_retired_paths():
    recipes = set(just("--summary").stdout.split())
    assert not recipes & {
        "deploy",
        "remove",
        "push",
        "dev",
        "restart",
        "status",
        "bootstrap-ops",
    }
    dumped = just("--dump").stdout
    for needle in ("ansible", "playbooks/", "/opt/apps", "rsync"):
        assert needle not in dumped


def test_logs_delegates_to_ops_control_read_only_recipe():
    # --dry-run prints the command on stderr without running it.
    result = just("--dry-run", "--set", "OPS_CONTROL", "/ops", "logs", "nyxmon-monitor")
    assert result.stderr.strip() == (
        "cd '/ops' && just logs 'nyxmon-monitor' 'macmini' '100'"
    )


def test_deploy_help_prints_a_shell_quoted_ops_control_path():
    result = just("--set", "OPS_CONTROL", "/x/ops control", "deploy-help")
    assert "  cd '/x/ops control' && just deploy-one nyxmon\n" in result.stdout
