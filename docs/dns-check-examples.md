# DNS Check Configuration Examples

This document provides example configurations for DNS monitoring checks in nyxmon.

## Configuration Structure

DNS checks use the following structure in the `check.data` field:

```python
{
    "expected_ips": ["192.168.178.94"],  # Required: List of expected IP addresses
    "dns_server": "192.168.178.94",      # Optional: DNS server to query (uses system default if not specified)
    # or, instead of dns_server:
    # "dns_servers": ["192.0.2.53", "198.51.100.53"],  # Optional: ordered servers with fallback, see below
    "source_ip": "192.168.178.50",       # Optional: Source IP to bind for the query (not interface name)
    "query_type": "A",                    # Optional: Record type (default: "A")
    "timeout": 5.0                        # Optional: Query timeout in seconds (default: 5.0)
}
```

```{tip}
**Prefer the NyxBoard UI?** The easiest way to create DNS checks is through the web dashboard. See {doc}`usage` → **Creating Checks via the Dashboard** for a visual guide to the DNS check form. The UI handles JSON structure automatically.
```

## Example Configurations

### Basic DNS Check

Query the default system DNS resolver to check if a domain resolves to expected IP:

```python
from nyxmon.domain import Check, CheckType

check = Check(
    check_id=1,
    service_id=1,
    name="Basic DNS - one.one.one.one",
    check_type=CheckType.DNS,
    url="one.one.one.one",
    data={
        "expected_ips": ["1.1.1.1"]
    },
    check_interval=300
)
```

### LAN DNS Check (Split-Horizon DNS)

Check that a domain resolves to the internal LAN IP when queried from a LAN interface:

```python
check = Check(
    check_id=2,
    service_id=1,
    name="DNS - home.wersdoerfer.de from LAN",
    check_type=CheckType.DNS,
    url="home.xn--wersdrfer-47a.de",
    data={
        "expected_ips": ["192.168.178.94"],
        "dns_server": "192.168.178.94",
        "source_ip": "192.168.178.50",  # Must be actual LAN IP of monitoring host
        "query_type": "A"
    },
    check_interval=60
)
```

**Important**: `source_ip` must be an actual IP address assigned to the monitoring host's LAN interface, not the interface name (e.g., not "eth0" or "en0").

### Tailscale DNS Check (Split-Horizon DNS)

Check that a domain resolves to the Tailscale IP when queried from a Tailscale interface:

```python
check = Check(
    check_id=3,
    service_id=1,
    name="DNS - home.wersdoerfer.de from Tailscale",
    check_type=CheckType.DNS,
    url="home.xn--wersdrfer-47a.de",
    data={
        "expected_ips": ["100.119.21.93"],
        "dns_server": "100.119.21.93",
        "source_ip": "100.119.21.50",  # Must be actual Tailscale IP of monitoring host
        "query_type": "A"
    },
    check_interval=60
)
```

### Custom DNS Server

Query a specific DNS server (e.g., Google DNS, Cloudflare DNS):

```python
# Google DNS
check = Check(
    check_id=4,
    service_id=1,
    name="DNS via Google DNS - one.one.one.one",
    check_type=CheckType.DNS,
    url="one.one.one.one",
    data={
        "expected_ips": ["1.1.1.1"],
        "dns_server": "8.8.8.8"
    },
    check_interval=300
)

# Cloudflare DNS
check = Check(
    check_id=5,
    service_id=1,
    name="DNS via Cloudflare - one.one.one.one",
    check_type=CheckType.DNS,
    url="one.one.one.one",
    data={
        "expected_ips": ["1.1.1.1"],
        "dns_server": "1.1.1.1"
    },
    check_interval=300
)
```

### Fallback DNS Servers

List the servers in `dns_servers` to keep a check answering when its first
server is down while another one still serves the zone, for example a primary
`ns1` and a secondary `ns2` of an authoritative zone:

```python
check = Check(
    check_id=6,
    service_id=1,
    name="MX of example.org via ns1, ns2 as fallback",
    check_type=CheckType.DNS,
    url="example.org",
    data={
        "expected_ips": ["mail.example.org."],
        "query_type": "MX",
        "dns_servers": ["192.0.2.53", "198.51.100.53"],
        "timeout": 5.0,
    },
    check_interval=300,
)
```

