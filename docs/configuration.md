# Configuration

## Runtime Settings

The production Rust agent (`nyxmon-agent`) and the local Python agent
(`uv run start-agent`) accept the following flags:

- `--db`: Path to the SQLite database file (required)
- `--interval`: Polling interval in seconds (default: 5)
- `--cleanup-interval`: Seconds between result-cleanup runs (default: 3600)
- `--retention-period`: Seconds to keep historical results (default: 86400)
- `--batch-size`: Rows deleted per cleanup batch (default: 1000)
- `--disable-cleaner`: Skip starting the results cleaner
- `--log-level`: Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`)
- `--enable-telegram`: Turn on Telegram notifications (requires credentials below)

The local Python agent accepts 1 through 9223372036854775807 whole seconds
for all three time options. To turn off pruning, pass `--disable-cleaner`.
The same bounds apply with pruning disabled.

### Result Cleanup

The following contract applies to the Rust agent. Its batch ceiling and
session-backlog draining intentionally differ from the retired Python agent.

Every `--cleanup-interval` seconds the cleaner deletes results older than
`--retention-period`. It works in batches of `--batch-size` rows, each in its
own short transaction, and keeps going until both tables return a short batch, so the
whole expired backlog is removed in one cycle. It yields between batches so the
collector can keep writing. One cycle runs at most 100 batches (100,000 rows
with the default batch size); a larger backlog continues on the next cycle and
the cleaner logs a warning. Each batch also removes up to `--batch-size` expired
Django sessions from the shared SQLite database when its `django_session` table
exists. A full session batch keeps the cycle running even when no results expire.
When either table had deletions, the cleaner logs the separate result and session
totals. The batch-limit warning includes both totals as well.
If a batch fails, the cycle logs the store error and the completed batch, result
and session counts. Earlier batches stay committed and the cleaner retries at
the next scheduled cycle.
`--batch-size` and direct Rust cleaner/store calls accept only 1..=1000 rows.
Both backlogs share the 100-batch cycle budget; any remainder continues next cycle. With `--disable-cleaner`, schedule Django's `clearsessions` separately.

The retention cutoff is computed on SQLite's UTC clock, the same clock that
stamps the results, so retention is exact whatever the host's time zone.

The retained Python SQLite repository selects and deletes each expired result
batch in one SQL statement. Concurrent cleanup and inserts can reuse a result
ID safely because the deletion checks the row's age in the same statement.
The cleaner counts result deletions only. Session cleanup runs separately.

Deleting rows does not shrink the SQLite file; SQLite reuses the freed pages
for new results. After the first cleanup of a large backlog you can reclaim
the space once with the agent stopped (back up the file first):

```bash
sqlite3 /path/to/database.sqlite 'VACUUM;'
```

### Environment Variables

Telegram notifications read:

- `TELEGRAM_BOT_TOKEN`: Bot token from BotFather
- `TELEGRAM_CHAT_ID`: Chat ID for notifications
- `NYXMON_NOTIFY_CONSECUTIVE_FAILURES`: Consecutive warning/error samples
  required before the *first* Telegram notification or OpsGate ticket of an
  incident (default `2`, range `1`–`100`). Setting `1` restores immediate
  first-failure alerting for every check; prefer the per-check override below
  when only a few checks need it.
- `NYXMON_NOTIFY_REPEAT_INTERVAL_SECONDS`: Wall-clock seconds that must elapse
  between reminders while an **error** incident stays open (default `21600`,
  six hours; range `60`–`2592000`).
- `NYXMON_NOTIFY_WARNING_REPEAT_INTERVAL_SECONDS`: The same, for **warning**
  incidents (default `86400`, 24 hours; range `60`–`2592000`). Warnings are
  never silenced; they simply remind daily, because standing warnings are
  usually acknowledged conditions waiting on an operator or a third party.
- `NYXMON_NOTIFY_WARNING_DELIVERY`: `individual` (default) alerts per warning
  as described above. `digest` sends no Telegram message for a warning and
  retries none; `manage.py send_warning_digest` reports all open warnings in
  one silent message instead, and sends nothing when none are open. Run it from
  a timer. A missing or zero incident start is shown as `since unknown`. Invalid
  start timestamps (outside positive UTC epochs through `9999-12-31`, or not
  convertible by the runtime) also show `since unknown` and log a warning with
  the check id for repair. The remaining warnings still send; the command never
  changes notification cadence state. Errors still alert per their own
  first-alert threshold (`NYXMON_NOTIFY_CONSECUTIVE_FAILURES` or the check's
  override). A warning that reaches the digest branch does not count towards
  it and ends an open error incident as an OK does: the next errors count from
  one and alert at that threshold, not at the reminder (agent releases after
  0.1.9; before, only an OK did). A warning held by site connectivity is
  counted before that branch, as in `individual` mode. An unknown value logs
  one warning and means `individual`, so a typo cannot silence an alert. A
  warning-only problem can stay unseen until the next digest, so give anything
  urgent a `critical` severity. The Rust agent reads this setting from release 0.1.2.
- `NYXMON_NOTIFY_REPEAT_FAILURES`: **Deprecated and ignored.** Reminder cadence
  is now elapsed time rather than a sample count. A sample count cannot be
  translated into a duration, because twelve samples mean about one hour for a
  five-minute check and about twelve hours for an hourly one — exactly the
  interval dependence this setting was removed for. If the variable is still
  set, the worker logs one warning per distinct value naming the replacement
  and then ignores it. Replace it with `NYXMON_NOTIFY_REPEAT_INTERVAL_SECONDS`.
- `NYXMON_NOTIFY_IMMEDIATE_COOLDOWN_SECONDS`: Per-check cooldown for results
  that explicitly ask for an immediate alert through
  `data.notification_immediate` (default `3600`). The collector no longer sets
  that flag when it reclaims an expired lease, so a stock installation does not
  use this path.
- `NYXMON_SHUTDOWN_GRACE_SECONDS`: Time to allow in-flight checks and result
  handling to finish after SIGTERM/SIGINT (default `5`, range `0`–`30` seconds;
  fractional values allowed). The next 15 seconds cover recording results that
  finished within the grace period and joining cancelled check tasks.
  Invalid/non-finite values warn and use `5`.
  See the graceful shutdown runbook below.
- `NYXMON_PROCESSING_LEASE_SECONDS`: Maximum time a claimed check may remain in
  `processing` before it is reclaimed, recorded as a `stale_processing_lease`
  result, and scheduled again (default `900`, minimum `30`). Invalid values
  fall back to the default and emit a warning in the worker log. Legacy claims
  without a timestamp, and claims dated more than a lease ahead because the
  clock stepped back, receive a fresh full lease when stamped. Reclaim and
  timestamp repair share the positive batch-size cap in each Rust transaction;
  expired claims take priority and remaining capacity repairs legacy rows in ID
  order. Repair-only sweeps resume on subsequent collector iterations, allowing
  other database writers to progress between batches.
  Nyxmon automatically raises the effective lease to its conservative estimate
  of the largest enabled check's timeout/retry budget and logs when it does so.
  This is a batch-wide safety bound: one unusually slow enabled check increases
  recovery latency for every check. A check may set `data.max_runtime_seconds`
  when its valid runtime cannot be derived from the standard timeout, retry, and
  retry-delay fields. Derived estimates are capped at `3600` seconds; set the
  global lease explicitly if a deliberately longer recovery window is required.
- `NYXMON_CHECK_BATCH_SIZE`: Requested maximum checks per collector iteration
  (default `5`, parsed in `1`–`100`); Rust execution admission is further capped
  at five, while stale recovery uses the configured value. The collector sleeps
  `--interval` seconds (default `5`) after every batch, so by default fast
  checks drain about one due check per second. Slow checks and serial
  notification I/O reduce that throughput.
  A batch additionally receives one minute per claimed check for serial result
  persistence and notification handling. Claims are
  processed in bounded batches of at most five, so the result-handling
  allowance is at most five minutes. With the
  default lease and batch size, a wedged batch therefore stops blocking lease
  recovery within twenty minutes. New executions
  stay paused while that single abandoned thread remains alive, and the pause is
  reported as one collector incident with hourly reminders. A failed reminder
  attempt is retried after one minute. On restart, the Rust collector retries
  closing any previous execution-paused incident on each iteration until SQLite
  confirms the close. It waits for that confirmation before reporting a new
  execution-paused incident. Stale-lease reclaim uses the same batch
  size but is drained in up to 20 rounds per iteration, so a restart that
  strands dozens of claims is recovered — and reported — in one go.
- `NYXMON_NOTIFY_DELIVERY_RETRY_SECONDS`: Retry a per-check alert whose send
  failed or whose outcome was ambiguous (default `0`, meaning off; otherwise
  `60`–`3600`). With `0` a failed send behaves exactly as before and is lost
  until the next reminder. When set, a notification attempt is recorded
  durably before the send and repeated on the next failing sample once the
  interval has elapsed, irrespective of the reminder window; an OK sample
  clears it. Immediate alerts (`data.notification_immediate`) participate on the
  same terms: a due retry sends again even inside the immediate cooldown, which
  bounds new alerts rather than the redelivery of one that may never have
  arrived. A notifier that never attempted a send — no Telegram credentials, no
  portal provider — reports "cannot tell" rather than a failure, so an
  installation without Telegram accumulates no intent to retry.
  Acknowledgements are written after every successful send
  regardless of this knob, so enabling it later cannot resend an alert that was
  already delivered. See {doc}`site-connectivity` for the full semantics.

Environment values that cannot be parsed, or that fall outside the documented
range, are ignored in favour of the default and warned about once per distinct
value, so a typo cannot flood the worker log. Two values are clamped to their
range instead: `NYXMON_PROCESSING_LEASE_SECONDS` below `30` (with a warning)
and `NYXMON_CHECK_BATCH_SIZE` outside `1`–`100` (silently).

#### Site Connectivity Observer

Nyxmon can observe its own internet connection and hold the alerts of checks
that declared they depend on it. The feature is **off** by default; nothing
changes until `NYXMON_SITE_CONNECTIVITY_MODE` is set. {doc}`site-connectivity`
documents the detection, the hold rule, the messages, and the rollout steps.

| Variable | Default | Range / notes |
| --- | --- | --- |
| `NYXMON_SITE_CONNECTIVITY_MODE` | `off` | `off`, `observe`, `enforce`. `observe` probes, persists and sends the site messages but holds nothing. |
| `NYXMON_SITE_PROBE_INTERVAL_SECONDS` | `60` | `15`–`600`. One probe round per interval, per process. |
| `NYXMON_SITE_PROBE_TIMEOUT_SECONDS` | `3` | `1`–`10`, per target. The whole round is additionally bounded at timeout plus two seconds. |
| `NYXMON_SITE_PROBE_IPV4_TARGETS` | `1.1.1.1:443,8.8.8.8:443,9.9.9.9:443` | Comma-separated `ip:port` IPv4 literals. An explicitly empty value marks the path `unobserved`. |
| `NYXMON_SITE_PROBE_IPV6_TARGETS` | `[2606:4700:4700::1111]:443,[2001:4860:4860::8888]:443,[2620:fe::fe]:443` | Comma-separated `[ip]:port` IPv6 literals; empty means `unobserved`, which is how an IPv4-only site is configured. |
| `NYXMON_SITE_PROBE_DNS_NAMES` | `cloudflare.com,google.com,quad9.net` | Comma-separated host names resolved through the system resolver; empty means `unobserved`. |
| `NYXMON_SITE_DOWN_AFTER_FAILURES` | `2` | `1`–`10` consecutive failed rounds before a path is confirmed `down`. Holding starts only at `down`. |
| `NYXMON_SITE_RECOVERY_GRACE_SECONDS` | `900` | `60`–`3600`. How long a recovered path stays `recovering` before it releases. |
| `NYXMON_SITE_MAX_HOLD_SECONDS` | `10800` | `600`–`86400`. Hard bound per check and hold; afterwards the check follows ordinary policy again. |
| `NYXMON_SITE_INCIDENT_NOTIFY_AFTER_SECONDS` | `900` | `60`–`86400`. Age at which an ongoing outage alerts, and the threshold above which a closed outage gets a summary. |
| `NYXMON_SITE_INCIDENT_REMINDER_SECONDS` | `21600` | `60`–`2592000`. Reminder cadence of a *delivered* ongoing alert. It is also the cadence at which an outage that flapped back to `down` may attempt a new ongoing alert after an earlier, undelivered one was retired on recovery, measured from the later of the last delivery and the last attempt. |

A round fails for a path only when every one of its targets failed, so a single
dead server can never take a path down. Address literals are used on purpose for
`ipv4` and `ipv6`, so those paths do not depend on DNS.

Snapshot staleness is derived, not configured: a snapshot older than three probe
intervals is not trusted, nothing is held, and a frozen observer therefore stops
holding within about three minutes. The retry cadence of an undelivered site
message is fixed at 60 seconds.

Invalid values follow the same fail-safe rule as the reliability knobs: they are
warned about once per distinct value and replaced by the default. An empty
target list is a valid configuration, not an invalid value.

#### Suppression Freshness Guard

`notification_suppression` fetches a payload from another endpoint to decide
whether a failure is expected. When that endpoint is **the same one the check
itself monitors**, a frozen payload becomes self-silencing: if the freeze
captured a unit mid-run, the suppression source reports "still running" forever
and suppresses every later failure — including the staleness assertion that
exists to report the freeze.

Guard against it by pointing `freshness_path` at the payload's own age field:

```json
{
  "notification_suppression": {
    "url": "https://metrics.example/endpoint",
    "active_if": [
      {"path": "$.units.backup.service.active_state", "op": "==", "value": "activating"}
    ],
    "freshness_path": "$.meta.age_seconds",
    "freshness_max_seconds": 600
  }
}
```

| Key | Effect |
| --- | --- |
| `timeout` | Fetch timeout in seconds. Invalid, nonfinite, nonpositive, or overflowing values use the default of 3 seconds. Finite positive values are capped at 30 seconds. |
| `freshness_path` | JSON path to the payload's own age, in seconds. Omit to disable the guard (existing configs are unchanged). |
| `freshness_max_seconds` | Suppress nothing once the reported age exceeds this. |

The guard **fails open**: a missing field, a non-numeric value, an absent or
non-positive `freshness_max_seconds`, or an age past the limit all mean
*suppress nothing*. A stale source can therefore never silence an alert, which
is the safe direction — an unnecessary page beats a permanently hidden outage.

`active_if` rules fail open the same way: a rule matches only when its `path`
exists in the payload and holds a value of the same JSON type as the rule's
`value`. A missing path never matches, whatever the operator (so `!=` and
`== null` cannot silence an alert when the source drops or renames a field),
and neither does a type mismatch such as `true <= 24`. A suppression payload
larger than 256 KiB, a compressed response, more than five redirects, or a
payload that fails to load or parse suppresses nothing.

Suppression paths use zero-based array indexes written with ASCII digits.
Leading zeros are accepted, and selectors longer than 4,300 digits, out-of-range
indexes, and other invalid array selectors count as missing paths. A missing
freshness path leaves the alert active. A missing status or rule path allows
the remaining suppression conditions to be evaluated.
`active_for_seconds` uses one wall-clock reading after the maintenance fetch
finishes; a grace window that expires during the request no longer suppresses
the failure. The exact expiry second remains included in the window.

Rust `notification_suppressed` evidence keeps `source_url` as the HTTP(S)
origin only (scheme, host and optional port); credentials, path, query and fragment
are discarded. Invalid or opaque sources use `<invalid-url>`. Matching still
uses the complete in-memory payload and configured transport/authentication.
Stored reason, status and matched-rule fields are scalar diagnostics: strings
are retained only up to 128 UTF-8 bytes without control characters; larger or
control-bearing strings become `<string>`, objects `<object>`, arrays `<array>`,
and nonfinite or larger-than-256-bit numbers `<number>`. Short scalar values,
rule path/operator and ordinary expiry numbers remain available for provenance.
This applies to new Rust results; existing history is not rewritten. Avoid putting
secrets in configured reasons, rule paths or short scalar status/value fields.

#### Maintenance Windows

A maintenance window holds the alerts of whole services for a bounded time,
for example while a deploy restarts them. It needs no agent change: it writes
an ordinary `notification_suppression` block into each check of the chosen
services and points it at the dashboard's stateless endpoint
`/maintenance/until/<epoch>/`, which answers `{"last_status": "running"}`
before that epoch second and `"finished"` from it on.

```bash
python manage.py maintenance start --service homepage --minutes 30 --reason "deploy homepage"
python manage.py maintenance start --all --minutes 20 --reason "host reboot"
python manage.py maintenance list
python manage.py maintenance end --id <window-id>      # the id start printed
python manage.py maintenance end --service homepage    # every window on it
```

- `start` prints `window=<id> until=<epoch>` on its first line. Durations are
  1 minute to 24 hours; the reason (at most 80 printable characters) is shown
  in the suppressed results' evidence. Service names match
  case-insensitively; an unknown name fails before anything is written unless
  `--ignore-missing` is given.
- While the window runs, failing results are stored with
  `notification_suppressed` evidence, send no Telegram message or OpsGate
  ticket, and do not count toward the consecutive-failure threshold. After the
  window the next failing results count again, so a service that is still
  broken alerts as usual instead of being swallowed.
- A check that already has its own `notification_suppression` (a backup grace
  window, for example) keeps it and is listed as `not covered`.
- Windows overlap: the marker keeps every open window of a check
  (`maintenance_window.windows`), and the block's URL follows the one that
  ends last. `end --id` ends only that window, so the others keep holding the
  check whichever finishes first; `end` without an id ends every window on
  the named services. With `--grace-seconds` a window is shortened instead
  of removed. Expired windows are removed by the next `start` or `end`.
  `start` writes the block with the current `NYXBOARD_MAINTENANCE_BASE_URL`
  (also when it joins another window); `end` and the cleanup keep the base
  the block was last written with.
- Service names are not unique in Nyxmon: a name selects every service with
  it, and `--all` every service.
- Everything fails open: an expired block, an unreachable endpoint, or a
  window cut short suppresses nothing. Writes compare the stored check data
  first, so a concurrent dashboard edit or provisioning upsert is never
  overwritten; such a check is retried and otherwise reported as skipped.
- Saving a check in the dashboard keeps its windows. A check running while
  `start` or `end` rewrites its data ran with a superseded definition: the
  agent drops that sample and runs the check again right away. The warning
  digest (`send_warning_digest`) is not held: it may still list a warning
  stored before the window began.
- A provisioning tool that rewrites check data replaces the block. Tools that
  should keep it carry over a `notification_suppression` whose
  `maintenance_window.until` lies in the future when their own definition has
  no suppression.
- `NYXBOARD_MAINTENANCE_BASE_URL` (default `http://127.0.0.1:$APP_PORT`) is the
  base the agent fetches. The production settings exempt the endpoint path
  from the HTTPS redirect, because the agent fetches it over plain loopback
  HTTP without proxy headers.

