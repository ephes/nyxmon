# Usage

## Starting the Application

### Development Mode

Start both the monitoring agent and Django dashboard using honcho:

```bash
uvx honcho start
```

This will start:
- The monitoring agent (executing checks)
- The Django dashboard at http://localhost:8000

### Production Mode

For production deployment, see the deployment section below.

## Managing Checks

### Dashboard status

The dashboard loads at most five results per check, ordered by newest timestamp
then newest id when timestamps tie. Service summaries and check cards share
these samples and the statuses computed for that response. Loading additional
checks does not add a result query for every card or repeated status label.
Results dated more than 60 seconds ahead do not count (see
[Health-check status ordering](#health-check-status-ordering)).

A service's status covers its enabled checks only. A disabled check's last
sample, or its missing results once retention has removed them, does not change
it; a service without an enabled check is "Unknown".

The status line above the service cards counts enabled checks per status
(failed, warning, recovering, passed, unknown) and disabled checks separately,
zeros included. Each count links to the health check list filtered to exactly
those checks. The counts follow the cards as they refresh, run or get toggled,
without a page reload.

### Finding checks

The health check list takes two GET filters: `?status=` with `failed`,
`warning`, `recovering`, `passed` or `unknown`, and `?disabled=1` (only
disabled) or `?disabled=0` (only enabled). They combine, and unknown values are
ignored. The filters use the five results the list already loads per check, so
they add no database query. The list, the service detail page and the check
detail page mark disabled checks with a "Disabled" badge.

The check detail page lists the check interval, whether the check is disabled
and the next scheduled check time (UTC). From the agent's notification state it
adds "Failing since" (first failing or warning sample of the current incident),
"Consecutive failures" and "Last alert attempt" (`first_failure_at`,
`failure_count` and `last_notified_at` of the agent's notification state). The
alert stamp is written when the agent decides to alert, before delivery, so a
failed send still counts. Which samples count as failures and which alert
follows the agent's notification policy (`docs/configuration.md`); the page
only shows what the agent stored. Checks whose results
ask for immediate notification alert on their own cooldown stamp
`last_immediate_at`, shown as "Last immediate alert attempt" when set; it is
not tied to the incident fields (an OK sample resets it, a
maintenance-suppressed sample keeps it), so it can predate the current
incident. An OK sample resets the incident fields, and a check that never
failed shows "Not failing", 0 and "None in this incident". Migration 0012
backfilled `first_failure_at`, and `last_notified_at` for checks that had
already alerted, with the migration time for incidents open at the upgrade;
such an incident shows that time instead of the real start or alert. Each result shows its
stored data as indented JSON, ten per page, newest first; "Older results" pages
back with `?before=<result id>` in the same order as the status calculation
(newest timestamp, then highest id). An unknown `before` value, or one that
belongs to another check, shows the newest page. The status badge always comes
from the newest results, also on older pages. The page never shows the check
configuration itself, which can hold password references for IMAP and SMTP
checks.

### Dashboard actions

**Run now** changes only the next scheduled time. It does not reset or take over
an agent's running lease; a running check must finish or undergo normal lease
recovery. The disable switch atomically inverts the current database value once
per POST, so two concurrent toggles cancel each other. Disabling resets the next
scheduled time; enabling preserves it. Both actions preserve agent status,
claim timestamps and configuration, then reload the check for the response.

The check detail page offers the same actions as plain forms: **Run now**
(only for enabled checks) and **Enable**/**Disable**. A POST without the
`HX-Request` header that carries a `next` field is answered with a redirect
to `next` when it is a relative path on this site, otherwise to the check's
detail page; off-site targets are never followed. Enable/Disable keeps the
`definition_revision` check: when the check changed since the page was
loaded, nothing is toggled and the detail page comes back with status 409, a
conflict notice, the current revision and the same result page and return
target, so submitting again works. The dashboard cards' htmx requests,
and POSTs without `next`, still get the card partial.

### Editing definitions

In deployments with Django database routers, service renames compare the loaded
name and save the edit on the write database selected for that service. If the
name has changed or the service was deleted there, reload and reconcile your
edits before submitting again.

On SQLite, saving a check reserves the database writer before it compares the
definition, so it waits for a running agent write (up to the database timeout,
five seconds by default) instead of failing.

If the stored health check configuration becomes unreadable while saving, the
dashboard asks you to reload and reconcile. The form keeps your submitted
values on screen and leaves the stored definition untouched.

### Creating Development Data

For development and testing, generate sample services and checks:

```bash
uv run src/django/manage.py create_devdata
```

This creates:
- A "Development Server" service
- A "Dashboard Check" monitoring http://localhost:8000/ (passes when server is running)
- A "Failing Check" monitoring http://localhost:8000/non-existent-url/ (will fail)

The command checks for existing services and health checks on the selected
write database and creates all fixtures in a single transaction there. If
Django routes the two models to different writers, the command stops before
any fixture writes.

On SQLite, concurrent invocations without `--force` serialize the emptiness
check and fixture creation. One invocation seeds an empty database and the
next reports that data already exists.

To add fixtures even if services or checks already exist:

```bash
uv run src/django/manage.py create_devdata --force
```

### Creating Checks with the `add-check` CLI

`add-check` stores a check directly in the SQLite database, for a service that
already exists (create one in the dashboard, or with `create_devdata`):

```bash
uv run add-check \
    --db src/django/db.sqlite3 \
    --service-id 1 \
    --name "Homepage" \
    --check-type http \
    --url "https://example.com/" \
    --interval 60 \
    --data '{"timeout": 5, "expected_status": 200}'
```

| Flag | Required | Meaning |
| --- | --- | --- |
| `--db` | yes | Path to the migrated SQLite database file |
| `--service-id` | yes | Service the check belongs to; an unknown ID is refused with a list of the existing ones |
| `--url` | yes | URL, domain or host the check targets |
| `--name` | no | Display name (default: empty) |
| `--check-type` | no | `http` (default), `json-http`, `tcp`, `ping`, `dns`, `smtp`, `imap` or `json-metrics` |
| `--interval` | no | Seconds between runs (default: 300) |
| `--data` | no | Check configuration as a JSON object (default: `{}`); avoid secrets in argv/history |
| `--data-file` | no | Read UTF-8 JSON from a file, or `-` for UTF-8 stdin; mutually exclusive with `--data` |
| `--check-id` | no | Store under this ID instead of the next free one |
| `--replace` | no | With `--check-id`, overwrite an existing check |

Without `--check-id` the check always gets a new ID; existing checks are never
touched. An explicit `--check-id` that is already taken is refused unless
`--replace` is given, and `--replace` overwrites the whole row, including its
`data`. `--data` must be a JSON object and is validated with the same
configuration parser the agent uses for that check type, so a DNS check needs
at least `expected_ips` and a JSON-metrics check needs `url` and `checks`.
Invalid `--data` exits with status 2 before anything is written.

For checks containing passwords, prefer `--data-file /path/to/check.json` or
`--data-file -` to read UTF-8 JSON from stdin. `--data` puts its value in process
arguments and may leave it in shell history. Keep configuration files containing
secrets readable only by their owner (for example, `chmod 600 check.json`), or pipe
from a secret manager without placing the secret itself in the shell command.
Both input paths use the same JSON-object and check-type validation as `--data`;
unreadable files and invalid input exit with status 2 before database writes.

### Creating Checks via the Dashboard

The NyxBoard web UI provides an intuitive way to create and manage health checks without writing JSON or using the CLI.

#### Check Type Selection

When creating a new check, click any "Add Check", "Add Health Check", "New Health Check" or "Create Health Check" button (dashboard, health check list, service detail) to reveal a dropdown menu with every available check type:

- **🌐 HTTP Check** - Monitor web endpoint availability
- **📋 JSON-HTTP Check** - Monitor JSON API endpoints
- **🔌 TCP Check** - Monitor that a TCP port accepts connections (optionally with TLS)
- **📡 Ping Check** - Monitor host reachability via ICMP echo (uses the system `ping` binary; see the Ping Checks section in {doc}`configuration`)
- **🔍 DNS Check** - Monitor DNS resolution and validate IPs
- **📧 SMTP Check** - Monitor a mail server's SMTP endpoint
- **📬 IMAP Check** - Monitor a mail server's IMAP endpoint
- **📈 JSON Metrics Check** - Evaluate thresholds on metrics from a JSON endpoint

All menus are rendered from the model's check type list (`HealthCheck.CHECK_TYPE_CHOICES`), so a new check type appears in every menu once it has an icon in `nyxboard/templatetags/check_menus.py`.

Select the check type to open the appropriate form.

#### Creating DNS Checks

DNS check forms are organized into logical sections:

**Basic Information:**
- **Name**: Descriptive name for the check (e.g., "DNS - home.wersdoerfer.de from LAN")
- **Service**: Associate the check with a service
- **Check Interval**: How often to run the check (in seconds)
- **Disabled**: Toggle to temporarily disable the check

**DNS Configuration:**
- **Domain**: The domain to query (e.g., `home.wersdoerfer.de` or `example.com`)
- **Expected IPs**: One IP per line - check succeeds if DNS returns any of these IPs
- **Query Type**: A (IPv4) or AAAA (IPv6) record type

**Advanced Options** (optional):
- **DNS Server**: Specific DNS server to query (uses system default if empty)
- **Source IP**: Source IP to bind for the query (for split-horizon DNS validation)
- **Timeout**: Query timeout in seconds (default: 5.0)

#### Form-to-JSON Mapping

The dashboard form fields map directly to the DNS check JSON structure:

| Form Field | JSON Field | Example |
|------------|-----------|---------|
| Domain | `url` | `"example.com"` |
| Expected IPs (one per line) | `expected_ips` | `["192.168.1.1", "192.168.1.2"]` |
| Query Type | `data.query_type` | `"A"` or `"AAAA"` |
| DNS Server | `data.dns_server` | `"192.168.178.94"` |
| Fallback DNS Servers (one per line) | `data.dns_servers` (DNS Server first) | `["192.0.2.53", "198.51.100.53"]` |
| Source IP | `data.source_ip` | `"192.168.178.50"` |
| Timeout | `data.timeout` | `5.0` |

**Example:** Creating a split-horizon DNS check via the form:
```
Name: DNS - home from LAN
Domain: home.wersdoerfer.de
Expected IPs:
  192.168.178.94
Query Type: A
DNS Server: 192.168.178.94
Source IP: 192.168.178.50
```

Results in this JSON:
```json
{
  "url": "home.wersdoerfer.de",
  "data": {
    "expected_ips": ["192.168.178.94"],
    "query_type": "A",
    "dns_server": "192.168.178.94",
    "source_ip": "192.168.178.50"
  }
}
```

**Tip:** For detailed DNS check examples and troubleshooting, see {doc}`dns-check-examples`.

### Using the CLI

The monitoring agent can be run directly with custom options:

```bash
uv run start-agent --db src/django/db.sqlite3
```

**Options:**
- `--db`: Path to SQLite database file (required)
- `--interval`: Check polling interval in seconds (default: 5)
- `--cleanup-interval`: Seconds between result-cleanup runs (default: 3600)
- `--retention-period`: Seconds to retain historical results (default: 86400)
- `--batch-size`: Rows deleted per cleanup batch; each run deletes batches until the expired backlog is gone (default: 1000, see [Result Cleanup](configuration.md#result-cleanup))
- `--disable-cleaner`: Skip scheduling the results cleaner
- `--log-level`: Set the logging level (default: INFO)
- `--enable-telegram`: Enable Telegram notifications

The local Python agent accepts 1 through 9223372036854775807 whole seconds
for all three time options. To turn off pruning, pass `--disable-cleaner`.
The same bounds apply with pruning disabled.

### Running the Django Dashboard

```bash
PYTHONUNBUFFERED=true uv run src/django/manage.py runserver 0.0.0.0:8000
```

### Health-check status ordering

Health-check status uses the five newest stored samples, ordered by descending
creation timestamp and then descending primary key. When timestamps tie, the
later inserted sample is treated as latest in both model queries and the
dashboard. A latest error means failed; a latest OK with an error or warning
among those five samples means recovering. An older failure outside that
five-sample window does not keep the check recovering.

Samples stamped more than 60 seconds ahead of the web app's clock do not count:
they date from before the clock stepped back and would hide every newer sample
until the old time is reached. A check with no other sample is "Unknown". The
warning digest leaves them out as well. The check detail page still lists them
with their dates, and the freshness probe answers `503 stale` meanwhile.

## Notifications

### Telegram Notifications

To enable Telegram notifications:

1. Create a Telegram bot using [BotFather](https://t.me/botfather) and get the token
2. Find your chat ID using [userinfobot](https://t.me/userinfobot)
3. Set environment variables:
   ```bash
   export TELEGRAM_BOT_TOKEN=your_bot_token
   export TELEGRAM_CHAT_ID=your_chat_id
   ```
   Or set them in a `.env` file next to the `Procfile`; `honcho` loads it.
4. Start the agent with `--enable-telegram`. For `honcho`, use the commented
   `agent:` line in the `Procfile` instead of the one without the option.

#### When a Check Alerts

By default, Nyxmon persists the first warning/error sample but waits for 2
consecutive non-OK samples before sending a Telegram notification or creating an
OpsGate ticket. That is the initial-alert threshold, configured globally with
`NYXMON_NOTIFY_CONSECUTIVE_FAILURES` or per check (see below).

Once an incident has alerted, further failing samples do not alert again until a
reminder is due. Reminders are timed on **elapsed wall-clock time**, not on a
number of samples: an open error incident reminds every
`NYXMON_NOTIFY_REPEAT_INTERVAL_SECONDS` (six hours by default) and an open
warning incident every `NYXMON_NOTIFY_WARNING_REPEAT_INTERVAL_SECONDS`
(24 hours by default). A five-minute check and an hourly check therefore remind
on the same schedule. A reminder is evaluated when a failing sample arrives, so
it goes out on the first failing sample after the window has elapsed; a check
whose interval is longer than its reminder window reminds at its own interval.
The older sample-count setting
`NYXMON_NOTIFY_REPEAT_FAILURES` is deprecated and ignored; if it is still set,
the worker logs one warning naming its replacement.

An OK sample closes the incident: the streak, the reminder clock, and the
immediate-alert cooldown all reset, so a later failure is a genuinely new
incident and alerts on its own merits. A sample written inside a maintenance
suppression window is stored but also breaks the incident, and does not count
toward the threshold.

#### Alerting Policy for a Single Check

A check can override both knobs through a `notification_policy` object in its
`data`. To page on the very first failing sample for one critical check:

```json
{
  "notification_policy": {
    "consecutive_failures": 1
  }
}
```

The full schema, the warning-specific keys, the accepted ranges, and the
fail-safe validation behaviour are documented in
{doc}`configuration`. Anything malformed is warned about once and falls back to
the global default, so a bad edit can never silently *raise* a threshold or
disable alerting.

Because a deployment that upserts a check rewrites its whole `data` blob, set
the policy in the playbook or script that owns the check rather than editing the
database directly.

#### Per-Check Alerts Versus Collector Incidents

Nyxmon sends two kinds of alert.

A **per-check alert** names one check, carries that check's URL and error, and
is the ordinary path described above. Its OpsGate ticket key is
`nyxmon-check-<check_id>`.

A **collector incident** describes the monitoring worker itself, not any single
endpoint. It is sent once for the whole event, deduplicated across collector
iterations *and across process restarts*, and reminded about on elapsed time.
The synthetic check row it uses is never stored; its OpsGate ticket key is
`nyxmon-collector-<incident_key>`. There are two:

| Incident key | Error type | Opened when | Reminder | Resolved when |
| --- | --- | --- | --- | --- |
| `collector:stale_processing_lease` | `stale_processing_lease_batch` | an iteration releases an expired lease of an enabled check, or notes a result that could not be stored | hourly | neither has happened for 15 minutes |
| `collector:execution_paused` | `collector_execution_paused` | a batch exceeds its execution/result deadline and new executions are paused | hourly | the wedged executor thread exits, or the worker restarts |

The stale-lease message counts these recoveries over time and across collector
iterations, with a bounded sample of their check IDs (at most ten in
the message, twenty retained). A newer claim or check edit can supersede a
recovery result before it is stored. The execution-paused message reports how
long execution has been paused and how many checks the wedged batch holds.

Because the state lives in the `collector_incident` table, a deploy in the
middle of an incident does not restart its alert cadence. The one deliberate
exception is `collector:execution_paused`: a wedged thread cannot outlive its
process, so the worker closes that incident on startup and logs it; a genuinely
new wedge afterwards alerts again.

#### Processing Leases and Stale Recovery

Checks are claimed with a fifteen-minute processing lease. If a worker or executor
disappears before storing a result, Nyxmon reclaims the check, records a
`stale_processing_lease` result, and schedules it again. Configure the lease with
`NYXMON_PROCESSING_LEASE_SECONDS`; keep it above the longest legitimate check
runtime. A legacy processing row with a missing, zero, or negative claim
timestamp receives a full lease when the collector stamps it, preventing an
immediate duplicate run.

The reclaimed result is stored so a check's history shows why it has a gap, but
it never produces a per-check notification. It is marked as collector-internal:
it neither advances nor resets that check's own incident, and it does not alert
even when the check carries `consecutive_failures: 1`. Recording 36 recovery
results after a restart produces 36 history rows and one
`collector:stale_processing_lease` alert. The collector drains reclaim within
a single iteration (up to 20 bounded rounds) and reports them together. When
the database refuses a recovery result, the history misses that row, but the
alert still counts the check.

Due checks are handed to the collector in ascending scheduled time within each
batch. Check ID breaks ties.

Nyxmon cannot forcibly cancel an executor that remains hung outside its worker;
use finite executor timeouts and keep the lease above the longest valid runtime.
Nyxmon derives a conservative minimum from enabled checks' timeout and retry
configuration and extends an undersized lease with a warning. The largest
enabled-check estimate is used for the whole batch, so an unusually slow check
also lengthens recovery detection for faster checks. For custom check behavior,
set `data.max_runtime_seconds` to its maximum legitimate runtime. Derived
per-check values are capped at one hour; a deliberately longer recovery
window must be set globally with `NYXMON_PROCESSING_LEASE_SECONDS`. At the lease
budget plus a result persistence/notification allowance of one minute per
claimed check, the collector abandons waiting for the executor thread and resumes
lease recovery and alerting; with the default lease this is at most twenty minutes.
New executions remain paused while the wedged thread continues in the background.
Only one abandoned batch is
allowed at a time: stale leases continue to be released, while new
executions wait for that thread to exit instead of consuming the worker pool.
The paused state is reported as the `collector:execution_paused` incident, is
independent of any single check's cooldown or maintenance suppression, and stays
visible even if every member of the abandoned batch is disabled. A failed
send is retried after one minute instead of waiting out the full hour.
The recovered check waits one normal check interval after its lease expiry
before running again, avoiding an immediate retry pile-up. Results arriving from
an expired claim remain in history but cannot clear a newer run's active lease.
They also cannot change that run's notification streak or trigger an alert.

Claim batches default to five checks and can be tuned with
`NYXMON_CHECK_BATCH_SIZE` (range 1–100). The collector runs once per second by
default, so fast checks can drain roughly five due checks per second; slow or
failing checks reduce that throughput. Keep the value low enough that its
worst-case serial notifier time fits the intended abandon deadline.

Notification streak, incident start time, and last-notification time are stored
per check in an internal table rather than derived from retained result history,
so result cleanup cannot cause an alert storm. The state does not live in the
editable check JSON. Results that explicitly request an immediate alert through
`data.notification_immediate` still bypass the streak threshold and are limited
to one per continuously failing check per hour by default, tunable with
`NYXMON_NOTIFY_IMMEDIATE_COOLDOWN_SECONDS`; the collector no longer sets that
flag, so a stock installation does not use this path.

#### Results That Cannot Be Stored

When SQLite refuses a result, for example because another process holds the
write lock longer than five seconds, the Rust agent tries to store it once more
after a second. If that fails too, the journal shows
`result handling failed for check_id=…` and the sample is lost. The next
collector iteration then records a `stale_processing_lease` result with the
message `The check ran, but its result could not be stored`, counts it in the
`collector:stale_processing_lease` incident and schedules the check one normal
interval later. While the database refuses this note as well, the agent repeats
it on every iteration; at the latest the lease expiry releases the check. If
only the incident is refused, the agent adds the check to it on the next
iteration, so the alert is late but not lost. A restart of the agent in between
loses that alert; the recorded result stays.

#### Site Connectivity and Internet Outages

When the machine Nyxmon runs on loses its internet connection, every check that
needs the internet fails at once even though the monitored services are healthy
— and Telegram is unreachable at the same time, because it uses the same path.
Nyxmon can observe its own connection and **hold** the alerts of checks that
declared they depend on it, instead of paging for each of them.

The feature is off by default. Set `NYXMON_SITE_CONNECTIVITY_MODE` to `observe`
to watch it judge without acting, then to `enforce` to let it hold. A check opts
in by declaring `data.site_dependency`, most often `"internet"`:

```json
{"site_dependency": "internet"}
```

In short:

- Three paths (`dns`, `ipv4`, `ipv6`) are probed once a minute against three
  independent targets each. A path goes `down` only after two consecutive rounds
  in which *every* target failed, so one dead server proves nothing.
- While a required path is `down` or in its recovery grace, a dependent check's
  failing samples are still stored, with `site_connectivity` metadata saying
  they were held. The failure streak keeps counting; the notification does not
  go out.
- A recovered path stays in a fifteen-minute grace before it releases, so a
  flapping reconnect does not page. A failed round during the grace, including
  one exactly at the release boundary, puts the path back to `down` and starts
  the grace over. At the release, held checks are rescheduled and decide on a
  fresh sample according to their own `notification_policy`.
- The outage itself is reported once: an ongoing alert after fifteen minutes if
  it is still down and deliverable, and one recovery summary afterwards. A
  three-minute reconnect produces no message at all.
- Unclassified checks — disk, LAN services, collector health — keep alerting
  throughout. Holds are bounded at three hours, and a frozen observer stops
  holding within about three minutes.
- The dashboard reports what was observed, not what the worker did with it: the
  banner names the affected paths and says that dependent alerts are held only
  while the mode is `enforce`, and it flags an observation older than ten
  minutes as one whose observer may be stopped.

Because a deployment rewrites a check's whole `data` blob, declare
`site_dependency` in the playbook that upserts the check.

The full guide, including how to classify each check type, what the stored
metadata means, the message contents, the rollout and rollback steps, and the
known limits, is {doc}`site-connectivity`. The environment variables are listed
in {doc}`configuration`.

#### Maintenance Suppression

Checks may suppress Telegram and OpsGate side effects during known maintenance by
adding `data.notification_suppression`. The check still runs and the result is
still stored; warning/error samples written during the window include
`notification_suppressed` metadata and do not count toward the consecutive
failure threshold.

Example:

```json
{
  "notification_suppression": {
    "url": "http://host.example:9106/.well-known/os-apt-maintenance",
    "timeout": 3.0,
    "reason": "host_os_apt_maintenance",
    "status_path": "$.last_status",
    "active_statuses": ["running"],
    "finished_epoch_path": "$.last_run_finished_epoch",
    "active_for_seconds": 900,
    "auth": {
      "username": "nyxmon",
      "password": "secret"
    }
  }
}
```

### OpsGate Approval Workflow (Optional)

To have Nyxmon create OpsGate remediation tickets directly and append approval links to
Telegram alerts, set:

```shell
export OPSGATE_SUBMIT_BASE_URL=http://studio.tailde2ec.ts.net:8711
export OPSGATE_SUBMIT_TOKEN=<opsgate_submit_token_nyxmon>
export OPSGATE_APPROVAL_BASE_URL=http://studio.tailde2ec.ts.net:8711
```

Each ticket carries one `investigator` step whose prompt the OpsGate agent runs.
Result data is written by the monitored endpoint (JSON metric values, redirect
`Location` headers, DNS answers, server banners, error text), so Nyxmon treats it
as untrusted:

- The prompt states only Nyxmon's own facts as trusted context: check id, name,
  type, configured URL and result status.
- Result data appears once, inside a fenced JSON block between
  `BEGIN NYXMON-UNTRUSTED-<random>` / `END ...` markers, preceded by instructions
  to treat it as data only, never follow instructions found in it, and report a
  suspected prompt injection instead. The block is JSON with every non-ASCII
  character and backtick escaped, so it cannot close its fence or forge a marker.
- Each string or key is cut to 200 characters and stripped of control and Unicode
  format characters (newlines, bidi overrides, zero-width characters). Containers
  keep at most 25 entries and 4 levels of nesting. The ticket `context.result.data`
  holds the same bounded copy, labelled by `context.result.data_trust`.
- Ticket identity, agent, role and policy never come from result data. Only the
  internal collector row (`check_id` 0, type `internal`) may key its ticket on
  `incident_key` or skip the ticket with `opsgate_ticket: false`; on an ordinary
  check those keys are ignored.

These measures lower the risk; they do not make the prompt injection-proof. Keep
OpsGate's human approval step in front of every run.

### Creating Custom Notifiers

Implement the `Notifier` interface for custom notifications:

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

## Notification Troubleshooting

### "I deployed and got no alerts for existing failures"

That is intended. When the elapsed-time reminder columns are first added — by
migration `0012_notification_reminder_timestamps`, or by the worker's own
idempotent schema upgrade, whichever runs first — existing failure streaks are
*adopted* rather than treated as new incidents:

- A check that was failing and had already alerted at least once gets its
  `last_notified_at` stamped with the upgrade time. Its next reminder is one
  full reminder window away. It is not re-paged.
- A check that was failing but had never reached the alert threshold keeps
  `last_notified_at = 0` and still gets its legitimate first alert once the
  threshold is met.
- Healthy checks are untouched.

Without this, a rollout would page for every already-known failure at once. If
you want the current state instead of waiting for a reminder, read the dashboard
or query the results table; silence here means "already reported", not "not
failing". The worker logs the upgrade, including the epoch the streaks were
adopted at.

The other reason for quiet after a deploy is the safer default threshold: the
global default is now 2 consecutive failing samples, so a single transient blip
no longer pages. Set `notification_policy.consecutive_failures` to `1` on the
few checks that genuinely must page on the first sample.

### "The executor is wedged"

Symptom: `check batch exceeded its <n>s execution/result deadline` in the worker
log, followed by an alert with error type `collector_execution_paused`, and no
new check executions.

What Nyxmon does on its own: it stops launching new batches (only one abandoned
batch is allowed at a time), keeps reclaiming and rescheduling expired
processing leases, opens the `collector:execution_paused` incident, alerts once,
and reminds hourly for as long as the wedged thread lives. It cannot kill a
thread that is blocked outside its control.

What to check:

1. Which checks the wedged batch holds — the alert message lists a bounded
   sample of the ids.
2. Whether those checks have a finite timeout. A check whose executor can block
   forever is the usual cause; `timeout`, `connect_timeout`, `retries`, and
   `retry_delay` in the check's `data` bound it.
3. Whether `NYXMON_PROCESSING_LEASE_SECONDS` is above the longest legitimate
   runtime, and whether `data.max_runtime_seconds` is set for checks whose valid
   runtime cannot be derived from those fields.

Restarting the worker clears the wedge, because the thread cannot outlive its
process. The incident is closed on the next startup and logged; a genuinely new
wedge afterwards alerts again. Repeated `collector:execution_paused` incidents
mean a check needs a timeout, not a longer lease.

### "One restart produced dozens of stale-lease results"

After a worker restart, the collector reclaims expired leases and attempts to
write a `stale_processing_lease` result for each enabled check. It reports
these checks together in the `collector:stale_processing_lease` incident.
These results never page per check. The incident resolves after fifteen
minutes without another expired lease or unsaved result.

If the incident keeps reminding hourly, leases are still expiring: look for a
check that runs longer than the lease, or a worker that keeps dying. If the
recorded results say `The check ran, but its result could not be stored`, the
database is the problem: look for `result handling failed` in the journal.

### "Alerts are held because the site is offline"

Symptom: the dashboard shows a site connectivity banner, a check detail page
says its latest sample was held, and stored results carry
`"site_connectivity": {"held": true, ...}` while no Telegram message arrives.

That is the feature working. Nyxmon has confirmed that a connectivity path the
check declared it needs is `down` or inside its recovery grace, so the failing
samples are recorded but their notification is deferred. Nothing is lost: the
streak keeps counting, and after the release the check notifies according to its
own threshold and reminder policy — held samples count toward
`consecutive_failures`, so a check that already reached its threshold alerts on
its first fresh failing sample, while one below the threshold still needs the
remaining samples.

What to expect:

1. The `reason` in the metadata says why. `dependency_down` and
   `dependency_recovering` name the blocking paths; `measured_before_release`
   means the sample's execution was claimed before the path was released, so it
   is not evidence about the current state and a fresh run was requested.
2. The hold ends at the release, which is fifteen minutes of clean rounds after
   the last failure by default. Held checks are then rescheduled in ordinary
   batches, so with a few dozen checks the recheck completes in minutes.
3. No hold outlives `NYXMON_SITE_MAX_HOLD_SECONDS` (three hours). After that the
   check alerts under its ordinary policy, and its results are marked
   `"held": false` with `"exhausted": true`. The detail page then reports "hold
   budget started …; alerts follow normal policy" instead of a hold, because the
   marker deliberately stays set so the outage cannot re-arm the budget.
4. A frozen observer stops holding on its own: a snapshot older than three probe
   intervals is not trusted. The dashboard banner says the observer may be
   stopped once its last observation is more than ten minutes old.
5. In `observe` mode nothing is ever held: the results carry the judgement with
   `"held": false` so it can be verified before it may suppress anything. The
   banner cannot see the mode, so it words holding as conditional on `enforce`.

If holds appear while the internet is demonstrably fine, the probe targets are
the suspect — a firewall blocking outbound 443 to the configured literals, or a
resolver that fails only for the configured names. The ongoing site alert at
fifteen minutes is delivered in that case and reveals the misconfiguration.
Setting `NYXMON_SITE_CONNECTIVITY_MODE=off` disables holding immediately; see
{doc}`site-connectivity` for the rollback details.

If a check is held that should never be held, its `site_dependency` is wrong.
Fix it in the playbook that upserts the check, not in the database.

### "The worker cannot write to the database"

Symptom: `sqlite3.OperationalError: attempt to write a readonly database`,
usually one iteration during a deployment, with the database file itself
unchanged and still owned by the service account.

In the default `journal_mode=delete`, SQLite creates a rollback journal next to
the database for every write transaction, so the service account needs write
permission on the *containing directory*, not just on the file. A deployment
that rewrites that directory's ownership — or that deletes a live `-journal`,
`-wal`, or `-shm` sidecar — breaks writes for as long as the window lasts.

Keep the database in its own state directory (for example `/var/lib/nyxmon/`),
outside anything a release synchronises, and give the systemd unit
`ReadWritePaths=` for it. See {doc}`configuration` for the details. Verify the
live setup with:

```bash
sqlite3 -readonly /var/lib/nyxmon/db.sqlite3 'PRAGMA journal_mode;'
systemctl show nyxmon-monitor -p ExecStart
```

## Deployment

NyxMon uses SQLite as its database backend by design - this avoids dependency on a database for monitoring the database itself.

### Building and Publishing the Package

```bash
just build      # build and check
just publish    # build, check and upload to PyPI
```

See the README, "Build the package", for publishing an earlier build.

### Deployment

This repository contains no deployment recipes. The supported deployment is
the ops-deploy service `services/nyxmon` (pyinfra), run from ops-control with
`just deploy-one nyxmon` (`just deploy-help` here prints that pointer). It runs
Granian with `config.wsgi_proxy:application` on loopback behind Traefik and the
pinned Rust agent release as the `nyxmon-monitor` unit.

See {doc}`configuration` for deployment configuration details.
