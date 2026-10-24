#!/usr/bin/env bash
# Automated API Testing Framework - the single entry point.
#
# Creates (or re-syncs) the project's Conda environment when needed, activates
# it for this script only, and runs the requested command inside it. You never
# need to activate Conda yourself. Run `./run.sh help` for the command list.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

ENV_FILE="environment.yml"
ENV_NAME="$(sed -n 's/^name:[[:space:]]*//p' "$ENV_FILE" | head -n 1 | tr -d '[:space:]')"
ENV_NAME="${ENV_NAME:-api-testing-framework}"
STAMP_FILE=".apitf-environment.sha256"  # stored inside the env; records which environment.yml built it

if [ -t 1 ]; then
  BOLD=$'\033[1m'; BLUE=$'\033[1;34m'; YELLOW=$'\033[1;33m'; RED=$'\033[1;31m'; RESET=$'\033[0m'
else
  BOLD=""; BLUE=""; YELLOW=""; RED=""; RESET=""
fi
info() { printf '%s==>%s %s\n' "$BLUE" "$RESET" "$*"; }
warn() { printf '%sWarning:%s %s\n' "$YELLOW" "$RESET" "$*" >&2; }
fail() { printf '%sError:%s %s\n' "$RED" "$RESET" "$*" >&2; exit 1; }

usage() {
  cat <<EOF
${BOLD}Automated API Testing Framework${RESET}

Usage: ./run.sh [command] [arguments]

Commands:
  start            (default) Prepare everything and start the app on http://127.0.0.1:5050
  test [args]      Run the automated test suite (arguments are passed to pytest)
  lint [args]      Run ruff lint rules and the formatting check (arguments go to 'ruff check')
  demo             Run all demo suites against the bundled mock API and print a summary
  run-suite NAME   Run one suite by name or id; exit code 1 unless every test passes (CI-friendly)
  setup            Create the Conda environment, database and demo data without starting the app
  reset            Delete all data and reports, then restore the demo data (asks for confirmation)
  update-env       Force-sync the Conda environment with environment.yml
  help             Show this help

The first run creates the Conda environment '${ENV_NAME}' from environment.yml,
which downloads packages and needs internet access. Later runs reuse it and only
update it when environment.yml changes. Settings live in .env (see .env.example).

Without Conda (Linux, macOS, Windows): docker compose up --build - see README.md.
EOF
}

# -- Conda ---------------------------------------------------------------------

conda_missing() {
  cat >&2 <<'EOF'
Conda was not found.

./run.sh uses Conda as its environment manager (no venv or pip-only setup).
Install Miniforge, a free Conda distribution that uses conda-forge:

  https://github.com/conda-forge/miniforge#install

  Linux / macOS:
    curl -L -O "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-$(uname)-$(uname -m).sh"
    bash "Miniforge3-$(uname)-$(uname -m).sh"

Miniconda or Anaconda work as well. Open a new terminal afterwards (so 'conda'
is on your PATH) and run ./run.sh again.

No Conda? If Docker is installed, run the app in a container instead:
  docker compose up --build        (see "Run with Docker" in README.md)
EOF
  exit 1
}

find_conda() {
  local candidate
  if [ -n "${CONDA_EXE:-}" ] && [ -x "${CONDA_EXE}" ]; then
    printf '%s\n' "$CONDA_EXE"; return 0
  fi
  candidate="$(command -v conda 2>/dev/null || true)"
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then
    printf '%s\n' "$candidate"; return 0
  fi
  for candidate in "${CONDA:-}" "$HOME/miniforge3" "$HOME/mambaforge" "$HOME/miniconda3" "$HOME/anaconda3" \
                   /opt/conda /opt/miniforge3 /opt/miniconda3 /opt/anaconda3 /usr/local/miniconda3; do
    [ -n "$candidate" ] || continue
    if [ -x "$candidate/condabin/conda" ]; then printf '%s\n' "$candidate/condabin/conda"; return 0; fi
    if [ -x "$candidate/bin/conda" ]; then printf '%s\n' "$candidate/bin/conda"; return 0; fi
  done
  return 1
}

env_prefix() {
  # Path of the project environment, or nothing if it does not exist yet.
  "$CONDA_BIN" env list 2>/dev/null | awk -v name="$ENV_NAME" '$1 == name { print $NF; exit }'
}

file_hash() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{ print $1 }'
  else
    shasum -a 256 "$1" | awk '{ print $1 }'
  fi
}