#### Per-Check Notification Policy

A single check can override the global thresholds through a
`notification_policy` object in its `data` JSON, alongside
`notification_suppression`. Every key is optional:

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

| Key | Applies to | Range | Falls back to |
| --- | --- | --- | --- |
| `consecutive_failures` | error and warning results | `1`–`100` | `NYXMON_NOTIFY_CONSECUTIVE_FAILURES` |
| `reminder_seconds` | error and warning results | `60`–`2592000` | `NYXMON_NOTIFY_REPEAT_INTERVAL_SECONDS` (errors) / `NYXMON_NOTIFY_WARNING_REPEAT_INTERVAL_SECONDS` (warnings) |
| `warning_consecutive_failures` | warning results only | `1`–`100` | `consecutive_failures`, then the global default |
| `warning_reminder_seconds` | warning results only | `60`–`2592000` | `reminder_seconds`, then the global warning default |

Resolution is per result severity. A warning result prefers the `warning_*`
key, then the unprefixed key, then the global default; an error result uses the
unprefixed key, then the global default.

Validation is fail-safe and follows the `notification_suppression` precedent:

- A non-object `notification_policy`, a non-integer value, a boolean, `null`,
  or a value outside the documented range is ignored and the global default is
  used instead. Nothing raises into the check path.
