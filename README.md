# NyxMon

A monitoring application for services and health checks.

## Documentation

Full documentation is available at [nyxmon.readthedocs.io](https://nyxmon.readthedocs.io/en/latest/)

## Setup for Development

NyxMon runs from a checkout of this repository. The `nyxmon` package on PyPI
contains the dashboard as a Django app and the command line tools, but no
runnable project; see
[Installation](https://nyxmon.readthedocs.io/en/latest/installation.html#pypi-package).

You need git and [uv](https://docs.astral.sh/uv/getting-started/installation/);
for the `just` recipes also [just](https://just.systems/), and
[rustup](https://rustup.rs) for those that check the Rust agent (`just test`,
`just lint`, `just typecheck`).

```shell
git clone https://github.com/ephes/nyxmon.git
cd nyxmon
```

1. Install Python (3.12 or higher)
```shell
uv python install
```

2. Create a virtual environment:
```shell
uv venv
```

3. Install dependencies and local packages in editable mode:
```shell
uv sync
```

4. Install pre-commit hooks:
```shell
uvx pre-commit install
```

5. Run tests:
```shell
uv run pytest
```
The Python suite verifies the synthetic historical notification-migration fixture.
`just test` first runs `just check-migrations` (`makemigrations --check
--dry-run` under `config.settings.test`), which fails when a model change has
no migration; the suite repeats that check as a test. It also runs Rust's
semantic oracle and `just notification-handoff`,
which opens an actual migrated scratch DB through Rust. These local commands need
the pinned toolchain in `agent-rs/rust-toolchain.toml`; the Python-only suite does
not require Cargo. All fixtures and notification transports are synthetic.


6. Run static analysis:
```shell
uv run mypy src/
```

### Legacy developer CLI

Run `uv run python commands.py test` or `uv run python commands.py mypy`
to use the current interpreter and receive the tool's exit status.
`uv run --with coverage python commands.py coverage` stops on a test or report
failure. It writes the successful report under `htmlcov/run-*/index.html`
and opens that report on macOS or WSL.

`uv run python commands.py update` runs `uv lock --upgrade` by default.
Pass `--no-upgrade` to run `uv lock` and retain locked versions where the
project requirements allow. The command returns the lock operation's exit
status.

The legacy `switch-to-dev-environment` and `recreate-resume-tables` commands
have been removed. Use the NyxMon development setup above (`uv sync`) for
its local environment.

Use `just docs-build` to build NyxMon's Sphinx documentation.
The legacy `uv run python commands.py docs` command uses the same build and
opens its HTML index on success. To invoke it from another directory, select
the project explicitly:

```shell
uv run --project /path/to/nyxmon python /path/to/nyxmon/commands.py docs
```

## Usage

### Run Database Migrations

Before running the application, make sure to run the database migrations:

```shell
uv run src/django/manage.py migrate
```

This will create the SQLite database file `src/django/db.sqlite3`. The agent
refuses to start on a database without these migrations.

Migration `nyxboard.0016` refuses to apply while an *enabled* health check
still uses a removed check type such as `custom` (SSH-JSON custom checks were
removed in December 2025); such checks only produce ERROR results. Its error
names the affected checks. List them with
`uv run src/django/manage.py find_legacy_checks`, disable them with `--disable`
(or remove them with `--delete`), then run `migrate` again. Disabled legacy
checks are kept and remain editable in the dashboard; the migration never
changes or deletes rows.

### Starting the monitoring agent and Django dashboard

For local development you can start the Python monitoring agent (`start-agent`)
and the Django dashboard together using `honcho`:

```shell
uvx honcho start
```

This will start the monitoring agent and the Django dashboard (<http://localhost:8000/>) in separate processes.
You can add services and health checks through the Django dashboard.
Production runs the Rust agent instead (see [Deployment](#deployment)).

### Creating development data

For development and testing purposes, you can quickly generate sample services and checks using the `create_devdata` management command:

```shell
uv run src/django/manage.py create_devdata
```

This command creates:
- A "Development Server" service
- A "Dashboard Check" that monitors http://localhost:8000/ (should pass when the server is running)
- A "Failing Check" that monitors a non-existent URL http://localhost:8000/non-existent-url/ (will fail)

If you already have data and want to add the development data anyway, use the `--force` flag:

```shell
uv run src/django/manage.py create_devdata --force
```

The checks run every 60 seconds, so after starting the monitoring agent, you'll see results within a minute.

## Build the package
The build backend has to be hatchling to allow for multiple top level packages (nyxmon and nyxboard). To build the
package, run:

```shell
just build
```

Each successful build prints the wheel and source archive paths under a new
`dist/build-*` directory. Both files appear together after validation against
`pyproject.toml`. Earlier successful pairs remain available after a failed build.

Run `just publish` to build and upload the verified pair from that invocation.
To publish a previously built pair, pass both printed paths explicitly:
```shell
uv publish PATH_TO_WHEEL PATH_TO_SDIST
```

### The start-agent command (local development only)

The Python monitoring agent registers an entrypoint named `start-agent` in the
`pyproject.toml` file. It is for local development only: production retired the
Python agent on 2026-10-25 and runs the Rust agent `nyxmon-agent`
([agent-rs/README.md](agent-rs/README.md)).

```shell
uv run start-agent --db src/django/db.sqlite3
```

Stop any older Python agent before upgrading or switching implementations. An
older process started through a symlink can still hold the alias-specific lock.
Both current agents resolve the existing database path and hold the sibling
`<resolved-db>.agent.lock` until process exit. The database must be a regular
file with a single hard link. Leave the database and lock file in place while
an agent is running.

Options:
- `--db`: Path to SQLite database file (required)
- `--interval`: Check interval in seconds (default: 5)
- `--cleanup-interval`: Seconds between cleanup runs (default: 3600)
- `--retention-period`: Seconds to keep results (default: 86400)
- `--batch-size`: Maximum number of old results deleted per batch (default: 1000)
- `--disable-cleaner`: Turn off cleanup
- `--log-level`: Set the logging level (default: INFO)
- `--enable-telegram`: Enable Telegram notifications

All three time options accept whole seconds from 1 through 9223372036854775807,
including when `--disable-cleaner` is set.

### Running the Django dashboard

```shell
PYTHONUNBUFFERED=true uv run src/django/manage.py runserver 0.0.0.0:8000
```

## Notifications

### Telegram Notifications

To enable Telegram notifications:

1. Create a Telegram bot using [BotFather](https://t.me/botfather) and get the token
2. Find your chat ID (you can use the [userinfobot](https://t.me/userinfobot))
3. Set environment variables:
   ```shell
   export TELEGRAM_BOT_TOKEN=your_bot_token
   export TELEGRAM_CHAT_ID=your_chat_id
   ```
   Or set them in a `.env` file next to the `Procfile`; `honcho` loads it.
4. Start the agent with `--enable-telegram`. For `honcho`, use the commented
   `agent:` line in the `Procfile` instead of the one without the option.

### OpsGate Ticket Producer (Phase 4A)

Nyxmon can create OpsGate tickets directly on check failures and include an approval
link in Telegram notifications.

Set these optional environment variables on the monitor process:

```shell
export OPSGATE_SUBMIT_BASE_URL=http://studio.tailde2ec.ts.net:8711
export OPSGATE_SUBMIT_TOKEN=<opsgate_submit_token_nyxmon>
export OPSGATE_APPROVAL_BASE_URL=http://studio.tailde2ec.ts.net:8711
```

Optional tuning:

```shell
export NYXMON_NOTIFY_CONSECUTIVE_FAILURES=2
export NYXMON_NOTIFY_REPEAT_INTERVAL_SECONDS=21600
export NYXMON_NOTIFY_WARNING_REPEAT_INTERVAL_SECONDS=86400
export NYXMON_NOTIFY_IMMEDIATE_COOLDOWN_SECONDS=3600
export NYXMON_SHUTDOWN_GRACE_SECONDS=5
export NYXMON_PROCESSING_LEASE_SECONDS=900
export NYXMON_CHECK_BATCH_SIZE=5
export OPSGATE_TICKET_EXPIRES_SECONDS=14400
export OPSGATE_SUBMIT_TIMEOUT_SECONDS=10
export OPSGATE_SUBMIT_INCLUDE_WARNINGS=false
```

`NYXMON_NOTIFY_CONSECUTIVE_FAILURES` applies to Telegram and OpsGate. The first
failing sample is still stored in history; the first notification of an incident
is sent once the configured warning/error streak is reached. The default is `2`,
so a single transient blip no longer pages.

While an incident stays open, reminders are timed on **elapsed wall-clock
time**, never on a number of samples: `NYXMON_NOTIFY_REPEAT_INTERVAL_SECONDS`
(default six hours) for errors and `NYXMON_NOTIFY_WARNING_REPEAT_INTERVAL_SECONDS`
(default 24 hours) for warnings. A five-minute check and an hourly check
therefore remind on the same schedule. A reminder is evaluated when a failing
sample arrives, so it goes out on the first failing sample after the window has
elapsed. Warnings are never silenced; they simply
remind daily, because a standing warning is usually an acknowledged condition
waiting on an operator or a third party. A successful sample closes the
incident, resetting the streak, the reminder clock, and the immediate-alert
cooldown.

`NYXMON_NOTIFY_REPEAT_FAILURES` is **deprecated and ignored**. Twelve samples
meant about an hour for a five-minute check and about twelve hours for an hourly
one, and that interval dependence is exactly what the elapsed-time model
removes, so the old value is not translated into a duration. If the variable is
still set, the worker logs one warning naming its replacement and carries on.
Values that cannot be parsed, or that fall outside the documented range, fall
back to the default and warn once per distinct value.

Individual checks can override both knobs with a `notification_policy` object in
their `data`, which is how a critical check keeps first-sample paging while the
global default stays at two:

```json
{
  "notification_policy": {
    "consecutive_failures": 1,
    "reminder_seconds": 21600,
    "warning_consecutive_failures": 3,
    "warning_reminder_seconds": 86400
  }
}
```

Every key is optional; anything malformed or out of range warns and falls back
to the global default. Rust policy warnings contain type names instead of raw
values. A shared 1024-key FIFO suppresses repeats; evicted keys may warn again.
See `docs/configuration.md` for the ranges, resolution order and logging contract.


The Rust runner executes at most five checks at a time. Collector execution
admission is `min(NYXMON_CHECK_BATCH_SIZE, 5)`; checks beyond that remain idle
until later iterations, without consuming a lease while waiting for a slot.
The existing largest-check lease estimate therefore still covers execution;
there are no queued claimed waves to add to it. Stale recovery continues to
use the configured batch size (1..100). Shutdown stops admitting tasks and
releases unfinished owned claims without failure results. This deliberately
tightens the retired Python runner's all-at-once behavior. Held-check rechecks
deduplicate IDs and use chunks of at most 500 IDs, reduced further to leave two
parameters below the SQLite connection limit. One transaction commits all
chunks or rolls them all back; only idle, enabled, later-due checks change.

On SIGTERM/SIGINT, the monitor stops taking work and drains its current batch
for up to `NYXMON_SHUTDOWN_GRACE_SECONDS` (default five seconds). Then it cancels
the checks still running, records the results that finished in time (within up
to 15 more seconds, including alerts and check cleanup), and releases unfinished
claims from batches whose checks have retired. If cleanup outlasts that window,
the batch keeps its remaining leases for expiry recovery. Checks that finish
during the grace period record results normally. See the operations
runbook in `docs/configuration.md` for stop-timeout assumptions and crash recovery.

The collector treats `processing` as a lease rather than a permanent state. A
check still processing after `NYXMON_PROCESSING_LEASE_SECONDS` is released,
records a `stale_processing_lease` result, and is scheduled again. The Rust
agent does the same, without waiting for the expiry, for a check whose result it
could not store after two attempts.
Legacy processing rows with missing, zero, or negative claim timestamps
receive one full lease from the time the collector stamps them before recovery,
avoiding duplicate work.
Rust reclaim and legacy timestamp repair share a positive batch-size write cap
per transaction. Expired claims take priority; repairs proceed in ID order with
the remaining allowance and continue on later collector iterations.
A recorded stale-lease result explains the gap in the check's history. The
collector reports these checks together in a single incident, also when the
database refused the recovery result itself. It excludes samples superseded by a newer claim or check definition before
publication. Recovery results never trigger a per-check notification.

Each due batch is handed to the collector in ascending scheduled time, with
check ID breaking ties.

Nyxmon sends two kinds of alert. A per-check alert names one check and keys its
OpsGate ticket on `nyxmon-check-<check_id>`. A collector incident describes the
monitoring worker itself, is deduplicated across collector iterations and across
process restarts, reminds hourly, and keys its ticket on
`nyxmon-collector-<incident_key>`. There are two incident keys:
`collector:stale_processing_lease` opens when an expired lease of an enabled check
is released or a result that could not be stored is noted, and resolves after fifteen quiet minutes. `collector:execution_paused` opens when
a batch exceeds its deadline and new executions pause. It resolves when the
wedged thread exits or on the next worker startup. If SQLite rejects the
startup close, the Rust collector retries on the next iteration. Incident state
lives in the `collector_incident` table, so a deploy in the middle of an incident
does not restart its alert cadence.

Recovery cannot cancel an executor that is still hung outside Nyxmon, so every
executor must have a finite timeout and the lease must exceed its longest valid
runtime. Nyxmon estimates that runtime from each check's timeout/retry settings
and uses the largest enabled-check estimate as the batch-wide lease, automatically
extending an undersized configured value and logging a warning;
`data.max_runtime_seconds` can provide an explicit budget for custom behavior.
Derived per-check estimates are capped at one hour so a mistyped retry value
cannot disable recovery; operators can still set a deliberately larger global
`NYXMON_PROCESSING_LEASE_SECONDS`.
The collector abandons its wait after that execution budget plus a conservative
result persistence/notification allowance of one minute per claimed check, so lease
recovery and alerting resume even if the underlying executor thread remains
wedged. New executions stay paused until that thread exits. With the default
lease, the worst-case batch wait is twenty minutes. Keep the configured lease
at least five minutes plus one minute per claimed check so a service restart
during valid result handling cannot reclaim the batch early.
Nyxmon permits only one abandoned batch at a time; lease recovery and alerts
continue, but another execution batch is not launched until that thread exits.
The paused-collector incident is independent of any single check's cooldown or
maintenance suppression and stays visible even if every member of the abandoned
batch is disabled. A failed send is retried after one minute instead of waiting
out the full hour.
After recording expiry, Nyxmon waits the check's normal interval before the
replacement run. A late result from an expired or superseded claim is discarded: it cannot
replace the latest dashboard observation, release or reschedule a newer claim,
change its notification streak, or trigger an alert. The stale-lease recovery
result remains in history; the discarded execution is logged by check ID.
Unexpected executor exceptions are likewise converted into ordinary error
results so a single broken check cannot strand its batch; exception details stay
in the worker log rather than the stored result.

Notification and incident state is persisted in Nyxmon's internal
`check_notification_state` and `collector_incident` tables, separate from
editable check `data` and from prunable result history. Run
`python manage.py migrate` when upgrading so migration
`0012_notification_reminder_timestamps` is applied; the worker performs the same
schema upgrade idempotently on start, so either order is safe. Existing failure
streaks that had already alerted are adopted as ongoing incidents at upgrade
time rather than re-paged, so a rollout does not produce an alert storm.

Keep the SQLite database in a state directory of its own (for example
`/var/lib/nyxmon/db.sqlite3`), outside any tree a deployment synchronises. A
database inside the deployed source tree can lose a live `-journal`/`-wal`/`-shm`
sidecar to a delete-enabled sync, and a sync that rewrites the containing
directory's ownership makes SQLite fail with
`attempt to write a readonly database` even though the database file itself is
still writable.

Either mitigation works, and they are independent:

- **Relocate** the database to its own state directory, or
- **Exclude** `db.sqlite3` *and* every sidecar (`-wal`, `-shm`, `-journal`) from
  the sync, and stop the sync from rewriting the containing directory's
  ownership (with rsync that means not preserving owner/group on the
  destination).

Excluding only `db.sqlite3` is not sufficient - a delete-enabled sync will still
remove a live sidecar.

Checks can also set `data.notification_suppression` to suppress Telegram and
OpsGate side effects while a maintenance endpoint reports an active or recently
finished window. Nyxmon still stores the warning/error result with
`notification_suppressed` metadata, and suppressed failures do not count toward
the consecutive failure threshold.
`manage.py maintenance` uses the same mechanism for deploys and other planned
work: it holds a service's alerts until a window expires or is ended
([maintenance windows](docs/configuration.md#maintenance-windows)).

### Creating a Custom Notifier

You can create a custom notifier by implementing the `Notifier` interface:

```python
from nyxmon.adapters.notification import Notifier
from nyxmon.bootstrap import bootstrap

class CustomNotifier(Notifier):
    def notify_check_failed(self, check, result):
        # Implement your notification logic
        pass
        
    def notify_service_status_changed(self, service, status):
        # Implement your notification logic
        pass

# In your setup code (modify bootstrap.py or cli.py):
my_notifier = CustomNotifier()
bus = bootstrap(notifier=my_notifier)
```

## Deployment

This repository contains no deployment recipes. NyxMon is deployed from
ops-control with `just deploy-one nyxmon`, which runs the ops-deploy service
`services/nyxmon` (pyinfra): it syncs the Django dashboard (`nyxmon` unit,
Granian behind Traefik) and installs the pinned Rust agent release
(`nyxmon-monitor` unit). `just deploy-help` here prints the same pointer, and
`just logs [SERVICE] [HOST] [N]` follows a unit's journal read-only through
ops-control.

The choice of sqlite as a database backend was deliberate. How to monitor a database going down, when you depend
on the database to monitor?

## Dependency security checks

The dashboard uses Django 5.2.20 LTS from `uv.lock`. Apply the patch on the
next dashboard rollout with `uv sync --frozen` and restart the dashboard.
The Vitest environment uses jsdom 31, which no longer needs `ws` or
`@asamuzakjp/css-color`; the locked parse5 8.1.1 fixes GHSA-wp8c-jm64-5g84. Vitest also pulls in vite; the
locked 8.3.7 fixes GHSA-p4f5-76q4-ffq7. All are test dependencies only (the
dashboard's JavaScript is served as written, without a build step), so this
needs no deployment.

The retained Python tooling requires dnspython >=2.9.0 to address
CVE-2026-114605. Refresh Python environments with `uv sync --frozen`. Production
monitoring uses the Rust agent; this Python dependency change does not change
Rust DNS behavior or require an agent deployment.

The October 2026 refresh updates advisory-affected locked dependencies to patched
versions. Install the reviewed lock with `uv sync --frozen`; use targeted
`uv lock --upgrade-package PACKAGE==VERSION` updates rather than upgrading all packages.
Audit runtime, development and optional dependencies before and after an update,
using the same command as CI's separate **Python dependency audit** job:

```shell
uv run --frozen python scripts/audit_python.py
```

The command exports the frozen lock with all extras and groups (including `dev`
and `dashboard-dev`), then runs `pip-audit==2.10.1` with `--no-deps --disable-pip`.
It installs no project dependencies, uses temporary requirements and HTTP cache
files, and fails if either export or audit fails. It needs access to PyPI's
advisory service. Coverage is the registry graph selected by environment markers
on the running interpreter/platform; isolated pre-commit hook environments and
Rust dependencies have separate checks. CI uses Python 3.13 on Linux, read-only
repository permissions and a ten-minute job timeout.

The audit must fail against the vulnerable lock and pass against the refreshed
lock; rerun the CI checks to verify compatibility.

JavaScript tests now use Vitest 4.1.12 to remove vulnerable test-runner
dependencies. Use Node.js 22 (at least 22.22.2) as in CI, run `npm ci`, then
`just js-audit` and `npm test`. The local audit includes development
dependencies and fails for moderate or higher advisories. Run it explicitly
alongside `just lint`, `just typecheck`, `just test` and `just rs-deny`; it
requires npm registry access and adds no CI workflow. The refresh fixes
GHSA-qxg6-89mg-rqv8 and GHSA-xp26-3454-mjgp in the development mock server
(the latter is Windows-specific); these are not deployed-dashboard vulnerabilities.

`npm test` includes Chromium tests against synthetic production-template fixtures.
Run `uv sync --frozen` and `npx playwright install chromium` before the first run;
Linux CI installs browser system dependencies with `--with-deps`.

Dashboard component tests and refresh behavior are documented in
[docs/dashboard-components.md](docs/dashboard-components.md).

## Editing health checks

Edit forms save only check definitions and preserve the Rust agent's runtime
status, claim timestamp and schedule. Changing the interval makes an untouched
idle check due immediately; a concurrent claim, completion or scheduling action
keeps its schedule. Disabled-only POSTs to the edit endpoint update only the disabled flag.
Dashboard card toggles retain their existing scheduling behavior.

Each browser edit carries a signed definition fingerprint (including configuration
and credentials, without exposing them in the fingerprint). If another operator
changes or deletes the check, the form keeps submitted values and asks you to
reload and reconcile. Runtime-only agent changes do not invalidate an edit.
Programmatic form saves compare against the definition loaded when the form was
constructed. Deleted checks are never recreated by an edit.

With read/write database routing, existing-check saves compare the definition,
update it and read it back inside one transaction on the resolved writer.
Replica lag cannot supply the save acknowledgement; a failed readback rolls back
the update. Confirmed deletions likewise reserve, compare and cascade on one
writer. See [deletion confirmations](docs/configuration.md#private-dashboard-responses-and-deletion-confirmations).

## Current monitoring evidence

The Rust agent publishes a probe result and its notification transition only
while the check's executed definition (service, name, type, target, interval,
enabled flag and configuration) still matches in the publication transaction.
An edit or deletion during a probe supersedes its completion: the old sample is
discarded and cannot change alert state or send a notification. Only the matching
old claim is released; an operator's schedule or newer claim is preserved.
Probes run outside database write transactions. Edits after publication do not
revoke an already committed notification intent. This ships in Rust agent
`agent-rs-v0.1.3`; production runs a later release.

The warning digest selects each enabled check's latest result by timestamp,
then ID for ties, matching the dashboard. A later-inserted backdated warning
cannot reopen a warning after a newer recovery. Existing suppression and
notification cadence rules remain in effect.

Login limits for the dashboard and admin use atomic database reservations before
password checking, shared across workers. Apply migration
`0014_login_throttle_bucket` before starting the updated dashboard. See
[failed login limits](docs/configuration.md#failed-login-limits) for fixed-window,
cancellation and process-restart behavior.

Service edits carry a browser revision and update only the loaded service name.
A concurrent deletion or rename returns a conflict with the submitted name intact;
reload and reconcile before saving. Older open forms must be reloaded once. The
conditional update cannot reinsert a deleted service.

Rust store scheduling accepts batch sizes 1..100 and reclaim leases of at least
30 seconds (the runner's bounds); invalid calls return `InvalidArgument` before
SQL. The DB actor admits at most 32 queued/running operations. Calls waiting for
admission are cancellable; sent operations retain their slot until completion,
even when their caller is cancelled. Startup and `--check-schema` also verify
primary keys and foreign keys, so restored tables with only matching column
names are refused without repair. See [the schema contract](agent-rs/README.md#schema-contract).

Dashboard quick toggles require the card's signed definition revision, just like
full edits. A stale or missing revision returns a fresh 409 conflict card without
changing enablement; reload and review it before toggling again. Runtime agent
updates alone do not invalidate a revision. Status, Run now and toggle fragments
load the check and its five latest results in one SQLite read snapshot after any
mutation, then render outside the transaction. Login windows start after writer
admission, so database lock waits cannot create already-expired reservations.

### Rust agent startup and ownership

Since `agent-rs-v0.1.6` the Rust agent requires Django migrations through
`0015_healthcheck_claim_generation`; the deploy runs them before it starts the
new agent. Existing processing rows receive
distinct tokens; every new claim gets a fresh random 128-bit generation, so
clock repetition/rollback cannot revive an old completion or release. Check and
result IDs must match before persistence. The retired Python agent is unchanged.

Startup verifies the named lock inode and parent after acquisition, plus required
SQLite affinities/nullability from the Django-generated schema contract. Keep
lock names stable during a live run. Stderr escapes controls and limits physical
records to 8192 bytes plus newline, marking truncation explicitly.

Shutdown drains accepted DB actor operations before releasing singleton ownership.
The caller waits up to 15 seconds and reports drain uncertainty as failure; the
actor keeps its lock until SQLite closes even if an embedded caller times out.
See [Rust agent contracts](agent-rs/README.md) for migration and shutdown details.


### Shared system resolver capacity

Since `agent-rs-v0.1.6`, HTTP and site DNS/scoped-IP probes share mail resolution’s 16-job
process-wide cap. Jobs queued/running in the blocking pool retain admission
until the underlying system/NSS call ends, even after caller timeout or
cancellation. Admission remains inside each caller’s deadline; capacity returns
when libc returns. Plain IP literals bypass blocking work. HTTP here means the
check-side `HttpSession` (HTTP checks and suppression fetches). Explicit DNS
protocol checks are unchanged, and notification delivery, ping/TCP-check host
resolution and scoped DNS-check nameserver addresses still resolve outside this
cap.


### Nonblocking agent diagnostics

Since `agent-rs-v0.1.6`, Rust agent stderr uses one dedicated writer with a nonblocking queue of 128
records (at most 8193 bytes each). If the writer thread cannot start, the agent
and `run-check` exit with status 1. A full queue drops new records and increments
`nyxmon_agent::logging::dropped_log_records()`. Checks, deadlines and signal
handling continue while the stderr consumer is blocked. Exit closes the queue to
new records and allows up to 250 ms to drain and flush it, even when full. The
binary never joins the writer. `nyxmon_agent::logging::log_flush_failed()` reports
a terminal stderr flush error. Overload or blocked shutdown can lose logs,
including the payload-free panic diagnostic. See the [stderr delivery contract](agent-rs/README.md#nonblocking-stderr-delivery).
