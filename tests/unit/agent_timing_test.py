import sqlite3
import sys
from unittest.mock import AsyncMock, Mock

import pytest

from nyxmon.agent_lock import agent_lock_path
from nyxmon.entrypoints import cli


@pytest.mark.parametrize(
    "option", ["--interval", "--cleanup-interval", "--retention-period"]
)
@pytest.mark.parametrize("value", ["-1", "0", "9223372036854775808"])
@pytest.mark.parametrize("extra", [[], ["--disable-cleaner"]])
def test_invalid_cli_time_preserves_history(
    tmp_path, monkeypatch, capsys, option, value, extra
):
    path = tmp_path / "history.sqlite"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE check_result (id INTEGER PRIMARY KEY, created_at TEXT)"
        )
        db.execute(
            "INSERT INTO check_result VALUES (1, datetime('now', '-2 days')), (2, datetime('now', '-1 minute'))"
        )
        monkeypatch.setattr(
            sys, "argv", ["start-agent", "--db", str(path), option, value, *extra]
        )
        monkeypatch.setattr(
            cli, "SqliteStore", lambda **kwargs: pytest.fail("store opened")
        )
        db.commit()
        with pytest.raises(SystemExit) as exc:
            cli.start_agent()
        assert exc.value.code == 2
        assert option + " must be" in capsys.readouterr().err
        assert not agent_lock_path(path).exists()
        assert db.execute("SELECT id FROM check_result ORDER BY id").fetchall() == [
            (1,),
            (2,),
        ]


@pytest.mark.parametrize("seconds", [1, 2**63 - 1])
def test_cli_accepts_time_bounds(tmp_path, monkeypatch, seconds):
    path = tmp_path / "db.sqlite"
    path.touch()
    args = [
        "--interval",
        str(seconds),
        "--cleanup-interval",
        str(seconds),
        "--retention-period",
        str(seconds),
    ]
    monkeypatch.setattr(sys, "argv", ["start-agent", "--db", str(path), *args])
    store = Mock()
    monkeypatch.setattr(cli, "SqliteStore", lambda **kwargs: store)
    monkeypatch.setattr(cli, "read_services", lambda path: {})
    monkeypatch.setattr(cli, "lock_agent_database", lambda path: (None, path))

    services = AsyncMock()
    monkeypatch.setattr(cli, "run_monitoring_services", services)
    cli.start_agent()
    services.assert_awaited_once_with(
        store,
        seconds,
        cleanup_interval=seconds,
        retention_period=seconds,
        batch_size=1000,
        disable_cleaner=False,
        enable_telegram=False,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("field", "value", "option"),
    [
        ("check_interval", 0, "--interval"),
        ("cleanup_interval", -1, "--cleanup-interval"),
        ("retention_period", 2**63, "--retention-period"),
        ("retention_period", 0.5, "--retention-period"),
        ("retention_period", True, "--retention-period"),
    ],
)
async def test_invalid_direct_call_fails_before_services(
    monkeypatch, field, value, option
):
    monkeypatch.setattr(
        cli, "LoggingNotifier", lambda: pytest.fail("services initialized")
    )
    timing = {"check_interval": 5, field: value}
    with pytest.raises(ValueError, match=option):
        await cli.run_monitoring_services(None, **timing, disable_cleaner=True)
