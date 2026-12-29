# IMAP Check Examples

Use the `imap` check type to verify that expected messages arrive and can be cleaned up. Typical use: inbound flow for mail monitoring (`[nyxmon-outbound]` subjects forwarded to a local mailbox).

```python
from nyxmon.domain import Check, CheckType

check = Check(
    check_id=202,
    service_id=1,
    name="Inbound mail flow (local)",
    check_type=CheckType.IMAP,
    url="imap.example.com",  # shown in the dashboard
    check_interval=900,
    data={
        "host": "imap.example.com",  # required: the server to connect to
        "port": 993,
        "tls_mode": "implicit",  # "implicit", "starttls", "none"
        "verify": True,  # default; False skips certificate/hostname checks
        "username": "monitor@example.com",
        "password": "<mail password>",
        "folder": "INBOX",
        "search_subject": "[nyxmon-outbound]",
        "max_age_minutes": 120,
        "delete_after_check": False,
        "no_recent_message_severity": "warning",
        "timeout": 30,
        "retries": 2,
        "retry_delay": 10,
    },
)
```

Behavior:
- Connects with the chosen TLS mode (implicit/starttls/none), logs in, and selects `folder`.
- Implicit TLS and STARTTLS verify the server certificate chain and hostname against the system trust store before the password is sent. `verify` defaults to `true`; set it to `false` only for a server with a self-signed certificate. That disables both checks and logs a warning on every connection, and the login password is then exposed to a man-in-the-middle. A certificate failure is reported as `error_type="tls_error"` and is not retried.
- Searches undeleted messages matching `search_subject`, filters to those newer than `max_age_minutes`.
- Uses UID SEARCH/FETCH/STORE so another client expunging mail cannot shift the selected identity. A UID that disappears before FETCH is treated as missing.
- The production Rust agent pins the positive 32-bit UIDVALIDITY returned by SELECT. Missing/invalid generation evidence, or an intervening changed value, returns nonretryable `invalid_mailbox_generation` before cleanup. Invalidations remain latched even if the server later announces the original value. A NOOP round trip drains pending status after FETCH. Rust then requires a successful, valid CAPABILITY response before STORE. Message ages and UIDVALIDITY are rechecked before STORE, and UIDVALIDITY is checked again before UID EXPUNGE. A generation change reported during STORE cannot undo that STORE, but prevents EXPUNGE. This relies on the server reporting generation changes truthfully and before the next destructive command; it is not an external atomic check-and-delete guarantee. Read-only scans do not require UIDVALIDITY.
- Rust validates all matching FETCH records for each requested UID as one observation. Duplicate INTERNALDATE values are accepted when they parse to the same instant; conflicting instants, or an unparseable date next to a valid one, return nonretryable `incomplete_scan` before health success or any cleanup, in either response order. Records for the UID without any INTERNALDATE (for example an unsolicited FLAGS update) are not date observations and are ignored, unlike the retired Python agent, which used only the first matching record. Unsolicited UIDs remain ignored.
- On success returns stable mailbox UIDs in `matched_uids` and `latest_internaldate`. `delete_after_check` defaults to true: matched messages are marked `\Deleted` and permanently removed only by UID EXPUNGE when the server advertises UIDPLUS. Without UIDPLUS they remain marked deleted (excluded from subsequent searches) until mailbox-side cleanup. Nyxmon never issues mailbox-wide EXPUNGE, preserving unrelated deleted mail. Set `delete_after_check` to false to retain matches without marking them.
- If Rust receives confirmation that STORE set the deletion flag but cannot confirm UID EXPUNGE, it returns a warning with `error_type="imap_cleanup_failed"`, `cleanup_stage="flags_set"`, `matched_uids` and `latest_internaldate`. The warning follows the normal notification policy and applies independently of `no_recent_message_severity`. Nyxmon does not retry the mutation within the check. Later searches exclude messages whose deletion flag is still set.
- Failures surface as `error_type` values such as `no_recent_message`, `tls_error`, `timeout`, `request_error`, `execution_error`, `incomplete_scan` (more than 256 matching UIDs or more than 8 MiB of FETCH replies; nothing is deleted) or `invalid_message_date` (INTERNALDATE more than 60 seconds in the future; nothing is deleted, not retried); retries/backoff apply only to empty recent-message searches, before `no_recent_message` is returned.
- `no_recent_message_severity` defaults to `critical`; set it to `warning` for third-party forwarded loopbacks where missing fresh mail means the forwarding path is stale but local IMAP/auth/connectivity should not page.

Tips:
- Use an app password and store it as `password`. The agent resolves no secret references: with only `password_secret` set the login fails.
- Pair with the SMTP check that sends `[nyxmon-outbound]` messages; IMAP retries briefly for a just-sent loopback before returning `no_recent_message`.
- Keep `max_age_minutes` aligned with the SMTP check’s interval + expected delivery delay (consider greylisting on first contact).
- For forwarded loopback checks where delivery can jitter, keep `delete_after_check` disabled and use mailbox-side retention cleanup so one delayed cycle does not remove the evidence needed by the next poll.
- The subject is searched as one quoted literal with quotes and backslashes escaped. It must be printable ASCII: control characters and non-ASCII subjects fail with `execution_error` before SEARCH.

Pairing guidance:
- Use the same `subject_prefix` in SMTP and `search_subject` in IMAP.
- If you forward via Gmail, deliveries may be delayed or skipped; retries and a freshness window well above the poll interval, such as 120 minutes for a 15-minute poll, cover multi-probe forwarding gaps.
- For Gmail-forwarded loopbacks, consider `no_recent_message_severity: "warning"` and keep a separate Gmail-independent inbound check critical.
- IMAP deletes matched messages when `delete_after_check` is true, so SMTP should continue sending at least once per interval to keep IMAP green.

Configuration validation:
- `delete_after_check` accepts only a boolean (`true`/`false` in JSON), defaulting
  to `true` when omitted. Strings such as `"false"`, numbers, null and containers
  are rejected; use explicit `false` to preserve mail.
- `port` must be an integer from 1 to 65535; `retries` an integer from 0 to 100;
  `max_age_minutes` an integer from 1 to 525600 (one year).
- `timeout` must be a finite number greater than zero and at most 300 seconds;
  `retry_delay` must be a finite number from 0 to 300 seconds.
- Numeric strings, booleans, null, containers, NaN and infinity are unsupported.
  These limits bound retry work and datetime/socket calculations. Invalid values
  produce `configuration_error` before creating a session or changing mail.
