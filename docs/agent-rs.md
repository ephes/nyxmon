# Rust Monitoring Agent (`nyxmon-agent`)

`nyxmon-agent` is a Rust port of the monitoring agent (`start-agent`). It
runs the same checks against the same SQLite database, writes the same rows,
sends the same Telegram and OpsGate messages and takes the same command line
and environment variables, so it replaced the Python agent in the
`nyxmon-monitor` service without the dashboard noticing which one wrote a row.
The Python agent (`start-agent` in `src/nyxmon`) stays in the repository, but
it is no longer deployed and no longer a rollback target.

The contract is `agent-rs/PLAN.md`; build, test and release commands are in
`agent-rs/README.md`. This page is the overview for operators and
contributors.

```{note}
Production runs the Rust agent since 2026-10-16 (cutover with release
`agent-rs-v0.1.0`; the release macmini runs is the ops-control pin
`nyxmon_agent_rust_version`, see `agent-rs/README.md` for the releases). Before
the switch the binary was validated by the process tests, an offline parity
harness and a shadow run on the production host. After a clean 7-day soak the
Python fallback was retired on 2026-10-25: the deployment no longer offers a
switch back to `start-agent`, and the parity harness, the shadow-run tools
and the fixture drift test were removed (see git history). Rollback is a
previous Rust release pin, or git history. The `start-agent` entry point
remains in `src/nyxmon` but is not deployed; removing it together with its
`_ensure_schema` DDL is a separate follow-up.
```

## Architecture

The binary is one process with one tokio runtime (two worker threads, up to
32 blocking threads for the system resolver) and one dedicated thread that
owns the only read-write SQLite connection (the "DB actor"):

| Component | Crate | Python counterpart |
| --- | --- | --- |
| JSON values with CPython semantics (`PyJson`), environment readers, notification policy, suppression rules, the notification decision, the site observer state machine, lease estimate | `nyxmon-core` | `domain/`, `service_layer/`, `site_connectivity.py` (pure parts) |
| SQLite store: claims, stale reclaim, release, result persistence, incidents, cleaner deletes, schema verification, the agent lock | `nyxmon-store` | `adapters/repositories/sqlite_repo.py`, `agent_lock.py` |
| Check executors: `http`, `json-http`, `json-metrics`, `tcp`, `ping`, `dns`, `smtp`, `imap`; maintenance-suppression fetch | `nyxmon-checks` | `adapters/runner/executors/` |
| Telegram (MarkdownV2 with plain-text fallback), OpsGate tickets, the logging notifier (`--shadow`) | `nyxmon-notify` | `adapters/notification.py` |
| Collector loop, batch runner, result handler, cleaner, site observer runtime, CLI and shutdown | `nyxmon-agent` | `collector.py`, `async_runner.py`, `handlers.py`, `cleaner.py`, `cli.py` |

Long-lived tasks: the collector loop (one batch task per iteration), the
cleaner loop (unless `--disable-cleaner`), the site observer (only when
`NYXMON_SITE_CONNECTIVITY_MODE` is not `off`) and the main task that handles
signals. Every store operation is one transaction; writes start with
`BEGIN IMMEDIATE`. Checks of a batch run concurrently and their results are
handled one at a time in completion order (suppression, decision,
persistence, notification, acknowledgement), as in Python. See
{doc}`concurrency-overview` for both runtimes.

HTTP checks use a small HTTP/1.1 client that reproduces httpx (URL handling,
per-read timeouts, redirects, cookies, decoding). Two deliberate differences:
each check keeps its cookies to itself (no jar shared across the checks of a
batch), and the configured `timeout` also bounds each whole attempt,
redirects and body included. TLS is rustls with the
system roots (TLS 1.2+). The binary is built for `x86_64-unknown-linux-gnu`
against glibc 2.35 or older, so names resolve through `getaddrinfo` and
`nsswitch.conf` exactly like Python (PLAN.md 8.1).

## Schema contract

Django migrations own the database schema. The Rust agent runs no DDL: at
startup it checks that every table and column it uses exists and that the
`nyxboard` migration it needs (`0015_healthcheck_claim_generation`) is applied,
and refuses to start otherwise (exit 1 with contract diagnostics). It also
checks required primary/foreign keys, SQLite affinities and required nullability
against the generated migrated schema. Additive columns/indexes remain allowed. The
undeployed Python agent still creates and upgrades its tables itself
(`_ensure_schema`, to be removed with it), but **new DDL must never be added
there**: a schema change is a Django migration,
and `just rs-fixtures` regenerates the schema contract the Rust tests and
`tests/unit/test_agent_rs_schema_contract.py` check. A migration that the
Rust agent needs raises its minimum migration and is a breaking agent
release.

