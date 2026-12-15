# Repository Guidelines

## Project Structure & Module Organization
NyxMon separates the monitoring engine from its Django UI; the architecture is documented in `docs/Architecture.md`.
- `src/nyxmon`: agent code, adapters, and CLI entrypoints (`start-agent`, `add-check`, `show-checks`, `llm-content`).
- `src/nyxboard`: the main Django web UI (templates, views, static assets for NyxBoard).
- `src/django`: only the project wrapper (`manage.py`, settings in `config/settings/`, ASGI/WSGI bootstrap); config glue, no web UI business logic.
- `agent-rs/`: the Rust port of the agent (plan: `agent-rs/PLAN.md`, usage: `agent-rs/README.md`).
- Tests: `tests/unit`, `tests/adapters`, `tests/dashboard`, `tests/e2e`; JS tests via vitest/Playwright (`tests/browser`). Keep new fixtures near their consumers and avoid committing generated artifacts from Django collects.

## Build, Test, and Development Commands
Use the `justfile` as the main entry point (`just --list`); under the hood `uv sync` installs dependencies (default groups `dev` and `dashboard-dev`) and `uv run` executes scripts.
- `just test`: `just check-migrations` (fails when a model change lacks its migration; `makemigrations --check --dry-run`), then `uv run pytest`, `just rs-test`, and `just notification-handoff` (live historical Django DB -> Rust decision journey).
- `just test-one path/to/test_file.py::TestClass::test_function`: single test.
- `just lint`: Ruff pre-commit hooks (`uvx pre-commit run --all-files`), then `just rs-lint`.
- `just typecheck`: `uv run mypy` (files configured as `src/`), then `cargo check` of the Rust agent.
- `just dev-server` starts the Django dev server; `just manage <command>` runs management tasks.
- UI checks (if you touch frontend JS): `npm test` (vitest + Playwright) from the project root.
- Rust agent: `just rs-test`/`just rs-lint`/`just rs-fmt` run its checks alone, `just rs-deny` runs cargo-deny (as CI does). After adding a Django migration, run `just rs-fixtures`: it regenerates the Rust schema contract in `agent-rs/fixtures/schema/` (the schema contract test fails otherwise). Schema changes are Django migrations, never DDL in the Python agent. The other fixtures in `agent-rs/fixtures/` are Rust-owned test data (no generator, no drift test).
- Production runs only the Rust agent: the Python fallback was retired on 2026-10-25, `start-agent` in `src/nyxmon` is no longer deployed (its removal is a separate follow-up).
- Docs (Sphinx): `just docs-build`, `just docs-serve`, `just docs-watch`.
- CI (`.github/workflows/ci.yml`) runs only on manual dispatch: dependency audit, pre-commit, mypy, pytest, `npm test`, and the Rust fmt/clippy/deny/test/release build.

## Coding Style & Naming Conventions
- Python 3.12+ (`requires-python`; `.python-version` and CI use 3.13). Use uv for all package operations.
- Formatting and linting flow through pre-commit using Ruff (`ruff`, `ruff-format`). 4-space indentation, double quotes; snake_case for files/functions/variables, PascalCase for classes; imports grouped stdlib, third-party, first-party.
- Use type hints; use explicit exception handling with appropriate error types; use Python's `logging` module for operational logs; document functions with docstrings (Google style).
- Follow Django best practices; mirror existing naming when adding Django models, forms, or HTMX views inside `src/nyxboard`. Configuration modules in `src/django` should stay lean and declarative.

## Testing Guidelines
Follow the directory structure when adding coverage: name Python tests `test_*.py` and scope fixtures to the closest `conftest.py`. Async tests use `pytest.mark.anyio` (the `anyio_backend` fixture lives in `tests/conftest.py`). End-to-end flows live in `tests/e2e`; keep them deterministic and tag long-running checks appropriately. Before opening a PR, run `just test`; if you modified UI behaviour or web components, add `npm test` to the checklist.

## Commit & Pull Request Guidelines
Recent history favours short, present-tense commit subjects ("Add ops-control…"). Keep the subject under ~70 characters and expand on context in the body when needed. Ensure `pre-commit` passes locally before pushing. PRs should describe the change, call out test results (e.g., `just test`, `npm test`), and attach screenshots for UX updates.

## Deployment
- Deployment lives outside this repository: the ops-deploy service `services/nyxmon` (pyinfra), run from ops-control with `just deploy-one nyxmon`. This repository has no deploy, push or remove recipes (`just deploy-help` prints the pointer, `just logs` is read-only). Mention deployment considerations whenever a change affects what that deploy ships or runs (settings, migrations, the Rust agent release).
- Granian serves `config.wsgi_proxy:application` on loopback behind Traefik; SQLite database, no PostgreSQL.
- Python package: `just build` / `just publish` (`scripts/python_distribution.py`). Rust agent releases: `just rs-release` / `just rs-release-publish` (see `agent-rs/README.md` "Releases").
