# Dashboard components

Run `npm ci && just js-audit && npm test` on Node 22.22.2 or newer. Tests import each registered
production element once in jsdom, use synthetic DOM fragments and fake clocks,
and remove elements before restoring timers and request globals. The regular
`npm test` also runs Playwright Chromium against production Django templates,
shipped HTMX and component modules. Install with `uv sync --frozen` and
`npx playwright install chromium` (Linux CI uses `--with-deps`). All records live
in an in-memory synthetic database; HTTP fixtures never use external services
or accounts. `npm run test:browser` runs the browser gate alone. Progress tests pin the before-start,
halfway, due and overdue percentages, the SVG offset, rounding and timing edits.
Health-check tests exercise observed attributes and the real due event path.

Templates use the autonomous `health-check` and `service-card` tags registered
by the dashboard module, with list-item roles where appropriate. A check's
`status` describes displayed health; `execution-status` preserves the processing
indicator independently. Disabled checks never initiate a component refresh.
Connected checks notify their containing service when inserted or when health
changes; the service recomputes from current siblings, including after a fragment
replacement. Overview cards with the same `service-id` mirror the group status,
including badge and border classes. Only the component owns due dispatch (no
second global or hidden HTMX trigger). The service removes the same listener on disconnect and installs it once on
reconnect. Detached checks do not notify former parents.

The default refresh boundary is HTMX. Duplicate due events issue one request for
the owning check. The card template has to carry `next-check` and
`check-interval` on the `health-check` element itself (not for a disabled check,
which has no schedule): the component copies its
own attributes to the ring and the timer and clears what it does not have.
The request starts one second after the deadline, the pace of the
server-rendered poll of due cards, so a browser clock ahead of the server cannot
cause more than one request per card and second. If a component refresh does not
replace the card, it is repeated every five seconds until it does. JavaScript changes take effect after a later dashboard/static
asset deployment; this work does not deploy them.


## Fetch fallback and clock updates

If HTMX is unavailable, a refresh accepts only an OK, non-redirected response
from the exact same-origin status URL, containing one `health-check` element
with the requested DOM ID and check ID. Whitespace around the fragment is fine.
The fallback streams at most 128 KiB of decoded response bytes, regardless of
Content-Length, before DOM parsing. Overflow cancels/releases the reader.
Invalid responses retain the current check and show a status message with a
manual **Retry status** button, enabled after five seconds. No automatic request
loop is added. Each fallback request has a ten-second deadline covering headers
and response text, one AbortController, and one active owner. Disconnect aborts
and clears its timers; reconnect starts a fresh request after an error or cancelled fetch/HTMX delay.
Successfully replaced nodes retire their request state before disconnect.
Late results from prior requests cannot replace the current check.

Removing card timing, mode or health attributes removes the corresponding child
attributes too. Re-adding valid timing starts the current schedule. Health
removal still notifies the containing service.

Progress rings require a valid timestamp and a positive interval in whole
decimal seconds within the JavaScript safe integer range. Missing or invalid
timing resets the ring to 0% and cancels pending due events.
Progress rings cancel delayed due events on timing/mode edits and disconnect,
and recheck attachment and the current schedule before dispatch. Each schedule
notifies once; reconnect of an overdue normal ring starts a fresh schedule.
In normal mode, the timer requires whole decimal Unix seconds within the
JavaScript Date range. Missing or invalid timestamps clear both labels.
Timer headings update with the countdown at the deadline and at local midnight.
Tomorrow means the next calendar date, including 23/25-hour DST days. Unchanged
heading text retains its DOM node. Tests fix the DST timezone in a child Node
process, independent of the machine's local zone.

## Controls, theme and form navigation