`nyxmon-agent --db PATH --check-schema` runs the same verification
read-only, without the lock, and exits 0 or 1; the deployment role runs it
before it points the service at a new binary.

## What "same behaviour" means

PLAN.md 1.3 defines three parity classes:

- **P1 — exact**: every SQL effect (rows, columns, values, transaction
  boundaries), `check_result.status` and the keys, key order and values of
  `check_result.data` (serialised like Python's `json.dumps`), notification
  decisions and `check_notification_state` transitions, collector incident
  payloads, the text of every Telegram, OpsGate and collector message,
  environment variables, CLI flags, exit codes, signal handling, and the
  operator log lines listed in PLAN.md 1.7. Pinned by fixtures that the
  Python code generated (`agent-rs/fixtures`). Since the Python fallback was
  retired (2026-10-25) the fixtures are Rust-owned test data: the generators
  and the drift test are gone, and a behaviour change edits the fixture
  together with the Rust code.
- **P2 — equivalent**: error messages that come from library exceptions
  (`str(exc)` of httpx, ssl, smtplib, dnspython), durations, other log lines,
  and the order of set reprs in configuration errors.
- **P3 — intentional divergences**, listed exhaustively in PLAN.md 1.5. The
  owner's parity policy: byte parity for everything that occurs in
  production configurations and network responses; for exotic inputs that
  do not, the Rust agent may fail closed (a `configuration_error` or a clear
  error result) instead of reproducing CPython internals, and each such case
  is documented and pinned by a test.

### Divergences (PLAN.md 1.5)

| | Divergence |
| --- | --- |
| D-2 | Set reprs in configuration error messages are sorted. |
| D-3 | At shutdown an in-flight batch is aborted before leases are released, so no result is written after the release (Python could still persist one). |
| D-4 | An executor panic is `executor_exception` with message `panic`. |
| D-5 | No DDL; an old schema refuses to start (see above). |
| D-6 | Only ASCII digits count as digits (environment values, JSON paths, numeric strings). |
| D-8 | JSON with lone UTF-16 surrogates (and `data` the store cannot decode) is rejected as a whole; such a check reports `configuration_error`. |
| D-9 | rustls instead of OpenSSL: no TLS 1.0/1.1, no SHA-1 signatures, no RSA keys under 2048 bits; server names rustls cannot represent are sent without SNI and fail verification closed. |
| D-10 | The agent lock file `<db>.agent.lock` (also taken by the Python agent). |
| D-11 | `health_check.data` that is JSON `null` reads as `{}`; other non-objects are "no configuration" for policy, suppression and site dependency. |
| D-12 | Random values (SMTP correlation token, OpsGate boundary nonce) differ by nature. |
| D-13, D-15 | Proxy environment variables are not honoured (neither by the notifiers nor by HTTP checks and the suppression fetch); the production unit sets none. |
| D-14 | SMTP `from_addr`/`to_addr` must be plain ASCII addresses (optionally with a display name); anything else is a `configuration_error`. Server replies must use one consistent three-digit code per (multiline) reply. A partial recipient refusal after DATA acceptance is nonretryable `partial_delivery` (Python: retryable `recipient_refused`, which could resend to accepted recipients). |
| D-16 | DNS: non-ASCII names, DNS-over-HTTPS nameservers in `resolv.conf` and some malformed responses are handled differently from dnspython. |
| D-17 | Non-UTF-8 `PATH` entries are skipped when looking up `ping`; `PATH` candidates must be executable regular files (or symlinks to them), so executable special files such as FIFOs are skipped where `shutil.which` accepts them. Direct `run_process` calls reject a timeout without a positive, representable deadline with `ValueError` before spawning (validated check configuration never passes one). |
| D-18 | IMAP: non-string hosts; out-of-range, unparsable or future (`invalid_message_date`) INTERNALDATEs; subjects as one escaped quoted printable-ASCII literal; bounded batched UID FETCH and conflicting duplicate FETCH dates (`incomplete_scan`; records without INTERNALDATE are ignored instead of Python's first-record rule); destructive cleanup fenced by SELECT UIDVALIDITY plus NOOP (`invalid_mailbox_generation`, nonretryable); cleanup runs CAPABILITY before UID STORE and treats missing or malformed CAPABILITY data as `unexpected_error` (Python: STORE first, loose parsing, EXPUNGE skipped without data); an unconfirmed UID EXPUNGE after a confirmed STORE is a nonretryable `imap_cleanup_failed` warning with `cleanup_stage="flags_set"` (Python: `execution_error`). |
| D-19 | A persisted site payload that cannot be restored stops the observer with a log line. |
| D-20 | Processing leases beyond SQLite's integer range. |
| D-21 | Rust cleanup batches accept only 1..=1000 rows and continue while either sessions or results fill a batch. The retired Python cleaner has no upper limit and stops on a short result count. Result totals exclude sessions in both agents. |
| D-22 | Notifier credentials are scrubbed in raw/encoded diagnostics; ticket IDs are bounded scalars and approval links use URL segments. Optional ticket construction failures keep the alert. Telegram delivery requires a valid success envelope and message ID (see [configuration](configuration.md#opsgate-integration)). |
| D-23 | Invalid notification-policy warnings project only key/check ID, fixed reason and static type name, never rejected values or nested contents. Rust-owned policy fixtures pin the changed diagnostic text. |
| D-24 | Shared warning deduplication retains at most 1024 keys in FIFO order across policy/site/runtime scopes; repeats do not refresh order and evicted keys may warn again; more than 1024 cyclically recurring keys warn on every evaluation. Environment warnings keep separate bookkeeping. |
| D-26 | The site observer logs recheck completion only after the cleared recheck is persisted; a failed write keeps the recheck pending and retries it later (Python logged first and cleared it in memory regardless). |
| D-27 | json-metrics requires a final 2xx other than 206 Partial Content; every other final status (including an unfollowed 3xx such as 304) is `http_error` `HTTP <s>` without reading the body, and only 5xx is retried (Python: `http_error` only for `>= 400`). A final response with an otherwise accepted status and a `Content-Range` header also returns a nonretryable `http_error` before reading the body (Python ignores the header). Comparing a boolean with a number fails for every operator with `reason="type_mismatch"` (Python compared `True` as `1`); int/float comparisons are unchanged. |
| D-28 | An SMTP message whose recipients were all refused with 4xx replies is `temporary_failure` and retried (Python: permanent `smtp_error`). |
| D-29 | A result the store refused is saved once more after a second; if that fails, the next collector iteration records the gap and reschedules the check (Python: only the lease expiry did). A gap the stale-lease incident could not take up is added by a later iteration (Python: logged only). |
| D-30 | After the clock stepped back, a check scheduled more than its interval ahead is due at once, a claim dated more than a lease ahead gets a new lease, and a reminder, cooldown, delivery retry, hold or site connectivity wait dated further ahead than its own wait counts as elapsed (Python: all wait until the old time is reached). |

D-1 and D-7 were withdrawn: non-standard JSON numbers and big integers are
handled exactly like CPython.

## Operations

### Command line

`nyxmon-agent` accepts `start-agent`'s flags with the same defaults
(`--db`, `--interval`, `--cleanup-interval`, `--retention-period`,
`--batch-size`, `--disable-cleaner`, `--log-level`, `--enable-telegram`) and
reads the same environment variables ({doc}`configuration`). Additions:

| Command | Purpose |
| --- | --- |
| `nyxmon-agent --version` | `nyxmon-agent <version> (<git commit>)` |
| `nyxmon-agent --db PATH --check-schema` | verify the schema read-only, exit 0/1 |
| `nyxmon-agent --db PATH --shadow` | the logging notifier with one machine-readable line per alert (`notification check_id=<id> status=<s> error_type=<t>`) instead of Telegram/OpsGate; `TELEGRAM_*`/`OPSGATE_*` are ignored and `--enable-telegram` is refused. Only the notifier changes: checks run, results and notification state are written and the cleaner deletes as in production, so use it only on a copy of the database, and disable the `smtp` and `imap` checks in the copy first (an SMTP check sends real mail; an IMAP check deletes the messages it matched, which the production check expects). |
| `nyxmon-agent run-check --db PATH --check-id N [--imap-no-delete]` | execute one check from a read-only database and print the result as one JSON line; no lock, no result row, no notification; disabled checks run too |

Log lines go to stderr in the Python format
(`%(asctime)s - %(name)s - %(levelname)s - %(message)s`, the Python logger
names). Exit status: 0 after SIGTERM/SIGINT, 1 for a missing database, an old
schema, a held agent lock or a fatal database error, 2 for usage errors.

`run-check` verifies the schema and reads the selected check from the same
read-only SQLite snapshot. It closes the snapshot before executing the check.
If writing the JSON line fails, for example because stdout is a closed pipe,
it logs the error and exits with status 1.

### One agent per database

The Rust agent resolves the existing database path and takes an exclusive
`flock` on `<canonical db path>.agent.lock` before opening SQLite through that
same canonical path. Symlinked and relative spellings share ownership. Missing,
non-regular and hard-linked databases are refused; initialize through Django
migrations. Lock-file symlinks, FIFOs, directories and hard links are refused.
Keep the state directory trusted and stable, and never delete the lock file.
The local Python agent also locks the canonical database path. Stop older Python
processes before switching agents. A competing agent exits 1 with
`another nyxmon agent holds <lock path>; refusing to start` (see "Operations:
one agent per database" in {doc}`configuration`). A database copy has its
own lock, so a `--shadow` run on a copy does not conflict with the
production agent.

### Shutdown

SIGTERM and SIGINT stop new claims, give a running batch
`NYXMON_SHUTDOWN_GRACE_SECONDS` (default 5) to finish, record the results
that finished in time, abort the rest and release their claims (idle again,
next run one check interval later), so they never turn into stale-lease
results. After SIGKILL the
claims stay until the processing lease expires. On restart the collector
reclaims expired leases and records `stale_processing_lease` results for the
enabled checks whose samples are still current at publication. It reports the
committed results together in one batch alert.

### Deployment and rollback

The `nyxmon-monitor` unit runs the pinned `nyxmon-agent` release
(`/opt/nyxmon-agent/<version>/nyxmon-agent`); the ops-deploy service
`services/nyxmon`, run from ops-control, installs, validates (`--version`,
`--check-schema`) and selects it. Rollback is pinning the previous Rust release again (the
previously selected version stays installed) and deploying, or a revert
from git history. Until 2026-10-25 the deployment (then the ops-library
Ansible role) could also switch back to the Python agent (`nyxmon_agent_impl: python`); that fallback is retired.

The cutover on 2026-10-16 was verified as in PLAN.md 9.3: every enabled check
had a new result within its interval, the status distribution matched the
hour before, no claim got stuck, one controlled failing check sent exactly
one Telegram message and opened one OpsGate ticket, and a rollback drill
(Rust to Python and back, two deploys) showed each agent continuing on the
database the other left. Memory against the budget of PLAN.md 4.4: cgroup
memory about 12 MB (peak 14.4 MB) and anonymous RSS about 10.7 MiB; `ps`
reports about 21 MiB RSS, of which about 10.3 MiB is the file-backed mapping
of the binary. The ops-control runbook `docs/NYXMON_RUST_AGENT.md` has the
commands and the deploy log.

## Testing

- **Fixtures** (`agent-rs/fixtures`): expected outputs of every pure function
  and of executor runs against scripted servers, generated from the Python
  code until 2026-10-25 and Rust-owned test data since; the Rust tests replay
  them. `just rs-fixtures` regenerates only the schema contract
  (`fixtures/schema/`) from the Django migrations.
- **Process tests** (`agent-rs/crates/nyxmon-agent/tests/binary.rs`): the
  built binary against temporary databases and fake servers (signals,
  SIGKILL and stale-lease reclaim, the cleaner, the site observer, the lock,
  `run-check`).
- **Before the cutover** an offline parity harness (both agents side by side
  against scripted fake servers, PLAN.md 7.4) and a shadow run on the
  production host (PLAN.md 9.1) compared the two implementations. Both were
  removed with the Python fallback on 2026-10-25; see git history.

## Startup, publication and shutdown contracts

Lock admission checks the opened lock against its current name and pins the
parent directory identity after acquisition. A replacement is refused without
unlinking anything. Keep the lock namespace stable throughout the live run.
Stderr escapes record-breaking controls and limits each physical UTF-8 record
to 8192 bytes plus newline, marking truncation with `[truncated]`.

Before adopting this agent, apply Django migration 0015 (an older agent may keep
running during the migration; see `agent-rs/README.md`). Existing
processing rows receive distinct UUID generations; idle rows start empty. Every
new Rust claim assigns a fresh random 128-bit token atomically. Completion and
release compare this token, independently of wall-clock expiry timestamps; a
late result cannot complete a same-second replacement claim. Check and result
IDs must match or persistence fails before any transaction changes.

Shutdown closes/drains the DB actor after task supervision. New submissions are
rejected; accepted writes survive cancellation. Close acknowledges after SQLite
closes. A 15-second drain timeout or actor death fails shutdown. The actor retains
the singleton lock through connection closure even if the caller times out or an
embedded runtime stops, so ownership cannot transfer ahead of old writes.
