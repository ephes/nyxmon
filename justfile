# Justfile for nyxmon project development

# ========= Config (override via .envrc or environment) =========
# Path to your local ops-control clone (deploys and host access live there)
OPS_CONTROL := env_var_or_default("OPS_CONTROL", "/Users/jochen/projects/ops-control")

# Default recipe - show available commands
default:
    @just --list

# ========= Development Commands =========

# Install dependencies
install:
    uv sync

# Package management
add PACKAGE:
    uv pip install {{PACKAGE}}

# Lint code (Python pre-commit hooks, then the Rust agent)
lint:
    uvx pre-commit run --all-files
    just rs-lint

# Type check (mypy, then cargo check of the Rust agent)
typecheck:
    uv run mypy
    cd agent-rs && cargo check --workspace --all-targets --locked

# Run all tests (migration drift gate, Python suite incl. the Rust schema contract test, then the Rust agent)
test:
    just check-migrations
    uv run pytest
    just rs-test
    just notification-handoff

# Local JavaScript advisory gate (includes test tooling)
js-audit:
    npm run audit

# Run the live historical Django DB -> Rust decision journey locally.
notification-handoff:
    NYXMON_TEST_LIVE_HANDOFF=1 uv run pytest tests/dashboard/test_notification_migration_handoff.py -q

# Fail when Django models and migrations have drifted (no migration is written)
check-migrations:
    cd src/django && DJANGO_SETTINGS_MODULE=config.settings.test uv run python manage.py makemigrations --check --dry-run

# Run specific test
test-one TEST_PATH:
    uv run pytest {{TEST_PATH}} -v

# Django management commands
manage *ARGS:
    cd src/django && uv run python manage.py {{ARGS}}

# Run Django development server
dev-server:
    cd src/django && uv run python manage.py runserver

# Database operations
db-migrate:
    @just manage makemigrations
    @just manage migrate

db-shell:
    @just manage dbshell

# Shell access
shell:
    @just manage shell_plus

# Build the wheel and sdist separately, then expose the validated pair
build:
    uv run --frozen python -I scripts/python_distribution.py

# Publish package to PyPI
publish:
    uv run --frozen python -I scripts/python_distribution.py --publish

# ========= Rust agent (agent-rs/, see agent-rs/README.md) =========
# Recipes cd into agent-rs so rustup picks up agent-rs/rust-toolchain.toml.

# Rust agent tests
rs-test:
    cd agent-rs && cargo test --workspace --locked

# Rust agent lint: rustfmt check and clippy with warnings as errors
rs-lint:
    cd agent-rs && cargo fmt --all --check
    cd agent-rs && cargo clippy --workspace --all-targets --locked -- -D warnings

# Rust agent supply-chain check (licenses, advisories, sources; needs cargo-deny, see agent-rs/README.md)
rs-deny:
    cd agent-rs && cargo deny --locked check

# Format the Rust agent
rs-fmt:
    cd agent-rs && cargo fmt --all

# Regenerate the Rust agent's schema contract (agent-rs/fixtures/schema) from the Django migrations
rs-fixtures:
    uv run python agent-rs/fixtures/generate_schema.py

# Release build of the Rust agent for this host
rs-build:
    cd agent-rs && cargo build --release --locked

# Local release build of the current version (agent-rs/README.md "Releases"; publishes nothing)
[positional-arguments]
rs-release *args:
    python3 -I agent-rs/scripts/local_release.py build "$@"

# Tag and publish what `just rs-release` built as GitHub release agent-rs-v<version>, then download and compare
[positional-arguments]
rs-release-publish *args:
    python3 -I agent-rs/scripts/local_release.py publish "$@"

# Release build for macmini (x86_64 glibc) in Docker; output in agent-rs/target/docker-linux-amd64
rs-build-linux:
    docker run --rm --platform linux/amd64 \
      -v "{{justfile_directory()}}/agent-rs:/work" -w /work \
      -v nyxmon-agent-rs-cargo-registry:/usr/local/cargo/registry \
      -e CARGO_TARGET_DIR=/work/target/docker-linux-amd64 \
      -e NYXMON_AGENT_GIT_COMMIT="$(git -C "{{justfile_directory()}}" rev-parse HEAD)" \
      rust:1.99.0-bookworm \
      cargo build --release --locked --target x86_64-unknown-linux-gnu

# ========= Documentation Commands =========

# Build documentation
docs-build:
    uv run sphinx-build -b html docs docs/_build/html

# View documentation locally
docs-serve:
    uv run python -m http.server 8000 --directory docs/_build/html

# Clean documentation build artifacts
docs-clean:
    rm -rf docs/_build

# Check documentation for broken links
docs-check:
    uv run sphinx-build -b linkcheck docs docs/_build/linkcheck

# Watch mode for documentation with auto rebuild
docs-watch:
    uv run sphinx-autobuild docs docs/_build/html

# ========= Production (read-only; deploys run from ops-control) =========
# Deployment lives in ops-control (pyinfra, ops-deploy `services/nyxmon`).
# No recipe here deploys, restarts or removes anything on a host.

# Follow a unit's journal on a host, read-only via ops-control `just logs` (Ctrl-C stops)
logs SERVICE="nyxmon" HOST="macmini" LINES="100":
    cd {{quote(OPS_CONTROL)}} && just logs {{quote(SERVICE)}} {{quote(HOST)}} {{quote(LINES)}}

# Where deploys, restarts and removals live
deploy-help:
    @echo "NyxMon is deployed from ops-control, not from this repository:"
    @echo ""
    @printf '%s\n' {{quote("  cd " + quote(OPS_CONTROL) + " && just deploy-one nyxmon")}}
    @echo ""
    @echo "ops-control (pyinfra) runs the ops-deploy service services/nyxmon;"
    @echo "see docs/PYINFRA.md there for dry runs, backups and removal."
    @echo ""
    @echo "Read-only from this repository:"
    @echo "  just logs [SERVICE] [HOST] [N]  # follow nyxmon (or nyxmon-monitor) on macmini"
