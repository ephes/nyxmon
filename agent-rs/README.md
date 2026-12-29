# nyxmon-agent (Rust)

A Rust port of the nyxmon monitoring agent (`start-agent`). The contract is
[`PLAN.md`](PLAN.md). **Production (macmini) runs this agent since
2026-10-16** (release `agent-rs-v0.1.0`, slice S16; later releases are
pinned in ops-control): the ops-deploy service `services/nyxmon`, run from
ops-control, installs a pinned release binary and runs it (PLAN.md 8 describes
the original Ansible role it replaced). rsync and git deploys still ship `src/`
only; `agent-rs/` reaches the host only as a release.

The Python fallback was retired on 2026-10-25: the deployment can no longer
switch back to `start-agent`, rollback is a previous Rust release pin or git
history, and the transition tooling (the offline parity harness, the
shadow-run tools and the fixture drift test with its generators) was removed;
see git history. The Python agent stays in `src/nyxmon` but is not deployed;
removing it together with its `_ensure_schema` DDL is a separate follow-up.

Releases are cut from the commit that sets the crate version (see
"Releases" below): `agent-rs-v0.1.10` (2026-12-29: checks and alerts go on
after the system clock stepped back, a check whose result could not be stored
runs again after its interval, a digest warning ends an error incident, SMTP
checks are retried after greylisting)
follows `agent-rs-v0.1.9` (2026-12-15, `e154b29`: DNS fallback to
listed servers, JSON metrics `Content-Range` rejection, every attempt capped
by the remaining execution budget, the default retry budgeted and a 16 MiB
body limit, sample receipt kept when the notifier raises, legacy SQLite text
and claim order matching Python, `jiff` log timestamps)
follows `agent-rs-v0.1.8` (2026-11-26, `efa8ad3`: notification
request validation and IPv4 fallback order, cancelled checks joined before
the drain acknowledgement, database generation check at startup, stderr
writer and flush reporting, suppression selector and timeout handling,
2xx-only JSON metrics reads and boolean/number threshold mismatches, IMAP
cleanup capability checks, ping deadline and lookup checks, site observer
recheck ordering)
follows `agent-rs-v0.1.7` (2026-11-24, `7c40c6d`, stop-signal handling at
startup and a shared shutdown deadline, claim release after a batch panic,
DNS TCP fallback truncation, IMAP FETCH indexing, retention log counts)
follows `agent-rs-v0.1.6` (2026-11-18, `65ef1e3`, the first one built
locally, ships the fixes marked "pending Rust rollout" in the CHANGELOG)
follows `agent-rs-v0.1.5` (2026-11-15, `1a22db0`, bounded IMAP scans,
hardened notification delivery and suppression evidence, store admission and
schema constraint checks, strict json-metrics input) follows
`agent-rs-v0.1.4` (2026-11-12, `e854b58`, bounded fleet execution,
per-check cookies, whole-attempt HTTP deadlines and json-metrics clock bounds),
which follows `agent-rs-v0.1.3` (2026-11-12, `291a7e5`), which follows
`agent-rs-v0.1.2` (2026-11-02, `cb3928b`, warning digest delivery mode) and
the eMudhra security patch
[`agent-rs-v0.1.1`](https://github.com/ephes/nyxmon/releases/tag/agent-rs-v0.1.1),
published on 2026-10-21 from `c578530b64561c43ea56eb4377a9a03dd2131ddc`.
Publication is separate from the managed deployment and running-process proof:
the version macmini runs is the ops-control pin
(`nyxmon_agent_rust_version`).

Status: slice S1 (foundations): workspace, CI, recipes, the `pyjson`
module, the fixture pipeline, the environment readers, the domain types and
the TLS helpers; slice S3 (alerting core): notification policy, site
dependencies, the site snapshot hold logic, maintenance-suppression rules,
the notification decision, the runtime (lease) estimate and the incident
delivery markers, all pure functions in `nyxmon-core`; slice S4 (site
observer core): the site connectivity observer as a pure state machine
(`nyxmon_core::site::Observer`: path and phase machines, payload codec and
restore, ongoing alert, summaries, recovery recheck, message rendering) whose
I/O goes through the `SitePorts` trait; slice S2 (store): the SQLite
store (`nyxmon-store`: DB actor and every repository operation), the schema
contract and the agent lock; slice S5a: the `http`, `json-http` and
`json-metrics` executors with their configs, the json-metrics evaluation
and the httpx-compatible HTTP client; slice S5b part 1: the
maintenance-suppression fetch, and the DNS check's configuration, text
helpers and wire format; S5b part 2: the `dns` executor on an own stub
resolver that follows dnspython.

Slice S8 adds the notifiers (`nyxmon-notify`): Telegram with the OpsGate
ticket integration, and the logging notifier (`--shadow`).

Slice S9a adds the agent runtime library (`nyxmon-agent`): the executor
registry (`nyxmon_checks::registry`), the batch runner with the shutdown
intake stop, the result handler (`add_check_result`: suppression, decision,
persistence, notification, acknowledgement), the results cleaner and the
Python log format. Slice S9b adds the collector loop (claim, execute, sleep)
with the shutdown grace period, intake stop and lease release, the CLI
(`start-agent` flags plus `--check-schema` and `--shadow`), startup
validation and signal handling: the binary runs.

Slice S10 adds collector reliability: restart reconciliation, the
runtime-derived processing lease, stale-lease reclaim with
collector-internal results, the batch deadline that abandons a wedged batch
and pauses execution, and the two collector incidents
(`collector:stale_processing_lease`, `collector:execution_paused`) with
delivery retry and acknowledgement.

Slice S11 adds the site connectivity runtime (`nyxmon_agent::site`): the
default probe runner (TCP connects to address literals, `getaddrinfo` for
DNS names), the observer task with its ports on the store and the process
notifier, the snapshot channel the result handler reads, and the
unobserved-requirement warning. With `NYXMON_SITE_CONNECTIVITY_MODE` set to
`observe` or `enforce` the binary now runs the observer like the Python
agent.

Slice S6 part 3 adds the `ping` executor (`nyxmon_checks::ping`): the
system `ping` binary as a subprocess per attempt, with the command line,
output parsers and statistics in `nyxmon_core::ping_text`.

Slice S12 adds `nyxmon-agent run-check`, the process tests of PLAN.md 7.3
(signals, SIGKILL and stale-lease reclaim, the cleaner), the offline parity
harness against the Python agent, the shadow-run tools (both removed on
2026-10-25) and the operator documentation (`docs/agent-rs.md`).

Slices S13 to S16 released and rolled out the binary: the release pipeline
(S13), the deployment role switch and the install on macmini (S14), the
shadow run on macmini (S15) and the production cutover with a controlled
test alert and a rollback drill (S16, 2026-10-16).

## Layout

```
agent-rs/
  Cargo.toml            workspace; release profile (thin LTO, stripped)
  Cargo.lock            committed; every build uses --locked
  rust-toolchain.toml   pinned toolchain (also the MSRV)
  deny.toml             cargo-deny policy (licenses, advisories, sources)
  scripts/
    release_checks.py   release workflow checks (version, GLIBC floor, smoke, pack)
  PLAN.md               the implementation plan and parity contract
  TESTMAP.md            Python test -> Rust test coverage, per slice
  crates/
    nyxmon-core/        pure logic (no I/O): pyjson, env readers, domain types,
                        alerting (policy, site, suppression, decision, lease)
    nyxmon-store/       SQLite store: DB actor, all SQL, schema contract, agent lock
    nyxmon-checks/      executors (S5-S7); TLS helpers (S1)
    nyxmon-notify/      Telegram, OpsGate, logging notifier (S8, done)
    nyxmon-agent/       runtime library (runner, result handler, cleaner, logging)
                        and the binary (S9+)
  fixtures/
    generate_schema.py  writes schema/ from `manage.py migrate`
    *.json              fixtures generated from the Python code until
                        2026-10-25, Rust-owned test data since
    schema/             the Django schema contract (generated)
```

## Requirements

- [rustup](https://rustup.rs); it installs the toolchain pinned in
  `rust-toolchain.toml` on first use. Run cargo from inside `agent-rs/` (the
  just recipes do) so the pin applies; a non-rustup `cargo` on `PATH` ignores
  the pin.
- `uv` for the schema contract generator (`uv sync` at the repository root).
- Docker only for `just rs-build-linux`; on an ARM Mac the Docker VM needs
  amd64 emulation (Docker Desktop's default; colima: `--vz-rosetta` or
  QEMU binfmt), otherwise the container fails with `exec format error`.

## Commands

From the repository root:

| Command | What it does |
| --- | --- |
| `just rs-test` | `cargo test --workspace --locked` |
| `just rs-lint` | `cargo fmt --all --check` and `cargo clippy --workspace --all-targets --locked -- -D warnings` |
| `just rs-fmt` | format the workspace |
| `just rs-fixtures` | regenerate the schema contract `fixtures/schema/` from the Django migrations |
| `just rs-build` | release build for the host (`agent-rs/target/release/nyxmon-agent`) |
| `just rs-build-linux` | release build for macmini (`x86_64-unknown-linux-gnu`, glibc) in a pinned `rust:<ver>-bookworm` container; output under `agent-rs/target/docker-linux-amd64/` |
| `just rs-deny` | `cargo deny --locked check` against `deny.toml` (licenses, advisories, sources); needs [cargo-deny](https://github.com/EmbarkStudios/cargo-deny) on `PATH` |
| `just test` / `just lint` / `just typecheck` | the Python checks followed by `rs-test` / `rs-lint` / `cargo check --workspace --all-targets --locked` |

Tests must not depend on how busy the host is. When you add one:

- Load the schema and seed many rows in one transaction (`TestDb` does this).
- Test a deadline against a scripted server with `skip_time` (`Action::Skip`,
  `Step::Skip`): the server moves tokio's clock by tens of seconds between two
  pieces of its answer, so nothing waits and the margins are seconds, not
  milliseconds. In memory, `start_paused` is enough. Code that reads
  `std::time::Instant` (the DNS lifetime, the JSON metrics budget) needs real
  time.
- Give a timeout that must not expire in the test a value it cannot reach.
- Take a refused address from `closed_port()`, and take a lock another owner
  just released with `lock::acquire_released`.

CI runs the same Rust checks in the `rust` job of `.github/workflows/ci.yml`,
plus `cargo deny --locked check` (a pinned, checksum-verified cargo-deny
release; PLAN.md R9), and reports the release binary size; the schema
contract test runs in the `python` job as part of pytest.

## Running the binary

```
nyxmon-agent --db PATH [--interval 5] [--cleanup-interval 3600]
             [--retention-period 86400] [--batch-size 1000] [--disable-cleaner]
             [--log-level INFO] [--enable-telegram]     # start-agent's flags
nyxmon-agent --db PATH --check-schema    # verify the schema read-only, exit 0/1
nyxmon-agent --db PATH --shadow          # alerts as machine-readable log lines, no Telegram/OpsGate
nyxmon-agent run-check --db PATH --check-id N [--imap-no-delete] [--log-level LEVEL]
nyxmon-agent --version
```

`run-check` verifies the schema and reads the selected check from the same
read-only SQLite snapshot. It releases the snapshot before executing the check
(no lock, no result row, no notification; disabled checks run too) and prints one
JSON line, `{"check_id": N, "check_type": "...", "status": "...", "data":
{...}}`, on stdout; logs go to stderr. `--imap-no-delete` keeps the matched
messages of an IMAP check in the mailbox. Exit status 0 when the check ran and
its result was written, or 1 for a missing database, an old schema, an unknown
id or an output failure such as a closed stdout pipe (PLAN.md 7.4).

`--shadow` replaces only the notifier: checks run, results and notification
state are written and the cleaner deletes as in production. Use it only on a
copy of the database, with the `smtp` and `imap` checks disabled in the copy
(an SMTP check sends real mail; an IMAP check deletes the messages it
matched, which the production check expects).

### Notification diagnostic text

The logging notifier emits one line per alert in normal and `--shadow` modes.
Untrusted check names and shadow error types keep at most 200 Unicode code
points; normal-mode result diagnostics keep at most 1000, each followed by an
accurate truncation marker when needed. Controls, format characters and Unicode
line/paragraph separators become `?`; trusted IDs and statuses remain intact.
This deliberately hardens legacy Python fixture text. Delivery still succeeds
once the line is written. Adopting this change requires a later Rust rollout.

Handwritten sanitizer invariants supplement the frozen fixtures: safe Unicode,
200-code-point strings/keys, 25 input entries per container, and containers
omitted at depth four (root depth zero). Scalars remain allowed there. Sanitized
key collisions replace the earlier value in place; omission counts refer to
input entries, and the reserved `[omitted]` marker replaces a colliding key.
Run these offline cases with `cargo test -p nyxmon-notify --locked` in `agent-rs/`.

## Releases

Releases are built and published locally by `scripts/local_release.py`,
driven by `local-release.json` (PLAN.md 8.2); there is no release workflow
and no CI run (the tag-triggered `.github/workflows/agent-rs-release.yml` was
removed on 2026-11-18). The same program releases mailgun-relay, opsgate and
the graphyard agent; ops-deploy's `rust/scripts/release.py` follows the same
approach. Needs Docker with working `linux/amd64` containers (on an Apple
silicon Mac: colima with `vmType: vz` and `rosetta: true`; the build checks
that `docker run --platform linux/amd64 ubuntu:22.04 uname -m` prints
`x86_64`), `git`, `cargo` (for `cargo metadata`) and an authenticated `gh`
2.74.0 or newer.

- Bump `version` in `Cargo.toml`'s `[workspace.package]` (and `Cargo.lock`),
  add the CHANGELOG entry, merge to `main` and push, then from a clean
  checkout of that commit run `just rs-release` (builds and checks,
  publishes nothing) and `just rs-release-publish`. `just rs-release
  --compare-released` builds an already tagged version as a dry run that
  `publish` refuses.
- `build` refuses a worktree with changes or untracked files, a commit that
  is not on `main` on GitHub, a non-empty output directory and a version
  whose tag `agent-rs-v<version>` already exists. It reads the crate version
  from the same pinned commit archive used for the build, including when
  selecting the tag for `--compare-released`.
- Image phase, the only one with network: two `ubuntu:22.04` images (base
  pinned by digest), one of the Docker engine's own platform and one
  `linux/amd64` (glibc 2.35), each with `ca-certificates` at least at the
  USN-8944-1 version and a CA bundle without the 2026-10-21 incident roots
  (checked after the APT installation that brings the CA update, before the
  rustup, toolchain and dependency downloads), rustup 1.29.2 (sha256-checked), the
  source as `git archive` of the build commit (`agent-rs/`, `LICENSE`, and
  `src/nyxmon` for the Python side of the agent lock test), the
  pinned toolchain and `cargo fetch --locked`.
- Checks job on the engine's own platform (under Rosetta, emulation artefacts
  could fail tests that are about the code, not the target): `cargo fmt --all
  --check`, clippy with `-D warnings`, `cargo test --workspace --locked`.
- Release job on `linux/amd64`: the tag must equal the crate version, `cargo
  build --release --locked --target x86_64-unknown-linux-gnu` with
  `NYXMON_AGENT_GIT_COMMIT` set to the build commit, then
  `scripts/release_checks.py`: `glibc-floor` (no symbol version newer than
  `GLIBC_2.35`, only glibc/libgcc libraries linked), `smoke` (`--version`
  prints exactly `nyxmon-agent <version> (<commit>)`), `pack` and
  `sha256sum --check`. Both jobs run with `--network none`, no mounts,
  memory, process and time limits, and `--init`, which reaps the orphaned
  processes that the ping tests wait for.
- The archive `nyxmon-agent-<version>-x86_64-unknown-linux-gnu.tar.gz` holds
  `nyxmon-agent` (0755) and `LICENSE` (0644) at its root, owned by root, all
  timestamps set to the commit time, so a rebuild of the same binary gives
  the same archive. `<archive>.sha256` is `sha256sum` output. Both, with
  `build.json` and `notes.md` (naming the sha256 that ops-control pins as
  `nyxmon_agent_rust_sha256`), land in
  `agent-rs/target/local-release/nyxmon-agent-<version>/`.

In `macos-native` mode the release notes include up to 16 KiB of the
binary-check log and mark truncation explicitly. The workspace check commands
remain listed and failed checks abort the build. The native Cargo fetch,
workspace checks and release build inherit only the host tool path, home and
temporary directories, basic locale, and dependency-fetch settings for proxies,
CA certificates and the SSH agent.
The release sets its own Rust toolchain, target directory and deployment floor.
Ambient compiler, wrapper, linker, SDK and flag variables are discarded.
The repository's explicit `check_env` applies only to workspace checks.
The host's Cargo and rustup configuration files are trusted.

Remote facts (is the commit on `main`, does the tag exist) are read from
GitHub, and the tag is created there, through `gh api --hostname github.com`
on `ephes/nyxmon`: nothing is pushed with git, so no git remote, URL rewrite
or `GH_HOST` decides where the tag or the release goes (a gh `api_host`
override for github.com is refused; `main` is the branch `refs/heads/main`,
resolved exactly). `publish` requires a complete,
well-typed `build.json` with a boolean dry-run flag and a build mode that
matches the current release configuration before checking the archive checksum.
Before creating a tag, `publish` copies `notes.md` from a readable regular file
into a private temporary directory. With those checks passed and `gh` 2.74.0 or
newer (for asset digests), it creates the annotated tag `agent-rs-v<version>` on
the build commit, which must be on `main`. An existing tag must be annotated and
point at that commit. It then uses the staged notes to create the GitHub release
with exactly the archive and its `.sha256` (`gh release create --verify-tag`;
a semver pre-release such as `0.4.0-rc.1` becomes a GitHub pre-release). It
downloads both again and compares them byte for byte in 1 MiB chunks.
It succeeds only if the verified release is still published with the same
release and asset IDs, the expected
prerelease flag, exactly those two assets and GitHub's sha256 of each equal
to the built one. A draft (left by an interrupted `gh release create`) is
refused: check it, delete the draft by hand (the tag stays) and run
`publish` again. It never replaces an asset and can be rerun until that end
state is reached; fetch the tag afterwards with `git fetch --tags`. The
output directory is staged privately. The build checks the tar listing and
gzip integrity before the rename, so an invalid archive leaves the destination
available for a retry. The rename keeps concurrent builds from mixing files.

`nyxmon-agent --version` prints the version and the git commit, which
`crates/nyxmon-agent/build.rs` takes from `NYXMON_AGENT_GIT_COMMIT` (set by
the local release and `just rs-build-linux`), else from `git rev-parse
HEAD`, else `unknown`. A local build from a dirty tree reports the HEAD
commit.

## Fixtures

The JSON files in `fixtures/` pin the behaviour the port reproduces. Until
2026-10-25 they were generated from the Python implementation
(`fixtures/generate.py` called the real Python functions on a fixed corpus,
with clocks, nonces and the environment injected, and a drift test
regenerated them on every `pytest` run; the oracle was the newest CPython
3.13 patch release). With the Python fallback retired, the generators and
the drift test were removed (see git history) and the files are Rust-owned
test data: a behaviour change edits the fixture together with the Rust code.
Rust tests embed the files with `include_str!` and must reproduce every case.
The descriptions below say what each file was generated from.

Current fixtures:

- `pyjson.json`: `json.loads`/`json.dumps` (every option set the agent uses),
  float `repr`, `format(x, "g")`, `round`, `int()`/`float()` parsing, rich
  comparison over JSON values, truthiness, `repr(str)`/`repr(bytes)`.
- `env.json`: every environment reader of PLAN.md section 1.4 with its
  warnings, including warn-once sequences.
- `idna.json`: `host.encode("idna")`, the server name Python's `ssl` sends
  for a Unicode host (`nyxmon_checks::tls::idna_encode`).
- `idna_tables.json`: the Unicode 3.2 stringprep tables of Python's
  `nameprep`, embedded by `nyxmon_checks::pyidna` so the IDNA 2003 encoding
  is Python's.
- `config_tcp.json`: the TCP check configuration (`TcpCheckConfig.from_dict`
  + `validate`), the target host (`urlparse(url).hostname`), `str()` of
  non-string hosts, `ip_address(int)` and anyio's IDNA 2008 encoding of
  hosts (`nyxmon_core::config::tcp`, `nyxmon_checks::idna2008`).
- `idna2008_tables.json`: the data behind `idna.encode(host, uts46=True)`:
  the `idna` package's UTS 46 table, code point classes, joining types and
  scripts, and CPython's bidirectional classes, marks and virama class,
  embedded by `nyxmon_checks::idna2008` (also used without UTS 46 for
  httpx hosts, `idna.encode(host)`).
- `starttls_text.json`: the STARTTLS classification helpers and patterns,
  and scripted dialogues (received chunks, sent bytes, outcome) replayed
  through `nyxmon_checks::starttls`.
- `config_http.json`, `config_json_metrics.json`: `from_dict` + `validate`
  outcomes for a data corpus (`cases`), and `executor_cases`: the real
  Python executor run on a scripted httpx `MockTransport` (result, key
  order, requests, retry delays), which the Rust tests replay against a
  local fake server. Messages derived from httpx or Python internals are
  stored as `<P2>`.
- `config_dns.json` (`gen_dns.py`): `DnsCheckConfig.from_dict` +
  `validate` outcomes (`cases`), including the exception class and message
  of the `TypeError`s the executor reports as `unexpected_error`.
  `executor_cases`: the real Python executor (dnspython) against a scripted
  DNS server on `127.0.0.1` (UDP and TCP on one port; response templates
  whose ID the server replaces), with the result, key order and the queries
  received; the Rust tests replay the same scripts on their own fake DNS
  server. The `rust_outcome` override covers a complete-looking TCP reply
  with TC set. The Rust resolver rejects the reply even if it contains a
  matching record.
- `dns_text.json` (`gen_dns.py`): `normalize_dns_value`,
  `expected_ip_error`, `_check_ip_match`, query names
  (`dns.name.from_text` + `to_text`), `dns.ipv6.inet_ntoa` and CPython's
  UTF-8 decode errors.
- `suppression_fetch.json` (`gen_suppression.py`): `_fetch_payload` on a
  scripted httpx `MockTransport` (payload or failure, request paths,
  `Authorization`, `Accept-Encoding`, `Cookie`), replayed against a fake
  server; large bodies are described by their padding length.
- `httpx_url.json`: httpx URL parsing (`raw_path`, host, port, credentials)
  and redirect resolution (`Client._redirect_url`, `urljoin`). The parser rejects
  URLs at the first Unicode scalar beyond the 65,536-scalar input limit.
  Each URL component is quoted into one buffer, preserving existing percent
  escapes exactly as written and applying that component’s safe character set.
- `metrics_eval.json`: json-metrics path resolution, evaluation, failure
  summaries and the `actual` truncation.
- `config_smtp.json`: `SmtpCheckConfig.from_dict` + `validate` and the
  message the SMTP executor builds (clock, token and Message-ID injected),
  over a corpus of plain and non-plain addresses (PLAN.md 1.5 D-14).
- `smtp_text.json`: `_build_subject`. Mail fixture builders live in
  `fixtures/gen_mail.py`.
- `config_imap.json`: `ImapCheckConfig.from_dict` + `validate` over a data
  corpus. `imap_text.json`: `_normalize_host`, the UID match and
  INTERNALDATE conversion of `_fetch_internaldate`, and the `SEARCH` result
  split. `imap_dialogues.json`: recorded from the real IMAP executor
  (`imaplib`) against scripted servers on 127.0.0.1 (script, result, retry
  delays, wire transcript without the random tag), which the Rust tests
  replay against the same scripts; hand-edited since 2026-11-14 for the
  intentional Rust differences (PLAN.md D-18).
- `unicode_nonprintable.json`: the code points `str.isprintable()` rejects.
  `nyxmon-core` embeds it, so `repr(str)` escapes exactly what the oracle's
  Unicode database (15.1 for CPython 3.13) escapes.
- `policy.json`, `site_dependency.json`, `site_snapshot.json`,
  `suppression_rules.json`, `decision.json`, `lease.json`,
  `incident_payloads.json` (`gen_alerting.py`): the alerting core. JSON
  whose key order matters is stored as JSON text (`*_json`) because the
  files are written with sorted keys. `decision.json` was generated under
  `sys.monitoring` line tracing and the generator failed unless the corpus
  executes every line of `_should_notify_check_result`. `policy.json` and
  `decision.json` are hand-edited since 2026-11-17 for the intentional
  policy-warning text (type names instead of raw values, PLAN.md D-23);
  regenerating them from Python would restore the raw-value text.
- `site_replay/*.json` (`gen_site.py`): the real `SiteConnectivityObserver`
  driven round by round by a scripted probe runner, clock, in-memory store
  and scheduler (with injected read/write/query failures) and a recording
  notifier. Each step records the store, scheduler and notifier calls and the
  log lines in call order (payloads as `json.dumps` text), the probed
  targets, the published snapshot and the exception a round raised;
  `nyxmon-core` replays them against `site::Observer` with the same fakes.
  The replay compares the historical v1 projection of current v2 payloads;
  exact v2 roundtrips and native SQLite restart/clock/collision regressions test
  generation ownership separately. Invalid/unsupported restore fixtures now
  expect admission refusal (PLAN.md D-19).
  `site_replay/coverage.json` failed generation unless the corpus executed
  every line of the observer's pure methods and rendering helpers.
- `config_ping.json`, `ping_text.json`, `ping_unicode.json` (`gen_ping.py`):
  the ping configuration and target host; `build_ping_command`,
  `parse_rtt_ms`, `_error_detail`, `is_permission_failure`, the packet and
  RTT statistics (Python's compensated `sum`), the output decoding and
  scripted executor runs (stub process runner, resolver and sleep) that
  `nyxmon_checks::ping` replays; and the `re`/`str` character classes the
  hand-written matchers of the four ping regexes follow (`\w` is embedded,
  `\s`, the `IGNORECASE` letter classes and `splitlines` separators are
  checked in tests).
- `unicode_props.json`: `str.isdigit()`, `str.lower()` (with the final-sigma
  properties) and the NFKC delimiter check of `urlsplit`, embedded by
  `nyxmon_core::pyjson` (`py_isdigit`, `py_lower`) so they follow the
  oracle's Unicode version.

## Schema contract

Django migrations own the schema (PLAN.md section 2). The Rust agent runs no
DDL: at startup it checks that every table and column it uses exists and that
`nyxboard.0015_healthcheck_claim_generation` (`MIN_NYXBOARD_MIGRATION`) is
recorded, and refuses to start otherwise (`nyxmon_store::check_schema` is the
core of `--check-schema`). Public SQLite introspection also checks the exact
single-column primary keys on service/check/result/notification/incident identity
and the service/check/result foreign keys (including notification-state `ON DELETE
CASCADE`). Additive columns and indexes are allowed. Missing constraints produce
bounded contract diagnostics; the agent never repairs a restored schema. Restore
a valid Django-generated schema and data before retrying; migrations alone may
not repair an already-recorded but manually rebuilt table. `fixtures/generate_schema.py` migrates a temporary
database with the test settings and writes `fixtures/schema/schema.sql` (DDL
plus `django_migrations` rows; every store test builds its database from it)
and `fixtures/schema/agent_tables.json` (the agent tables' columns and the
minimum migration). `tests/unit/test_agent_rs_schema_contract.py` fails when a
migration changes them: run `just rs-fixtures`, then update
`nyxmon-store/src/schema.rs` (and PLAN.md 2.2) if the agent tables changed.
Never add DDL to the Python agent; a new required column raises
`MIN_NYXBOARD_MIGRATION` and is a breaking agent release.
- `telegram.json` (S8): MarkdownV2 escaping and plain-text fallback, the
  alert text, and whole `async_notify_check_failed` calls replayed against
  scripted responses (`httpx.MockTransport`): request bodies, headers,
  timeouts, outcome and log lines.
- `opsgate.json` (S8): `sanitize_untrusted_data`, the remediation prompt,
  `task_ref`, and the ticket payload as httpx encodes it (nonce and clock
  injected).
- `unicode_untrusted.json` (S8): the code points of the categories Cc, Cf,
  Zl and Zp that the OpsGate sanitizer replaces by `?`; `nyxmon-notify`
  embeds it.

The Rust store decodes legacy values in check names, types, URLs, statuses and
incident keys using `str(value or "")`. NULL, numeric zero and empty values
read as empty strings. Nonempty BLOBs use Python's bytes representation, while
ordinary TEXT is read as UTF-8. Invalid UTF-8 in a TEXT value is a conversion
error.

## Conventions for later slices

- JSON values are `nyxmon_core::PyJson`, never `serde_json::Value`: it keeps
  dict order, int/float distinction, big integers and `NaN` like CPython.
  Store and payload text is `PyJson::to_json_string()` (CPython's
  `json.dumps` defaults).
- `PyJson` parsing, serialisation, comparison, cloning and dropping are
  iterative, so hostile nesting (up to CPython's limit of 9998 levels) cannot
  overflow a thread stack. `PyJson` implements `Drop`: move contents out with
  `into_dict`/`into_list`/`into_string` instead of destructuring by value.
- Pure code reports operator-facing warnings through
  `nyxmon_core::log::LogSink` with the Python logger name; `TracingSink`
  forwards to `tracing` with that name as the target, `RecordingSink`
  captures them in tests.
- Warn-once state of the alerting readers (Python's module-level
  `_warned_*` sets) lives in one `nyxmon_core::log::WarnOnce` per process,
  keyed by `(scope, check_id, field)`.
- Environment readers take an `&Env` (`Env::process()` in the binary,
  `Env::from_map` in tests); its warn-once state lives as long as the `Env`.
  Unbounded integers are returned exactly as `BigInt` (see the `env`
  module documentation).
- The site observer is I/O-free: `nyxmon_agent::site::SiteRuntime`
  implements `nyxmon_core::site::SitePorts` (clock, probe round, the
  `site:connectivity` row, scheduler queries, notifier, snapshot publication
  into a `tokio::sync::watch` channel, log lines) and calls
  `Observer::restore`/`Observer::run_once`; an `Err` from `run_once` is the
  Python exception a malformed persisted value raises, which the loop logs
  as `site connectivity round failed`; one from the startup restore ends
  the observer (D-19). Tests inject a `ProbeRunner` and a manual clock.
- Notifiers implement `nyxmon_notify::Notifier`
  (`notify_check_failed -> Result<Delivery, NotifyRaised>`); only
  `Delivery::Failed` is a delivery failure, and `NotifyRaised` stands for a
  notifier exception. The result handler keeps the committed sample receipt,
  leaves the attempt pending and logs
  `notification delivery failed for persisted result check_id=<id>`. Optional OpsGate expiry/payload errors now become a ticket-error notice
  while Telegram delivery continues. Telegram is acknowledged only for a valid
  `ok: true` JSON envelope with a positive integer `result.message_id`; malformed
  replies return `Failed` under the existing retry policy. See the notification
  privacy and ticket-ID contract in `docs/configuration.md`. `TelegramNotifier::new` takes the `notifier_env` reading plus
  `NotifierSettings` (clock, nonce, log sink, Telegram endpoint for tests).
- Check configurations live in `nyxmon_core::config` and return a
  `ConfigOutcome` (`Ok`, `ConfigError(message)` for Python's `ValueError`,
  `PyException(class)` for exceptions that escape the executor and become
  `executor_exception`).
- HTTP goes through `nyxmon_checks::http_client::HttpSession` (one per
  batch), a small HTTP/1.1 client on hyper's connection API that reproduces
  httpx (PLAN.md 5.5): URLs parsed and joined like httpx
  (`nyxmon_checks::httpx_url`, so the request target is httpx's `raw_path`),
  per-read/per-write timeouts, redirects and `Authorization` stripping,
  `Content-Encoding` decoding, anyio's Happy Eyeballs connects, and a cookie
  jar ordered like `http.cookiejar`. Unlike httpx, every check execution
  gets its own jar (`HttpSession::for_check`), so cookies never cross from
  one check to another, and the check executors bound each whole attempt,
  redirects and body included, by the configured `timeout`. A plain reqwest client cannot express the per-read
  timeouts or the request target. Proxy environment variables are not read
  (none is set for the production agent, PLAN.md D-15). Retry delays go through
  `nyxmon_checks::ctx::Sleeper` so tests can record them.
- The maintenance-suppression fetch is
  `nyxmon_checks::suppression_fetch::fetch_payload(&SuppressionRequest)`
  (`None` = fail open); it builds a fresh `HttpSession` per fetch, so no
  cookies are shared with the batch.
- The DNS executor is `nyxmon_checks::dns::execute(check, &DnsSettings)`
  (returns a `CheckResult`, never an exception); `DnsSettings::default()`
  reads `/etc/resolv.conf` and queries port 53 (tests point both at fakes).
- The DNS configuration (`nyxmon_core::config::dns::DnsConfig::from_data`)
  returns `DnsConfigError::Value` (`configuration_error`) or
  `DnsConfigError::Exception { class, message }`: the DNS executor reports
  every exception as `unexpected_error` with `str(exc)`, so the message is
  kept.
- Config parsers written with `?` use `nyxmon_core::config::ConfigError`
  and convert with `ConfigError::into_outcome`.
- TLS goes through `nyxmon_checks::tls` (rustls with the `ring` provider,
  system roots, TLS 1.2+); `tls::server_name` IDNA-encodes Unicode hosts
  like Python.
- Database access goes through `nyxmon_store::Store`, a cloneable handle to
  the one read-write connection on its own thread. Each method is one
  transaction (writes `BEGIN IMMEDIATE`); a sent operation completes even if
  the caller is cancelled. Where Python reads `time.time()` or
  `check_batch_size()` inside a repository method, the Rust method takes
  `now`/`batch_size` arguments. Dropping the final handle drains queued work and
  closes the connection. A panicking operation rolls back its open transaction;
  queued and subsequent calls receive `StoreError::ActorDied`, which is fatal
  (exit 1). Channel-gated SQLite regressions cover these cases and cancellation
  both before execution and during a transaction.
- Shutdown uses a one-shot `sync::Flag`: all waiters observe set even when a
  peer is cancelled, late waiters return immediately, and repeated sets are
  harmless. Poll-driven and barrier-driven regressions exercise fan-out and
  registration/check races without sleeps or OS signals.
- Each retention batch checks for the optional Django sessions table and
  deletes expired sessions within the same immediate SQLite transaction.
  Result pruning runs in a separate transaction after the session phase.
- Retention accepts a batch size of 1..=1000 at both the cleaner and store
  boundary. `Store::delete_old_results` returns `CleanupBatch` with separate
  result/session counts. A full count in either table continues the bounded
  cycle. The cleaner logs separate result and session totals when either table
  had deletions and includes both counts in the batch-limit warning.
  `Cleaner::run_cleanup_cycle` returns the result count on success. On failure
  it logs committed result and session totals, including sessions deleted in
  the batch whose result transaction failed. It returns the original store
  error to the caller. The next cycle can retry result pruning.
- A `health_check.data` value that cannot be decoded reads as `PyJson::Null`
  (`nyxmon_store::data_is_undecodable`; valid `null` reads as `{}`, D-11).
  The runner reports such a check as `configuration_error` (D-8).
- The runner executes checks through `nyxmon_checks::registry::Executors`
  (`Registry` in production, fakes in tests); an executor returns
  `Result<CheckResult, PyException>`, and the runner turns an `Err`, a
  panic (D-4), an unknown type and undecodable data (D-8) into the runner
  results of PLAN.md 1.6. Results reach `nyxmon_agent::results::
  ResultHandler::receive` one at a time; the handler is generic over
  `ResultStore` so tests can inject conflicts and failures, and takes an
  injectable clock, suppression fetch and `SiteState` (the observer's
  `ObserverSiteState` when the mode is not off, else `NullSiteState`).
- Runtime log lines use `tracing` with the Python logger name as target;
  `nyxmon_agent::logging::capture()` collects them in tests (current-thread
  runtime).
- The Rust agent lock (`nyxmon_store::AgentLock`, `<canonical-db>.agent.lock`)
  is taken before opening SQLite and held until exit. The database must already
  exist as a regular file with one hard link; run Django migrations to initialize
  a missing database. Relative paths, symlinked files and directory aliases resolve
  to the same lock. SQLite is opened through that admitted canonical path.
  The actor checks the admitted device and inode before and after opening
  SQLite and refuses startup if the database has been replaced. Lock
  files must also be regular with one hard link; symlinks, FIFOs and directories
  are refused without waiting. The private lock file is stable: never delete or
  replace it while agents can run. Keep the database and its parent directories
  under trusted ownership, with stable names during operation. Hard-linked
  databases are unsupported. The local Python agent uses the same canonical database
  and lock paths. Stop older Python processes before switching agents. `--check-schema` stays read-only without a lock.

## Security dependency backport

See the [2026-10-21 eMudhra security backport](security/2026-10-21-emudhra.md)
for the two trust dependency fixes and the separate release/runtime boundary.


## Bounded HTTP decoding

The Rust decoder intentionally tightens httpx parity for resource safety. A
combined gzip fixed/optional header is limited to 128 KiB, independently of the
decoded body limit. Unterminated filename/comment fields fail at that limit;
ordinary extra fields (including the full 65,535-byte extra field), filenames,
comments and CRC/trailer validation remain supported.

`read_body` passes `max_body_bytes` (or the suppression fetcher's allowance)
into the inflater. Each stacked stage has its own cumulative allowance equal to
that limit, so a large intermediate stream may be refused even if a later stage
would shrink it. Inflate uses a fixed stack buffer and caps vector reservations
before copying; one stack byte can probe an exact output limit to allow stream
end/trailers without growing the output. Raw/zlib first-chunk fallback and
truncated/trailing-byte behavior are unchanged. Size refusals retain the normal
`BodyTooLarge` result/message. Discard mode also has an 8 MiB decoded allowance.
These changes require an eventual Rust-agent rollout; no deployment is included.


## Outbound response budgets

HTTP redirects close their bodies immediately before opening the next fresh
connection. No redirect bytes are drained or decoded; malformed compressed
redirect bodies are ignored intentionally. Destination validation, the
20-redirect cap, cookie handling and cross-origin credential stripping remain.
Ordinary HTTP checks still return from final headers alone.

Notifier POSTs validate the request target and headers before DNS or a
connection attempt. Invalid request metadata returns `LocalProtocolError`.
With mixed DNS results, the first IPv6 and first IPv4 addresses are tried
in that order, followed by the remaining addresses in resolver order.
Notifier POSTs retain their configured per-phase timeout `t` and additionally
have one whole-call deadline of `2 * t`, covering DNS, connect, TLS, upload and
response acquisition together. This allows one connect budget plus one transfer
budget while bounding progress that would otherwise reset every socket timer.
Ordinary connect/read/write timeout classes are retained; total exhaustion
returns the safe `TimeoutException: timed out` classification. Response bodies
are limited to 64 KiB, including chunked bodies. The response buffer is allocated
on the first nonempty data frame. Over-limit responses return a generic
`ReadError` without body content. Owned connection
drivers are aborted on success, rejection, timeout and cancellation. No extra
retry path is introduced. This tightening requires a future Rust-agent rollout;
no deployment is performed here.

### Mail response limits

Rust mail checks intentionally bound untrusted server replies. IMAP accepts
literals up to 1 MiB and at most 8 MiB of incoming response bytes and 1,024
response lines per command (including the greeting). Untagged data retained
from earlier commands counts against the next command's budget, preventing
unsolicited data from accumulating across commands. Literal lengths are checked
before their bodies are read. SMTP accepts at most 64 KiB of wire bytes and 100
lines per reply, in addition to its existing 8,192-byte line limit. Boundaries
are inclusive. Exceeding a limit closes the connection and records a controlled
protocol error without echoing the oversized payload. Normal UID selection,
targeted expunge, EHLO parsing and accepted-DATA classification are unchanged.
These limits ship in `agent-rs-v0.1.3`; production adopts them with the
owner-managed ops-control pin and rollout.

IMAP subjects are literal printable ASCII strings: quotes and backslashes are
escaped; unsupported/control characters fail before SEARCH. Selected-message
work is limited to 256 distinct positive UIDs, FETCH batches of 32, and 8 MiB
of total incoming FETCH bytes per attempt. Each batch indexes date observations
for requested UIDs in one pass. Unrelated UIDs and updates without an
INTERNALDATE item are ignored. Conflicting dates for a selected UID fail the
scan. Matches are sorted by date, with ties in SEARCH order. Exceeding
selection or work limits returns `incomplete_scan` without success or partial
deletion. Clear the matching backlog to recover. The existing Python dialogue
fixture records these intentional Rust admission and batch-command differences.

After all FETCHes, IMAP checks re-evaluate the age of selected messages against
the current clock immediately before success/deletion. Aged-out messages are
excluded and an empty final set retains normal no-recent retries. INTERNALDATE
more than 60 seconds ahead of the current clock fails with
`invalid_message_date` and no deletion; the 60-second boundary is inclusive.
This error is not retried, even if other matching messages are recent.

The Rust SMTP sender requires three ASCII digits, CRLF and a space/hyphen
separator on each reply line (a bare terminal code is supported). All multiline
codes must agree. Invalid evidence closes the stream with nonretryable
`smtp_error` before the next command. This applies to greeting, EHLO, TLS,
authentication and DATA replies.

If DATA is accepted for only some recipients, the result is nonretryable
`partial_delivery`, preserving `accepted_recipients` and `refused_recipients`
(address to `smtp_code`/`response_message`) plus the first refused `smtp_code`.
Whole-message retries would duplicate relay acceptance for the accepted subset;
operators must reconcile refused recipients separately. QUIT cannot change this
outcome. No result schema migration or retired Python-agent change is required.

Cleanup pins SELECT's positive 32-bit UIDVALIDITY. Missing or invalid SELECT
evidence, or a later changed/invalid value, returns nonretryable
`invalid_mailbox_generation`. An invalidation stays latched if the old value
returns. A NOOP round trip drains pending status after FETCH before STORE;
message ages are rechecked afterwards so the wait cannot retain expired evidence.
Before STORE and UID EXPUNGE, and after their replies, Rust verifies
the pinned generation; CAPABILITY evidence is included before EXPUNGE. A change
reported during STORE cannot undo flags already stored but prevents EXPUNGE.
Read-only scans do not require UIDVALIDITY. The server must truthfully report
changes before the next destructive command: this is a protocol evidence fence,
not an external atomicity guarantee.

All FETCH records matching each requested UID must agree on the parsed
INTERNALDATE instant (including presence/absence). Conflicts are nonretryable
`incomplete_scan`, before success or cleanup, regardless of reply order.
Identical instants, including different timezone spellings, are tolerated as
one observation; unsolicited UIDs are ignored. The dialogue fixture now
supplies UIDVALIDITY for its successful cleanup sessions.

### Mail attempt deadlines and resolver capacity

In addition to per-operation timeouts, each SMTP attempt has a total monotonic
budget of `5 * timeout` seconds and each IMAP attempt `8 * timeout` seconds,
using the validated check setting. This includes DNS/admission, TCP/TLS setup,
all commands, and best-effort QUIT/LOGOUT. Cleanup uses the remaining budget;
completed SMTP/IMAP session outcomes survive a QUIT/LOGOUT stall, including
accepted SMTP DATA, completed IMAP observations, and IMAP no-recent-message retries.
An unconfirmed UID EXPUNGE after acknowledged STORE preserves the match result
and returns an `imap_cleanup_failed` warning with `cleanup_stage="flags_set"`.
The expunge and logout share the original attempt deadline.
An exhausted SMTP attempt reports `timeout` (`connection timed out`). If the
IMAP deadline expires before a result is ready or STORE is confirmed, the
check reports `unexpected_error` (`mail attempt timed out`). Deadline failures
are not retried. Existing SMTP temporary-response retries (except partial delivery) and IMAP no-recent-message
retries remain unchanged, with at most `retries + 1` attempts and the configured
`retry_delay` between them. No retry sleeps are inside an attempt budget.

SMTP and IMAP dial each distinct resolved socket address once per connection
in first-seen order, with a per-address timeout and separate attempts for
different IPv6 scopes. If all dials fail, the last distinct address supplies
the error.

Mail destination lookups, SMTP local-hostname discovery, `HttpSession`
requests (HTTP checks and suppression fetches), and site DNS/scoped-IP probes share 16 process-wide
slots for blocking system resolver jobs, including jobs queued in Tokio's
blocking pool. A job owns its slot until the closure exits, even when its caller
is cancelled or times out. Destination resolution, including slot admission,
is bounded by the per-operation `timeout`; hostname discovery is inside the
SMTP attempt deadline. If all slots remain occupied, later callers time out
without queuing more blocking jobs. Capacity returns when those jobs finish;
libc calls cannot be cancelled. HTTP and site probes retain their existing caller
deadlines, NSS address order, and IDNA handling; plain IP literals need no resolver
slot. Explicit DNS protocol queries do not use this system pool. Other direct
system-resolver paths are unchanged and still unbounded: notification delivery
(`nyxmon-notify`), ping and TCP-check host resolution (`happy_eyeballs`), and
scoped DNS-check nameserver addresses. The mail paths ship in `agent-rs-v0.1.3`;
the `HttpSession` and site-probe routing is pending a later Rust agent release
and rollout (production: the ops-control pin and rollout).

Scheduling and retention flags (`--interval`, `--cleanup-interval`,
`--retention-period`) accept strictly positive signed 64-bit seconds (1 through
9223372036854775807). Invalid values fail before monitoring starts, even with
`--disable-cleaner`; that flag is the explicit way to turn pruning off.
Defaults remain 5, 3600 and 86400 seconds. Retry sleeps retain their existing
nonpositive-delay semantics. Direct cleaner/store calls also reject nonpositive
retention before deleting results or expired sessions.

The Rust agent supervises its collector and enabled observer/cleaner tasks.
If SIGTERM or SIGINT is already available on the registered signal stream when
monitoring is about to start, the agent logs the signal and exits through normal
database shutdown without starting any of these tasks or claiming checks.
Unexpected task return, panic or cancellation logs only the task/category and
exits unsuccessfully after stopping owned work. During monitoring, SIGTERM/SIGINT
trigger collector draining. An observer or cleaner already finished when the
supervisor handles the signal still counts as an unexpected exit. Cancellation
requested by the supervisor during shutdown is intentional.
Collector draining has a 60-second outer deadline starting at the stop request
(30s maximum configured grace, 15s result flush and cleanup allowance).
The runner acknowledges drain after joining cancelled check tasks and handing
over pre-cutoff results. When the flush window expires with check tasks still
running, their batch keeps its remaining claims for lease expiry recovery.
The supervisor cancels both auxiliary tasks before awaiting either and gives them
one shared second to stop within that collector deadline.
A deadline breach or panic during drain also fails the process for restart.
Probe panics/cancellations count conservatively as failed connectivity but are
classified as internal probe errors with a target index/type, without panic
payloads. A round deadline leaves unanswered targets failed and emits a DEBUG
deadline diagnostic; an ordinary negative answer is not an internal probe error.
Both agent and `run-check` commands install a process-wide panic hook at startup.
It writes only `nyxmon-agent: panic (payload withheld)` to stderr, without the
payload, thread name, source location or backtrace (even with `RUST_BACKTRACE`).
Task/category and check identity remain available in the existing diagnostics;
executor panics still become error results and required-task panics fail the process.

Unexpected observer return includes a failed lifecycle restore (PLAN.md D-19). With observation
enabled, silently running without its evidence/holds is no longer accepted.
A malformed persisted `site:connectivity` lifecycle needs operator repair; a
service manager restart alone repeats the failure. To collect without observation
during repair, explicitly set `NYXMON_SITE_CONNECTIVITY_MODE=off`.

## Result publication after definition edits

The claimed `Check` retains the definition that the runner executes. Before
publishing, the store compares its service, name, check type, URL, interval,
disabled flag and decoded configuration with the current row in the same
`BEGIN IMMEDIATE` transaction as completion, result and alert-state writes.
An edited or deleted definition supersedes the sample: no history row, alert
transition, hold marker or notification is published. A matching old processing
lease is released without changing the current schedule; a newer lease is kept.
JSON whitespace and key order do not constitute definition changes.

Network probes and notification delivery run outside the write transaction.
Publication is the fence: a later edit does not revoke delivery already granted
by a committed notification intent. Unchanged definitions retain normal
completion, stale-lease recovery and late-claim behavior. The Python fallback
remains retired. This ships in `agent-rs-v0.1.3`; production adopts it with
the ops-control pin and rollout.

Collector-incident acknowledgements compare both the attempt count and the random
`delivery_generation` payload token assigned by the store to each send intent.
This prevents delayed deliveries from acknowledging a reopened incident; no schema
change is required. Existing payloads are readable and receive a token on their
next send. Adopting this behavior requires a later owner-managed binary rollout.

The notification restart regressions use fresh Rust processes, scratch SQLite
files and a fake accepting transport. Death before a send leaves a durable
intent. Death after transport acceptance but before acknowledgement is uncertain:
a retry may duplicate that delivery. With delivery retry enabled, the next
failing sample waits for the configured retry interval, and a successful retry
ends pending delivery; it does not create an immediate alert loop. The normal
reminder/immediate cooldown still bounds new notifications. A late acknowledgement
cannot clear a replacement attempt.

The historical migration integration test creates a Django 0011 database from
historical models, applies the actual migrations with a fixed scratch-database
clock and opens that same file through the Rust store/result handler. Previously
alerted failures wait one full reminder window; never-alerted failures retain
the normal threshold. Both keep the adopted incident start date. Python tests
verify a small committed projection from the real migrations; Rust tests run its
semantic oracle independently, so the Python-only suite needs no Cargo. Locally,
`just notification-handoff` also opens the actual migrated file through Rust;
`just test` includes this live check and needs the pinned Rust toolchain. No
external notification endpoint is contacted.

The ignored `process_worker` test is a subprocess entry point launched explicitly
by the crash parent. It returns harmlessly when invoked without the parent's
inputs. `migrated_reminder_state` normally tests the committed migration projection;
the local live-handoff check also runs it against the actual Django-migrated file.

### Ping subprocess limits

Direct callers of `nyxmon_checks::ping::run_process` must supply a timeout in
seconds that yields a positive duration and a representable deadline. Invalid
timeouts return `ValueError` before the runner starts a child process.

The Rust ping runner drains stdout and stderr concurrently. Each stream is
limited to 64 KiB and their combined output to 96 KiB; overflow returns a single
`output_limit` failure without retaining or logging rejected output or retrying.
Each invocation owns a Unix process group. Timeout, overflow and task cancellation
kill that group, including wrappers and descendants that hold capture pipes.
Normal completion observes the leader with non-reaping `waitid(WNOWAIT)`;
the runner signals the group while the leader still reserves its identity, then
reaps the direct child. This also covers wrappers that close both pipes early.
Cleanup waits at most one second for the direct child; cancellation uses
Tokio kill-on-drop reaping. A denied group/direct-child kill or a failed/timed-out
wait refuses success as nonretryable `process_retirement_error`, even after a
previous successful attempt. `ESRCH` signalling means the process/group is already
absent. On macOS, XNU also returns `EPERM` for a group containing only the zombie
leader. Only the production signal helper may accept that case: the public
`proc_listpids(PROC_PGRP_ONLY)` group listing (called directly through `libc`)
must contain no additional member, and `waitid(WNOWAIT)` must still confirm the
owned leader's exit. Failed inspection or any additional member preserves the
signal error. This single FFI call is the workspace's only `unsafe` code
(`unsafe_code` is `deny`, allowed on that function); see [XNU killpg1](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/kern/kern_sig.c).
An existing timeout, output-limit or capture failure remains primary;
cleanup uncertainty is logged with at most three operation/error details (160
characters per OS error), without captured output. Drop remains nonblocking best
effort. Normal ping parsing and locale remain unchanged.

### DNS parsing work limit

DNS names are limited to 255 expanded wire bytes, checked before allocating each
label. Questions, records, labels and compression jumps share a budget of eight
operations per packet byte, capped at 65,536 operations per response. Budget
exhaustion uses the existing malformed-response classification. Ordinary compressed
names and UDP-to-TCP truncation fallback are preserved; heavily amplified pointer
ladders are refused even if their wire packet is otherwise valid.
Answer selection uses hashed canonical RDATA identities and retains first-seen
order (domain names remain case-insensitive). All CNAME-chain scans share a
512 KiB work allowance, charging record visits, compared owner-name wire bytes
and expanded canonical RDATA bytes before allocation/hashing. Exhaustion returns
a bounded resolver failure, including for otherwise valid compressed responses.
A selected CNAME RRset must have exactly one canonical target, both for direct
CNAME queries and while following aliases. Conflicting targets fail regardless
of answer order; equal targets with different ASCII casing remain duplicates.

## Lease result authority and bounded repair

Superseded claim completions are refused before result insertion, including when
a replacement claim has already finished. The stale-lease recovery result records
the gap; the refused execution is logged by check ID. This intentionally tightens
the historical Python audit-retention contract and keeps latest-result readers
on authoritative observations without a schema change.

Reclaim requires a positive batch size. Each transaction changes at most that
many health-check rows across expired-claim release and legacy timestamp repair.
Expired claims take priority. Remaining slots stamp claims with missing, zero,
or negative timestamps in ID order with a full lease from stamping time.
Repair-only work continues on later collector iterations, releasing the writer
lock between batches.

## Bounded fleet execution and rechecks

The Rust runner executes at most five checks at a time. Collector execution
admission is `min(NYXMON_CHECK_BATCH_SIZE, 5)`; checks beyond that remain idle
until later iterations, without consuming a lease while waiting for a slot.
Each claimed batch is returned to the runner in ascending scheduled time, with
check ID breaking ties.
The existing largest-check lease estimate therefore still covers execution;
there are no queued claimed waves to add to it. Stale recovery continues to
use the configured batch size (1..100). Shutdown stops admitting tasks and
releases unfinished owned claims without failure results. This deliberately
tightens the retired Python runner's all-at-once behavior. Held-check rechecks
deduplicate IDs and use chunks of at most 500 IDs, reduced further to leave two
parameters below the SQLite connection limit. One transaction commits all
chunks or rolls them all back; only idle, enabled, later-due checks change.

TCP TLS shutdown is best effort with a one-second total limit. A cleanup failure
adds a fixed `tls_close_error` diagnostic and preserves the completed probe or
certificate result. SMTP STARTTLS requires one consistent ASCII reply code across
all lines of each stage, and that code must be the stage's expected one; a
consistent multiline rejection is read completely for its diagnostic, and
malformed replies never advance to TLS negotiation.

Maintenance suppression has one configured total timeout across redirects,
headers and body; unavailable evidence fails open for normal alert delivery.
The local DNS executor journey covers cancelled/EOF/timed-out partial TCP
fallback frames and subsequent successful resolution with synthetic peers.

Maintenance suppression conversion errors fail open: the original result and
notification policy continue with a bounded check-ID/error-class diagnostic.
Grace expiry is evaluated after fetching, using one evaluation instant. New
suppression evidence stores only the HTTP(S) origin and bounded scalar diagnostics
(see `docs/configuration.md`); full payloads remain available only for matching.
The TCP executor cancellation oracle injects deferred connectors around the real
Happy Eyeballs race, holds three local sockets, and proves peer EOF after timeout,
parent cancellation and late winners, followed by a successful normal check.

The store validates claim/reclaim batches against `MAX_CHECK_BATCH_SIZE` (1..100)
and reclaim leases against `MIN_PROCESSING_LEASE_SECONDS` (30..i64::MAX), before
any SQL. Accepted timestamp arithmetic remains saturating. The DB actor uses
async semaphore admission (`MAX_PENDING_JOBS = 32`, queued plus running), without
blocking Tokio threads. Cancelling before admission sends no operation; after
sending, the closure retains its permit through completion, even if its reply is
no longer wanted. Waiting callers still own their input payloads, so producers
must also bound their own task fanout.

### JSON-metrics admission and diagnostic limits

External JSON-metrics bodies use `loads_metrics_bytes`: duplicate members at any
depth (after unescaping keys) and non-finite numbers, including exponent overflow,
return `json_error`. Byte encoding/integer admission otherwise follows the
compatible decoder. General `loads`/`loads_bytes` keep Python's duplicate-member
and NaN/Infinity behavior for configuration, storage and compatibility fixtures.
The NaN endpoint case in `fixtures/config_json_metrics.json` now deliberately
expects `json_error` instead of the historical Python threshold warning.
Only a final 2xx response other than 206 Partial Content is read; every other
final status is `http_error` (`HTTP <s>`) before the body is read, and only 5xx
is retried, so the 304 executor case in that fixture expects `http_error`
instead of Python's `json_error`. A rule comparing a boolean with a number
fails with `reason="type_mismatch"` for every operator, and
`fixtures/metrics_eval.json` carries these hand-edited cases (D-27).

Metric paths strip one leading `$.` only; later `$` segments are literal object
members. `a.$.b` differs from `a.b`. `$` alone is the root, and dotted/bracket array
indices retain their existing behavior. `fixtures/metrics_eval.json` explicitly
marks `$.$.a` and `$.a.$.b` missing for the historical payload and adds
explicit literal-dollar identity cases. The strict endpoint fixture also covers
contradictory health/count members.

Diagnostic serialization uses the existing iterative serializer with a stopping
writer and lazy container traversal. Each path, expected and actual value gets at most 200 code
points plus an ellipsis. Each evaluation shares 16,384 code points of diagnostic
work/output, including truncation lookahead, excluding markers; later diagnostics
may be shorter or just an ellipsis. Exact small values, including non-finite
values passed to the pure evaluator, retain their representation while budget
remains. Threshold decisions still run for all rules. This is a deliberate
bounded-work difference from the retired Python executor; ordinary oracle cases
remain unchanged. No active Python-agent behavior is changed.

### Site lifecycle admission and observation time

The site observer admits a complete persisted candidate before publication or
side effects. Invalid fields and unsupported payload versions preserve the row
and prevent probing, writes, releases and sends; startup refusal fails the
required observer through supervision. Preserve unknown pending data and use a
compatible binary or explicit operator repair (see `docs/site-connectivity.md`).
Do not roll back to a binary that overwrites unknown payload versions.

New writes use payload version 2. A permanent monotonic generation counter owns
active outages, path participation and pending messages independently of wall
seconds; v1/missing-version rows migrate on their next normal write without a
schema migration. Wall-time `incident_id` remains the display/snapshot label.
Only exact selected summary records are acknowledged. One wall clock sampled at
probe completion drives observations, grace expiry, notifications and rechecks;
probe deadlines use their separate monotonic timer. Adopting these changes needs
a future Rust runner rollout; no release or deployment is part of this change.

## Startup and stderr record contracts

After acquiring the lock, startup verifies that its name still identifies the
opened single-link inode and its parent still identifies the opened directory.
Replacement during admission is refused without deleting the replacement.
Pinning the parent opens the database directory, so the agent user needs read
and search permission on it (not only write and search).
The lock namespace must remain stable for the entire live run; startup checks
cannot protect against an administrator replacing a live lock afterward.

Readiness also verifies the generated Django storage contract for required
columns: SQLite affinity and required NOT NULL properties, alongside names,
primary/foreign keys and the migration marker. Equivalent declared types and
unrelated columns/indexes remain supported. Verification never repairs the DB;
restore the migrated schema before starting a collector.

Each stderr event occupies one physical UTF-8 line of at most 8192 bytes before
its terminating newline. CR/LF, terminal controls and Unicode line/bidi controls
are escaped at the final formatting boundary. Oversized diagnostics end with
`[truncated]`; message/field formatting has a bounded intermediate buffer.
Printable Unicode, logger and level metadata retain the existing format.
Notification text is unaffected. These changes need a future Rust agent rollout.

## Claim identity and ordered store retirement

Migration `nyxboard.0015_healthcheck_claim_generation` is now required. Apply
Django migrations, then adopt the updated Rust agent. Stopping agents first is
the simplest order, but migrating while an older agent (0.1.x) still runs, as the
ops deploy does, is supported: the old agent ignores the column and keeps its
timestamp fences. Rows it claims after the migration carry an empty or stale
token until it completes them or the updated agent's stale reclaim repairs them. Existing
processing rows receive distinct UUID tokens without changing their lease times;
idle rows start with an empty token. A claim assigns a new SQLite random 128-bit
hex token atomically with its processing state. Tokens are independent of wall
seconds, survive restarts and scheduling, and fence release and completion even
when the clock repeats or rolls back. Stale reclaim retains the token with an idle ownership snapshot;
its repair result can publish only before another generation takes ownership.
The store decodes each check row's status once for display and the ownership
snapshot. The snapshot reports a processing claim only for the exact decoded
status `processing`.
The Rust agent never migrates the database; the Python agent remains retired.

Persistence rejects a request whose Check and CheckResult IDs differ with
`InvalidArgument`, before opening a transaction. Completion, history and alert
state therefore share one check identity.

Shutdown closes the DB actor after stopping supervised tasks. Close rejects new
submissions and drains accepted jobs before explicitly closing SQLite. If SQLite
reports a close error, the actor drops the returned connection before releasing
the agent lock and reports the error to every close caller. The agent allows 15
seconds for the drain and exits unsuccessfully on timeout, actor death or SQLite
close failure. The actor retains the lock through connection teardown, including
after caller cancellation or drain timeout in an embedding. Uncancellable
accepted work may keep the lock past the caller's deadline, so a second agent
must wait or refuse startup. Normal process exit terminates remaining threads.
No deployment or version bump is included.

### HTTP execution resource envelope

Plain HTTP/JSON-HTTP admit attempts and retry sleeps against the capped lease
estimate on the Tokio monotonic clock. HTTP-family cookies have per-execution
count/byte admission: oversized fields and cookies beyond a full jar are
ignored, as in a browser, without failing the check. See the exact limits and
outcomes in `docs/configuration.md` (HTTP execution and cookie limits).

Rule admission precedes cloning/transport: 256 rules, 16,384 UTF-8 path bytes,
65,536 expected-value work bytes, 8192 value nodes and depth 64; the
dashboard form mirrors this admission (parity test in `config/tests.rs`). The summary
retains all severity counts under a 4096-byte limit; every failure retains its
severity and explicit field truncation markers. See `docs/configuration.md` for
accounting and the serialized envelope guarantee.


### Nonblocking stderr delivery

One dedicated standard thread owns stderr writes outside Tokio and its blocking
pool. If the thread cannot start, the agent and `run-check` exit with status 1
before doing any monitoring or running a check. This path skips a synchronous
stderr write, which could block on an unread pipe. Subscriber submission uses a
nonblocking 128-record queue. Each queued record is at most 8193 UTF-8 bytes
including newline. The queue holds up to 1,048,704 text bytes, and the writer
can hold one additional record. A full, closed, or disconnected queue drops the newest
record. `nyxmon_agent::logging::dropped_log_records()` exposes queue rejections and
sink write failures without logging recursively. Panic-hook text uses the same
queue and may also be lost during overload. Retained records keep their order,
control escaping, and truncation markers; notifications are unchanged.

On normal exit or main-thread unwind the binary closes the queue to new records
and waits up to 250 ms for the writer to drain it in order and flush stderr, even
if the queue is full. The writer is never joined, so an unread pipe cannot prevent
exit. Accepted records may be lost if the sink stays blocked at shutdown.
If the terminal flush returns an error,
`nyxmon_agent::logging::log_flush_failed()` becomes true. Reading this
process-local flag requires no sink I/O.
Restore the stderr consumer to resume delivery. This change requires a later
owner-managed Rust agent rollout.
