# SMTP Check Executor

NyxMon's SMTP executor sends a real message through an authenticated SMTP relay and marks the check as successful once the server accepts the message after `DATA`.

## Configuration

Store the executor settings in `check.data`:

```python
{
    "host": "smtp.example.com",
    "port": 587,
    "tls": "starttls",                  # "none" | "starttls" | "implicit"
    "verify": true,                     # default; false skips certificate/hostname checks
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

Validation rules:

- `host`, `from_addr`, `to_addr`, and `subject_prefix` are required.
- `tls` must be one of `none`, `starttls`, or `implicit`.
- `verify` must be a boolean when present; it defaults to `true`.
- If `username` is set, `password` must be provided. `password_secret` is accepted as an older name for the same value: it is sent as the password itself, not looked up as a reference.
- `port` must be an integer from 1 through 65535; `retries` must be a nonnegative integer. Booleans are rejected.
- `timeout` must be a finite number greater than zero and at most 300 seconds; `retry_delay` must be a finite number from 0 through 300 seconds. Strings and booleans are rejected.
- `from_addr`, `to_addr`, and `subject_prefix` must be nonempty strings without CR/LF. Display-name addresses such as `Monitor <monitor@example.com>` are supported.
- Invalid numeric/header configuration or message-header construction produces `error_type="configuration_error"` before any SMTP connection.

## Behaviour

- Performs STARTTLS or implicit TLS when requested. Both verify the server certificate chain and hostname against the system trust store before credentials are sent. Set `verify` to `false` only for a server with a self-signed certificate: that disables both checks, logs a warning on every connection, and exposes the password to a man-in-the-middle. A certificate failure is reported as `error_type="tls_error"`.
- Authenticates before sending when credentials are provided.
- Builds subjects as `<prefix> <UTC timestamp> <6-char token>` and returns the token for IMAP correlation.
- QUIT and socket close are best-effort: shutdown failures preserve DATA acceptance or recipient refusal and do not trigger another send.
- The production Rust sender requires three ASCII code digits, CRLF and a space or hyphen separator (a bare terminal code is allowed). Every line of a multiline reply must carry the same code. Malformed or mixed replies close the connection with `smtp_error` before another command; no retry follows.
- Retries on 4xx response errors (greylisting/temporary failures) with configurable backoff, except after partial DATA acceptance. This includes a message whose recipients were all refused with 4xx replies: nobody received it. When the retries are used up, `error_type="temporary_failure"` names every refused recipient and `smtp_code` is the first refusal's. If one of the refusals is permanent (5xx), the result is `smtp_error` without a retry.
- When DATA is accepted for some recipients and others were refused, Rust returns an error with `error_type="partial_delivery"`, `attempts`, the first refused `smtp_code`, `accepted_recipients` (list) and `refused_recipients` (address to `smtp_code`/`response_message` evidence). It never retries the whole message, even for a temporary recipient refusal. SMTP acceptance is relay acceptance, not proof of final delivery. Reconcile refused recipients separately; the retired Python sender is unchanged.
- Fails fast on 5xx errors, auth failures, connection errors, and timeouts.
- Drives the IMAP inbound check: keep `subject_prefix` in sync with the IMAP `search_subject`, and send at least once per IMAP interval so the IMAP check can find a fresh message.

## Integration Test Plan (Mail Monitoring PRD)

1. **Prerequisites**
   - Postfix running on macmini with submission (`587`) and STARTTLS enabled.
   - Monitor mailbox credentials (local `monitor@` + Gmail app password) available in secrets.
   - Postgrey enabled on the edge to exercise greylisting.
2. **Happy-path send**
   - Create a check with the configuration above and set `retries=2`, `retry_delay=5`.
   - Execute once via a quick harness:
     ```bash
     PYTHONPATH=src uv run python - <<'PY'
     import anyio
     from nyxmon.domain import Check, CheckType
     from nyxmon.adapters.runner.executors.smtp_executor import SmtpCheckExecutor

     check = Check(
         check_id=1,
         service_id=1,
         check_type=CheckType.SMTP,
         url="smtp.example.com",
         data={
             "host": "smtp.example.com",
             "port": 587,
             "tls": "starttls",
             "username": "monitor@example.com",
             "password": "<app-password>",
             "from_addr": "monitor@example.com",
             "to_addr": "loopback@example.net",
             "subject_prefix": "[nyxmon-outbound]",
         },
     )

     async def main():
         executor = SmtpCheckExecutor()
         result = await executor.execute(check)
         print(result.status, result.data)
         await executor.aclose()

     anyio.run(main)
     PY
     ```
   - Verify `result.status == "ok"` and Postfix logs show acceptance on `DATA`.
3. **Greylisting path**
   - Enable Postgrey, clear its cache, and repeat. Expect one retry with `error_type="temporary_failure"` on the first attempt and success on the second/third.
   - Confirm the final result reports `attempts` > 1 and includes the correlation token for the IMAP check.
4. **Failure modes**
   - Provide an invalid password to confirm `error_type="auth_error"` and no retries.
   - Stop Postfix to confirm a single `connection_error`.

Record findings in `bd` comments when running these steps against staging/live mail.
