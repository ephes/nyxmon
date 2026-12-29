# NyxMon Documentation

Welcome to the NyxMon documentation. NyxMon is a minimalistic monitoring application for services and health checks, designed with a clean architecture approach and SQLite as its storage backend.

## Quick Start

NyxMon runs from a checkout of the repository; you need git and
[uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/ephes/nyxmon.git
cd nyxmon
uv sync
uv run src/django/manage.py migrate
uvx honcho start
```

Open the dashboard at <http://localhost:8000>, add a service and then a check
for it. To see something right away, run
`uv run src/django/manage.py create_devdata` in a second terminal; the first
results appear after about a minute.

```{note}
For the development setup and what the PyPI package is for, see {doc}`installation`.
```

## Key Features

- **Event-Driven Architecture**: Built on a message bus pattern with commands and events
- **Multiple Check Types**: HTTP, JSON-HTTP, JSON metrics, TCP, DNS, SMTP, IMAP and ping checks
- **Django Dashboard**: Web interface for monitoring and configuration
- **Telegram Notifications**: Optional notifications for check failures
- **SQLite Backend**: Deliberate choice to avoid database dependencies for monitoring
- **Async Check Runner**: Efficient concurrent check execution

## Contents

```{toctree}
:maxdepth: 2
:caption: Guides

installation
usage
configuration
site-connectivity
dashboard-components
dns-check-examples
smtp-checks
imap-checks
json-metrics-check-examples
```

```{toctree}
:maxdepth: 2
:caption: Architecture

Architecture
async-check-runner
concurrency-overview
agent-rs
```

```{toctree}
:maxdepth: 2
:caption: Reference

api
```

## Additional Resources

- Source code: <https://github.com/ephes/nyxmon>
- {doc}`Architecture Overview <Architecture>` - detailed system design and component documentation
- {doc}`Async Check Runner <async-check-runner>` - detailed walkthrough of the asynchronous runner implementation