- Each rejected field is warned about once per retained `(check_id, field)`.
  Rust retains at most 1024 keys in the shared warning FIFO across notification
  policy, site dependency, unobserved-path and runtime-estimate warnings. New
  keys evict the oldest first-seen key; repeats do not refresh FIFO order.
  A rejected field can warn again after eviction. New warnings are never
  globally silenced by a full cache. With more than 1024 distinct warning keys
  recurring every cycle, keys are evicted before they repeat and each
  evaluation warns again (memory stays bounded; log volume follows the number
  of malformed fields per cycle). Environment-variable warnings use separate
  bookkeeping.
- Rust policy warnings include the policy key, check ID, fixed rejection reason
  and type name only. Rejected values and nested contents are never formatted or
  logged, so diagnostic work and output do not grow with configuration size.
- A missing key is not an error; it simply inherits the global default.
- Unknown keys inside `notification_policy` are ignored, and the object as a
  whole is ignored by the check executors, so it is safe to add to any check
  type.

Per-check policy is normally rendered by the playbook that upserts the check,
not edited by hand — the dashboard has no form field for it, and a deployment
that rewrites the whole `data` blob would drop an out-of-band edit.

#### Per-Check Site Dependency

A check declares which connectivity paths it needs through a `site_dependency`
entry in its `data` JSON, alongside `notification_policy`. It is what makes the
check eligible for having its alerts held during a site outage; without it,
nothing about the check changes.

```json
{"site_dependency": "internet"}
{"site_dependency": {"requires": ["dns", ["ipv4", "ipv6"]]}}
{"site_dependency": {"requires": ["ipv6"]}}
{"site_dependency": "none"}
```

| Form | Meaning |
| --- | --- |
| absent or `"none"` | Unclassified. Never held, never rescheduled by the recovery recheck. |
| `"internet"` | Shorthand for `{"requires": ["dns", ["ipv4", "ipv6"]]}`. The right choice for HTTP/TCP/SMTP/IMAP against a dual-stack host addressed by name, because Happy Eyeballs keeps such a check working while only one address family is broken. |
| `{"requires": [...]}` | A list of requirements. Each entry is a path name (`dns`, `ipv4`, `ipv6`) or a list of alternatives forming an any-of group. The check is affected when **any** requirement is unmet. |

A single-path requirement is unmet when that path is `down` or `recovering`. An
any-of group ignores `unobserved` members and is met as soon as one observed
member is `up` *or* `failing`, so an unconfirmed failure never holds. A group
whose members are all unobserved is met, which makes `["ipv4", "ipv6"]` behave
exactly like `ipv4` on an IPv4-only site.

Validation is fail-safe, like `notification_policy`: an unknown shorthand, a
non-object value, an empty or non-list `requires`, or an entry naming something
other than a known path is treated as unclassified, even if warning delivery
fails. The Python agent deduplicates warnings for the 1,024 most recently seen
malformed check IDs. A single-path requirement on an *unobserved* path is
always met and can never hold; the observer logs one warning per such check at
startup so the misclassification is visible.

As with `notification_policy`, put the key in the playbook that upserts the
check. A deployment rewrites the whole `data` blob and would drop an edit made
directly in the database.

#### Notification State Storage

Failure streak, incident start time, last-notification time, and the
immediate-alert cooldown are stored in Nyxmon's internal
`check_notification_state` table. It is intentionally separate from editable
check `data` and from prunable result history, so neither dashboard edits nor
result cleanup can restart an incident.

Collector-level incidents (a wedged executor, a burst of expired leases) are
stored in the `collector_incident` table, one row per incident key. Persisting
them is what makes their deduplication and reminder cadence survive a service
restart.

When upgrading an existing installation, run `python manage.py migrate` so
migrations `0011_checknotificationstate`,
`0012_notification_reminder_timestamps` and `0013_site_connectivity_state` own
those tables. The ops-deploy `services/nyxmon` deploy runs Django migrations
automatically before it starts the agent. Migrations must complete first: the
Rust agent runs no DDL, checks the schema at startup and exits when a required
migration is missing. (The retired Python agent applied the same upgrade
itself on start.)

Migration `0013_site_connectivity_state` adds three more columns to
`check_notification_state`: `held_since` (epoch of the first sample of the
current hold, `0` when no hold budget is armed), `attempt_seq` (a monotonic
counter of external notification attempts, never reset, which fences the
acknowledgement written after a send) and `attempt_at` (epoch of the current
unacknowledged attempt, `0` when no delivery is pending). All three are
meaningful at their zero default, so no backfill is needed and the columns are
inert until the site connectivity mode or the delivery retry is switched on.

`held_since` is the *budget* marker, not a live "this check is held" flag: it
stays non-zero after the budget is exhausted and after a stale-snapshot bypass,
and a maintenance-suppressed sample carries it and `attempt_at` through
unchanged, because clearing them would re-arm the budget, drop the check from
the observer's recovery recheck and cancel an unacknowledged send. Only an OK
sample, or a failing sample evaluated while the dependency is observed recovered
on a fresh snapshot, clears it.

Migration `0012_notification_reminder_timestamps` also decides how existing
failures behave at rollout. A check that was already failing *and* had already
alerted at least once is adopted as an ongoing incident: its `last_notified_at`
is stamped with the migration time, so its next reminder is one full reminder
window away instead of being re-paged as new. A check that was failing but had
never reached the alert threshold keeps `last_notified_at = 0` and follows the
normal initial-alert threshold.

#### OpsGate Integration

OpsGate producer integration (optional) reads:

- `OPSGATE_SUBMIT_BASE_URL`: OpsGate base URL (for example `http://studio.tailde2ec.ts.net:8711`)
- `OPSGATE_SUBMIT_TOKEN`: Nyxmon submit token for OpsGate
- `OPSGATE_APPROVAL_BASE_URL`: Base URL used for approval links in notifications (defaults to submit base URL)
- `OPSGATE_TICKET_EXPIRES_SECONDS`: Ticket expiry window in seconds (default `14400`)
- `OPSGATE_SUBMIT_TIMEOUT_SECONDS`: Submit HTTP phase timeout in seconds (default `10`).
  The Rust notifier also bounds the whole call to twice this value and caps its
  response at 64 KiB. Telegram uses a 10-second phase timeout and a 20-second
  whole-call deadline. Oversized responses fail without logging their contents.
- `OPSGATE_SUBMIT_INCLUDE_WARNINGS`: Whether warning checks also create tickets (`false` by default)

The Rust notifier treats tickets as optional: expiry/payload construction,
encoding, submission or invalid success IDs add “Ticket creation failed; please
create one manually” to the primary alert. These failures never suppress the
Telegram send or change persisted check results. An invalid expiry is logged
with the check ID and a fixed configuration diagnostic, without the payload.

A ticket's HTTP 201 response must contain an `id` that is either a positive
JSON integer or a string of 1..128 ASCII bytes matching
`[A-Za-z0-9][A-Za-z0-9_.-]*`. UUIDs and ordinary numeric IDs are supported;
whitespace, null, containers, booleans, fractions and URL delimiters are refused.
Approval URLs append `tickets` and the ID through URL path segments, preserving
the configured base path and removing query/fragment components. A malformed
approval base (not http(s), or without a host) never produces a broken link: the
alert still names the created ticket and says the approval link is unavailable, so
check `OPSGATE_APPROVAL_BASE_URL` instead of creating a duplicate ticket by hand.

Notification diagnostics scrub both `TELEGRAM_BOT_TOKEN` and
`OPSGATE_SUBMIT_TOKEN`, including URL/form and JSON/diagnostic-escaped forms,
before detail truncation (500 characters) and log formatting. Never copy raw
provider replies or transport errors into other logs.