- The servers are asked in order, each with the full `timeout` (plus the
  resolver's 0.1 s retry backoff before it gives up on a silent server, as
  for a single `dns_server`). Only a timeout
  or a server that cannot be reached at all (every attempt failed with a
  socket error, such as a refused or unreachable connection) moves on to the
  next server.
- Any answer ends the check with that server's result: a wrong answer
  (`resolution_mismatch`), NXDOMAIN, no answer, SERVFAIL or REFUSED is an
  error, and the next server is **not** asked.
- When a later server answers, the result names it in `dns_server` and carries
  a `warning` and the skipped servers in `server_failures`; the agent logs the
  warning as well. The status still follows the answer (OK for a matching
  answer), so watch the warning, or keep a separate check on the first server
  (such as the authoritative DNS check), to notice that it is down.
- When no server answers, the check fails with `error_type` `timeout` (all
  servers timed out) or `unreachable` (at least one could not be reached).
- `dns_servers` is a non-empty list of at most four IP address strings and
  cannot be combined with `dns_server`. A check with `dns_server` (or neither
  field) behaves exactly as before.
- A check may take up to `timeout` times the number of servers (plus about
  0.1 s per silent server); the collector's processing lease budgets for that.

In the dashboard form, enter the first server as **DNS Server** and the others
as **Fallback DNS Servers**, one per line.

### Multiple Expected IPs

Check that DNS returns one of several acceptable IP addresses:

```python
check = Check(
    check_id=6,
    service_id=1,
    name="DNS - CDN with multiple IPs",
    check_type=CheckType.DNS,
    url="cdn.example.com",
    data={
        "expected_ips": [
            "192.0.2.1",
            "192.0.2.2",
            "192.0.2.3"
        ]
    },
    check_interval=300
)
```

The check will succeed if the DNS response contains **any** of the expected IPs.

### Custom Timeout

Set a custom timeout for DNS queries (useful for slow DNS servers):

```python
check = Check(
    check_id=7,
    service_id=1,
    name="DNS with custom timeout",
    check_type=CheckType.DNS,
    url="slow-dns.example.com",
    data={
        "expected_ips": ["192.0.2.1"],
        "timeout": 10.0  # 10 second timeout
    },
    check_interval=300
)
```

### AAAA (IPv6) Record Check

Check IPv6 addresses:

```python
check = Check(
    check_id=8,
    service_id=1,
    name="DNS - IPv6 check",
    check_type=CheckType.DNS,
    url="one.one.one.one",
    data={
        "expected_ips": ["2606:4700:4700::1111"],
        "query_type": "AAAA"
    },
    check_interval=300
)
```

## Using the CLI

You can add DNS checks using the `add-check` CLI tool. `--db` and
`--service-id` are required; each call creates a new check (see the
`add-check` section in {doc}`usage` for all flags). The service has to exist
already; the split-horizon example needs your own names and addresses:

```bash
# Add a basic DNS check
uv run add-check \
    --db src/django/db.sqlite3 \
    --service-id 1 \
    --name "DNS - one.one.one.one" \
    --check-type dns \
    --url "one.one.one.one" \
    --interval 300 \
    --data '{"expected_ips": ["1.1.1.1"]}'

# Add a split-horizon DNS check for LAN
uv run add-check \
    --db src/django/db.sqlite3 \
    --service-id 1 \
    --name "DNS - home from LAN" \
    --check-type dns \
    --url "home.xn--wersdrfer-47a.de" \
    --interval 60 \
    --data '{
        "expected_ips": ["192.168.178.94"],
        "dns_server": "192.168.178.94",
        "source_ip": "192.168.178.50"
    }'
```

## Result Data Structure

### Success Result

When a DNS check succeeds, the result includes:

```python
{
    "resolved_ips": ["192.168.178.94"],
    "query_time_ms": 23,
    "response_code": "NOERROR",
    "questions": ["home.xn--wersdrfer-47a.de. IN A"],
    "rrset": ["192.168.178.94"],
    "dns_server": "192.168.178.94",
    "source_address": "192.168.178.50"  # Only if source_ip was specified
}
```

### Failure Result (Resolution Mismatch)

When resolved IPs don't match expected:

