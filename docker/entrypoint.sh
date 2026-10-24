#!/bin/sh
# Container entrypoint: the Docker counterpart of ./run.sh.
#
# Docker Compose passes everything after the service name to this script:
#   docker compose up                           -> "start" (the default command)
#   docker compose run --rm app test -k policy  -> "test", with arguments for pytest
# Any other program in the image can be started the same way, for example "bash".
set -eu

usage() {
  cat <<'EOF'
Automated API Testing Framework - Docker commands

Usage: docker compose up --build                  build the image and start the app
       docker compose run --rm app COMMAND [ARGS]  run any other command

Commands:
  start            (default) Initialize the database, seed demo data and start the server
  test [args]      Run the automated test suite (arguments are passed to pytest)
  lint [args]      Run ruff lint rules and the formatting check (arguments go to 'ruff check')
  demo             Run all demo suites against the bundled mock API and print a summary
  run-suite NAME   Run one suite by name or id; exit code 1 unless every test passes (CI-friendly)
  setup            Create the database and demo data without starting the server
  reset            Delete all data and reports, then restore the demo data (asks first; --yes skips)
  help             Show this help

The database and reports live in the Docker volume mounted at /data.
After changing code or environment.yml, rebuild the image: docker compose build
EOF
}

info() { printf '==> %s\n' "$*"; }
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

flask_cmd() {
  python -m flask --app app "$@"
}

init_data() {
  info "Initializing the database..."
  flask_cmd init-db
  info "Seeding demo data (idempotent)..."
  flask_cmd seed-demo
}

cmd="${1:-start}"
if [ "$#" -gt 0 ]; then shift; fi

case "$cmd" in
  start|serve)
    init_data
    info "Starting the server (Ctrl+C or 'docker compose down' stops it)..."
    # exec: Python becomes the main process and receives the stop signal directly.
    exec python -m flask --app app serve
    ;;
  test|tests)
    # The image's code directory is read-only, so pytest keeps no cache between runs.
    exec python -m pytest -p no:cacheprovider "$@"
    ;;
  lint)
    info "Running ruff (lint rules, then formatting check)..."
    ruff check --no-cache "$@"
    exec ruff format --check --no-cache
    ;;
  demo)
    init_data
    exec python -m flask --app app demo
    ;;
  run-suite)
    [ "$#" -ge 1 ] || fail 'Usage: docker compose run --rm app run-suite "Suite name or id" [--environment NAME]'
    flask_cmd init-db >/dev/null
    exec python -m flask --app app run-suite "$@"
    ;;
  setup)
    init_data
    info "Setup complete. Start the app with: docker compose up"
    ;;
  reset)
    exec python -m flask --app app reset-db "$@"
    ;;
  help|-h|--help)
    usage
    ;;
  *)
    # Not one of the commands above: run it as a program (bash, python, ...) if it exists.
    if command -v "$cmd" >/dev/null 2>&1; then
      exec "$cmd" "$@"
    fi
    usage >&2
    fail "Unknown command: $cmd"
    ;;
esac
