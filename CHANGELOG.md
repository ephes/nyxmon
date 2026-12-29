# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## agent-rs-v0.1.10 — 2026-12-29

Rust agent release 0.1.10 (crate version 0.1.10), to be built and published
locally by `agent-rs/scripts/local_release.py`. It carries the *Rust agent*
entries below, merged since `agent-rs-v0.1.9` (`e154b29`). No new
configuration; the agent's minimum migration stays
`nyxboard.0015_healthcheck_claim_generation`.

### Rust agent

- Rust agent: when a result could not be stored and the
  `collector:stale_processing_lease` alert about the gap could not be stored
  either, the next collector iteration sends that alert. Before, it was lost.
  An expired lease is also reported when its `stale_processing_lease` result
  could not be stored.

- Rust agent, with `NYXMON_SITE_CONNECTIVITY_MODE` set: an outage during which
  the system clock steps back is still reported. Before, the outage alert, its
  retry and reminder, the end of the recovery grace and the retry of a recovery
  summary waited until the old time was reached, an outage that let no alert
  through got no summary, and dependent alerts were held for up to three hours
  after an earlier outage. A failed outage alert is retried after 60 seconds
  also when the clock stepped back by a few minutes only.

- Rust agent: checks go on when the system clock steps back, for example when
  the machine started with a clock that was ahead. Before, every check waited
  until the old time was reached, without any alert, and so did reminders, the
  retry of an undelivered alert, and the lease of a claim left by a crash. A
  check scheduled further ahead than its interval is now due at once; the other
  waits end when they are dated further ahead than they last. Small corrections
  repeat nothing.

- Rust agent: a check whose result could not be stored runs again after its
  normal interval. Before, it stayed `processing` until the lease expired
  (fifteen minutes by default). The agent now tries to store the result once
  more after a second. If that fails too, the next collector iteration records
  a `stale_processing_lease` result saying so and reports it through the
  existing `collector:stale_processing_lease` alert. A repeated save never
  stores a result twice.

- Rust agent: an SMTP check is retried when the server refuses all recipients
  with 4xx replies, the usual form of greylisting (`450`), or shuts down with
  `421` at that point. Before, it failed at once with `smtp_error`; if the
  retries fail too, it now reports `temporary_failure` with `smtp_code`. A
  broken reply to the `RSET` after a refusal no longer replaces the refusal in
  the result.

- Rust agent: a site connectivity observation dated in the future (the clock
  stepped back) is stale, as already documented. Until now only the Python
  agent, which is no longer deployed, treated it so. Only relevant with
  `NYXMON_SITE_CONNECTIVITY_MODE` set.

- Rust agent, with `NYXMON_NOTIFY_WARNING_DELIVERY=digest`: a warning ends an
  error incident, as an OK does. Before, a check with a standing warning never
  closed one, so single errors days apart added up to an alert, and a new
  outage within the reminder time of an earlier one stayed silent.

- `serde`, `serde_core` and `serde_derive` 1.0.230 and `pin-project-lite` 0.2.19
  replace locked versions that were withdrawn (yanked) from crates.io.

- Tests: the Rust suite creates each test database in one transaction instead
  of about 70, which was most of its run time. Tests of deadlines move the
  clock instead of waiting, and several tests that failed now and then on a
  busy host no longer do (agent lock hand-over, reused ports, lost log lines,
  notifier and suppression deadlines). The Python cleaner tests wait for
  finished cycles instead of fixed times. No change to the agent.

### Dashboard, local Python agent, documentation and dependencies

Not part of the agent archive; the dashboard is deployed from `main`.

- Dashboard, warning digest and `/health/monitor/`: the result stored last
  counts, whatever its date. Before, results from before the system clock
  stepped back hid newer ones until the old time was reached: a check could
  show "Passed", a warning could be missing from the digest, and the probe
  could answer `503 stale` although the agent was working. The results on the
  check detail page have the same order.

- `just rs-release` runs its containers with `--init`. Without it, two ping
  tests waited in vain for a killed process to disappear, and the build of the
  Rust agent stopped there.

- Dependencies updated.

- The installation guide and the quick start work when followed literally. They
  begin with a checkout of the repository; the package on PyPI has no
  `manage.py` and no `Procfile`, so `pipx install nyxmon` followed by the next
  step could not work. The guide says what the package is for. Also corrected:
  the database path in the `add-check` examples, the DNS examples, the missing
  `--enable-telegram` step, and the audit command.

- `start-agent`, `add-check` and `show-checks` refuse a database without the
  Django migrations and name the missing step. Before, `start-agent` and
  `add-check` created some tables in an empty database (one that had only seen
  the dashboard, for example), and `migrate` then failed for good with "table
  already exists". If that happened to you and the database holds nothing you
  need, delete it and run `migrate` again.

- `add-check` refuses a service ID that does not exist and lists the existing
  services. Before, it reported success; the agent ran the check, but the
  dashboard never showed it.

- `commands.py mypy` checks the files configured in `pyproject.toml`, like
  `just typecheck`. Before, it also checked the tests and always failed.

- Dashboard cards show the next check time, the countdown and the progress ring
  again and refresh themselves when their check is due. Since 14 November 2026
  a card cleared these values on load, so an open dashboard kept its old status
  until someone reloaded it. A refresh that gets no answer (server restart,
  network back after sleep) is repeated every five seconds, and a card asks at
  most once a second, also when the browser's clock is ahead of the server's.

- Saving a check waits when the agent writes at the same moment. Before, the
  page answered with an internal server error ("database is locked") and the
  edit was lost.

- Dashboard layout and readability: the add-check menus stay on the screen on a
  phone and show keyboard focus; the check list shows type and URL there; long
  names wrap instead of widening the page or hiding a service's check count; a
  checkbox is followed by its label; status labels, links, check URLs and error
  texts have a contrast of at least 4.5:1 in both themes. New mail and JSON
  metrics checks no longer offer to keep a password that is not stored yet.

- A service's status on the dashboard and the service pages no longer counts
  disabled checks. Before, a check switched off while red kept its service
  "Failed", and once retention had removed its results the service stayed on
  "Warning" for good. A service without an enabled check is "Unknown".

- Dashboard cards and the check detail page mark result times as UTC. The card
  shows them next to the next check time, which is in the browser's zone.

- Saving a check in the dashboard keeps the options its form does not show.
  Before, any edit of an HTTP check cleared its whole configuration, so a
  redirect check (`expected_status`, `expected_location`) turned into a plain
  one that is green on any final 2xx. Edits of SMTP, IMAP, TCP, DNS and JSON metrics
  checks dropped `notification_policy`, `notification_suppression` (including
  an open maintenance window), `site_dependency` and `max_runtime_seconds`.

- Saving a check keeps an interval that is not in the dashboard's list (set by
  `add-check` or a deploy, for example 120 or 600 seconds). Before, the page
  submitted the first entry and the check ran every 30 seconds.

- The check forms refuse or convert input the agent answers with a permanent
  `configuration_error`: JSON metrics rules that are empty or lack a valid
  path, operator or severity, a new Basic Auth username without a password, and
  umlaut domains in DNS names and SMTP addresses (stored in `xn--` form).

- Remove unused dashboard code: the `partials/healthcheck.html` template and
  its `HX-Request-URL` switch (htmx never sends that header), the unlinked
  `css/styles.css`, a script that filled in already rendered result times, and
  the `cast` and `indieweb` loggers in the production settings.

- Update sqlparse, a Django dependency, from 0.6.0 to 0.6.1 for the advisory
  CVE-2026-112307.

- Update vite, which Vitest pulls in, from 8.3.4 to 8.3.7 for the critical
  advisory GHSA-p4f5-76q4-ffq7 (remote code execution through a
  network-exposed development server). rolldown moves to 1.2.18 and postcss to
  8.5.32, the lowest versions vite 8.3.7 accepts. Development only; vite builds
  no shipped files and no deployment is needed.

- Update the test dependency jsdom from 24.1.3 to 27.4.0, which moves parse5
  from 7.3.0 to 8.1.1 and fixes GHSA-wp8c-jm64-5g84 (denial of service through
  incorrect low-surrogate pairing). There is no fixed parse5 7 release, and
  jsdom 27 is the first major version on parse5 8. Development only; no
  deployment is needed.