sync_env() {
  # sync_env [force]: create the environment if missing, update it if environment.yml changed.
  local force="${1:-}" prefix wanted
  CONDA_BIN="$(find_conda)" || conda_missing
  prefix="$(env_prefix)"
  wanted="$(file_hash "$ENV_FILE")"
  if [ -z "$prefix" ]; then
    info "Creating the Conda environment '$ENV_NAME' (first run: downloads packages, needs internet access)..."
    CONDA_ALWAYS_YES=true "$CONDA_BIN" env create --file "$ENV_FILE" \
      || fail "Could not create the Conda environment. Check your internet connection and try again."
    prefix="$(env_prefix)"
    [ -n "$prefix" ] || fail "The environment '$ENV_NAME' was created but could not be located."
  elif [ -n "$force" ] || [ "$(cat "$prefix/$STAMP_FILE" 2>/dev/null || true)" != "$wanted" ]; then
    info "Updating the Conda environment '$ENV_NAME' to match $ENV_FILE..."
    CONDA_ALWAYS_YES=true "$CONDA_BIN" env update --name "$ENV_NAME" --file "$ENV_FILE" --prune \
      || fail "Could not update the Conda environment. Check your internet connection and try again."
  fi
  printf '%s\n' "$wanted" > "$prefix/$STAMP_FILE"
  ENV_PREFIX="$prefix"
}

activate_env() {
  # Activate the environment inside this script only; your shell is not changed.
  local hook
  hook="$("$CONDA_BIN" shell.bash hook 2>/dev/null)" || fail "Could not initialize Conda for bash."
  set +u  # Conda's activation scripts reference unset variables
  eval "$hook"
  conda activate "$ENV_NAME" || fail "Could not activate the Conda environment '$ENV_NAME'."
  set -u
  [ "${CONDA_PREFIX:-}" = "$ENV_PREFIX" ] || fail "Activated '${CONDA_PREFIX:-?}' instead of '$ENV_PREFIX'."
}

prepare() {
  sync_env
  activate_env
}

ensure_dotenv() {
  if [ ! -f .env ] && [ -f .env.example ]; then
    cp .env.example .env
    chmod 600 .env
    info "Created .env from .env.example (contains fake demo secrets for the local mock API only)."
  fi
}

flask_cmd() {
  python -m flask --app app "$@"
}

init_data() {
  info "Initializing the database..."
  flask_cmd init-db
  info "Seeding demo data (idempotent)..."
  flask_cmd seed-demo
}

# -- Commands ------------------------------------------------------------------

cmd_start() {
  prepare
  ensure_dotenv
  init_data
  info "Starting the server inside Conda environment '$ENV_NAME' (Ctrl+C to stop)..."
  # exec: Python receives Ctrl+C directly and shuts the server down cleanly.
  exec python -m flask --app app serve
}

cmd_test() {
  prepare
  info "Running the test suite..."
  exec python -m pytest "$@"
}

cmd_lint() {
  prepare
  info "Running ruff (lint rules, then formatting check)..."
  ruff check "$@"
  exec ruff format --check
}

cmd_demo() {
  prepare
  ensure_dotenv
  init_data
  exec python -m flask --app app demo
}

cmd_run_suite() {
  [ $# -ge 1 ] || fail "Usage: ./run.sh run-suite \"Suite name or id\" [--environment NAME]"
  prepare
  ensure_dotenv
  flask_cmd init-db >/dev/null
  exec python -m flask --app app run-suite "$@"
}

cmd_setup() {
  prepare
  ensure_dotenv
  init_data
  info "Setup complete. Start the app with: ./run.sh"
}

cmd_reset() {
  prepare
  ensure_dotenv
  exec python -m flask --app app reset-db "$@"
}

cmd_update_env() {
  sync_env force
  info "Conda environment '$ENV_NAME' is up to date ($ENV_PREFIX)."
}

main() {
  local command="${1:-start}"
  [ $# -gt 0 ] && shift
  case "$command" in
    start|serve)        cmd_start "$@" ;;
    test|tests)         cmd_test "$@" ;;
    lint)               cmd_lint "$@" ;;
    demo)               cmd_demo "$@" ;;
    run-suite)          cmd_run_suite "$@" ;;
    setup)              cmd_setup ;;
    reset)              cmd_reset "$@" ;;
    update-env)         cmd_update_env ;;
    help|-h|--help)     usage ;;
    *)                  usage >&2; fail "Unknown command: $command" ;;
  esac
}

main "$@"