The theme checkbox is named **Dark theme**; checked means dark. Check toggles
are named **Disable check <name>**, where checked means disabled, and run buttons
include the check name. Native checkbox keyboard behavior is retained and
slider decorations are excluded from accessible names.
Theme changes apply to the document and notify components before best-effort
storage/session persistence. Storage denial uses the current in-memory choice;
session failures do not undo it or create an unhandled promise rejection.
Saved preference wins over the system preference at initial load.
Service forms return to service detail when editing and the service list when
creating. Check forms return to check detail when editing, the originating
service when creating there, or the check list for global creation. Back and
Cancel share a Django-resolved destination, including invalid bound POSTs.

## Dashboard evidence

The dashboard, service list and service detail load their services, checks and
up to five recent results per check in one SQLite read snapshot on the database
selected for the service read. Each page renders after the read transaction
closes. A collector completion committed during loading appears with its
updated schedule on a subsequent read.

The dashboard and refreshed cards use the same timing rule. A disabled check
stays in normal mode. An enabled check enters due mode and polls for updates
while processing or when its deadline has arrived. The initial dashboard
evaluates every card at the same reference time.

## Live check interaction

Status, Run now and toggle fragments load the check, its service and up to
five recent results on the database selected for the check read. On SQLite
these reads share one snapshot. Template rendering happens after the read
transaction closes.

A mutating toggle or Run now action owns its card while pending; its controls are disabled and duplicate
card requests are suppressed. A definite 4xx rejection restores the last
confirmed checkbox/text and announces failure. Network, timeout and 5xx outcomes
are uncertain: the browser fetches authoritative card state with GET, never
retries the inversion POST. If that GET fails, Refresh status retries only GET;
changing the check stays disabled until its state is confirmed. Requests have a
ten-second timeout. Other cards remain usable. HTMX's `beforeCleanupElement`
retires only the cleaned card's reservation (child cleanup leaves it intact).
A new card with the same ID starts its own mutation; old responses, reconciliation
continuations and focus callbacks cannot release or alter that newer owner.
Validated mutation/reconciliation swaps still confirm their own replacement.
A successful HTTP status confirms a mutation only after the old card is actually
replaced by one `health-check` with the same DOM ID and `check-id`. Before HTMX
swaps, full pages, empty/multiple fragments and mismatched identities are refused.
The expected identity belongs to the request, including when response headers
try to retarget the swap to another card.
A 204 or other success without replacement follows the same GET reconciliation
path. Reconciliation validates identity and replacement too; an invalid response
keeps mutation controls locked and offers Refresh status. Authentication
`HX-Redirect` responses continue through HTMX navigation without reconciliation.
Per-check controls have stable IDs. HTMX card swaps preserve focused controls
and selection; a removed/disabled action falls back to its labelled card. A
background swap never moves focus from another connected control.
One persistent polite Monitoring updates region announces changed service/check
health with identity. Initial render, unchanged polls, timer ticks and mirrored
service updates do not repeat announcements; simultaneous changes are combined.

HTMX's per-card synchronization marks polls abortable: overlapping polls are
dropped, while a deliberate mutation supersedes an older poll. Mutations use
queue-last and lock native controls, so they do not discard one another's POST
responses. A late pre-mutation poll cannot overwrite confirmed state. Component GETs use the owning card as their HTMX source. Reconciliation
starts after the completed POST releases its synchronization lock.

The pending guard also checks HTMX's request target for body-sourced requests.
Failed status recovery keeps focus on the replacement Refresh status action
when focus belonged to that card, including repeated failures; it never takes
focus back from an unrelated input/card.

A rejected mutation resumes a due component poll that it superseded. Run now
participates in the same pending/error ownership, rather than inheriting a poll
strategy that could silently discard the action.

All private pages and HTMX fragments, including errors, use private/no-store
headers. Deletion requires the current signed definition confirmation; a 409
keeps the definition and results intact and offers a fresh confirmation link.
Service confirmation lists the affected check names and links for review.
List/detail status rendering reuses the dashboard's five-result bounded prefetch
and timestamp/ID tie ordering without a cross-request cache.