- Add maintenance windows: `manage.py maintenance start|end|list` holds the
  alerts of chosen services (or all) for a bounded time by writing a marked
  `notification_suppression` block into their checks, served by the new
  unauthenticated endpoint `/maintenance/until/<epoch>/`. Suppressed failures
  do not count toward the threshold, so a service still failing after the
  window alerts as usual. No agent or schema change; see
  [maintenance windows](docs/configuration.md#maintenance-windows).

## Entries up to agent-rs-v0.1.9 — 2026-12-15

Everything since the Python package 0.1.7, dashboard included. The agent releases
up to 0.1.9 have their own *Rust agent* sections below.

- `/health/monitor/` now looks up the newest result per enabled, scheduled
  check without scanning its history. Apply migration `nyxboard.0017` before
  switching the dashboard and allow time and space for the SQLite index build.

- The local Python agent and Rust agent now share one lock across database
  symlinks. Python rejects multiply linked databases before starting the collector.
  Stop any older Python agent before switching.

- The local Python agent now rejects polling, cleanup and retention times
  outside 1–9223372036854775807 seconds before taking the database lock.
  Use `--disable-cleaner` to turn off pruning.

### Rust agent 0.1.9

- Prepare the Rust agent release `agent-rs-v0.1.9` (crate version 0.1.9), to
  be built and published locally by `agent-rs/scripts/local_release.py`.
  Compared with `agent-rs-v0.1.8` (`efa8ad3`) it ships the Rust parts of
  *DNS checks fall back to a second server* (`dns_servers`, `serde_json`
  1.0.157, `/` refused in `dns_server` and `source_ip`), *SQLite claim
  scheduling*, *Rust store* and *Rust agent time dependency* below, the
  *Rust JSON metrics checks* entries added since 0.1.8 (admitted rules reused
  for the runtime budget, `Content-Range` rejected, every attempt including
  the first capped by the remaining execution budget, the default retry
  budgeted, `max_body_bytes` capped at 16 MiB) and the first entry of
  *Rust agent result handling* (sample receipt kept when the notifier
  raises). Schema: unchanged, the agent's minimum migration stays
  `nyxboard.0015_healthcheck_claim_generation` (`0017` only adds the
  dashboard's freshness index). Upgrade notes: a json-metrics check with
  `max_body_bytes` above 16777216 now fails as `configuration_error`; a json-metrics
  check without `retries`/`retry_delay` and without a positive
  `max_runtime_seconds` now has a higher runtime estimate (the default retry),
  which can extend the derived processing lease (see *Rust JSON metrics
  checks*); DNS checks may
  switch to `dns_servers` once this release runs.

### Python 3.15

- granian 2.8.10 and uvloop 0.24.0, which ship CPython 3.15 wheels (the
  locked 2.7.4 and 0.21.0 did not): production runs Python 3.15.3. watchfiles
  1.3.0 for the documentation live-reload server (`sphinx-autobuild`). granian 2.8 needs
  `net.ipv4.tcp_migrate_req` only with more than one worker; the unit runs one.
  Django 5.2.20 stays: it does not list Python 3.15 (Django 6.1.3 is the
  first that does); the suite passes on 3.15.3, and Django sites on 5.2 and 6.0
  run on 3.15.2 since November.
- `config.wsgi_proxy` sets the request scheme from `X-Forwarded-Proto` of a
  trusted (loopback) peer again: granian 2.8's proxy wrapper applies it only
  together with `X-Forwarded-For`, so loopback health and freshness probes,
  which send only the proto, would have been redirected to HTTPS.
- Telegram acknowledgements nested deeper than 64 arrays/objects are rejected
  explicitly; CPython 3.14.11 and 3.15 decode far deeper JSON without a
  `RecursionError`.

### Legacy check inventory

- `find_legacy_checks --summary-json` reports enabled and disabled counts per
  legacy check type across all services or for a selected `--service-id`.

### Local warning list

- `send_warning_digest --list` prints the name and start date of every open
  warning, including checks omitted from the Telegram digest.

### Legacy check cleanup per service

- `find_legacy_checks --service-id ID` lists, disables or deletes legacy checks
  for one service. Cleanup skips checks moved after inventory.

### Dashboard: failure state, actions and older results on the check detail page

- The check detail page shows "Failing since", "Consecutive failures" and
  "Last alert attempt" from the check's notification state, next to the
  existing hold-budget notice, plus "Last immediate alert attempt" when the
  immediate-alert cooldown stamp is set. Alert stamps are written before
  delivery, so a failed send counts too.
- "Run now" and "Enable"/"Disable" work from the detail page as plain forms.
  A non-htmx POST with a `next` field redirects back (relative same-site
  targets only, otherwise to the detail page); a stale `definition_revision`
  re-renders the detail page (same result page and return target) with 409
  and a conflict notice. The dashboard
  cards' htmx responses are unchanged.
- "Older results" pages through results ten at a time with
  `?before=<result id>`, in the dashboard's recent-result order; the status
  still comes from the newest results.
- The page's inline footer style moved into `theme.css`.
- `docs/configuration.md` no longer claims that errors always alert at once
  in warning digest mode: they keep their first-alert threshold.

### Dashboard: readable results, disabled badges, filters and a status line

- The check detail page shows each result's data as indented JSON instead of
  the Python representation, plus the check interval, the disabled flag and
  the next check time. Lone surrogates stay escaped, so such a payload no
  longer breaks the page. Only result data is formatted; the check configuration
  (which can hold password references) is still never shown.
- The health check list, the service detail page and the check detail page
  show a "Disabled" badge. The list accepts `?status=<status>` and
  `?disabled=1|0`, filtered from the already loaded recent results without an
  extra query.
- The dashboard has a status line with the number of enabled checks per
  status and of disabled checks, each linked to the matching list filter. It
  follows the cards when they refresh or are toggled in place
  (`static/js/status-line.js`). The duplicated "Services
  Overview" heading is now "Dashboard" with a "Services" section.
- `docs/site-connectivity-plan.md` no longer says the feature is unapproved and
  undeployed: it is implemented and off by default.

### Deploy recipes removed, operator docs point at ops-deploy

- The justfile no longer deploys: `deploy`, `remove`, `push`, `dev`,
  `restart`, `status`, `bootstrap-ops` and the Ansible variables are gone.
  They called playbooks that no longer exist in ops-control, and `push`
  rsynced with `--delete` into `/opt/apps/nyxmon/site/`, which is not the live
  layout. `just deploy-help` now points at ops-control
  (`just deploy-one nyxmon`). No recipe here changes a host.
- `just logs` replaces `logs` and `logs-follow`: `just logs [SERVICE] [HOST]
  [N]` (defaults `nyxmon`, `macmini`, 100) always follows the unit's journal
  read-only through ops-control's `just logs`. The line count moved to the
  third argument: `just logs 200` now names a unit `200`; use
  `just logs nyxmon macmini 200`.
- CLAUDE.md, AGENTS.md, the README, `agent-rs/README.md` and the Sphinx docs
  name the ops-deploy service `services/nyxmon` instead of the archived
  ops-library `nyxmon_deploy` role. The README marks `start-agent` as local
  development only, and its "pending Rust rollout" sections describe current
  behavior (shipped since `agent-rs-v0.1.6`; production runs 0.1.8).
- `docs/configuration.md` no longer calls JSON assertions planned: they exist
  as the `json-metrics` check type. Its systemd example runs the Rust agent.

### DNS checks fall back to a second server

- DNS checks accept `dns_servers`, an ordered list of up to four servers, in
  place of `dns_server`. Only a timeout or an unreachable server moves on to
  the next one; a wrong answer, NXDOMAIN or SERVFAIL stays an error without
  asking the next server. A fallback answer reports the answering server in
  `dns_server` with a `warning` and `server_failures`, and is logged. Checks
  with `dns_server` or the system resolver behave as before. The Python and
  Rust agents share the cases in `agent-rs/fixtures/dns_fallback.json`, the
  dashboard form gains **Fallback DNS Servers**, and the processing lease
  budgets one `timeout` per listed server.
- Update `serde_json` in the Rust agent from 1.0.154 to 1.0.157.
- The Rust agent now rejects a `dns_server` or `source_ip` containing `/` (such
  as `fe80::1%eth0/64`) as a configuration error, like the Python agent.
- The dashboard DNS form keeps the zone of a scoped IPv6 DNS server
  (`fe80::1%en0`) instead of saving it without the interface.
- Rollout: the dashboard (form, validation) with the next deploy; the Rust
  agent only after its next release. Checks should switch to `dns_servers`
  only once that agent runs, since older agents ignore the field and query
  the system resolver.

### Monitor freshness probe

- Add `GET /health/monitor/`, an unauthenticated probe that answers 200 while
  the newest result of an enabled, scheduled check is fresh and 503 when it is
  stale or missing, so an external watcher can tell a stopped monitor from a
  running web app. The window is `NYXBOARD_FRESHNESS_SECONDS` (default 900),
  at least twice the shortest check interval. The body is only a status word.
  Only the dashboard needs a rollout; the alarm takes effect once the external
  watcher checks this probe.
- Production settings now refuse to start when the first path segment of
  `DJANGO_ADMIN_URL` is `health`, which is reserved for probes. Change such a
  value before deploying the dashboard; the deployed default `admin/` is
  unaffected.

### Dashboard and browser test dependencies

- Update the dashboard lock from Django 5.2.17 to 5.2.20 for the
  [Django LTS security fixes](https://docs.djangoproject.com/en/5.2/releases/5.2.20/).
  Only the dashboard needs a rollout for this change.

- Update the browser test dependency `ws` from 8.22.0 to 8.23.1 to fix
  [GHSA-37g9-w4hg-h9qr](https://github.com/advisories/GHSA-37g9-w4hg-h9qr).

### SQLite claim scheduling

- Give legacy processing claims with negative timestamps the same recovery
  lease as claims with zero or missing timestamps in both SQLite stores.
- Return due claims in scheduled time and check ID order in both SQLite stores.

### Rust store

- Match Python's `str(value or "")` conversion for legacy SQLite text fields,
  including numeric zero and BLOBs.
- Decode each check row's status once for display and claim classification.

### Dashboard

- Every "add check" menu (dashboard, health check list, service detail) now
  offers all eight check types. The dashboard menus lacked SMTP and IMAP, the
  list and service detail menus lacked Ping; all six menus are now rendered
  from `HealthCheck.CHECK_TYPE_CHOICES` by one template tag, and a regression
  test checks each of them.
- The dashboard shows its "No health checks available" menu again when
  services exist but none has a check (the branch was unreachable before).
- Warning boxes (form warnings, deprecated check type, site connectivity
  banners) use a `.notice-warning` class with theme variables instead of
  inline light-theme colours, so they stay readable in the dark theme.
- Health check cards label the 30-second interval like the other intervals.
- Remove three unreferenced May 2025 prototype files (`check_states_*.html`)
  from the repository root.
- Load services, checks and recent results from one SQLite read snapshot
  on the dashboard, service list and service detail, so displayed statuses
  reflect the same check and result data.
- Apply the same card mode on first render and refresh, including for disabled
  checks and enabled checks that are already processing.

### Legacy developer commands

- Return test, type-check and coverage failures through the CLI. Open only the
  coverage report generated by the current successful run.
- Honor `update --no-upgrade` and return lock failures.
- Remove the copied Cast development switch and homepage resume table reset.
- Route the legacy `docs` command through NyxMon's Sphinx build.

### Python distributions

- Build and validate each wheel and source archive pair in isolation, retaining
  earlier successful builds when a build fails.
- Pass only the two verified paths from the current build to `uv publish`.
- Run the build helper with the project's Python through `uv run`, so
  `just build` works where the system `python3` predates Python 3.11.

### Python agent dependency diagnostics

- Keep malformed site dependencies unclassified when a warning handler fails.
- Bound duplicate-warning suppression to 1,024 recently seen check IDs.

### Health check detail

- Render result history, status and the hold indicator from one read snapshot,
  so a concurrent check completion cannot mix evidence from different runs.

### Rust agent time dependency

- The Rust agent formats its stderr log timestamps (local time,
  `YYYY-MM-DD HH:MM:SS,mmm`) with `jiff` instead of the unmaintained `chrono`
  (RUSTSEC-2026-0543). The output is byte for byte the same (checked against
  chrono in five time zones from 1900 to 2100 and against Python logging in
  a new unit test). `agent-rs/deny.toml` no longer ignores the advisory.
  The release build gains `jiff` and `jiff-core` and loses `chrono` and
  `iana-time-zone`. The time zone still comes from `TZ` or `/etc/localtime`; after
  a host time zone change the log times follow within five minutes (jiff's
  cache; chrono followed at the next line, Python logging only after a
  restart).

### Local Rust agent releases

- Require a readable regular `notes.md` and stage a private copy before tag
  creation. Use that copy when creating the release.
- Compare downloaded release assets byte for byte in 1 MiB chunks to bound
  memory use for large archives.

### Rust agent 0.1.8

- Prepare the Rust agent release `agent-rs-v0.1.8` (crate version 0.1.8), to
  be built and published locally by `agent-rs/scripts/local_release.py`.
  Compared with `agent-rs-v0.1.7` (`7c40c6d`) it ships the Rust entries of
  *Rust JSON metrics checks*, *Rust site observer*, *Ping checks*, *Rust IMAP
  checks*, *Rust ping runner*, *Rust ping retirement inspection* (macOS-only;
  the Linux release binary is unaffected), *Rust notifications*, *Rust agent
  shutdown*, *Rust agent database ownership*, *Rust HTTP URL parsing* and
  *Notification suppression* below,
  plus the first entry of *Rust agent supervision* (an observer or cleaner
  that already exited when shutdown begins is a monitoring failure) and the
  three *Rust agent logging* entries (full stderr queue drained at shutdown,
  `log_flush_failed()`, startup refused when the stderr writer cannot start).
  Schema: unchanged, the agent's minimum migration stays
  `nyxboard.0015_healthcheck_claim_generation`. Upgrade notes: the agent now
  refuses to start when the canonical database is no longer the file admitted
  by the agent lock, and an agent whose stderr writer thread cannot start
  exits with status 1; see *Rust JSON metrics checks* for the stricter
  response status and threshold type handling.

### Python check runner

- Isolate executor registries and shared HTTP clients across overlapping batches.
- Attempt to close every distinct cached executor even when an earlier close
  fails, and report the first failure.
- Keep batch execution or delivery failures visible when resource cleanup also
  fails, with both cleanup attempts sharing the existing time budget.
- Deliver the intake-stop marker after queued results even when the result
  producer finishes while the queue is full.

### Python JSON metrics checks

- Measure attempt duration with a monotonic clock so clock adjustments cannot
  distort the result.
- Report invalid array indices as missing metrics, including oversized indices
  and non-decimal digit forms.

### Rust JSON metrics checks

- Admit metric rules once per execution and reuse the validated retry settings
  for the runtime budget.
- Reject terminal non-2xx statuses and 206 Partial Content before reading a
  metrics response body. Reject otherwise successful responses carrying
  `Content-Range` as well. Preserve retries for HTTP 5xx responses.
- Cap every metrics HTTP attempt by the remaining execution budget, including
  the first attempt. Recheck the budget after each retry delay.
- Report a threshold type mismatch when a boolean and a number are compared.
  Integer and floating-point thresholds remain compatible.
- Count the default retry (one retry after 2 seconds) in the runtime estimate
  of checks without `retries`/`retry_delay`, so the execution budget no
  longer drops it. The derived processing lease grows to match. An explicit
  `max_runtime_seconds` or `retries: 0` still limits the retries.
- Reject `max_body_bytes` above 16 MiB (16777216) as `configuration_error`
  before any request. Larger values previously let the agent read and parse
  an unbounded response.

### Rust site observer

- Log recovery recheck completion only after persisting it. Retry a failed
  completion write with the recheck still pending.
- Keep only the oldest candidates for one recovery-summary message in memory
  during selection, using the same order, retry rules and character limit.

### Ping checks

- Count replies observed before a terminal ping tool failure in both executors,
  while preserving the failure status.

### Rust IMAP checks

- Validate cleanup capabilities and recheck UIDVALIDITY and message freshness
  before setting the deletion flag.
- Preserve the IMAP match result and report a cleanup warning when targeted expunge
  cannot be confirmed after the deletion flag is set.

### Rust ping runner

- Reject invalid deadlines in direct calls to the ping runner before starting a
  subprocess.
- Skip executable special files such as named pipes when looking up `ping`
  and `ping6` on `PATH`.

### Warning digest

- Keep warnings with invalid incident timestamps in the digest when logging
  fails, showing their dates as `unknown`.
- Preserve confirmed Telegram delivery when writing the stdout confirmation
  fails, including a buffered pipe or journal stream that only fails on flush
  or at interpreter shutdown. Dry-run output errors still fail the command.

### Rust ping retirement inspection

- Replace the macOS-only `libproc` crate (and its build-time bindgen/libclang
  chain) with one direct `libc::proc_listpids(PROC_PGRP_ONLY)` call for the
  zombie-leader check; behaviour is unchanged. The workspace `unsafe_code` lint
  is now `deny` so that single call can opt out.

### Rust notifications

- Validate POST request targets and headers before dialing.
- Prefer the resolver’s first IPv4 address after the first IPv6 attempt.
- Collect empty HTTP receipts without reserving a response body buffer.

### Rust agent shutdown

- Join cancelled check tasks before acknowledging drain. Keep the remaining
  leases of batches that exceed the shutdown flush window during check cleanup.

### Rust agent database ownership

- Refuse startup when the canonical database no longer matches the file
  admitted by the agent lock.
- Report SQLite connection close failures after draining accepted work and
  releasing the agent lock.

### Rust HTTP URL parsing

- Stop scanning oversized URL inputs at the first scalar beyond the limit.
- Quote URL components without allocating temporary strings for escapes or
  runs between escapes.

### Notification suppression

- Treat invalid and out-of-range array selectors as missing paths in both
  runtimes, so a malformed rule cannot interrupt alert processing.
- Use the default three-second maintenance fetch timeout for invalid,
  nonfinite, nonpositive, or overflowing settings in both runtimes. Cap
  finite positive timeouts at 30 seconds.

### Rust agent 0.1.7

- Release the Rust agent as `agent-rs-v0.1.7` (crate version 0.1.7), built and
  published locally by `agent-rs/scripts/local_release.py`. Compared with
  `agent-rs-v0.1.6` (`65ef1e3`) it ships the Rust entries below: *Rust agent
  run-check*, *supervision*, *collector*, *result handling*, *check
  connections*, *IMAP*, *retention* and *DNS*. Schema: unchanged, the agent's
  minimum migration stays `nyxboard.0015_healthcheck_claim_generation`.
  Upgrade notes: cleanup log lines report deleted results and expired
  sessions separately; a host without usable native CA certificates logs one
  warning when the first verified TCP, SMTP or IMAP check loads the native
  roots (those handshakes still fail closed); a DNS TCP
  fallback reply with the TC flag set is discarded and the next nameserver is
  asked.
- Update `url` 2.5.8 → 2.5.9 (RUSTSEC-2026-0592, unbounded recursion in
  `Url::origin()` on nested `blob:` URLs; the agent calls it on the
  suppression URL) and `cookie` 0.18.2 → 0.18.3 (RUSTSEC-2026-0594, private
  cookie nonces after `fork()`; the agent uses no private cookies), so
  `cargo deny` passes again.

### Retained Python agent

- Raise `KeyError` when a SQLite result ID is unknown or has been pruned.
  Read the stored health check ID when decoding an existing result.
- Keep in-memory result IDs increasing after pruning and explicit inserts so
  automatic allocation cannot overwrite surviving results.
- Select and delete each expired SQLite result batch in one statement to keep
  fresh results safe when concurrent cleanup and inserts reuse an ID.
- Require a nonnegative integer limit when listing recent results on either
  Python adapter. A zero limit returns an empty list.
- Preserve the site connectivity incident and pending notifications when its
  stored payload version is unsupported.
- Treat future-dated connectivity observations as stale when restoring an
  outage or evaluating notification holds.
- Measure HTTP attempt duration with a monotonic clock.
- Keep HTTP status and required Location evidence when response close fails,
  and record a separate cleanup diagnostic.
- Return a TCP configuration error for unparseable check URLs before connecting.
- Clean up TCP certificate scratch files after write, flush, close, or decode
  failures and preserve the original error if cleanup also fails.

### Legacy check cleanup

- Require autocommit on the write database for cleanup mutations so each
  reported batch commits independently.
- Reserve the writer with a no-op update only on SQLite. PostgreSQL locks
  selected rows in ID order and writes only actual mutations.

### Dashboard

- Read each check card and its recent results on the same routed database
  within one transaction.
- Clear the normal check timer labels when its next-check timestamp is invalid.
- Reset progress rings and suppress due events when their timing is invalid.
- Compare and save service renames on the write database selected for the service.
- Keep submitted health check edits on screen with a reload message when the
  stored configuration cannot be decoded during save.
- Sign and display the same snapshot of a service's health checks on deletion
  confirmation pages.
- Return 405 for unsupported methods on service and health check deletion
  endpoints before looking up the target.

### Development tooling

- Count and create development fixtures atomically on one write database.
  Reject routing configurations that split services and health checks.
- Serialize concurrent SQLite development seeds so only one unforced
  invocation fills an empty database.

### Rust agent run-check

- Validate the database schema and load the selected check from one read-only
  SQLite snapshot.
- Report stdout write failures with exit status 1 after the check runs.

### Rust agent supervision

- Report an observer or cleaner that already exited when shutdown begins as a
  monitoring failure, even when a stop signal is ready at the same time.
- Honor a buffered SIGTERM or SIGINT before starting monitoring tasks, so
  shutdown at startup does not claim checks.
- Cancel the observer and results cleaner together on shutdown and give them
  one shared second to stop, with separate failure diagnostics.
- Start the collector's 60-second shutdown deadline at the stop request so its
  drain limit is independent of observer and results cleaner shutdown.

### Rust agent logging

- Drain queued stderr records at shutdown even when the queue is full, within
  the existing 250 ms wait limit.
- Expose terminal stderr flush failures through `log_flush_failed()`, alongside
  the dropped-record counter.
- Refuse startup with exit status 1 if the stderr writer thread cannot start.

### Rust agent collector

- Retry closing a previous process's execution-paused incident until SQLite
  acknowledges it, before reporting a pause for the current process.
- Release unfinished claims after a Rust batch task panics, preserving
  completed results and retrying unacknowledged releases.
- Release at shutdown the claims of an abandoned Rust batch that the shutdown
  intake stop ended while the collector iteration was still running, instead
  of leaving them leased until stale-lease recovery.

### Rust agent result handling

- Retain the committed sample receipt when the notifier raises. Report the
  delivery failure separately and keep the attempt pending for retries.
- Rebuild site connectivity annotations on notification-state retries so a
  recovered path does not leave a stale hold in history or notifications.
- Include only committed stale-lease results in collector incident counts and
  sampled check IDs, omitting results superseded by newer claims or edits.

### Rust agent check connections

- Warn once when native TLS trust initialization finds no usable CA certificates.
  Verified TCP and mail handshakes continue to fail closed.
- Dial each distinct SMTP and IMAP destination address once per connection,
  preserving resolver order and IPv6 scopes.

### Rust agent IMAP

- Index FETCH date observations once per batch, preserving SEARCH order for
  date ties and rejecting conflicting dates for selected UIDs.

### Rust agent retention

- Check for the optional Django sessions table under the same SQLite writer
  reservation as session deletion so concurrent migrations cannot invalidate
  the probe.
- Report deleted results and expired sessions separately in cleanup logs,
  including session-only cycles and batch-limit warnings.
- Log completed batch and deletion totals on cleanup failure. If result
  pruning fails, include session deletions committed in that batch.

### Rust agent DNS

- Discard truncated TCP fallback replies before interpreting their answers and
  continue with remaining nameservers.
- Stop DNS record comparison at the first matching expectation and avoid
  copying returned strings during exact comparisons.

### Rust agent 0.1.6

- Release the Rust agent as `agent-rs-v0.1.6` (crate version 0.1.6), the first
  agent release built and published locally by `agent-rs/scripts/local_release.py`
  (see *Rust agent release process*). Compared with `agent-rs-v0.1.5`
  (`1a22db0`) it ships the entries marked "pending Rust rollout" below:
  nonblocking diagnostics, shared resolver capacity, policy diagnostics,
  ping process retirement, DNS answer evidence, metric evaluation limits, HTTP
  execution limits, IMAP cleanup evidence, SMTP transaction evidence, site
  lifecycle safety, and agent startup, claim identity and store retirement.
  Schema: the agent's minimum migration is
  `nyxboard.0015_healthcheck_claim_generation` (0016 adds no schema the agent
  needs). Upgrade notes: a ping whose process group cannot be retired fails
  with `process_retirement_error`; a JSON-metrics check with excessive rule
  work is refused before HTTP; partial SMTP acceptance after DATA reports
  `partial_delivery`; conflicting duplicate IMAP FETCH dates fail as
  `incomplete_scan`; oversized cookies are ignored instead of failing.
- `agent-rs/deny.toml` ignores RUSTSEC-2026-0543 (chrono unmaintained, no
  known vulnerability, no safe upgrade) until the replacement (work item
  `rust-chrono-replacement`).

### Rust agent release process

- Validate the staged tarball before installing local Rust release output, so
  a corrupt archive leaves the destination available for a retry.
- Refuse malformed Rust release build records before reading checksums or
  changing tags and releases.
- Resolve the Rust release version from the same pinned source archive the
  builder uses.
- Refuse publication when the recorded build mode differs from the current
  Rust release configuration.
- Cap the macOS binary-check excerpt in Rust release notes at 16 KiB and mark
  truncation.
- Use an explicit environment for macOS release Cargo commands so ambient
  compiler and flag overrides cannot affect checks or the release build.

- Release the Rust agent locally with `agent-rs/scripts/local_release.py`
  (configuration `agent-rs/local-release.json`, `just rs-release` and
  `just rs-release-publish`, agent-rs/README.md "Releases") instead of GitHub
  Actions: workspace checks and a `linux/amd64` ubuntu-22.04 release build in
  local containers without network, the glibc floor, smoke test and
  deterministic archive of `release_checks.py`, then tag, GitHub release and a
  byte-for-byte download comparison. The tag-triggered
  `.github/workflows/agent-rs-release.yml` is removed. Tag names
  (`agent-rs-v<version>`), archive names and download URLs are unchanged, so
  ops-control's version and sha256 pins keep working.

### Security audit 2026-11-17

- Count failed NyxBoard and Django admin logins for an IPv6 client against its
  /64 network instead of the single address, so rotating addresses inside one
  /64 no longer opens a fresh address and username/address budget each time.
  IPv4-mapped IPv6 addresses count as their IPv4 address.
- Production settings trust only the exact origin
  `https://nyxmon.home.xn--wersdrfer-47a.de` for CSRF by default. The former
  `https://*.xn--wersdrfer-47a.de` wildcard let any sibling subdomain pass the
  Origin check, so a compromised sibling site could plant a parent-domain
  `csrftoken` cookie and forge dashboard POSTs. `DJANGO_CSRF_TRUSTED_ORIGINS`
  still overrides the default.
- Update `dnspython` to 2.9.2 (CVE-2026-128089, WKS record parsing in zone
  text) and the test-only `soupsieve` to 4.1.1 (CVE-2026-126190..126193,
  selector parsing/matching complexity).

### nyxboard migration drift

- Add migration `nyxboard.0016`, which records the removal of the `custom`
  check type (December 2025) and the `warning` result status. It changes no
  schema, but refuses to apply while an enabled health check still uses a
  removed check type such as `custom` (it can only produce ERROR results),
  naming up to 20 of them and pointing to `manage.py find_legacy_checks
  --disable`/`--delete`. Disabled legacy checks do not block it; rows are never
  changed or deleted. Reverse is a no-op.
  The Rust schema contract fixture gains the new migration row; the Rust
  agent's minimum migration stays at 0015.
- Add `just check-migrations` (`makemigrations --check --dry-run` with the
  test settings) and run it at the start of `just test`; a pytest test repeats
  the check, so model/migration drift fails the local gate.

### Warning digest delivery

- Require a bounded Telegram `ok: true` acknowledgement before the active Django
  warning-digest command reports delivery. Bound streaming replies to 64 KiB and
  both Markdown/plain-text attempts together to ten seconds; close resources on
  failure, log the HTTP status of non-2xx replies and omit provider bodies and
  secrets from diagnostics. This changes the
  Python helper used by the command, without extending the retired Python agent.
- Neutralize terminal controls in warning names and errors for digest dry-runs,
  retaining readable Unicode and digest layout without changing stored evidence
  or Telegram Markdown formatting.

### Nonblocking diagnostics (pending Rust rollout)

- Move stderr writes and panic diagnostics off Tokio onto one dedicated writer
  with a nonblocking 128-record queue and a loss counter. Drop newest records on
  saturation; preserve bounded, escaped record formatting. Keep checks, timers,
  and SIGTERM handling live with an unread pipe. Limit shutdown drain to 250 ms
  without joining a blocked writer; overload/shutdown may lose diagnostics.

### Shared resolver capacity (pending Rust rollout)

- Route `HttpSession` (HTTP checks, suppression fetches) and site DNS/scoped-IP
  system lookups through the existing 16-job mail resolver pool. Notification
  delivery, ping/TCP-check and scoped nameserver resolution are unchanged. Cancelled/timed-out callers cannot free queued or running
  jobs’ admission before libc returns. Preserve caller deadlines, NSS resolution,
  address ordering and literal-IP fast paths; recover capacity after completion.

### Bounded site connectivity banner

- Admit only the three established site paths and observer states before banner
  projection. Replace malformed path evidence with a fixed unavailable message
  rather than sorting or echoing arbitrary restored names. Keep stale observation
  and pending-summary reporting (also on the unavailable banner) and unknown path
  timestamps, and bound incident IDs to usable epochs.

### Dashboard definition database routing

- Keep confirmed service/check deletion, writer reservation, definition/child
  locks and revision comparison on one resolved writer alias and transaction,
  including cascade rollback when read and write databases differ.
- Compare health-check JSON, conditionally update its definition and read back
  the saved instance in one resolved writer transaction. Roll back on readback
  failure, avoid stale replica acknowledgements and preserve concurrent runtime
  claims and schedules.

### Policy diagnostics (pending Rust rollout)

- Replace full rejected notification-policy values with static type names in
  warnings, preserving fallback resolution and deduplication without traversing
  or exposing nested configuration. Update Rust-owned diagnostic fixtures.
- Bound shared warning deduplication to 1024 keys with FIFO eviction. Recent
  repeats stay suppressed; evicted policy/site/runtime warning keys may warn
  again, preventing unbounded retention during check churn.

### Ping process retirement (pending Rust rollout)

- Refuse successful ping results when group signalling or child kill/wait fails;
  report nonretryable `process_retirement_error`. Preserve primary timeout/output
  failures and log bounded secondary cleanup evidence. Keep Drop best effort.
  On macOS, verify the lone unreaped zombie-leader case through public libproc
  inspection before accepting XNU's otherwise ambiguous `EPERM`.

- Observe successful process completion without reaping the leader, signal the
  owned group while its identity remains reserved, then reap the direct child.

### DNS answer evidence (pending Rust rollout)

- Refuse selected CNAME RRsets with conflicting canonical targets, independently
  of answer order. Preserve equivalent and case-variant duplicate aliases.

- Deduplicate canonical answer records with hashing while preserving first-seen
  order and case-insensitive names. Bound expanded answer work across chain steps
  before allocating canonical evidence; refuse excessive compressed responses.

### Legacy check cleanup

- Skip delete confirmation when no legacy checks survive inventory.
- Keep each legacy inventory row on one line by sanitizing and bounding its
  check name, check type and service name.
- Recheck inventoried definitions under writer ownership before disabling or
  deleting legacy checks; skip concurrent repairs/edits and new entries. Count
  deleted checks independently of cascaded results.
- Stream legacy definition metadata in bounded keyset batches, spool only opaque
  confirmation receipts, and commit backend-safe cleanup batches with explicit
  partial-progress counts on failure.

### Metric evaluation limits (pending Rust rollout)

- Refuse excessive cumulative metric rule/path/expected-value work before HTTP;
  the JSON-metrics form refuses the same configurations when saving.
  Share bounded diagnostic evidence across paths, expected and actual values;
  cap summaries while preserving every failure and worst severity.

### HTTP execution limits (pending Rust rollout)

- Admit HTTP/JSON-HTTP retry delays and full attempts within the capped derived
  lease budget. Bound per-check HTTP-family cookie count and retained bytes;
  ignore oversized Set-Cookie fields and cookies beyond a full jar, as browsers
  do, instead of failing the check.

### IMAP cleanup evidence (pending Rust rollout)

- Fence destructive UID commands with SELECT UIDVALIDITY and latch intervening
  invalidations (`invalid_mailbox_generation`). Preserve UIDPLUS restrictions;
  the fence relies on truthful server protocol evidence, not external atomicity.
- Refuse conflicting duplicate UID FETCH timestamps as `incomplete_scan` before
  success or cleanup; tolerate duplicate observations of the same instant and
  ignore matching records without INTERNALDATE (unsolicited FLAGS updates).
  Update synthetic dialogues with selected-mailbox generation evidence. No
  database migration, version bump or retired Python-agent change.

### SMTP transaction evidence (pending Rust rollout)

- Reject malformed or mixed-code SMTP sender replies before advancing the
  transaction; preserve normal consistent multiline replies.
- Report accepted/refused recipients after partial DATA acceptance as
  nonretryable `partial_delivery`, preventing whole-message retry duplicates.
  Operator reconciliation of refused recipients is required. No version bump,
  database migration or retired Python-agent change.

### Site lifecycle safety (pending Rust rollout)

- Restore the complete Rust site lifecycle atomically; refuse invalid fields and
  unsupported versions without overwriting pending data, publishing partial state
  or sending notifications. Preserve the row for compatible recovery.
- Timestamp observations and evaluate grace, notifications and rechecks after
  probe completion. Persist independent incident generations in payload v2,
  migrate v1 pending state, and acknowledge only exact selected summary records
  even when wall-clock labels collide or time moves backwards. No schema or
  package version change.

### Agent startup, claim identity and store retirement (pending Rust rollout)

- Bind persisted check/result IDs before any transaction. Fence claim completion
  and release with fresh random 128-bit generations rather than wall seconds.
  Requires Django migration `0015_healthcheck_claim_generation` before the
  updated Rust binary is adopted; migrating while an older agent still runs (as
  the ops deploy does) is supported. No agent DDL or version bump.
- Drain accepted DB actor jobs before releasing singleton ownership. New work is
  refused after close; a 15-second drain timeout fails shutdown while a surviving
  actor retains its lock until SQLite closes.
- Refuse displaced lock names/parents during Rust startup; verify required
  SQLite affinities and nullability from the generated Django schema contract.
- Escape record-breaking stderr controls and cap physical log records at 8192
  bytes with an explicit truncation marker. Notification text stays unchanged.

### Rust agent 0.1.5

- Release the Rust agent as `agent-rs-v0.1.5` (crate version 0.1.5, tag
  2026-11-15). Compared with `agent-rs-v0.1.4` (`e854b58`) it contains the
  Rust agent changes merged since then, each with its own entry below
  (marked "Ships in `agent-rs-v0.1.5`"):
  bounded TLS probe cleanup and complete reading of consistent multiline SMTP
  STARTTLS rejections; one total deadline for maintenance-suppression fetches;
  suppression decisions that fail open on conversion errors, honour grace
  expiry after the fetch and store only credential-free origins and scalar
  evidence; scrubbed Telegram/OpsGate credentials, validated ticket IDs and
  approval links, and a Telegram send acknowledged only by a valid
  `message_id` envelope; bounded IMAP scans (at most 256 matching UIDs,
  FETCH batches of 32 and 8 MiB of FETCH replies, otherwise
  `incomplete_scan`), an escaped printable-ASCII subject literal and a
  `invalid_message_date` refusal for dates more than 60 seconds in the
  future; validated store batches and leases, a DB actor bounded to 32 jobs
  and a schema check that refuses restored tables without their primary or
  foreign keys; strict external JSON-metrics responses (duplicate members and
  non-finite numbers are `json_error`) and bounded metric diagnostics. The
  agent needs no new schema: its minimum stays
  `nyxboard.0013_site_connectivity_state`. Upgrade notes: an IMAP check whose
  subject search matches more than 256 messages now fails with
  `incomplete_scan` (keep the monitoring mailbox cleanup running); an IMAP
  `search_subject` with non-ASCII or control characters is refused; a
  json-metrics endpoint that returns duplicate object members or `NaN`/
  `Infinity` now fails with `json_error`; `--check-schema` and startup fail
  for a restored database that lost a required primary or foreign key.

### Changed and fixed since `agent-rs-v0.1.4`

Entries marked "Ships in `agent-rs-v0.1.5`" are Rust agent changes; the
others change the dashboard, which is deployed from the source tree.

- Bound Rust metric diagnostic serialization to 200 characters per value and a
  shared 16,384-character evaluation allowance. Stop traversal at the writer
  boundary instead of rendering complete subtrees before truncation. (Ships in
  `agent-rs-v0.1.5`.)
- Reject duplicate object members and non-finite numbers in external Rust
  JSON-metrics responses as `json_error`; retain the general Python-compatible
  decoder. Strip only one leading `$.` path prefix, preserving literal `$` keys. (Ships in
  `agent-rs-v0.1.5`.)
- Retire pending card mutations through HTMX cleanup and fence late callbacks
  by ownership, so replacement cards with the same ID can act independently.

- Cap fallback status fragments at 128 KiB before DOM parsing, retaining the card
  and retry feedback on overflow. Clear child countdown, progress and health
  attributes when removed from their card, cancelling obsolete due callbacks.

- Start login windows after writer admission, fence both quick toggle paths with
  the current signed definition, and return reloadable 409 conflict cards. Read
  status/trigger/toggle card inputs in one SQLite snapshot before rendering.

- Validate Rust store scheduling batches and leases before SQL, bound queued and
  running DB actor jobs to 32 while preserving accepted writes after cancellation,
  and reject restored schemas missing required primary/foreign-key constraints. (Ships in
  `agent-rs-v0.1.5`.)

- Recheck IMAP message age after all FETCHes before selecting/deleting matches.
  Preserve empty-result retries; refuse dates over 60 seconds in the future as
  `invalid_message_date` without deleting any matches. (Ships in
  `agent-rs-v0.1.5`.)

- Escape IMAP subject quotes/backslashes as one literal search argument and
  refuse unsupported/control characters. Bound scans to 256 distinct UIDs,
  batches of 32 and 8 MiB of total FETCH replies; report `incomplete_scan`
  without partial success or deletion when admission/work limits are exceeded. (Ships in
  `agent-rs-v0.1.5`.)

- Redact Telegram and OpsGate submit credentials, including encoded forms,
  before truncating notification diagnostics. Validate bounded scalar ticket IDs
  and construct approval links with URL path segments. With an unusable approval
  base URL the alert keeps the created ticket ID and says the link is unavailable. (Ships in
  `agent-rs-v0.1.5`.)
- Keep primary Telegram alerts when optional ticket expiry/payload construction
  fails. Require a bounded valid Telegram success envelope with a message ID
  before acknowledging delivery; malformed replies retain normal retry behavior. (Ships in
  `agent-rs-v0.1.5`.)
- Store Rust suppression sources as credential-free HTTP(S) origins and bound
  evidence to scalar diagnostics; keep private transport fields and large
  payload objects out of new result history without changing rule matching. (Ships in
  `agent-rs-v0.1.5`.)
- Add a local TCP executor cancellation oracle with three live connection
  attempts, covering timeout, task cancellation, late winners, peer EOF and
  subsequent recovery; retain the existing Happy Eyeballs cleanup policy. (Ships in
  `agent-rs-v0.1.5`.)
- Preserve Rust check results and normal alert delivery on suppression conversion
  errors, logging only a bounded diagnostic. Evaluate maintenance grace expiry
  after fetching evidence, so expired windows cannot silence current failures. (Ships in
  `agent-rs-v0.1.5`.)

- Give Rust maintenance-suppression fetches one total timeout across redirects
  and body reads; keep notification delivery fail-open on unavailable evidence.
  Add a local UDP/TCP DNS cancellation, EOF, deadline and recovery journey. (Ships in
  `agent-rs-v0.1.5`.)
- Apply private/no-store handling to dashboard pages, forms, fragments and
  errors. Bound theme JSON to 4096 bytes and normalize resource/duplicate-member
  refusals without session changes. Require current signed definitions and
  child sets for deletion, with reloadable 409 conflicts. Reuse bounded latest
  results for constant-query service/check list and service-detail statuses.

- Bound Rust TCP TLS cleanup to one second, preserving certificate/probe outcomes
  with a separate fixed cleanup diagnostic; reject inconsistent SMTP STARTTLS
  multiline reply codes before TLS negotiation while still reading consistent
  multiline rejections completely for their diagnostic. (Ships in
  `agent-rs-v0.1.5`.)

### Rust agent 0.1.4

- Release the Rust agent as `agent-rs-v0.1.4` (crate version 0.1.4, tag
  2026-11-12). Compared with `agent-rs-v0.1.3` (`291a7e5`) it contains these
  Rust agent changes, each with its own entry below: at most five checks
  execute at once and collector admission is `min(NYXMON_CHECK_BATCH_SIZE,
  5)`; held-check rechecks are deduplicated and chunked below the SQLite
  parameter limit in one transaction; http, json-http and json-metrics
  checks keep their cookies per check execution; every whole HTTP attempt,
  redirects and the json-metrics body read included, is bounded by the
  configured `timeout`; json-metrics `timeout`, `retry_delay` (finite, at most
  300 s) and `retries` (at most 100) are bounded, and json-metrics retries stop
  once they would exceed the check's runtime estimate. The agent needs no new
  schema: its minimum stays `nyxboard.0013_site_connectivity_state`. Upgrade
  note: a json-metrics check with an infinite, NaN or out-of-range `timeout`,
  `retry_delay` or `retries` now fails with `configuration_error`; correct such
  checks before the rollout.

### Rust agent 0.1.3

- Release the Rust agent as `agent-rs-v0.1.3` (crate version 0.1.3, tag
  2026-11-12). Compared with `agent-rs-v0.1.2` (`cb3928b`) it contains these
  Rust agent changes, each with its own entry below:
  superseded lease completions and edited check definitions no longer
  publish results; bounded stale-reclaim and legacy-timestamp repair; bounded
  HTTP decoding, mail responses and lifetimes, DNS parsing and ping capture
  (owned process group); bounded notifier calls and response bodies;
  sanitized single-line logging-notifier output; random collector-incident
  delivery identities; payload-free panic logs and task supervision (an
  unexpectedly ended collector, observer or cleaner now stops the agent with
  a failure exit); strictly positive `--interval`, `--cleanup-interval` and
  `--retention-period`; a cleanup batch size of 1..=1000; database alias
  resolution with a regular, single-link database and lock file. The agent
  needs no new schema: its minimum stays `nyxboard.0013_site_connectivity_state`
  (`0014_login_throttle_bucket` is for the dashboard only). Upgrade note: with
  site connectivity observation enabled, a malformed persisted site lifecycle
  now fails startup; repair the row or set `NYXMON_SITE_CONNECTIVITY_MODE=off`
  before the rollout.
- Security: update rusqlite to 0.41.1 with libsqlite3-sys 0.39.1 (bundled
  SQLite 3.54.0, RUSTSEC-2026-0459 / C SQLite CVE-2026-119375 for databases
  and `-wal` files written by a less trusted party) and rustix to 1.1.6
  (RUSTSEC-2026-0486, unsound zero-length xattr buffers), so `cargo deny`
  passes again. Nyxmon's database is written only by its own service users,
  so the exposure was low; both ship in `agent-rs-v0.1.3`.

### Fixed

- Reject json-metrics clock values the Rust agent cannot honour: `timeout`
  must be finite and at most 300 s, `retry_delay` finite and at most 300 s,
  `retries` at most 100 (the HTTP check's bounds). `Infinity`, `NaN` and huge
  numbers, which Python accepted and which could make a check wait or retry
  without end, now fail with `configuration_error`. (Ships in
  `agent-rs-v0.1.4`.)
- Stop json-metrics retries once another delay plus a whole attempt would
  exceed the check's runtime estimate (explicit `max_runtime_seconds`
  included, at most one hour), so retries never outlast the processing lease.
  (Ships in `agent-rs-v0.1.4`.)
- Keep HTTP cookies per check execution in the Rust agent: http, json-http and
  json-metrics checks no longer share the batch-wide cookie jar, so a session
  cookie set for one check is never sent by another check of the batch.
  Cookies still follow the redirects and retries of the same execution.
  (Ships in `agent-rs-v0.1.4`.)
- Bound each whole Rust http/json-http/json-metrics attempt, every redirect
  hop and the json-metrics body read included, by the configured `timeout`.
  A server dripping bytes or chaining slow redirects now fails with `timeout`
  instead of keeping the check beyond its runtime estimate. (Ships in
  `agent-rs-v0.1.4`.)
- Chunk Rust held-check rechecks below the connection's SQLite parameter limit,
  deduplicate IDs and preserve atomic rollback and exact changed-row counts.
  (Ships in `agent-rs-v0.1.4`.)
- Limit Rust check execution to five active tasks and collector admission to
  `min(NYXMON_CHECK_BATCH_SIZE, 5)`. Waiting fleet checks remain unclaimed,
  preserving the per-check lease estimate and shutdown release semantics.
  (Ships in `agent-rs-v0.1.4`.)

- Discard superseded Rust lease completions before inserting results, keeping
  late failures from replacing healthy dashboard observations. Retain the
  stale-lease recovery audit and log refused executions; no migration needed.
- Bound each Rust stale-reclaim/legacy-timestamp repair transaction to its
  positive batch-size cap, prioritizing expired leases and draining timestamp
  repairs in ID order over successive collector iterations.

- Bound Rust ping capture to 64 KiB per pipe / 96 KiB total and report overflow
  once without output disclosure. Kill the owned process group on timeout,
  overflow and cancellation, including pipe-holding wrapper descendants.
- Bound Rust DNS parsing work across compressed names and records and enforce
  expanded-name limits before copying labels; retain malformed-response handling.
- Reserve dashboard/admin login budgets atomically in the database before password
  checks and settle completion/cancellation without losing concurrent failures.
  Apply migration `0014_login_throttle_bucket` before the dashboard update.
- Resolve Rust agent database aliases before locking and opening SQLite. Require
  existing single-link regular databases and stable regular no-follow lock files;
  refuse missing/unsafe paths without modifying the retired Python agent.
- Fence service edits against their loaded name and browser revision. Concurrent
  deletion or rename returns a conflict without recreating the service or losing
  submitted values; reload older open service forms before saving.

- Pin notification intent/retry ownership across actual process death before
  sending and after fake-transport acceptance, including immediate cooldowns
  and delayed acknowledgements. Document the potentially repeated delivery.
- Verify real historical Django reminder migrations through the Rust store and
  decision pipeline: adopted incidents wait a full window, and never-alerted
  failures keep the normal threshold. Coverage only; no runtime/schema change.

- Reserve the escaped overflow summary in warning digests so every message fits
  the 3,800-character budget with the exact omitted count.
- Fence collector-incident acknowledgements with a fresh random delivery identity
  as well as attempt number, preserving pending alerts across same-second reopen.
  Requires a later owner-managed Rust binary rollout; no schema migration.

- Read warning digest results and incident dates in one consistent bulk query,
  avoiding per-check queries and mixed incident generations.

- Mark future site-observation timestamps stale in the dashboard, including
  pending recovery summaries. Freshness is the inclusive age interval 0..600
  seconds with no skew tolerance; agent notification policy is unchanged.
- Pin Rust shutdown-flag fan-out, cancelled-waiter, registration-race, pre-set
  and repeated-set behavior with deterministic polling and barriers.

- Protect Rust DB-actor durability and rollback contracts with gated SQLite
  tests for cancelled queued/in-flight writes, FIFO ordering, final-handle
  shutdown, panic rejection of queued callers, and safe restart. No runtime
  behavior or deployment change.

- Reject Rust cleanup batch sizes outside 1..=1000 before deleting sessions or
  results. Drain expired sessions even when the result backlog is empty, within
  the existing cycle budget, and keep reported result totals separate.

- Refresh Vitest and its mocker to 4.1.12 for development mock-server advisories
  GHSA-qxg6-89mg-rqv8 and GHSA-xp26-3454-mjgp. Add `just js-audit`
  (`npm run audit`) as an explicit local moderate-or-higher advisory gate,
  including development dependencies. No deployment is needed.

- Bound Rust logging-notifier labels and result diagnostics and replace unsafe
  controls/separators, preserving a single line, check IDs, statuses and delivery
  semantics in normal and shadow modes. Requires a later Rust binary rollout.
- Protect ticket sanitization with handwritten Unicode, 200-character, 25-item,
  depth-four and key-collision/omission invariants, independent of legacy fixtures.

- Fence Rust result and notification publication against the executed check
  definition. Superseded samples are discarded and only their matching old lease
  is settled, preserving current schedules and newer claims. Requires a later
  owner-managed Rust binary rollout.
- Select warning-digest results by timestamp then ID, matching the dashboard
  when results are inserted out of chronological order.

- Preserve agent-owned runtime columns when editing any health-check type.
  Reset only an untouched idle schedule on interval changes. Reject stale or
  deleted browser edits with a reload/reconcile error and retain submitted values;
  disabled-only edit POSTs write only the disabled flag.

- Validate HTMX health-check response identity before swapping and require an
  actual replacement before confirming mutations or reconciliation. Empty,
  malformed, wrong-card and no-swap successes retain ownership and recover with
  GET; authentication redirects keep navigating normally.

- Reconcile failed dashboard mutations with confirmed server state, scope pending
  controls and preserve Run now actions during polls, retain keyboard focus through card swaps, and announce meaningful
  check/service status transitions once across mirrored cards and repeated polls.

- Name dashboard theme/check controls, keep theme changes working when storage
  or session persistence fails, and restore correct form titles and Back/Cancel
  destinations for service and specialized check forms, including invalid POSTs.
  Exercise production templates and shipped HTMX in the regular browser gate.

- Supervise required Rust monitoring tasks: unexpected returns, cancellation and
  panics exit with failure after bounded cleanup. Classify probe task failures
  separately from negative connectivity answers without logging panic payloads.
  A malformed persisted site lifecycle now fails startup with observation enabled;
  repair the row or set `NYXMON_SITE_CONNECTIVITY_MODE=off` to avoid repeated
  failures on restart.

- Reject nonpositive Rust-agent retention and scheduling intervals before tasks
  start; reject invalid retention before any cleaner/store deletion. Use
  `--disable-cleaner` to turn pruning off.

- Bound dashboard fallback refreshes to ten seconds, abort detached requests,
  reject invalid/redirected status fragments and offer a five-second manual
  retry cooldown. Cancel superseded due callbacks and refresh timer headings
  across deadlines, midnight and daylight-saving changes. Requires a later
  dashboard/static-asset deployment; none is performed.

- Test the registered dashboard components instead of copied calculations and
  handlers. Fix due dispatch, listener cleanup and service-header updates after
  check replacement/recovery. Render the registered autonomous elements and
  preserve separate processing and displayed health states. Dashboard changes
  require a subsequent static-asset/dashboard deployment; none is performed.

### Added

- Warning digest. With `NYXMON_NOTIFY_WARNING_DELIVERY=digest` (Rust agent
  0.1.2) a warning sends no Telegram message of its own, and the new
  `manage.py send_warning_digest` reports all open warnings in one silent
  message, or nothing when none are open. Errors still alert at once. The
  default stays `individual`, so nothing changes without the setting.

### Security

- Install a payload-free process-wide Rust panic hook for the agent and
  `run-check` commands, preventing panic payloads and backtraces from leaking to
  stderr while preserving executor results and task failure diagnostics.

- Bound complete Rust SMTP/IMAP attempts to five/eight times their validated
  timeout, including setup and cleanup; retain completed session outcomes if
  QUIT/LOGOUT stalls, including accepted delivery and IMAP cleanup/retry results. Cap outstanding blocking mail resolver jobs at 16, retaining capacity
  charges until cancelled callers' underlying jobs exit. Admission consumes the
  caller's deadline. Requires a future Rust-agent release and deployment; none
  is performed.

- Bound Rust IMAP literals to 1 MiB and aggregate responses to 8 MiB/1,024
  lines, accounting for retained unsolicited data between commands. Bound SMTP
  replies to 64 KiB/100 lines. Close over-limit connections before further
  protocol work; normal mail delivery and targeted cleanup remain unchanged.
  Requires a future Rust-agent release and deployment; none is performed.

- Close Rust HTTP redirect bodies before following fresh connections, so
  trickling/oversized bodies cannot delay redirect validation or consume decoding
  resources. Cap notifier response bodies at 64 KiB and bound the complete call
  to twice its configured phase timeout; cancel connection drivers on exit.
  Requires a future Rust-agent deployment; none is performed.

- Bound Rust gzip headers to 128 KiB and enforce decoded byte allowances
  inside inflation and every stacked decoder, before vector growth. Discarded
  bodies have an 8 MiB decoded limit. Normal decoding and safe size-error
  messages are retained; oversized intermediate streams now fail intentionally.
  Requires a future Rust-agent deployment; none is performed.

- Add a separate read-only CI audit of the frozen Python runtime and all
  development groups using pinned pip-audit; export and advisory failures
  fail the job. Run it locally with `python scripts/audit_python.py`.
- Require dnspython >=2.9.0 and refresh its Python lock entry for
  CVE-2026-114605. Re-sync Python environments; Rust-agent DNS is unchanged.

- Update the locked certifi CA bundle to 2026.10.19 for the eMudhra/emSign
  CA compromise
  ([GHSA-6q48-6c7w-9gw2](https://github.com/certifi/python-certifi/security/advisories/GHSA-6q48-6c7w-9gw2)).
  Lock-only change. Re-sync deployed environments and restart long-running
  processes so they load the new bundle.
- Remove `config.settings.macos`; `config.settings.production` is the only
  deployed settings module. Compared with the removed module it redirects
  plain HTTP to HTTPS, sends HSTS, and accepts only the hosts in
  `DJANGO_ALLOWED_HOSTS` instead of any host.
  `config.settings.production` no longer sets `SECURE_PROXY_SSL_HEADER` or
  `USE_X_FORWARDED_HOST`: forwarded headers are trusted in one place,
  `config.wsgi_proxy`, and only from a loopback peer. **Upgrade note:** set
  `DJANGO_SETTINGS_MODULE=config.settings.production`, list the public host
  name and `127.0.0.1` in `DJANGO_ALLOWED_HOSTS`, start Granian with
  `config.wsgi_proxy:application`, and make sure the reverse proxy passes the
  original `Host` header and sets `X-Forwarded-Proto`. Plain-HTTP requests to
  the application port now get a 301 and cannot log in (cookies are
  `Secure`): loopback health probes must send `X-Forwarded-Proto: https` (see
  "Production settings" in `docs/configuration.md`).

- Remove the in-repo legacy deployment: the `deploy/` directory (Ansible
  playbooks, launchd plists that bound Granian to `0.0.0.0` and wrote the
  Telegram token into a world-readable plist, and a Traefik template that
  published NyxBoard without authentication) and the `deploy-staging`,
  `deploy-production`, `deploy-macos`, `remove-macos` and `db-from-production`
  commands, including `commands.py production-db-to-local`. **Upgrade note:**
  deploy through the ops-library `nyxmon_deploy` role.

- Add `add-check --data-file PATH` (or `-` for stdin) to accept check
  configuration without putting passwords in argv or shell history.

- Set production HSTS max-age to 180 days by default, configurable through
  `DJANGO_SECURE_HSTS_SECONDS` for staged HTTPS rollouts. **Upgrade note:** set
  a short max-age before upgrading if HTTPS on the host/subdomains is unproven;
  browsers retain a received policy until its max-age expires.

- Limit failed NyxBoard and admin logins by username/client address and client
  address, with configurable fixed windows and trusted proxy hop handling.
  **Upgrade note:** for the single loopback proxy setup, keep
  `NYXBOARD_LOGIN_PROXY_HOPS=0` with the Granian
  `config.wsgi_proxy` entrypoint, which rewrites `REMOTE_ADDR` for trusted peers.
  In this setup, only deployments running plain `config.wsgi` behind a proxy
  must set their trusted hop count; leaving 0 there shares the
  address budget across visitors.
  Negative limits/hops and nonpositive address limits/windows fail settings load.

- Editing an SMTP, IMAP or JSON-metrics check no longer reuses the stored
  password when the same edit changes where it is sent. A blank password
  field keeps the stored password only while the host, port and TLS mode
  (mail checks) or the URL origin (JSON metrics) are unchanged and certificate
  verification is not switched off; otherwise the form asks for the password
  again. An SMTP check saved without a username drops its stored password.

- Refresh advisory-affected Python dependencies in `uv.lock`, retaining Django
  5.2, and upgrade Vitest to 4.1.11 with a regenerated npm lockfile.
  Python and JavaScript dependency audits pass after the refresh.

- IMAP checks (implicit TLS and STARTTLS) and SMTP checks with implicit TLS
  now verify the server certificate and hostname before sending the mailbox
  password. They previously used Python's default unverified context, so a
  man-in-the-middle could capture the credentials; only SMTP STARTTLS was
  verified. **Upgrade note:** IMAP and implicit-TLS SMTP checks against
  servers with self-signed, expired or mismatched certificates now fail with
  `error_type="tls_error"`. Fix the certificate, or set the new per-check
  `verify` option to `false` (the "TLS Certificate Verification" select in the
  IMAP and SMTP forms). That opt-out also applies to SMTP STARTTLS, and every
  unverified connection logs a warning. `verify` defaults to `true` and must
  be a boolean.
- OpsGate remediation prompts no longer embed monitored-endpoint result data
  verbatim. Only Nyxmon's own check facts are stated as trusted context; result
  data is sanitized (control and Unicode format characters replaced, each string
  cut to 200 characters, containers bounded), fenced between per-prompt random
  `BEGIN`/`END NYXMON-UNTRUSTED-...` markers, and labelled as data the agent must
  never follow. The ticket context carries the same bounded copy marked
  untrusted. Result data from an ordinary check can no longer choose the
  ticket's dedup key (`incident_key`) or suppress the ticket
  (`opsgate_ticket: false`); only the internal collector row may.

### Fixed

- Keep warning digests deliverable when an individual incident start timestamp
  is invalid: show `since unknown` and log the check id without changing cadence
  state or suppressing neighboring warnings.

- Reuse each check's five prefetched samples and computed status throughout the
  dashboard, avoiding queries per card and repeated service status label.

- Preserve concurrent agent lease, status and configuration updates when running
  or toggling checks from the dashboard. Each toggle atomically inverts the
  current state, so concurrent toggles no longer collapse into one.

- Gracefully drain monitor checks on SIGTERM/SIGINT for a configurable five-second
  grace period, then release remaining owned leases without recording failures
  or sending stale-lease alerts. Crash/SIGKILL lease recovery still alerts, and
  a shutdown during that recovery waits for its results and alert.

- Record results that finish during the shutdown grace period even when they
  are still queued behind a slow alert of another check. At the end of the
  grace period the collector stops the checks still running and gives the
  results that already finished up to 15 seconds to be recorded (with their
  alerts) before it releases the remaining leases. Before, those results were
  dropped and their leases released, so a failure could go unrecorded and
  unalerted until the next check.

- Order the five recent health-check samples by descending timestamp and id
  in the model fallback, matching the dashboard when timestamps tie.

- Unrepresentable numeric ping settings now return `configuration_error` before
  DNS resolution or process execution, instead of raising `OverflowError`.

- Validate theme input as a light/dark JSON object, avoid creating sessions for
  the default light theme, and remove expired sessions during periodic cleanup.

- Validate TCP booleans, integer port/retry/certificate-day bounds and finite
  timeout/delay budgets before connecting; stop truncating or coercing values.
- Validate HTTP integer retries/status codes and finite timeout/delay budgets
  before requesting. Numeric strings and booleans are no longer accepted.
- Validate DNS timeout type, finiteness and the 300-second maximum before
  resolution. All three configurations validate on deserialization and on
  direct `validate()` calls; invalid values return `configuration_error`.
  See `docs/configuration.md` for accepted types, bounds and upgrade guidance.

- Require an actual boolean for IMAP `delete_after_check`, preventing strings
  such as `"false"` from enabling mailbox cleanup. The default remains true.
- Validate IMAP port, freshness window, retries and finite timeout/delay ranges
  at configuration admission, returning `configuration_error` before connecting
  for unsupported values instead of raising or attempting unbounded work.
  **Upgrade note:** Stored checks using numeric strings, integer-valued floats
  for port/retries/age, nonboolean cleanup switches, or values above the new
  limits now fail configuration validation. Replace those values with explicit
  booleans and supported numeric types/ranges before restarting the collector.
- SMTP checks reject invalid numeric types, nonfinite or excessive timeout/delay values,
  and malformed header fields as configuration errors before connecting. Valid
  display-name addresses remain supported, with correctly parsed Message-ID domains;
  message-build failures return check results. **Upgrade note:** stored checks with
  timeout or retry delay above 300 seconds now return `configuration_error`; lower
  those values to 300 or less before upgrading.
- SMTP shutdown failures no longer replace DATA acceptance or recipient refusals,
  preventing false failures and duplicate probes after a failed QUIT. Temporary
  delivery and pre-DATA failures retain their retry policy.

- IMAP cleanup now uses UID-scoped EXPUNGE with UIDPLUS and leaves matches
  marked deleted on other servers; it never expunges unrelated deleted mail.
- IMAP SEARCH, FETCH and STORE now use stable mailbox UIDs. Concurrent
  expunges cannot redirect a check to another message; vanished UIDs are missing.

- JSON-metrics rules now fail when their `path` is missing from the response,
  for every operator. Previously the missing value was compared as `None`, so
  `!=` rules (`$.status != "error"`) and `==` rules against `null` passed when
  the endpoint stopped sending the field. The failure records
  `"reason": "path_missing"`. **Upgrade note:** a check that only passed
  because its path was missing (a typo, or a field the endpoint renamed) now
  alerts; fix the path. A failure's `actual` value is cut to 200 characters of
  its JSON form (`"actual_truncated": true`), so `path: "$"` no longer stores
  the whole response document in the result.
- JSON-metrics checks read at most `max_body_bytes` of the response (new
  option, default 1 MiB) and fail with `error_type="body_too_large"` above it.
  The cap counts decompressed bytes. Error responses are not read. HTTP and
  JSON-HTTP checks no longer download the response body at all; they close
  the stream after the status line and headers.
- `add-check` without `--check-id` creates a new check under the next free
  ID. It previously always wrote check 1 and, because the store upserts,
  replaced that check's type, URL and whole `data` (including stored mail
  passwords) with `{}` on every call. An explicit `--check-id` that already
  exists is now refused unless the new `--replace` flag is given. The
  documented `--name` and `--data` flags now exist: `--data` must be a JSON
  object and is validated with the check type's configuration parser before
  anything is written. The DNS examples in the docs gained the required
  `--db` and `--service-id` flags, and `docs/usage.md` lists every flag.
- TCP checks with `tls_mode="starttls"` can now monitor SMTP, IMAP and
  ManageSieve servers. The probe used to send `STARTTLS` before reading the
  server greeting, took the greeting (`220 ...`, `* OK ...`) as the reply and
  then failed the TLS handshake with `tls_error`, so certificate expiry on
  ports 25, 587, 143 and 4190 could not be monitored. The new per-check
  `starttls_protocol` option (`smtp`, `imap`, `sieve` or `generic`) runs the
  protocol's dialogue (SMTP `EHLO` first, IMAP tagged `a1 STARTTLS`, Sieve
  capability lines) with a size-capped line reader, and no longer treats an
  `ok` substring as success for these protocols. `generic` stays the default,
  so existing checks behave as before; it can now read one greeting line first
  (`starttls_read_greeting`). The TCP form gains a "STARTTLS Protocol" select
  that infers the protocol from the port (25/587 SMTP, 143 IMAP, 4190 Sieve)
  and warns when a mail port uses `generic`. New error types:
  `starttls_protocol_error` (oversized dialogue, or, for the mail protocols,
  data sent after the STARTTLS reply) and `starttls_connection_closed` (retried); rejections report
  `starttls_stage`. **Upgrade note:** existing STARTTLS checks on mail ports
  stay `generic` and keep failing until the protocol is set on the check.
- Result cleanup now drains the whole expired backlog each cycle. It used to
  delete a single batch of `--batch-size` rows (default 1,000) per
  `--cleanup-interval` (default one hour), so it topped out at 24,000 rows a
  day and `check_result` grew without bound on any fleet writing more than
  about 17 results a minute. The cleaner now deletes batch after batch, each
  in its own short transaction, yields between batches, and stops after 100
  batches per cycle (the rest continues next cycle, with a warning). It logs
  the total deleted per cycle. `--batch-size` is now the size of one batch,
  not a per-cycle limit, and must be at least 1.
- The result retention cutoff is computed on SQLite's UTC clock. It used
  Python's naive local time while rows are stamped in UTC, so on a host not
  set to UTC retention was off by the UTC offset (on a UTC+2 host, results
  were deleted two hours early). **Upgrade note:** the first cleanup after the
  upgrade may delete a large backlog. The SQLite file does not shrink by
  itself; see "Result Cleanup" in `docs/configuration.md` for a one-off
  `VACUUM`.
- Notification suppression `active_if` rules no longer silence alerts when the
  rule's path is missing from the suppression payload. A missing field used to
  resolve to `null`, so a `!=` rule (or `== null`) matched and suppressed every
  failure as soon as the source stopped sending that field. A rule now matches
  only a present value of the same JSON type as the rule's `value`; a missing
  path or a type mismatch (for example `true <= 24`) suppresses nothing. The
  suppression payload is also read with a 256 KiB cap: a larger body, a
  compressed (`Content-Encoding`) body or more than five redirects suppress
  nothing instead of being buffered in full. Redirect bodies are no longer read,
  and credentials still go only to the original origin.
- DNS checks compare expected and resolved IP addresses by value, so an `AAAA`
  expectation entered in upper case or uncompressed form
  (`2A01:04F8:0000::0001`) matches the answer `2a01:4f8::1` instead of
  failing with `resolution_mismatch` forever. Existing checks are fixed at
  comparison time and need no data migration; the dashboard now stores the
  canonical form for new and edited checks. An expected address of the wrong
  family (IPv4 on an `AAAA` check or IPv6 on an `A` check) is now a form error
  and a `configuration_error`, and `expected_ips` must be a list of strings (a
  bare string used to be split into characters).
- Telegram alerts whose check name, URL or error text contained a backslash
  were rejected by Telegram (HTTP 400 "can't parse entities") and silently
  dropped. `escape_markdown_v2` now escapes `\` before the other reserved
  characters, and any MarkdownV2 body Telegram still cannot parse is resent
  once as plain text (no `parse_mode`) so formatting never costs an alert.
  Check alert fields are capped before escaping (name 200, URL 500, error type
  and status 100, error message 2000 characters, with a `...[truncated N
  chars]` marker) so an endpoint's long error text can no longer push a
  message past Telegram's 4096 character limit.
- The health-check quick enable/disable toggle no longer redirects to an
  arbitrary `Referer`. Only a same-host referrer (and, on HTTPS, an HTTPS
  one) is followed; anything else returns to the dashboard.
- The monitoring CLI now keeps `httpx` and `httpcore` at `WARNING`, preventing
  their INFO request lines from writing Telegram bot tokens embedded in API
  URLs to journald.
- The `notification_suppression` freshness guard fails open on hostile numeric
  values instead of raising or suppressing. An arbitrarily large JSON integer
  made `float()` raise `OverflowError` and aborted result handling for the
  check, while `nan`, `-inf` and negative ages compared as "fresh" and
  permitted suppression from a value carrying no freshness information. An
  unusable `freshness_max_seconds` (overflowing, non-finite, boolean) fails
  open the same way.
- The in-memory store's compare-and-swap on notification state is now covered
  by regression tests for two forked units of work racing on the same
  snapshot, mirroring the SQLite atomic-rollback tests.
- `notification_suppression` now supports a `freshness_path` /
  `freshness_max_seconds` guard and fails open when the suppression source is
  stale. Where the suppression endpoint is the same one a check monitors, a
  frozen payload that captured a unit mid-run previously reported "still
  running" indefinitely and suppressed every later failure — including the
  staleness assertion meant to report the freeze, so the alert silenced exactly
  the condition it existed to detect. Configs without `freshness_path` are
  unchanged.

### Added
- Rust port of the monitoring agent, foundations (`agent-rs/`, plan in
  `agent-rs/PLAN.md`): Cargo workspace with a pinned toolchain, the
  CPython-compatible JSON module, the environment variable readers, the
  domain types and the TLS helpers, tested against fixtures generated from
  the Python code (`just rs-fixtures`; `tests/unit/test_agent_rs_fixtures.py`
  fails on drift). `just test`, `just lint` and `just typecheck` now also run
  the Rust checks, and CI gains a `rust` job. Nothing deploys the Rust agent
  yet; the Python agent is unchanged.
- Rust agent store (`nyxmon-store`, slice S2 of `agent-rs/PLAN.md`): the
  SQLite actor with every claim, result, incident and cleaner operation of
  the Python repository, the agent lock, and the schema contract. The Rust agent runs no DDL;
  it verifies the Django-migrated schema instead. `agent-rs/fixtures/schema/`
  holds the migrated schema the Rust tests run against, and
  `tests/unit/test_agent_rs_schema_contract.py` fails when a migration changes
  it (`just rs-fixtures` regenerates it). Rule from now on: no new DDL in the
  Python agent; schema changes are Django migrations.
- Rust agent runtime core (slice S9 of `agent-rs/PLAN.md`): the
  `nyxmon-agent` binary now runs with the `start-agent` flags plus
  `--check-schema` (read-only schema verification, exit 0/1) and `--shadow`
  (logging notifier with machine-readable lines, refused together with
  `--enable-telegram`): executor registry and batch runner, result handling
  (maintenance suppression, notification decision, persistence, alert and
  acknowledgement), the results cleaner, the claim/execute/sleep collector
  loop and SIGTERM/SIGINT shutdown with the grace period and lease release.
  Nothing deploys the Rust agent yet.
- Rust agent release pipeline (slice S13 of `agent-rs/PLAN.md`):
  `.github/workflows/agent-rs-release.yml` builds `nyxmon-agent` on
  ubuntu-22.04 for a tag `agent-rs-v<version>` (which must equal the crate
  version), checks that it needs no glibc newer than 2.35 and links only
  glibc/libgcc, and publishes a GitHub release with
  `nyxmon-agent-<version>-x86_64-unknown-linux-gnu.tar.gz` and its `.sha256`;
  `workflow_dispatch` builds the same files as a workflow artifact.
  `nyxmon-agent --version` now also prints the git commit. The CI `rust` job
  runs `cargo deny` (licenses, advisories, sources; `just rs-deny`).
- Rust agent site connectivity runtime (slice S11 of `agent-rs/PLAN.md`):
  with `NYXMON_SITE_CONNECTIVITY_MODE=observe` or `enforce` the
  `nyxmon-agent` binary now runs the site connectivity observer like the
  Python agent: TCP and DNS probes every probe interval, the persisted
  `site:connectivity` lifecycle, the ongoing alert and recovery summary
  through the process notifier, the recovery recheck, holds in the result
  handler, and the startup warning about requirements on unobserved paths.
  The mode is logged at startup (`site connectivity observation is
  <mode>`); with the mode off (the default) nothing changes.
- Rust agent collector reliability (slice S10 of `agent-rs/PLAN.md`): the
  `nyxmon-agent` collector now recovers expired processing leases like the
  Python agent (a collector-internal `stale_processing_lease` result per
  check, never a per-check page), extends the lease to the estimated check
  runtime, abandons a batch that misses its deadline and pauses execution
  until it ends, and reports both as the deduplicated collector incidents
  `collector:stale_processing_lease` and `collector:execution_paused` with
  delivery retry, acknowledgement and restart reconciliation.
- Rust agent `run-check` and process tests (slice S12 of
  `agent-rs/PLAN.md`): `nyxmon-agent run-check --db PATH --check-id N
  [--imap-no-delete]` executes one check from a read-only database and
  prints the result as one JSON line, without lock, result row or
  notification. Process tests now cover SIGINT, a result finishing within
  the shutdown grace, prompt idle shutdown, SIGKILL followed by stale-lease
  reclaim with exactly one batch alert, and the cleaner.
- Rust agent offline parity harness (`just rs-parity`, CI job `parity`):
  the Python and the Rust agent run side by side on the same check corpus
  against scripted fake servers, and any difference in results, key order,
  notification state or alerts outside the documented masks fails the job.
- Rust agent shadow-run tools and documentation: `agent-rs/parity/`
  `shadow_prepare.py` (database copy for a shadow run), `shadow_record.py`
  (records the production and the shadow database over time) and
  `shadow_compare.py` (comparison report); new page `docs/agent-rs.md`
  (architecture, schema contract, parity classes and divergences,
  operations, shadow run, rollback), Rust sections in
  `docs/configuration.md` and `docs/concurrency-overview.md`.
- GitHub Actions CI (`.github/workflows/ci.yml`) runs the pre-commit Ruff
  hooks, mypy, pytest and the vitest suite on every push and pull request.
- Ping checks now run. The `ping` check type was selectable in NyxBoard but
  only produced `not_implemented` errors; a new executor resolves the host,
  sends `count` single-echo attempts (default 3, `timeout` 5 s each,
  `interval` 1 s) through the system `ping` binary and passes when any reply
  arrives, reporting RTT statistics, packet loss and per-attempt details.
  The agent itself needs no ICMP privileges; a `ping` binary without them
  yields a `permission_error` result explaining `CAP_NET_RAW`,
  `net.ipv4.ping_group_range` or setuid. NyxBoard gains a dedicated Ping form
  and "Ping Check" entries in the dashboard's add-check menus, and the
  collector's processing-lease estimate accounts for the ping attempt budget.
  See "Ping Checks" in `docs/configuration.md`.
- Opt-in `NYXBOARD_REQUIRE_LOGIN` setting (default off) that requires a
  logged-in Django user for every NyxBoard view. Pages redirect to the new
  `/accounts/login/` page; HTMX requests get `403` with `HX-Redirect` to the
  login page; the theme endpoint gets a JSON `403`. A header logout button is
  shown while the setting is on. The Traefik dual router stays the outer
  access-control layer; see `docs/configuration.md`.
- View tests for every NyxBoard view: POST-only mutations, CSRF enforcement,
  404s for unknown objects, the HTMX card/list partial switch, service and
  health-check create/update/delete, and the trigger and enable/disable side
  effects.
- Site connectivity detection. Nyxmon can observe its own internet connection
  through three independent paths (`dns`, `ipv4`, `ipv6`) and hold the alerts of
  checks that declared they depend on it, so a provider reconnect no longer
  produces one Telegram message per internet-dependent check. Failing samples
  are still stored with their real status and carry `site_connectivity`
  metadata naming why their notification was deferred. The outage itself is
  reported once — an ongoing alert after 15 minutes if it is still down and
  deliverable, and one recovery summary afterwards — while a three-minute
  reconnect produces nothing at all. The feature ships **off**; see
  `docs/site-connectivity.md` for detection, hold semantics, rollout and
  rollback.
- The observer never writes a lifecycle it has not read: restoration is retried
  at the start of every round, and an unrestored round neither probes nor
  writes, so an empty lifecycle can never overwrite the pending summaries, the
  undelivered ongoing intent and the release watermarks. A round applies its own
  probe outcome before evaluating a release, so a round that fails exactly at
  the release boundary returns the path to `down` instead of letting the grace
  expire and dropping the holds.
- An undelivered ongoing outage alert that was retired when the last path
  started recovering no longer silences the incident for good. The retired
  attempt itself is never retried, but a path that flaps back to `down` may earn
  a new attempt once `NYXMON_SITE_INCIDENT_REMINDER_SECONDS` have elapsed since
  the later of the last delivery and the last attempt.
- Recovery summaries are delivered in size-bounded batches — at most five
  records and 3500 characters per message — because Telegram rejects anything
  above 4096 characters and a concatenated backlog could never be delivered.
  A batch is built strictly oldest first from records that are individually due,
  stopping at the first record whose retry window has not elapsed, so a record
  appended one probe tick after a failed send cannot pull that send forward.
  Only the records a batch covered are stamped and, on success, removed; a
  single oversized record is truncated rather than left to block the backlog.
- Sample freshness is evaluated per requirement rather than per path. A
  requirement is usable since the *earliest* release among the members that are
  usable **now**; a member that is still `down` or `recovering` contributes
  nothing. An IPv6-only outage therefore never makes a sample of an `internet`
  check stale, because the group kept working over IPv4 throughout, while a
  staggered release of two downed families holds every sample claimed before the
  first family came back.
- Per-check `data.site_dependency`, accepting `"internet"`, `"none"` and
  `{"requires": [...]}` with path names and any-of groups. `"internet"` is
  shorthand for `{"requires": ["dns", ["ipv4", "ipv6"]]}`, matching Happy
  Eyeballs: a dual-stack host addressed by name keeps working while only one
  address family is broken. Malformed values are warned about once per check and
  treated as unclassified, which is byte for byte the previous behaviour. A
  single-path requirement on an unobserved path warns once at startup, because
  it can never hold.
- Site connectivity configuration: `NYXMON_SITE_CONNECTIVITY_MODE` (default
  `off`; `observe` probes, persists and sends the site messages without holding
  anything, `enforce` holds), `NYXMON_SITE_PROBE_INTERVAL_SECONDS` (`60`),
  `NYXMON_SITE_PROBE_TIMEOUT_SECONDS` (`3`),
  `NYXMON_SITE_PROBE_IPV4_TARGETS`, `NYXMON_SITE_PROBE_IPV6_TARGETS`,
  `NYXMON_SITE_PROBE_DNS_NAMES` (an explicitly empty list marks its path
  unobserved), `NYXMON_SITE_DOWN_AFTER_FAILURES` (`2`),
  `NYXMON_SITE_RECOVERY_GRACE_SECONDS` (`900`), `NYXMON_SITE_MAX_HOLD_SECONDS`
  (`10800`), `NYXMON_SITE_INCIDENT_NOTIFY_AFTER_SECONDS` (`900`) and
  `NYXMON_SITE_INCIDENT_REMINDER_SECONDS` (`21600`). Invalid values warn once
  per distinct value and fall back to the default. Snapshot staleness is derived
  from the probe interval rather than configured.
- Per-check delivery retry via `NYXMON_NOTIFY_DELIVERY_RETRY_SECONDS` (default
  `0`, off; otherwise `60`–`3600`). A notification attempt is now recorded
  durably before the send and acknowledged after it, fenced by a monotonic
  `attempt_seq`, so an alert whose send failed or crashed is repeated on the
  next failing sample instead of being lost until the next reminder six hours
  later. Immediate alerts participate on the same terms: a due retry sends again
  even inside the immediate cooldown, which bounds new alerts rather than the
  redelivery of one that may never have arrived. An OK sample clears the pending
  intent, so a failure that recovered before delivery was possible is not
  reported after the fact, while a maintenance-suppressed sample carries the
  intent through unchanged so a maintenance window cannot cancel an alert nobody
  acknowledged. Delivery is at-least-once: an ambiguous Telegram outcome can
  produce a duplicate, which is the deliberate trade for not losing incidents.
- The dashboard shows a banner while the site connectivity incident is active or
  a recovery summary is still pending, naming the affected paths with their
  state and `down_since`. The banner reports what was observed rather than what
  the worker did with it: it cannot see the mode, so it says dependent alerts
  are held only while the worker runs in `enforce` mode, and it names when the
  payload was last observed — adding that the observer may be stopped once that
  is more than ten minutes old, missing or unusable, which is what an `off`
  mode, a stopped worker or a stale persisted incident looks like from the
  dashboard. A malformed payload renders no banner rather than raising.
- The check detail page reports a hold from the newest stored result, not from
  `held_since`: it says the latest sample was held only when that result's
  `site_connectivity` metadata says `held: true`, and otherwise — an exhausted
  budget, a stale-snapshot bypass, an `observe`-mode judgement, a marker carried
  through a maintenance window — shows "hold budget started …; alerts follow
  normal policy". It no longer promises that the first fresh sample notifies;
  the check notifies according to its own threshold and reminder policy.
  Individual results carrying `site_connectivity` metadata keep their held or
  observed badge.
- Persistent warning/error incidents now send reminder notifications on
  elapsed wall-clock time rather than a sample count:
  `NYXMON_NOTIFY_REPEAT_INTERVAL_SECONDS` (default `21600`, six hours) for
  errors and `NYXMON_NOTIFY_WARNING_REPEAT_INTERVAL_SECONDS` (default `86400`,
  24 hours) for warnings. A five-minute check and an hourly check now remind on
  the same schedule.
- Per-check alerting policy via `data.notification_policy`, supporting
  `consecutive_failures`, `reminder_seconds`, `warning_consecutive_failures`,
  and `warning_reminder_seconds`. Malformed or out-of-range values are warned
  about once per check and field and fall back to the global default, so a bad
  edit can neither raise a threshold silently nor disable alerting.
- Collector-level incidents are now persisted in a `collector_incident` table
  and deduplicated across collector iterations and process restarts. Reclaiming
  a batch of expired processing leases raises exactly one
  `collector:stale_processing_lease` alert with an hourly reminder, and a wedged
  executor raises exactly one `collector:execution_paused` alert, instead of one
  notification per affected check.
- Results that explicitly request an immediate alert through
  `data.notification_immediate` have a per-check cooldown
  (`NYXMON_NOTIFY_IMMEDIATE_COOLDOWN_SECONDS`, default `3600`).
- The collector now reclaims checks abandoned in `processing` after a
  configurable lease (`NYXMON_PROCESSING_LEASE_SECONDS`, default `900`),
  records a `stale_processing_lease` result, and schedules the check again.
  Stale-lease reclaim is drained within a single collector iteration so a
  restart storm is recovered, and reported, in one go.
- Claim and stale-recovery batch size is configurable with
  `NYXMON_CHECK_BATCH_SIZE` (default `5`, range `1`–`100`).
  This replaces the previous hardcoded batch size of `100`; synchronized bursts
  can consequently incur more scheduling latency unless operators raise the
  setting for their workload.
- IMAP checks now support `no_recent_message_severity` so missing fresh messages
  can be warning-only for third-party forwarded loopback checks while other IMAP
  execution failures remain critical.
- Plain HTTP checks can now retry transient HTTP statuses (`502`, `503`, `504` by default), timeouts, connection errors, and request errors via `health_check.data`.
- Plain HTTP checks can disable redirect following and require an exact status
  and `Location` header, enabling continuous canonical-redirect contract checks.
- Notification dampening via `NYXMON_NOTIFY_CONSECUTIVE_FAILURES`, defaulting to 2 consecutive warning/error samples before Telegram or OpsGate side effects.
- Check-level `data.notification_suppression` can suppress Telegram and OpsGate
  side effects during active or recently finished maintenance windows while
  still storing the warning/error result. A suppressed sample breaks the failure
  streak and nothing else: the site connectivity hold marker and any pending
  delivery intent are carried through unchanged, so a maintenance window inside
  an outage neither re-arms the hold budget (which would also drop the check
  from the observer's recovery recheck) nor cancels an unacknowledged send.

### Changed
- Production (macmini) runs the Rust agent `nyxmon-agent` 0.1.0 instead of
  `start-agent` since 2026-10-16 (slice S16 of `agent-rs/PLAN.md`), after a
  shadow run, a controlled test alert and a rollback drill. The Python agent
  stayed in the repository and on the host as the rollback target until the
  fallback was retired on 2026-10-25 (see "Removed"). PLAN.md 4.4
  now states the memory budget as cgroup and anonymous memory: 0.1.0 uses
  about 12 MB cgroup memory (`ps` RSS about 21 MiB, half of it the
  file-backed binary).
- `start-agent` takes an exclusive lock on `<db path>.agent.lock` (created
  with mode 0600 next to the database) before touching the database and holds
  it until it exits. A second agent on the same database, Python or the Rust
  port, logs `another nyxmon agent holds <lock path>; refusing to start` and
  exits 1. The ops-library deployment is unaffected: the file matches its
  existing `db.sqlite3*` rsync excludes and permission normalisation.
  `just push` now excludes `db.sqlite3*` as well (it excluded only
  `db.sqlite3`), so its `rsync --delete` cannot remove a held lock file.
- Notifiers now report whether a message was actually delivered.
  `Notifier.notify_check_failed` returns `bool | None`; the Telegram notifier
  returns `False` only for an attempted request that failed (the OpsGate ticket
  outcome deliberately does not count) and `None` when it never attempted a send
  at all, because it has no portal provider or no credentials, so an
  installation that never configured Telegram accumulates no delivery intent it
  would retry forever. `LoggingNotifier` returns `True`, and `None`
  from a custom notifier or a mock is treated as delivered. Previously every
  exception was caught and logged, so no caller could tell a delivered message
  from a failed one. The collector's incident helper treats a literal `False` as
  a failure, which makes the existing `delivery_pending` retry of collector
  incidents work with the real notifier for the first time.
- `claim_collector_incident_alert` now records the delivery intent inside the
  claim transaction: a granted alert merges `delivery_pending` and
  `delivery_attempt` into the payload, and both keys are repository-owned, so a
  non-granting payload refresh cannot erase a pending intent. A crash between
  claim and send therefore leaves a durable retry obligation, restored after a
  restart, instead of a recently-alerted row that resolves without ever paging.
- A delivered collector incident alert is acknowledged by a single repository
  operation, `acknowledge_collector_incident_delivery`, which compares the
  stored attempt and clears only `delivery_pending` and `delivery_attempt` in
  one critical section. Fencing on the `alert_count` the claim granted means a
  claim committed in between keeps its own, newer intent, and incident details
  written between the claim and the send are never rolled back. Comparing in the
  collector and then replacing the payload in a second call let such a claim
  lose both its intent and its payload.
- A result carrying `data["opsgate_ticket"] = False` skips OpsGate ticket
  creation regardless of severity and regardless of
  `OPSGATE_SUBMIT_INCLUDE_WARNINGS`. The site connectivity recovery summary uses
  it: a message about an event that is already over must not open a remediation
  ticket. The ongoing outage alert still does, under the key
  `nyxmon-collector-site:connectivity`.
- Reclaimed processing leases no longer produce a per-check notification. The
  result is still stored so a check's history explains its gap, but it is marked
  collector-internal: it never alerts on its own, not even under a per-check
  `consecutive_failures: 1` policy, and it neither advances nor resets that
  check's own incident. The batch is reported once at collector level. This
  removes the failure mode where one wedged batch produced one Telegram message
  per reclaimed check.
- OpsGate tickets for collector incidents now use the task reference
  `nyxmon-collector-<incident_key>` instead of `nyxmon-check-0`, so a wedged
  executor and a stale-lease sweep no longer collide on one ticket while each
  still deduplicates across reminders and restarts.
- `NYXMON_NOTIFY_IMMEDIATE_COOLDOWN_SECONDS` now applies only to results that
  explicitly set `data.notification_immediate`. No production code path sets
  that flag any more.

### Deprecated
- `NYXMON_NOTIFY_REPEAT_FAILURES` is ignored. A sample count cannot be
  translated into a duration - twelve samples meant about one hour for a
  five-minute check and about twelve hours for an hourly one, which is the
  interval dependence the elapsed-time model removes - so no automatic
  conversion is attempted. If the variable is still set, the worker logs one
  warning per distinct value naming `NYXMON_NOTIFY_REPEAT_INTERVAL_SECONDS` and
  `NYXMON_NOTIFY_WARNING_REPEAT_INTERVAL_SECONDS`, then continues with the
  defaults. Remove it from deployment configuration.

### Removed
- Retire the Python agent fallback (2026-10-25, after the clean 7-day soak
  of the Rust agent): production runs only `nyxmon-agent`, the deployment no
  longer offers a switch back to `start-agent`, and rollback is a previous
  Rust release pin or git history. Removed with it is the transition-only
  tooling: the offline parity harness (`agent-rs/parity/run_parity.py`,
  `fakes.py`, `just rs-parity`, CI job `parity`), the shadow-run tools
  (`shadow_prepare.py`, `shadow_record.py`, `shadow_compare.py`), the fixture
  drift test (`tests/unit/test_agent_rs_fixtures.py`) and its Python-oracle
  generators (`agent-rs/fixtures/generate.py`, `gen_*.py`), and the tests of
  the harness and the shadow tools. The fixture JSON files stay as Rust-owned
  test data; `just rs-fixtures` now regenerates only the schema contract
  (`agent-rs/fixtures/schema/`), which `test_agent_rs_schema_contract.py`
  still checks against the Django migrations. `nyxmon-agent --shadow` and
  `run-check` are unchanged (a notifier-only switch and a one-check runner
  of the released binary). The Python agent (`start-agent` in `src/nyxmon`) stays in
  the repository but is no longer deployed; removing it together with its
  `_ensure_schema` DDL is a separate follow-up.

### Fixed
- Upgrade note: apply Django migration `0013_site_connectivity_state` (normally
  run automatically by the deployment role) before starting the updated worker.
  It adds `held_since`, `attempt_seq` and `attempt_at` to
  `check_notification_state`. The worker performs the same upgrade idempotently
  on start, so either order is safe. Unlike `0012` there is no backfill: all
  three columns are meaningful at their zero default — not held, no attempts
  recorded, no delivery pending — which is exactly the state of every check
  before the feature existed. The columns stay inert until
  `NYXMON_SITE_CONNECTIVITY_MODE` or `NYXMON_NOTIFY_DELIVERY_RETRY_SECONDS` is
  set, so the rollout itself changes no alerting behaviour and produces no alert
  storm.
- Upgrade note: apply Django migration `0012_notification_reminder_timestamps`
  (normally run automatically by the deployment role) before starting the
  updated worker. It adds `last_notified_at` and `first_failure_at` to
  `check_notification_state` and creates the `collector_incident` table. The
  worker performs the same upgrade idempotently on start, so either order is
  safe. Existing failure streaks are adopted rather than re-paged: a check that
  was already failing and had already alerted gets `last_notified_at` stamped
  with the upgrade time, so its next reminder is one full window away, while a
  streak that had never reached the threshold keeps its normal first alert.
  Healthy checks are untouched, so the rollout produces no alert storm.
- Operators should either keep the SQLite database in a state directory of its
  own (for example `/var/lib/nyxmon/db.sqlite3`), outside any tree a deployment
  synchronises, or exclude the database *and every sidecar* from the sync while
  preventing it from rewriting the containing directory's ownership. A database inside the deployed source tree can lose a live
  `-journal`/`-wal`/`-shm` sidecar to a delete-enabled sync, and a sync that
  rewrites the containing directory's ownership makes SQLite fail with
  `attempt to write a readonly database` for the duration of the window even
  though the database file itself stays writable.
- Upgrade note: apply Django migration `0011_checknotificationstate` (normally
  run automatically by the deployment role) before starting the updated worker.
- Unexpected executor exceptions now become error results instead of leaving
  claimed checks permanently stuck in `processing`; detailed exception text is
  logged but no longer copied into stored results.
- Notification reminder state is now persisted in a dedicated internal table,
  preventing check edits, stale workers, or result-history cleanup from turning
  persistent failures into duplicate alerts.
- Untimestamped legacy processing claims now receive a full lease before
  recovery, and one failed stale-result write no longer blocks recovery of other
  checks in the same collector iteration.
- Abandoned-batch alerts no longer borrow an unrelated live check row. They are
  sent as a collector-scoped incident that remains visible when affected checks
  are disabled, is independent of per-check cooldown and maintenance
  suppression, and retries a failed send after one minute instead of waiting out
  the full reminder window.
- In-memory and SQLite result persistence now both refuse to resurrect checks
  deleted while an execution or lease recovery was in flight, preserve
  concurrent check edits, and suppress notifications for dropped results.
- Superseded late results remain in history but no longer change notification
  state or emit alerts, and bounded five-check batches keep worst-case serial
  notification time inside a result-handling allowance that scales with the
  configured batch size.
- Invalid reliability environment values now warn once per distinct value
  instead of flooding the worker log on every collector iteration or result.
- The effective processing lease now accounts for enabled checks' configured
  timeout/retry budgets, caps derived estimates at one hour, and prevents late
  results from overwriting a newer active claim.
- Runtime estimation rejects non-finite numeric values, and lease recovery uses
  repository views with independent event sets so a wedged batch cannot disable
  or cross-drain recovery work.
- Successful Telegram deliveries are now recorded in the worker log, making
  notification transport verification observable.
- Telegram HTTP failure logging now redacts the bot token while preserving the
  response status and bounded API error detail.
- IMAP checks now retry empty recent-message searches according to `retries` and `retry_delay` before returning `no_recent_message`.

## agent-rs-v0.1.1 — 2026-10-21

- Publish the Rust-only security patch with rustls-webpki 0.103.16 and
  webpki-roots 1.0.10, preserving maintained cutover documentation and the fixed
  Python certifi lock. No application, protocol or database changes are included.
- Hosted bootstrap uses signed CA-only package updates, verified Rustup 1.29.2
  and uv 0.13.4. Exact-source CI (including cargo-deny/parity) and the tag release
  build passed; the Linux binary embeds `c578530b64561c43ea56eb4377a9a03dd2131ddc`.
- Published archive SHA256: `288dbf02893b16d2993450eb9bfd610c7edbb31ecb2026a4e80eeb6af1892a2f`.
  Publication does not establish controller selection or live incident-chain rejection.

## [0.1.7] - 2025-10-05

### Fixed
- **Package Build Issue (Again)**: The 0.1.6 wheel published to PyPI was built before the pyproject.toml fix was applied
  - Rebuilt wheel with correct configuration now properly includes all source code
  - Wheel size: 96KB (vs 3.8KB broken version)
  - Both `nyxmon` and `nyxboard` packages are now correctly included

### Changed
- **Build Process**: Must build wheel and sdist separately to avoid hatchling sdist-to-wheel build issues
  - Use `uv build --wheel && uv build --sdist` instead of just `uv build`
  - This ensures the wheel is built directly from source, not from the sdist

## [0.1.6] - 2025-10-05 [YANKED - Broken Build]

### Fixed
- **Critical Package Build Issue**: Fixed hatchling wheel build configuration to properly include both `nyxmon` and `nyxboard` packages
  - The 0.1.5 wheel was missing all Python source files, causing `ModuleNotFoundError: No module named 'nyxboard'`
  - Updated `pyproject.toml` to use `only-include` and `sources` directives for proper package discovery
  - Verified wheel contents include all necessary modules and templates

### Changed
- Build configuration: Added explicit `only-include` and `sources` settings in `[tool.hatch.build.targets.wheel]`

## [0.1.5] - 2025-10-05

### Added
- **DNS Health Check Support via Web Dashboard**
  - Type-specific forms for creating DNS, HTTP, and JSON-HTTP checks
  - Native HTML5 dropdown for check type selection (replaces manual URL editing)
  - DNS configuration fields: expected IPs, DNS server, source IP, query type, timeout
  - Form validation for DNS-specific fields with comprehensive error messages
  - Dedicated form templates with organized sections for better UX
  - Database schema support for check-type-specific configuration via JSONField

### Changed
- HealthCheck model: `url` field changed from URLField to CharField(512) to support bare domains
- HealthCheck model: Added `data` JSONField for storing type-specific configuration
- Repository implementations updated to handle DNS configuration serialization
- Form architecture: Introduced HttpHealthCheckForm, DnsHealthCheckForm, and GenericHealthCheckForm
- Template rendering: Only wrap HTTP URLs in anchor tags, render bare domains as plain text
- UI: Replaced single "Add Check" buttons with dropdown menus showing all check types

### Removed
- Bootstrap CSS/JS dependency (replaced with lightweight native CSS dropdowns)

### Fixed
- Confusing UX requiring manual URL editing to select check types
- Broken relative links for DNS checks with bare domain names
- Missing JSON-HTTP option in check type selectors

### Documentation
- Added "Creating Checks via the Dashboard" section to usage guide
- Added form-to-JSON mapping documentation for DNS checks
- Cross-referenced web UI workflow in dns-check-examples.md

### Testing
- Added 114 comprehensive form tests covering validation, tampering prevention, and data preservation
- Added repository tests for DNS configuration handling

## [0.1.4] - Previous release

_(Earlier versions not documented in changelog)_