Telegram delivery requires a 2xx response with strict JSON, `ok: true`, and a
`result` object with a positive integer `message_id`, as returned by
[`sendMessage`](https://core.telegram.org/bots/api#sendmessage). The existing
64 KiB body limit applies before parsing. Empty/HTML/malformed or negative
success envelopes return `Delivery::Failed`, with a fixed diagnostic containing
no response body. They do not advance successful-delivery state; existing caller
retry rules apply. Since an unacknowledged send may have reached Telegram, the
notifier does not resend it immediately. The one plain-text retry remains
reserved for an explicit HTTP 400 Markdown parse rejection, and its response
must pass the same acknowledgement checks.

If the notifier raises after SQLite commits a check result, the Rust agent
logs `notification delivery failed for persisted result check_id=…`. The
result stays in check history and the notification attempt remains pending
under the configured delivery retry policy.

### Django Settings

Django configuration is managed through environment variables in the `src/django/config/settings/` directory.

- `DJANGO_SECRET_KEY`: Secret key for Django (required in production)
- `DJANGO_DEBUG`: Enable debug mode (default: False in production)
- `DJANGO_SECURE_HSTS_SECONDS`: Production HSTS max-age (default 15552000); see below.
- `DJANGO_ALLOWED_HOSTS`: Comma-separated list of allowed hosts
- `NYXBOARD_LOGIN_FAILURE_LIMIT`: Pair limit (default 5; 0 disables throttling)
- `NYXBOARD_LOGIN_ADDRESS_FAILURE_LIMIT`: Positive address limit (default 50)
- `NYXBOARD_LOGIN_FAILURE_WINDOW_SECONDS`: Positive fixed window (default 900)
- `NYXBOARD_LOGIN_PROXY_HOPS`: Trusted proxy count (default 0)
- `NYXBOARD_REQUIRE_LOGIN`: Require a logged-in Django user for every
  NyxBoard view (default `false`). See below.
- `NYXBOARD_FRESHNESS_SECONDS`: Maximum age of the newest result before
  `/health/monitor/` answers 503 (default 900, at least 60). See below.

#### Production HSTS

Production sends a 180-day HSTS max-age (`15552000` seconds). Override it with
`DJANGO_SECURE_HSTS_SECONDS` for a staged rollout; `0` disables the header.
Browsers retain HTTPS enforcement until the previously received max-age expires,
so choose a short override before testing a new HTTPS deployment. Existing
include-subdomains and preload settings are unchanged.

#### Optional NyxBoard Login

NyxBoard has no login of its own by default; access control is left to the
reverse proxy. The ops-deploy `services/nyxmon` deployment puts NyxBoard behind a Traefik dual
router: LAN and Tailscale clients reach it directly, public clients must pass
HTTP basic auth. Setting `NYXBOARD_REQUIRE_LOGIN=true` adds an application
login *inside* that layer. It does not replace the Traefik router. The setting
is off by default; the production deployment turns it on (`require_login=True`
in ops-control's `nyxmon_config()`, `pyinfra_support/services.py`).

When enabled:

- Every NyxBoard page (dashboard, service and health-check list, detail,
  create, update and delete pages) redirects an anonymous visitor to
  `/accounts/login/?next=<page>`.
- HTMX requests from the dashboard (status polling, trigger, enable/disable)
  answer `403` with an `HX-Redirect` header pointing at the login page, so an
  expired session sends the whole window to the login form instead of
  swapping it into a card. The `next` parameter is the page the browser was
  showing, taken from `HX-Current-URL` when it is on the same host.
- The theme endpoint (`/set-theme/`) answers `403` with a JSON error.
- No mutation runs for an anonymous request.
- A **Log out** button appears in the header for a logged-in user.

`403` is used instead of `401` on purpose: a `401` must carry a
`WWW-Authenticate` challenge, which on the public router could be confused
with Traefik's own basic-auth prompt.

To enable it:

1. Create an account (any active user may log in; staff status is not
   needed) by running `manage.py createsuperuser` with the web service's
   settings module and environment, or `just manage createsuperuser` in
   development.
2. Set `NYXBOARD_REQUIRE_LOGIN=true` in the web service's environment. For a
   deployment managed by ops-control, set `require_login` in the `NyxmonConfig`
   ops-control passes to ops-deploy `services/nyxmon` and deploy
   (`just deploy-one nyxmon`); the deploy renders the site `.env` from that
   configuration, so a hand edit of the `.env` is undone by the next deploy.
   For a local run, use `src/django/.env`.
3. Restart the web service (the deploy does this itself).

To turn it off again, set it to `false` the same way (or remove the variable
from a local `.env`) and restart.
The Django admin keeps its own staff login regardless of this setting.

The login needs HTTPS in the deployed configuration.
`config.settings.production` marks the session and CSRF cookies `Secure`, so a
browser sends them only over HTTPS: log in through the reverse proxy, not
through a plain-HTTP connection to the application port. The development
settings leave the cookies unmarked so the login works on `http://localhost`.
A session lasts two weeks (Django's default `SESSION_COOKIE_AGE`) unless the
user logs out.

#### Failed login limits

Both `/accounts/login/` and the Django admin refuse further authentication after
5 failures for a username/client-address pair or 50 failures for a client address
within a fixed 900-second window. The ordinary invalid-login form is shown, and
password checking resumes when the window expires. Successful login resets the
pair counter; the address budget remains until expiry. This applies regardless
of `NYXBOARD_REQUIRE_LOGIN`; its access-control behavior is unchanged.

Configure `NYXBOARD_LOGIN_FAILURE_LIMIT`, `NYXBOARD_LOGIN_ADDRESS_FAILURE_LIMIT`
and `NYXBOARD_LOGIN_FAILURE_WINDOW_SECONDS` with positive integers. Setting the
pair limit to 0 disables throttling; the address limit and window must remain
positive. Negative limits or proxy hops are rejected at settings load. Run
`manage.py migrate` before starting the updated dashboard: migration
`0014_login_throttle_bucket` creates database-backed fixed-window counters.
Admission acquires the database writer before reading the decision timestamp,
so a lock wait cannot age a newly reserved window. The same timestamp governs
expiry cleanup and both reservations. It reserves both budgets atomically before
password work, across workers;
no database lock is held while checking a password. Completed failures consume
the reservation, successful authentication releases it and resets completed pair
failures, and exceptions/cancellation release it. Other in-flight checks still
own their slots. Process death leaves a slot reserved until its original window
expires; refused attempts never extend that deadline. Old completions cannot
modify a replacement window. Expired rows are cleaned in batches of at most 100
per admission. Cache eviction and restarts no longer reset failure budgets.
The configured ModelBackend remains available for existing sessions; new password
authentication is owned by LoginThrottleBackend, including its async entrypoint.
IPv4 addresses (including IPv4-mapped IPv6 addresses) are counted one by one.
An IPv6 address is counted for its /64 network, because one client usually
controls a whole /64 and could otherwise rotate through 2^64 fresh budgets;
clients sharing one /64 share both budgets. Clients able to rotate across many
IPv4 addresses or IPv6 /64 networks still receive separate budgets.

`NYXBOARD_LOGIN_PROXY_HOPS` defaults to 0 (use `REMOTE_ADDR`, ignore forwarded
headers in the throttle). For the single loopback proxy setup, keep it at 0
when starting Granian through `config.wsgi_proxy`: that wrapper already rewrites
`REMOTE_ADDR` from
`X-Forwarded-For` for trusted loopback peers (`127.0.0.1` and `::1`), and ignores
forwarded headers from untrusted peers. The reverse proxy must supply the actual
client address; only trusted proxies should be able to connect from loopback.

**Upgrade note:** in this setup, only deployments running plain `config.wsgi`
behind a proxy must configure the trusted hop count before upgrading; leaving 0
there shares
one address budget across visitors and can lock everyone out. Set it to 1 only
when a trusted proxy is the only route to the backend and appends the actual
client address to `X-Forwarded-For`. With N trusted hops, the N-th address from
the right is used; client-supplied entries on the left are ignored. Missing,
short or invalid headers fall back to `REMOTE_ADDR`.

#### Theme preferences

`POST /set-theme/` accepts a JSON object with `theme` set to `light` or `dark`.
The body is limited to 4096 bytes. Malformed/oversized JSON, decoding resource
errors, invalid UTF-8 and duplicate object members return the fixed 400
`Invalid JSON` envelope without changing the session. Other shapes, missing
themes and unsupported values return 400 (`Theme must be light or dark`).
Dark mode is stored in the session; light mode removes the preference and does
not create a session for a new visitor. Other session values are preserved.

#### Monitor freshness probe

The web app keeps answering while the agent that runs the checks is stopped,
so a watcher that only fetches the dashboard does not notice a dead monitor.
`GET /health/monitor/` (also `HEAD`) measures the completion time
(`Result.created_at`) of the newest result of any enabled check with a positive
interval:

| Response | Meaning |
| --- | --- |
| `200 fresh` | the newest result is at most the freshness limit old |
| `503 stale` | it is older, or stamped more than 60 seconds ahead of the web app's clock |
| `503 missing` | no enabled, scheduled check exists, or none has a stored result yet |

Migration `nyxboard.0017` adds an index on `check_result(health_check_id,
created_at)`. Apply it before switching the dashboard to the new probe.
Allow time and disk space to index existing history while SQLite blocks
other writes. Each future insert also updates the index.

In one SQLite snapshot the probe reads the shortest eligible interval and
looks up only the newest timestamp per eligible check using the index.
A check with no results still contributes its interval.

- The status reflects whether results are still being stored, not whether the
  monitored services are healthy: a fresh error result answers 200 like a
  fresh OK result.
- The freshness limit is `NYXBOARD_FRESHNESS_SECONDS` (default 900 seconds),
  raised to twice the shortest interval of the enabled checks so a slow
  schedule cannot read as stale. A short limit reports harmless delays such as
  a slow check batch or an agent restart; keep it well above the shortest
  interval.
- Result cleanup must keep results at least as long as the effective limit:
  with only a daily check, the default 24-hour `--retention-period` can delete
  its last result before the next one is stored, and the probe then answers
  `503 missing` for a running agent. Keep a short-interval check enabled or
  raise the retention period.
- First start: until the agent has stored the first result of an enabled
  check, the probe answers `503 missing`. A watcher should tolerate this
  window (for example through its own consecutive-failure count) or switch to
  the probe only after the first results exist. Disabling every check also
  answers `503 missing`.
- The body is only the status word. It contains no check name, target or
  result content. The response is `no-store`.
- The probe does not require a login, even with `NYXBOARD_REQUIRE_LOGIN=true`:
  a watcher cannot log in. The reverse proxy still controls who reaches it.
  In production a loopback probe needs the `X-Forwarded-Proto: https` header
  described under [Production settings](#production-settings).

## Check Types

### HTTP Checks

The built-in HTTP executor issues a `GET` request and treats only 2xx responses as success. Redirects are followed automatically before the final response status is evaluated:

```python
{
    "type": "http",
    "url": "https://example.com/health",
    "data": {
        "timeout": 10.0,
        "retries": 3,
        "retry_delay": 10.0,
        "retry_status_codes": [502, 503, 504]
    }
}
```

`timeout` defaults to `10.0`, `retries` defaults to `0`, `retry_delay` defaults to `2.0`, and `retry_status_codes` defaults to `[502, 503, 504]`. Timeouts and request/connection errors also retry when `retries` is greater than zero. Non-transient HTTP statuses such as `404` do not retry unless explicitly listed in `retry_status_codes`.

HTTP numeric fields accept JSON numbers, never booleans or numeric strings.
`timeout` must be finite and greater than zero, up to 300 seconds;
`retry_delay` must be finite between 0 and 300 seconds. `retries` must be a
JSON integer between 0 and 100. `expected_status` (when present and non-null)
and each `retry_status_codes` entry must be JSON integers between 100 and 599;
fractional and integer-valued floats such as `200.0` are rejected.

`timeout` bounds every connect, TLS handshake, read and write, and also each
whole attempt including all redirect hops: a server that drips its response
or chains slow redirects fails the attempt with `timeout` once `timeout`
seconds have passed. Each check execution keeps its own cookies; a cookie set
for one check (for example a login session) is never sent by another check.

Canonical redirects can be checked without following them by setting
`follow_redirects` to `false`, `expected_status` to the required 3xx response,
and `expected_location` to the exact absolute `Location` value. For example:

```json
{
  "follow_redirects": false,
  "expected_status": 301,
  "expected_location": "https://example.com/probe/path?query=preserved"
}
```

The check streams the response and closes it after reading the status line and
headers; the body is never downloaded, so pointing a check at a large resource
(an audio file, a feed) costs one request, not one full download per interval.
Redirects are still followed by httpx, which reads the (usually tiny) bodies
of redirect responses.

Assertions on JSON response values are available as the `json-metrics` check
type, which evaluates threshold rules against a JSON endpoint (see
*JSON Metrics Checks* below and {doc}`json-metrics-check-examples`). HTTP checks, and `json-http`
checks, which use the same executor, do not match response bodies.

### TCP Checks

TCP `port` must be a JSON integer between 1 and 65535; `retries` between 0
and 100; `min_cert_days` between 0 and 36500. `connect_timeout` and
`tls_handshake_timeout` accept finite JSON numbers greater than zero, up to
300 seconds; `retry_delay` accepts finite JSON numbers between 0 and 300
seconds. `verify`, `check_cert_expiry` and `starttls_read_greeting` require
JSON booleans (`true`/`false`). Strings such as `"false"` or `"443"`, booleans
in numeric fields, and floats in integer fields are rejected.

The retained Python executor uses `data.host` when set. It otherwise accepts a
bare host or extracts the host from `check.url`. A URL the parser rejects
returns `configuration_error` with the fixed message `invalid TCP check URL`
before any connection attempt.

The TCP executor validates that a port is reachable and, optionally, that TLS negotiation works and certificates are not close to expiry:

```python
{
    "type": "tcp",
    "url": "smtp.example.com",
    "port": 587,
    "tls_mode": "starttls",           # "none", "implicit", or "starttls"
    "connect_timeout": 10,
    "tls_handshake_timeout": 10,
    "retries": 1,                     # retry transient socket or TLS failures
    "check_cert_expiry": true,        # optional certificate age check
    "min_cert_days": 14,              # warning if below this threshold
    "verify": true,                   # set false to skip certificate validation (e.g., self-signed tests)
    "starttls_protocol": "smtp",      # "smtp", "imap", "sieve" or "generic" (default)
    "starttls_command": "STARTTLS\r\n", # generic only: override the upgrade command
    "starttls_read_greeting": false   # generic only: read one greeting line first
}
```

If certificate expiry falls below `min_cert_days`, the executor returns an error result with `error_type="cert_expiry"` and `severity="warning"` in the payload.

When the retained Python executor decodes a DER certificate for expiry
checking, it cleans up its temporary PEM file after writing, flushing,
closing, or decoding fails. If removal also fails, the original error
remains the reported diagnostic.

The Rust agent loads native CA certificates when the first verified TCP, SMTP,
or IMAP TLS configuration needs them. If it finds no usable roots, it logs one
warning per process under `nyxmon.adapters.runner.executors.tls`. Verified
handshakes fail closed. Restore the CA certificate configuration visible to the
agent and restart the agent to reload its trust store.

#### STARTTLS protocols

Mail servers speak first and expect a short dialogue before they accept
STARTTLS. `starttls_protocol` selects that dialogue; every step shares the
`tls_handshake_timeout` budget:

| `starttls_protocol` | Typical ports | Dialogue before the TLS handshake |
|---------------------|---------------|-----------------------------------|
| `smtp`    | 25, 587 | read the (multi-line) `220` greeting, send `EHLO nyxmon.invalid`, expect `250`, send `STARTTLS`, expect `220` |
| `imap`    | 143     | read the `* OK` greeting, send `a1 STARTTLS`, expect `a1 OK` (untagged lines are skipped) |
| `sieve`   | 4190    | read capability lines until `OK`, send `STARTTLS`, expect `OK` |
| `generic` | custom  | optionally read one greeting line (`starttls_read_greeting`), send `starttls_command`, read one chunk and accept it if it starts with `2` or contains `ok` |

`generic` is the default, so checks created before this option keep their
behaviour. It cannot pass against SMTP, IMAP or ManageSieve servers: they send
a greeting first, which the generic probe would take as the STARTTLS reply.
The dashboard form offers "Auto-detect from port", which stores `smtp` for
ports 25/587, `imap` for 143, `sieve` for 4190 and `generic` otherwise, and
warns when a mail port uses `generic`. The form does not show the
generic-only options; editing a check keeps the stored `starttls_command` and
`starttls_read_greeting`. Existing generic checks on mail ports
need the protocol set once (edit the check and pick the protocol).

A negative or unexpected reply returns `error_type="starttls_rejected"` with
`starttls_stage` (`greeting`, `ehlo` or `starttls`) and the server's reply in
`starttls_response` (cut to 500 characters). A line over 4096 bytes, more than
64 KiB of dialogue, or (for `smtp`, `imap` and `sieve`) any data the server
sends after its STARTTLS reply and before the handshake returns
`starttls_protocol_error`. `generic` keeps its single read of the reply for
compatibility, so it cannot detect such pipelined data. A connection closed
mid-dialogue returns `starttls_connection_closed` and is retried. Successful
STARTTLS results include `starttls_protocol`, and with `check_cert_expiry`
the certificate expiry is checked after the upgrade just as for implicit TLS.

### SMTP Checks

Sends an authenticated message (typically for outbound flow checks):

```python
{
    "type": "smtp",
    "url": "smtp.example.com",           # shown in the dashboard
    "host": "smtp.example.com",          # required: the server to connect to
    "port": 587,
    "tls": "starttls",                   # "none", "starttls", "implicit"
    "verify": true,                      # default; false skips certificate/hostname checks
    "username": "monitor@example.com",
    "password": "<mail password>",
    "from_addr": "monitor@example.com",
    "to_addr": "loopback@example.net",
    "subject_prefix": "[nyxmon-outbound]",
    "timeout": 30,
    "retries": 2,
    "retry_delay": 5
}
```

Returns `error_type` on auth failures, 4xx/5xx responses, TLS certificate failures (`tls_error`), or timeouts; includes attempts count for retry visibility. The Rust agent reports `partial_delivery` (nonretryable, with accepted and refused recipients) when the message was accepted for some recipients only; reconcile the refused recipients by hand instead of expecting a retry. Implicit TLS and STARTTLS always verify the certificate and hostname unless `verify` is set to `false`.

### IMAP Checks

Searches a mailbox for recent messages by subject and optionally deletes them:

```python
{
    "type": "imap",
    "url": "imap.gmail.com",             # shown in the dashboard
    "host": "imap.gmail.com",            # required: the server to connect to
    "port": 993,
    "tls_mode": "implicit",             # "implicit", "starttls", "none"
    "verify": true,                      # default; false skips certificate/hostname checks
    "username": "monitor@gmail.com",
    "password": "<app password>",
    "folder": "INBOX",
    "search_subject": "[nyxmon-outbound]",
    "max_age_minutes": 30,
    "delete_after_check": true,
    "no_recent_message_severity": "critical",  # or "warning"
    "timeout": 30,
    "retries": 2,
    "retry_delay": 10
}
```

On success returns `matched_uids` and `latest_internaldate`; empty searches are retried according to `retries`/`retry_delay` before returning `no_recent_message`, and other failures include `error_type` values such as `tls_error`, `timeout` or `execution_error`. Implicit TLS and STARTTLS always verify the certificate and hostname unless `verify` is set to `false`. `no_recent_message_severity` defaults to `critical`; set it to `warning` for third-party forwarded loopback checks that should not page on forwarding gaps.

The Rust agent treats `search_subject` as one literal quoted search argument,
escaping quotes and backslashes. Only printable ASCII is supported; control
characters and non-ASCII subjects fail with `execution_error` before SEARCH.
Search syntax in a subject never adds another criterion.

Freshness is checked again after all metadata FETCHes, immediately before
selecting successful UIDs and deleting them. Messages that age past
`max_age_minutes` during the scan are excluded; if none remain, the normal
`no_recent_message` retry/severity policy applies. INTERNALDATE may be at most
60 seconds ahead of that current clock (inclusive). A date further ahead fails
the attempt with `invalid_message_date`, with no deletion, even when another
matching message is recent. This is a clock/evidence error, not a no-recent retry.

A scan admits at most 256 distinct positive UIDs and fetches metadata in batches
of 32. All FETCH replies together have an 8 MiB incoming-byte budget (including
unsolicited data and literals), in addition to the per-command limits. An
oversized or malformed selection returns `incomplete_scan`, without a partial
healthy result, STORE or EXPUNGE. Reduce the matching backlog before retrying;
these errors do not take the no-recent-message retry path. Results contain at
most 256 `matched_uids`; cleanup remains scoped to the selected UIDs. Within
each batch the agent indexes FETCH dates by requested UID, ignores unrelated
UIDs and date-free updates, and sorts matches by date with ties in SEARCH
order. Conflicting date observations for a requested UID fail the scan before
cleanup.

Cleanup (STORE/EXPUNGE) additionally requires the SELECT UIDVALIDITY to stay
unchanged through a NOOP after the FETCHes; a missing, invalid or changed
mailbox generation fails with nonretryable `invalid_mailbox_generation` and
deletes nothing.

### JSON Metrics Checks

Fetches a JSON endpoint (e.g., `/.well-known/health`) and evaluates threshold rules:

```python
{
    "type": "json-metrics",
    "url": "http://macmini.tailde2ec.ts.net:9100/.well-known/health",
    "auth": {"username": "nyxmon", "password": "secret"},  # optional basic auth
    "timeout": 10,
    "retries": 1,
    "retry_delay": 2,
    "checks": [
        {"path": "$.mail.queue_total", "op": "<", "value": 100, "severity": "warning"},
        {"path": "$.services.postfix", "op": "==", "value": "active", "severity": "critical"}
    ]
}
```

The active Rust agent admits external metrics JSON only with unique object
members at every depth and finite numbers. Duplicates (including escaped key
aliases), `NaN`, `Infinity`, `-Infinity` and exponent overflow return `json_error`
before threshold evaluation. Ordinary nested objects/arrays and finite numbers
retain their behavior. This deliberately tightens the retired Python executor;
the general Python-compatible decoder used for stored/configuration data is
unchanged.

Supports operators `<`, `<=`, `>`, `>=`, `==`, `!=`; severities `warning`/`critical`; simple path resolver `$.field.subfield`, `$.items.0.value` or `$.items[0].value`.
Only one leading `$.` is stripped; later `$` segments name literal object keys:
`a.$.b` and `$.a.$.b` both select `b` under `a`'s `$` member. `$` alone selects
the whole payload. Failures return `error_type="threshold_failed"` with all failing rules.

A rule whose `path` does not exist in the response always fails, whatever its
operator; the failure records `"actual": null` and `"reason": "path_missing"`.
A rule that compares a boolean metric with a numeric threshold, or a numeric
metric with a boolean threshold, also fails for every operator; the failure
records the real `actual` value and `"reason": "type_mismatch"`. Use `true` or
`false` in rules for boolean fields; integer and floating-point values remain
comparable with each other. This deliberately tightens the retired Python
executor, which compared `true` as `1`.
A field that is present with the JSON value `null` is compared normally. An
`actual` value whose JSON form is longer than 200 characters is stored cut
down to 200 characters plus an ellipsis with `"actual_truncated": true`.
Serialization stops at that prefix without cloning/rendering the full subtree.
All diagnostics in one evaluation share a 16,384-character work/output allowance,
including truncation lookahead; ellipsis markers are extra. Once exhausted,
further actual values are represented by an ellipsis with `actual_truncated`.
Small values remain exact while the allowance permits them. Rule evaluation and
failure status still include every check.

`max_body_bytes` (default `1048576`, 1 MiB) caps how much of the response body
is read. The Rust agent accepts at most `16777216` (16 MiB); a larger value
fails with `error_type="configuration_error"` before any request. A larger body, or a `Content-Length` above the cap, fails with
`error_type="body_too_large"` without being parsed. The cap counts decoded
bytes as the stream is decompressed, so a compressed response is stopped once
its inflated size passes the cap. The agent accepts final 2xx statuses except
206 Partial Content. All other final statuses, including an unfollowed 3xx
such as 304, return `error_type="http_error"` with `"HTTP <status>"` before
the body is read. Only 5xx statuses are retried. If an otherwise accepted
status carries a `Content-Range` header,
the Rust agent also returns a nonretryable `http_error` with
`response contains Content-Range` before reading the body. The retired Python
executor rejects statuses 400 and above and ignores the range header. The
dashboard form has no field for the cap. A value set in the stored JSON is kept
when the check is edited.

`timeout` must be a finite number greater than zero, at most 300 seconds;
`retry_delay` finite between 0 and 300 seconds; `retries` between 0 and 100.
Other values, such as `Infinity`, `NaN` or huge numbers, fail with
`error_type="configuration_error"` before any request. Retries also stop once
another delay plus a whole attempt would exceed the check's runtime budget
(its `max_runtime_seconds`, or the estimate from timeout and retries, at most
one hour). Without `retries` and `retry_delay` the estimate counts the
defaults (one retry after 2 seconds), so the default retry still fits; the
collector's processing lease grows accordingly. If the budget is exhausted during the retry delay, the last failure
is returned without another request.

The scheduler and executor use the same runtime calculation. Each execution
validates its rules once and reuses the validated timeout and retry settings
to calculate its budget.

The Rust agent bounds every whole HTTP attempt, including the first, by the
lesser of `timeout` and the remaining execution budget. The limit includes
redirects and the body read. An attempt that runs out of time returns
`error_type="timeout"`. Cookies set by the endpoint stay with this check
execution and are never sent by other checks.

### Ping Checks

Ping checks verify that a host answers ICMP echo requests. They suit devices
without an HTTP endpoint (router, NAS, Raspberry Pis):

```python
{
    "type": "ping",
    "url": "192.168.1.1",    # IP address or host name (a URL's host is used)
    "timeout": 5,            # optional, seconds to wait per attempt (max 60)
    "count": 3,              # optional, echo requests per run (1-20)
    "interval": 1,           # optional, seconds between attempts (max 60)
    "host": "nas.local"      # optional, overrides url
}
```

Invalid numeric settings, including integers too large to represent as a float,
return `configuration_error` before DNS resolution or process execution. Values
must be finite and within the documented ranges; `count` must be a whole number.

Host names are resolved once per run (bounded by `timeout`); the first address
returned is pinged. Each attempt runs the system `ping` binary for a single
echo request and waits at most `timeout` seconds for the reply. The check is
`ok` when at least one attempt gets a reply, so partial loss still passes.

The Rust agent searches `PATH` before the system fallback locations for `ping`
and `ping6`. Both searches accept executable regular files and symlinks that
resolve to them.

Result data contains `target` (the pinged address), `hostname` (when a name was
resolved), `packets_sent`, `packets_received`, `packet_loss_percent`,
`rtt_min_ms`/`rtt_max_ms`/`rtt_avg_ms`/`rtt_list_ms` on success, and an
`attempts` list with one entry per echo request. Failures use the usual
`error_type`/`error_msg` fields:

| `error_type` | Meaning |
|--------------|---------|
| `timeout` | No attempt got a reply within `timeout` |
| `unreachable` | `ping` reported an error such as "Destination Host Unreachable" |
| `dns_error` / `dns_timeout` | The host name could not be resolved |
| `permission_error` | `ping` lacks the privilege to send ICMP (see below); not retried |
| `ping_unavailable` | No `ping` binary on `PATH` or in `/sbin`, `/bin`, `/usr/bin`, `/usr/sbin` |
| `configuration_error` | Invalid `timeout`/`count`/`interval` or an empty/unsafe target |

**Requirements.** NyxMon never opens raw sockets itself, so the agent runs
unprivileged. It relies on the platform `ping` binary having ICMP privileges,
which is the default on common systems:

- **macOS / FreeBSD:** `/sbin/ping` is setuid root and gets the reply wait via
  `-W` (milliseconds). IPv6 targets use `ping6`, whose wait is enforced by
  NyxMon killing the process after `timeout` plus a two second grace. Other
  BSDs (OpenBSD, NetBSD) get no wait flag and rely on that process timeout.
- **Linux:** iputils `ping` needs either file capabilities
  (`sudo setcap cap_net_raw+ep "$(command -v ping)"`) or unprivileged ICMP via
  `sysctl net.ipv4.ping_group_range` covering the agent's group (systemd-based
  distributions usually set `0 2147483647`). Without either, results report
  `permission_error`.
- **Windows:** `ping.exe` works without elevation. Its output is localized, so
  a reply is recognized by its `TTL=` field (IPv4) or by coming from the
  pinged address (IPv6), together with the RTT on that line. This path
  is covered by unit tests only.

The NyxBoard form ("📡 Ping Check") stores the host in `url` and `timeout`,
`count` and `interval` in `data`.

### DNS Checks

DNS checks verify that resolved records include at least one expected value and
support optional resolver overrides. The Rust agent compares normalized IP
addresses for A and AAAA queries and exact, case-sensitive text for other
record types such as TXT. Comparison stops at the first matching expectation.

```python
{
    "type": "dns",
    "url": "one.one.one.one",
    "expected_ips": ["1.1.1.1"],
    "dns_server": "8.8.8.8",    # optional
    # "dns_servers": ["192.0.2.53", "198.51.100.53"],  # optional instead of dns_server
    "source_ip": "192.0.2.10",   # optional, source address to bind
    "query_type": "A",            # optional, defaults to "A"
    "timeout": 5.0                 # optional, seconds
}
```

`dns_servers` is an ordered list of one to four IP address strings and cannot be
combined with `dns_server`. The servers are asked in order; only a timeout or
an unreachable server moves on to the next one, any answer (also a wrong one
or NXDOMAIN) ends the check. A fallback answer carries a `warning`; see
{doc}`dns-check-examples` → **Fallback DNS Servers**.

DNS `timeout` accepts a finite JSON number greater than zero, up to 300
seconds (default 5.0). Integers and floats are supported; strings, booleans,
null, NaN and infinity are rejected.

For HTTP, TCP and DNS, these constraints also apply to direct configuration
`validate()` calls. `from_dict()` validates before returning. Invalid values
raise `ValueError` and the executor returns `configuration_error` before any
connection or DNS resolution. Existing configurations using numeric strings,
coerced booleans, or values beyond these bounds must be updated.

The Rust agent retries over TCP when a DNS server returns a truncated UDP
reply. If the TCP reply is also truncated, the agent discards that reply and,
for a check through the system resolver, tries the remaining nameservers of
`/etc/resolv.conf`. If none can answer, or the check queries a single server
(`dns_server`, or one entry of `dns_servers`, where truncation is an answer
and not a reason to fall back), the check reports a resolver error.

See {doc}`dns-check-examples` for more configuration scenarios.

## Deployment Configuration

### Database Location

Keep the SQLite database outside the directory a deployment synchronises. The
recommended location is a dedicated state directory such as
`/var/lib/nyxmon/db.sqlite3`, owned by the service account, and passed to the
agent with `--db` (and to Django with `DATABASE_URL`, using the four-slash
absolute form `sqlite:////var/lib/nyxmon/db.sqlite3`).

A database that lives inside the deployed source tree shares that tree's
lifecycle, which produces two failure modes during a release:

- A source synchronisation that deletes unknown files can remove a live
  `db.sqlite3-journal`, `-wal`, or `-shm` sidecar. Excluding only the main
  database file is not enough; exclude the whole `db.sqlite3*` family.
- Rewriting the ownership of the directory that contains the database takes
  write permission on that *directory* away from the service account. In the
  default `journal_mode=delete`, SQLite must create a rollback journal next to
  the database for every write transaction, so the agent immediately fails with
  `sqlite3.OperationalError: attempt to write a readonly database` even though
  the database file itself is untouched and still writable.

Both disappear once the database lives in its own state directory. A systemd
unit with `ProtectSystem=strict` must list that directory in `ReadWritePaths=`.

### systemd (Linux)

NyxMon uses systemd for service management on Linux. In production the
ops-deploy `services/nyxmon` deploy renders two units: `nyxmon` (the dashboard
under Granian) and `nyxmon-monitor` (the pinned Rust agent release). A minimal
agent unit looks like this:

```ini
[Unit]
Description=NyxMon Monitoring Agent
After=network.target

[Service]
Type=exec
User=nyxmon
WorkingDirectory=/home/nyxmon
EnvironmentFile=/home/nyxmon/site/.env
ExecStart=/opt/nyxmon-agent/<version>/nyxmon-agent --db /var/lib/nyxmon/db.sqlite3 --enable-telegram
Restart=always

[Install]
WantedBy=multi-user.target
```

Keep Telegram credentials in a root- or service-readable environment file,
not inline in the unit. The Python agent (`start-agent`, local development
only) also raises the `httpx` and `httpcore` logger
thresholds to `WARNING`: their INFO request lines include Telegram's bot token
in the API URL path and must not be retained by journald.

### WSGI Server

NyxMon uses granian as its WSGI server (instead of gunicorn):

```bash
granian --interface wsgi config.wsgi_proxy:application --host 127.0.0.1 --port 8000
```

Bind Granian to loopback and publish it through a reverse proxy that
terminates TLS and enforces access control. `config.wsgi_proxy` trusts
forwarded headers from loopback peers only.

### Production settings

`config.settings.production` is the only deployed settings module. It expects
this environment:

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | required |
| `DJANGO_CACHE_LOCATION` | required; directory of the file cache |
| `DJANGO_ADMIN_URL` | required, for example `admin/`; its first path segment must not be `health`, which is reserved for probes; production refuses to start otherwise |
| `DJANGO_ALLOWED_HOSTS` | comma-separated host names; include the public host name and `127.0.0.1` for loopback probes |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | optional; not needed when the browser's origin equals the requested host. Default: only `https://nyxmon.home.xn--wersdrfer-47a.de`. List exact origins; avoid `https://*.<domain>` wildcards, which let every sibling subdomain pass the CSRF Origin check |
| `DJANGO_SECURE_HSTS_SECONDS` | optional, default 180 days |
| `DJANGO_SECURE_SSL_REDIRECT` | optional, default `true` |

It redirects plain HTTP to HTTPS, sends HSTS, marks cookies `Secure` and
rejects a `Host` header that is not in `DJANGO_ALLOWED_HOSTS` with status 400.
It sets neither `SECURE_PROXY_SSL_HEADER` nor `USE_X_FORWARDED_HOST`:

- HTTPS is recognised only through `config.wsgi_proxy`, that is from
  `X-Forwarded-Proto: https` sent by a loopback peer. Started through plain
  `config.wsgi` behind a proxy, every request would be redirected forever.
- The reverse proxy must pass the original `Host` header (Traefik does by
  default); `X-Forwarded-Host` is ignored.

A plain-HTTP request to the application port gets a 301 to HTTPS. A health
probe on the host therefore sends the header the proxy sends:

```bash
curl -H 'X-Forwarded-Proto: https' http://127.0.0.1:8000/admin/login/
```

## Repository Configuration

### In-Memory Store

For tests or demos you can use the in-memory store bundle:

```python
from nyxmon.adapters.repositories.in_memory import InMemoryStore

store = InMemoryStore()
```

### SQLite Store

The production-ready store persists to SQLite:

```python
from nyxmon.adapters.repositories.sqlite_repo import SqliteStore

store = SqliteStore(db_path="/path/to/database.sqlite")
```



## Operations: one agent per database

The production Rust agent resolves the existing database to a canonical path,
takes a non-blocking exclusive `flock` on `<canonical db path>.agent.lock`
(created with mode 0600), and opens SQLite through that same canonical path.
Symlinked files, directory aliases and relative spellings share the lock.
If the canonical database changes between lock acquisition and opening SQLite,
the agent refuses startup.
Missing, non-regular or hard-linked databases are refused; initialize a missing
database with Django migrations first. Lock files must be regular with one hard
link; symlink, FIFO and directory lock paths are refused without waiting.

A second agent logs `another nyxmon agent holds <lock path>; refusing to start`
and exits 1. A database copy for a `--shadow` run has its own lock. Keep the state
directory trusted and stable. Never delete or replace a lock file while an agent
can run: the kernel releases ownership when its holder exits, so a remaining file
is not a stale lock. The local Python agent also locks and opens the canonical database path
and requires a regular database file with a single hard link. Stop older Python
agents before an upgrade or handover, since they may hold an alias-specific lock.

## Operations: the Rust agent

The Rust port of the agent, `nyxmon-agent` (`agent-rs/`, see
{doc}`agent-rs`), reads the same command-line flags and the same environment
variables as `start-agent`, with the same defaults, bounds and fallbacks:
shared settings on this page apply to both implementations. The Rust canonical
agent-lock rules above apply to production. Production runs only `nyxmon-agent`; the Python fallback was
retired on 2026-10-25 and `start-agent` is no longer deployed. In addition it
offers:

- `nyxmon-agent --db PATH --check-schema`: verify the database schema
  against what the agent needs, read-only and without the lock; exit 0 or 1.
  The Rust agent never creates or alters tables: run `manage.py migrate`
  first.
- `nyxmon-agent --db PATH --shadow`: only the notifier changes. Checks run,
  results and notification state are written and the cleaner deletes as in
  production, so use it only on a copy of the database, with the `smtp` and
  `imap` checks disabled in the copy (an SMTP check sends real mail; an IMAP
  check deletes the messages it matched). Alerts become one log line each
  (`notification check_id=<id> status=<s> error_type=<t>`); `TELEGRAM_*` and
  `OPSGATE_*` are ignored and `--enable-telegram` is refused.
- `nyxmon-agent run-check --db PATH --check-id N [--imap-no-delete]`: run one
  check from a read-only database and print the result as one JSON line,
  without lock, result row or notification.
- `nyxmon-agent --version`: version and git commit.

Proxy variables (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`) are
not honoured by the Rust agent; the production unit sets none.

## Operations: graceful monitor shutdown

`start-agent` handles SIGTERM (including systemd restarts) and SIGINT by stopping
new check claims, waiting up to `NYXMON_SHUTDOWN_GRACE_SECONDS` for the current
batch, then releasing remaining leases for batches whose checks have retired.
An already abandoned batch is included. Completed checks persist their results
and normal notification state during the grace period. When the grace period ends, the
checks still running are cancelled and every result that finished before that
point is recorded first, in order and with its normal notification, even if it
was still queued behind a slow alert of another check. Recording results and
joining cancelled check tasks share a 15-second flush window. At expiry the
collector logs `check cleanup or pre-cutoff result handling exceeded the 15s
shutdown flush window` and stops outstanding result handling, including alerts.
If check task cleanup is incomplete, the collector leaves that batch's remaining
leases for expiry recovery. Otherwise, released checks return to `idle` and are
scheduled one normal check interval after release (at least one second),
without a failure result, failure streak increment, or notification. Disabled
checks stay disabled. Other collectors' claims are never released. A result that
could not be persisted is logged as `result handling failed for check_id=…`.
If its batch had already finished, the check keeps its lease and is reclaimed
and alerted after expiry like any other unrecorded execution (while the agent
keeps running it does not wait for the expiry, see
[results that cannot be stored](usage.md#results-that-cannot-be-stored)). If shutdown
interrupts result handling after the checks have retired, the lease is released
with the rest of the batch, so the log line is the only trace. When a Rust batch
task panics, the collector releases its unfinished leases after the task exits using the
same ownership check as on shutdown. Completed results keep their original
schedule. If SQLite rejects the release, the collector retries before claiming
another batch or during shutdown. An abandoned batch that the shutdown intake
stop ends also keeps its unfinished leases for the shutdown release. A failure
to release leases at shutdown is logged and falls back to expiry recovery.

The Rust supervisor allows up to 60 seconds to drain the collector from the stop
request. The observer and results cleaner share a separate one-second limit
within that window.

The ops-deploy `services/nyxmon` template `nyxmon-monitor.service.j2` has no
explicit `TimeoutStopSec`. Assume systemd's usual 90-second manager default;
host overrides have not been inspected. Keep the grace period plus the 15
seconds for recording finished results well below the unit's effective stop
timeout, allowing time for component cleanup. The default is five seconds and the setting is capped at thirty seconds.
No deployment role change is required to use the default.

On a normal stop, the journal reports the received signal and the process exits
with status zero after lease release. To investigate a stale-lease alert, inspect
the preceding worker exit: crashes, SIGKILL, an exceeded stop timeout, or a hung
process still leave leases for expiry recovery. Those leases retain the existing
`stale_processing_lease` history and the collector's single
`stale_processing_lease_batch` alert. Do not suppress that alert globally: it
still identifies interrupted monitoring that could not shut down gracefully.

If a stop arrives while the collector is recovering expired leases (for example
after an earlier crash), shutdown waits for that recovery to finish: the expired
leases are already cleared at that point, so their `stale_processing_lease`
results and the `stale_processing_lease_batch` alert are written before the
process exits. That wait is not limited by the grace period; only the unit's
stop timeout ends a recovery that genuinely hangs.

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
Collector draining has a 60-second outer deadline (30s maximum configured grace,
15s result flush and cleanup allowance). The supervisor requests cancellation of
both auxiliary tasks before awaiting either and gives them one shared second to stop.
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

The warning digest reads latest warning results and incident start dates in one
SQLite statement, ordered by result timestamp then ID. Query count is independent
of the number of checks; recovered checks and historical result payloads are not
loaded into the digest. Concurrent recovery/reopen cannot mix incident dates.
Results stamped more than 60 seconds ahead do not count, as in the dashboard.
An invalid incident timestamp is shown as `unknown` even if logging the
timestamp warning fails.

Warning digests include a complete prefix of warnings and the exact omitted count
within 3,800 characters, including Markdown escapes and the overflow summary.

To look up a check omitted from the digest on the Nyxmon host, load the
dashboard service's environment, including its `DATABASE_URL`. From the
deployed checkout, run

```shell
uv run src/django/manage.py send_warning_digest --settings=config.settings.production --list
```

It prints every open warning locally, one check name and UTC start date per line
(`since unknown` when unavailable). Use `--dry-run` for the size-limited
digest preview. Both modes run without contacting Telegram.

The active Django `send_warning_digest` command uses the Python Telegram helper.
It reports success only after a 2xx response containing a valid UTF-8 JSON object
with literal `ok: true`. Empty, HTML, malformed, duplicate-member and negative
acknowledgements fail the command. Responses are streamed with a 64 KiB limit;
compressed responses are refused. A ten-second deadline covers the entire send,
including the one plain-text fallback for a valid HTTP 400 Markdown parse refusal.
Responses and clients close on refusal or timeout. A non-2xx reply logs its HTTP
status; only a 400 reply to a Markdown send has its body read. Failure diagnostics
contain no provider body, URL or exception text. An accepted message with a lost response
still counts as failure, so a manual retry can duplicate it. These helper changes
serve the active command; they do not extend the retired Python monitoring agent
or require a Rust agent rollout.

After Telegram acknowledges delivery, the stdout confirmation is best effort.
It is flushed right away, so a broken pipe or journal stream fails while the
command can still ignore it; the stream is then pointed at `/dev/null`, so the
interpreter's shutdown flush cannot turn the run into a failure either.
Errors writing the dry-run digest still fail the command.

`send_warning_digest --dry-run` projects each field through the existing
untrusted-text sanitizer before adding the digest's line separators. Terminal
controls (including ESC, C1, carriage return and field newlines) and Unicode
format/line-separator characters become `?`. Names and errors retain ordinary
Unicode; the digest keeps its intentional multiline layout. This projection
changes neither stored evidence nor the separate Telegram Markdown formatting.

Collector-incident delivery intent includes a random `delivery_generation` token
in the existing payload. Acknowledgements must match both it and the attempt
number. Refreshes preserve the token; a new send replaces it. Closing/reopening
an incident cannot let a delayed old acknowledgement clear the new pending send,
even in the same second. Legacy payloads without a token remain readable and get
one on their next claimed send. This needs a later Rust binary rollout.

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

### Superseded lease observations

The Rust store discards results whose claim no longer owns completion, even if
its check definition is unchanged. They are logged by check ID but never inserted
into result history, so a late failure cannot replace a replacement run's healthy
dashboard observation. The collector's stale-lease result remains the audit of
expiry. Notification state and newer schedules remain untouched. This deliberately
tightens historical Python parity; no schema migration is needed.

### Rust fleet execution and held rechecks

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

### Private dashboard responses and deletion confirmations

Dashboard, service/check lists, details, forms and HTMX fragments always use
Django's private/no-store/no-cache response policy (including redirects, JSON
rejections, missing IDs and method errors). This also applies when login is
disabled and the reverse proxy controls access. Public health endpoints keep
their separate cache contract. Logout followed by another private read must
reauthenticate when login is enabled; the browser must not reuse a stored card.

Deletion confirmation pages carry an opaque signed definition fingerprint.
Both deletion endpoints accept GET and HEAD for confirmation and POST to submit
it. After the dashboard's access checks, other methods return 405 with an
`Allow: GET, HEAD, POST` header before looking up the service or check.
Deleting a check requires its current definition; deleting a service also
requires its current name and complete ordered child-check definitions and IDs.
The service confirmation reads the service and its ordered children in one
SQLite snapshot and signs the same children it displays. A conflict page uses
the child definitions checked on the writer.
Added, removed, moved or edited children make an old confirmation return 409.
Reload the confirmation and review the linked checks before confirming again.
Missing or altered confirmations also return 409. Agent status, claim, schedule
and result updates do not invalidate confirmation. The final comparison and
cascade share a short database write transaction (SQLite reserves its writer
before reading the definition), with no network work inside it. With read/write
database routing, deletion resolves the authoritative writer once and uses that
alias for the reservation, definition and child locks, revision comparison and
cascade. Replica lag cannot admit a stale confirmation, and a deletion failure
rolls back the writer's entire cascade.

Existing health-check form saves also resolve the authoritative writer once.
Candidate admission (including decoded-JSON comparison), the conditional
definition update and the instance readback share that writer transaction.
Only a successful authoritative readback can acknowledge the edit; a readback
failure rolls back the update. Replica lag cannot reject a current writer
definition or return an old saved instance. Runtime status, claim generation,
claim timestamp and newer schedules remain owned by the agent/scheduling action.

Service lists/details and the check list share the dashboard's request-local
five-result prefetch, ordered by descending timestamp then result ID. Their
status query counts stay constant as the number of checks grows (three queries
for service pages, two for the check list, excluding authentication). Check
detail retains its ten-sample history. No status cache is shared across requests.

The Rust maintenance-suppression fetch uses its configured timeout as one total
monotonic budget across redirects, response headers and the capped body. A
slow-drip response cannot extend it through activity. Timeout/unavailable
evidence fails open: the alert proceeds under ordinary notification policy.
Every owned response/session is dropped, retaining the existing redirect
credential rules. This intentionally tightens the retired Python per-read limit.

### Current dashboard card state

Both the quick `disabled` POST to the check edit route and the HTMX toggle route
require `definition_revision`, an opaque signed revision covering the check's
name, service, type, URL, configuration, interval and disabled flag. The same
conditional UPDATE checks all loaded definition fields, including exact stored
JSON after semantic comparison. A stale, absent or altered revision changes no
activation state and returns HTTP 409 with the current card and a reload message.
HTMX accepts only a matching card fragment for that conflict. Review the current
definition before trying again; an old card cannot repeat its toggle. Agent
scheduling, lease and result changes remain independent of the definition.

Status polls, Run now and toggle responses load the check (including its service)
and at most five results ordered by timestamp and ID in one SQLite read
transaction. Inputs are fully materialized before rendering outside that
transaction. A completion committed between the reads cannot mix a prior lease
or schedule with its new result. Disabled checks remain in normal card mode;
processing enabled checks remain due even if their schedule is in the future.

### Rust claim generations and shutdown drain

Since `agent-rs-v0.1.6`, run Django migrations through
`0015_healthcheck_claim_generation`, then install/start the updated binary. An
older agent may keep running during the migration (as the ops deploy does).
Processing rows get distinct initial UUID tokens; idle rows get an empty token.
The agent runs no DDL. Every new claim gets a fresh random 128-bit token in its
claim transaction. Scheduling and expiry still use timestamps; release and
publication compare generation tokens, so repeating/rollback wall seconds do not
restore an old claim's authority. Mismatched check/result IDs are refused before
any transaction changes.

After supervised task shutdown, an ordered store close refuses new operations,
drains accepted operations and attempts to close SQLite. If SQLite reports a
close error, the actor drops the returned connection before releasing the
singleton lock. A close error, actor death or expiry of the 15-second caller
deadline logs a failure and returns an unsuccessful exit status. An actor still
executing uncancellable work retains the lock through connection teardown, even
if an embedding returns or tears down its async runtime. Include these 15 seconds
in the service stop allowance.
Stderr records escape controls, retain printable Unicode and are capped at 8192
bytes plus newline with `[truncated]` on oversized records.

### HTTP execution and cookie limits

Plain HTTP and JSON-HTTP retries share one monotonic execution allowance: the
existing runtime estimate, including `max_runtime_seconds`, capped at 3600
seconds. A retry requires room for its delay and full configured timeout; when
it cannot fit, the last failure is returned. An initial attempt that cannot fit
returns `timeout` without transport. Scheduler delays also consume the allowance.

Each HTTP-family check jar retains at most 128 cookies and 32,768 bytes of cookie
text/domain/path evidence, including expired entries. Limits apply across
redirects and retries. Like a browser, the agent ignores a Set-Cookie field over
4096 bytes, and once the jar is full it ignores further new or growing cookies
while the retained ones keep working; deleting (expiring) a cookie is always
accepted. Cookie limits never fail the check itself, so an endpoint that sends
large authentication cookies still reports its real status. Ordinary
replacements and redirect sessions remain supported.

### JSON-metrics evaluation work and evidence

The Rust executor refuses configurations exceeding 256 metric rules, 16,384
cumulative UTF-8 path bytes, or 65,536 expected-value work bytes before cloning
rules or requesting HTTP. Expected values admit at most 8192 nodes and depth 64;
keys/strings charge UTF-8 bytes, scalar values charge eight bytes and large
integers conservatively charge their bit count. Limits are cumulative across
rules. Refusal returns `configuration_error`; split oversized configurations. The
dashboard's JSON-metrics form applies the same limits when a check is saved and
reports `metric checks exceed the evaluation work limit`.

All failure paths, expected values and actual values share the 16,384-character
diagnostic budget. Each field retains at most 200 characters plus an ellipsis;
`path_truncated`, `expected_truncated` and `actual_truncated` identify omissions.
Every failed rule keeps a record and severity, even after evidence is exhausted,
so failure totals and worst status remain exact. The summary is at most 4096
UTF-8 bytes and keeps severity counts with `[paths omitted]` when needed. For
admitted configurations the serialized failure evidence and summary stay below
512 KiB, including JSON escaping and omission metadata.

### Cleaning legacy check definitions

`uv run src/django/manage.py find_legacy_checks` lists unsupported checks;
`--disable` disables them and `--delete` requires interactive confirmation when
the inventory contains at least one check. If the last candidate is repaired or
removed before it can be inventoried, the command reports no legacy checks and
exits without prompting.
Cleanup rechecks each inventoried definition and supported-type eligibility
inside its write transaction. Edited, repaired or deleted entries are skipped;
new entries require another invocation. Runtime-only agent changes do not
invalidate confirmation. Deleted counts count checks, excluding cascaded results.

For a staged cleanup, preview one service by its database ID (here, 42), then
disable its legacy checks. To remove them later, inventory the same ID again
and confirm the deletion:

```shell
uv run src/django/manage.py find_legacy_checks --service-id 42
uv run src/django/manage.py find_legacy_checks --service-id 42 --disable
uv run src/django/manage.py find_legacy_checks --service-id 42 --delete
```

A check moved to another service after inventory is counted as skipped. An
unknown service ID exits with an error. An existing service with no legacy
checks reports an empty inventory and exits successfully. Omit the filter to
inventory all services.

For an automated inventory, redirect the read-only summary to a file:

```shell
uv run src/django/manage.py find_legacy_checks --summary-json --service-id 42 > legacy-checks.json
```

The JSON array contains one object per observed legacy type, sorted by
`check_type`, with integer `enabled_count` and `disabled_count` fields.
An empty selection returns `[]`. Omit `--service-id` for fleet-wide counts.
The summary is mutually exclusive with `--disable` and `--delete`.

The interactive listing and cleanup inventory read definition/service metadata in keyset batches of 100 up to the
initial highest legacy ID, closing each query before display. An anonymous
on-disk receipt retains only IDs and opaque revisions until confirmation;
credentials and whole model inventories are not spooled. No writes happen before
inventory completes and delete confirmation succeeds. Disable remains
noninteractive.

Each inventory row appears on one line. Check names, check types and service
names display `?` in place of control characters, Unicode formatting characters
and line or paragraph separators. Longer labels show the first 200 characters
followed by a truncation marker. Definition rechecks use the stored values.

Mutation uses batches of at most 100 IDs (smaller for backend parameter limits),
with an independent transaction and definition recheck per batch. Invoke
`--disable` and `--delete` with autocommit enabled on the write database. They
refuse to start inventory or prompt inside a transaction. Listing is available
inside a transaction. SQLite reserves its writer before re-reading definitions.
PostgreSQL locks the selected rows in ID order and skips the reservation write.
Progress reports completed mutations, changed/deleted skips, already-disabled
rows and remaining unprocessed rows. A failed batch rolls back; earlier batches
stay committed and the command exits nonzero with exact completed/remaining
counts. Rerun the inventory to review current definitions before retrying.
Cleanup is deliberately not fleet-wide atomic. Dry runs also use bounded
inventory queries.