```python
{
    "error_type": "resolution_mismatch",
    "expected": ["192.168.178.94"],
    "actual": ["192.168.178.95"],
    "query_time_ms": 45,
    "response_code": "NOERROR",
    "questions": ["home.xn--wersdrfer-47a.de. IN A"],
    "rrset": ["192.168.178.95"],
    "dns_server": "192.168.178.94"
}
```

### Result with Fallback

When `dns_servers` is set, every result also lists the configured servers, and
the server that produced the result is `dns_server`. After a fallback:

```python
{
    "resolved_ips": ["203.0.113.10"],
    "query_time_ms": 5012,
    "response_code": "NOERROR",
    "questions": ["mx.example.org. IN A"],
    "rrset": ["203.0.113.10"],
    "dns_server": "198.51.100.53",
    "dns_servers": ["192.0.2.53", "198.51.100.53"],
    "server_failures": [{"server": "192.0.2.53", "error": "timeout"}],
    "warning": "Fell back to DNS server 198.51.100.53: 192.0.2.53 timed out"
}
```

When no server answers:

```python
{
    "error_type": "timeout",  # "unreachable" when a server could not be reached
    "error_msg": "No DNS server answered for mx.example.org: 192.0.2.53 timed out; 198.51.100.53 timed out",
    "dns_servers": ["192.0.2.53", "198.51.100.53"],
    "server_failures": [
        {"server": "192.0.2.53", "error": "timeout"},
        {"server": "198.51.100.53", "error": "timeout"}
    ]
}
```

### Failure Result (DNS Error)

When DNS query fails:

```python
{
    "error_type": "nxdomain",  # or "timeout", "no_answer", etc.
    "error_msg": "Domain example.invalid does not exist"
}
```

## Finding Your Source IP

To find the appropriate `source_ip` for your checks:

```bash
# List all network interfaces and their IPs
ip addr show        # Linux
ifconfig            # macOS/BSD

# Find your LAN IP (typically 192.168.x.x or 10.x.x.x)
ip addr show eth0   # Linux - replace eth0 with your interface

# Find your Tailscale IP (typically 100.x.x.x)
tailscale ip
```

Use the IP address shown, not the interface name (e.g., "192.168.178.50", not "eth0").

## Supported Query Types

The following DNS record types are supported via the `query_type` field:

- **A**: IPv4 address (default)
- **AAAA**: IPv6 address
- **MX**: Mail exchange records
- **TXT**: Text records
- **CNAME**: Canonical name
- **NS**: Name server
- **SOA**: Start of authority
- **PTR**: Pointer (reverse DNS)

### Expected values and address families

- `expected_ips` must be a JSON list of strings. A bare string such as
  `"192.0.2.1"` is rejected as a `configuration_error`.
- For `A` checks every expected value must be a literal IPv4 address, and for
  `AAAA` checks a literal IPv6 address. An address of the other family can
  never match the answer, so the dashboard form refuses it and the executor
  reports a `configuration_error` for such a check created through the CLI or
  JSON.
- IP addresses are compared by value, not spelling: `2A01:04F8:0000::0001`
  matches the answer `2a01:4f8::1`. The dashboard stores the canonical
  (lower-case, compressed) form; checks saved earlier in another spelling keep
  matching without any data migration.
- For the other query types (`MX`, `TXT`, ...) expected values are compared as
  exact strings, even when they look like IP addresses.

## Best Practices

1. **Split-Horizon DNS**: Create separate checks for each network context (LAN, VPN, public)
2. **Intervals**: Use shorter intervals (60s) for critical internal services, longer (300s) for external
3. **Multiple IPs**: List all acceptable IPs when using load balancers or CDNs
4. **Timeouts**: Keep timeouts reasonable (5-10s) to avoid blocking other checks
5. **Documentation**: Document why specific source IPs are used in check names

## Troubleshooting

### "Source IP binding failed"

- Ensure the source IP is actually assigned to the monitoring host
- Check that you're using an IP address, not an interface name
- Verify network permissions allow binding to that source

### "DNS timeout"

- Check if the DNS server is reachable
- Increase the timeout value
- Verify firewall rules allow DNS (UDP/TCP port 53)
- If another server serves the same zone, list both in `dns_servers`

### "Resolution mismatch"

- Verify the expected IPs are correct
- Make sure the expected IPs belong to the queried family (IPv4 for `A`,
  IPv6 for `AAAA`)
- Check if DNS records have changed
- For split-horizon DNS, ensure you're querying the correct DNS server with the correct source IP