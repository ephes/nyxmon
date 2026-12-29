# Installation

NyxMon runs from a checkout of the repository. The dashboard's settings,
`manage.py` and the `Procfile` are only there, not in the
[PyPI package](#pypi-package).

## Prerequisites

- git
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Python 3.12 or higher; uv installs it for you
- For the `just` recipes only: [just](https://just.systems/), and
  [rustup](https://rustup.rs) for those that also check the Rust agent
  (`just test`, `just lint`, `just typecheck`)

## Get the Code

```bash
git clone https://github.com/ephes/nyxmon.git
cd nyxmon
```

All commands in this documentation run in this directory.

## Install

To only run NyxMon, `uv sync` is enough; continue with the
[database setup](#database-setup). For development:

1. Install Python (3.12 or higher):
```bash
uv python install
```

2. Create a virtual environment:
```bash
uv venv
```

3. Install dependencies and local packages in editable mode:
```bash
uv sync
```

4. Install pre-commit hooks:
```bash
uvx pre-commit install
```

5. Run tests:
```bash
uv run pytest
```

6. Run static analysis:
```bash
uv run mypy src/
```

## Database Setup

Before running the application, run the database migrations:

```bash
uv run src/django/manage.py migrate
```

This creates the SQLite database file `src/django/db.sqlite3`. The monitoring
agent refuses to start on a database without these migrations.

## PyPI Package

`nyxmon` on PyPI is the library: the dashboard as the Django app `nyxboard`,
and the commands `start-agent`, `add-check` and `show-checks`. Installing it
alone gives you no runnable dashboard. Use it to add the dashboard to a Django
project of your own:

```bash
uv add nyxmon
```

```python
# settings.py
INSTALLED_APPS = [
    # ... Django's default apps ...
    "django_htmx",
    "nyxboard",
]
MIDDLEWARE = [
    # ... Django's default middleware ...
    "django_htmx.middleware.HtmxMiddleware",
]

# urls.py
from django.urls import include, path

urlpatterns = [
    # ...
    path("", include("nyxboard.urls", namespace="nyxboard")),
]
```

Then migrate, and start the agent on the project's SQLite database:

```bash
uv run manage.py migrate
uv run start-agent --db db.sqlite3
```

## Next Steps

See {doc}`usage` for information on running the application.
