#!/usr/bin/env bash
# Start and stop both halves of the prototype with one command.
#
#   ./dev.sh              backend + frontend, logs interleaved, Ctrl-C stops both
#   ./dev.sh start -d     same, detached — returns the shell
#   ./dev.sh start --lan  also reachable from other devices on this network
#   ./dev.sh stop         stop whatever this script started
#   ./dev.sh restart [-d] [--lan]
#   ./dev.sh status
#   ./dev.sh logs [backend|frontend]
#
# The backend must run with cwd=backend: pydantic-settings reads .env relative
# to the working directory, and the token lives there.
#
# --lan is for testing captures on a real phone. It binds both servers to every
# interface and rewrites the two settings that hardcode loopback: the browser's
# base URL for the API, and the backend's CORS allowlist. Both are passed as
# environment variables, which win over .env, so nothing on disk changes and a
# plain ./dev.sh goes back to loopback-only. Anyone on the network can then
# reach the service with the shared secret that ships in the bundle — fine on a
# home or office LAN, not on a cafe's.

set -uo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
RUN_DIR="$ROOT/.dev"

BACKEND_PORT=${BACKEND_PORT:-8000}
FRONTEND_PORT=${FRONTEND_PORT:-5173}

# ONNX Runtime and OpenMP each try to claim every core; uncapped they thrash.
# Keep this * OCR_MAX_CONCURRENT_INFERENCES at or below the core count.
export OMP_NUM_THREADS=${OMP_NUM_THREADS:-2}

die() { printf '%s\n' "$*" >&2; exit 1; }

# The address other devices can reach this machine on. Taken from whichever
# interface carries the default route, so it follows a move between Wi-Fi and
# Ethernet instead of assuming en0.
lan_address() {
  local iface addr
  iface=$(route -n get default 2>/dev/null | awk '/interface:/ { print $2; exit }')
  [[ -n "$iface" ]] || return 1
  addr=$(ipconfig getifaddr "$iface" 2>/dev/null) || return 1
  [[ -n "$addr" ]] && printf '%s' "$addr"
}

pidfile() { printf '%s/%s.pid' "$RUN_DIR" "$1"; }
logfile() { printf '%s/%s.log' "$RUN_DIR" "$1"; }

# Echoes the pid if the recorded process is still alive. Deliberately does not
# clear a stale pidfile: stop still needs the dead leader's pid to reach the
# children it left in its process group.
running_pid() {
  local pid
  pid=$(cat "$(pidfile "$1")" 2>/dev/null) || return 1
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null || return 1
  printf '%s' "$pid"
}

port_owner() { lsof -ti "tcp:$1" -sTCP:LISTEN 2>/dev/null | head -1; }

preflight() {
  [[ -x "$ROOT/backend/.venv/bin/uvicorn" ]] ||
    die "backend/.venv is missing or incomplete — see README, 'Running it'."
  [[ -d "$ROOT/frontend/node_modules" ]] ||
    die "frontend/node_modules is missing — run 'npm install' in frontend/."

  if [[ ! -f "$ROOT/backend/.env" ]]; then
    cp "$ROOT/backend/.env.example" "$ROOT/backend/.env"
    echo "created backend/.env from .env.example"
  fi

  local name port owner
  for spec in "backend:$BACKEND_PORT" "frontend:$FRONTEND_PORT"; do
    name=${spec%%:*}; port=${spec#*:}
    # Already ours — leave it to spawn, which reports it as running. The pid on
    # the port is not compared: the listener is usually a child (vite's node,
    # uvicorn --reload's worker), not the pid recorded here.
    running_pid "$name" >/dev/null && continue
    owner=$(port_owner "$port")
    if [[ -n "$owner" ]]; then
      die "port $port is in use by pid $owner — if that is a leftover from a
previous run, './dev.sh stop' clears it; otherwise stop it yourself."
    fi
  done
}

# Launch one server detached, in its own process group so stop can take its
# children (uvicorn --reload's worker, vite's esbuild) down with it.
spawn() {
  local name=$1; shift
  local dir=$1; shift
  if running_pid "$name" >/dev/null; then
    echo "$name already running (pid $(running_pid "$name"))"
    return 0
  fi
  ( cd "$dir" && exec "$@" >"$(logfile "$name")" 2>&1 ) &
  echo $! >"$(pidfile "$name")"
  disown 2>/dev/null    # job-control notices ("Terminated: 15 ...") are noise here
}

start() {
  local detach=${1:-no} lan=${2:-no}
  preflight
  mkdir -p "$RUN_DIR"

  # Loopback unless --lan. Both servers default to it; naming it either way
  # keeps the two branches symmetrical.
  local host=127.0.0.1 host_ip=
  if [[ "$lan" == lan ]]; then
    host_ip=$(lan_address) ||
      die "no default route — this machine is not on a network right now."
    host=0.0.0.0

    # The phone's 'localhost' is the phone, so the bundle needs the address of
    # this machine, and the backend has to accept that origin in turn.
    export VITE_OCR_BASE_URL="http://$host_ip:$BACKEND_PORT"
    export OCR_CORS_ORIGINS="[\"http://$host_ip:$FRONTEND_PORT\"]"
  fi

  # set -m puts each background job in its own process group even though this
  # is a non-interactive shell; setsid is not available on macOS.
  set -m
  spawn backend "$ROOT/backend" \
    .venv/bin/uvicorn app.main:app --reload --host "$host" --port "$BACKEND_PORT"
  spawn frontend "$ROOT/frontend" \
    npm run dev -- --host "$host" --port "$FRONTEND_PORT" --strictPort
  set +m

  echo "backend   http://localhost:$BACKEND_PORT   (pid $(running_pid backend))"
  echo "frontend  http://localhost:$FRONTEND_PORT   (pid $(running_pid frontend))"
  if [[ -n "$host_ip" ]]; then
    echo "on LAN    http://$host_ip:$FRONTEND_PORT   (open this on the phone)"
  fi
  echo "logs      $RUN_DIR/{backend,frontend}.log"

  if [[ "$detach" == "detach" ]]; then
    echo "detached — './dev.sh stop' when you're done"
    return 0
  fi

  echo "Ctrl-C stops both."
  echo
  trap 'echo; stop_tailer; stop; exit 0' INT TERM
  start_tailer

  # Exit as soon as either server dies, rather than leaving half a stack up.
  while running_pid backend >/dev/null && running_pid frontend >/dev/null; do
    sleep 1
  done
  stop_tailer
  echo
  echo "a server exited — shutting the other one down"
  stop
}

TAILER=

# Own process group again, so stop_tailer takes the tail|awk pipelines with it
# instead of orphaning them onto the terminal.
start_tailer() {
  set -m
  follow_logs &
  TAILER=$!
  disown 2>/dev/null
  set +m
}

stop_tailer() {
  [[ -n "$TAILER" ]] && kill -TERM "-$TAILER" 2>/dev/null
  TAILER=
}

follow_logs() {
  tail -n +1 -f "$(logfile backend)" |
    awk '{ print "[backend]  " $0; fflush() }' &
  tail -n +1 -f "$(logfile frontend)" |
    awk '{ print "[frontend] " $0; fflush() }' &
  wait
}

# True while any process remains in the group led by $1.
group_alive() { [[ -n "$(pgrep -g "$1" 2>/dev/null)" ]]; }

stop_one() {
  local name=$1 pid leader=down
  pid=$(cat "$(pidfile "$name")" 2>/dev/null)
  rm -f "$(pidfile "$name")"

  if [[ -z "$pid" ]]; then echo "$name not running"; return 0; fi
  kill -0 "$pid" 2>/dev/null && leader=up

  # Signal the group, not the pid: children go too, and orphaned children are
  # still reachable this way after their leader has died.
  if ! group_alive "$pid" && [[ "$leader" == down ]]; then
    echo "$name not running"
    return 0
  fi

  kill -TERM "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
  for _ in $(seq 50); do
    group_alive "$pid" || break
    sleep 0.1
  done
  if group_alive "$pid"; then
    kill -KILL "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null
    echo "$name killed (pid $pid)"
  elif [[ "$leader" == up ]]; then
    echo "$name stopped (pid $pid)"
  else
    echo "$name had already exited — cleaned up its leftovers"
  fi
}

stop() {
  trap - INT TERM
  stop_one frontend
  stop_one backend
}

status() {
  local name pid port
  for spec in "backend:$BACKEND_PORT" "frontend:$FRONTEND_PORT"; do
    name=${spec%%:*}; port=${spec#*:}
    if pid=$(running_pid "$name"); then
      printf '%-9s running  pid %-7s http://localhost:%s\n' "$name" "$pid" "$port"
    else
      pid=$(port_owner "$port")
      if [[ -n "$pid" ]]; then
        printf '%-9s port %s held by pid %s (not started by this script)\n' \
          "$name" "$port" "$pid"
      else
        printf '%-9s stopped\n' "$name"
      fi
    fi
  done
}

DETACH=no
LAN=no

# Sets globals rather than echoing them: die inside a command substitution would
# only kill the subshell, and the caller would carry on with an empty value.
parse_flags() {
  DETACH=no
  LAN=no
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -d|--detach) DETACH=detach ;;
      --lan)       LAN=lan ;;
      *)           die "unknown option: $1 (start and restart take -d and --lan)" ;;
    esac
    shift
  done
}

case "${1:-start}" in
  start)   shift || true; parse_flags "$@"; start "$DETACH" "$LAN" ;;
  stop)    stop ;;
  restart) shift || true; parse_flags "$@"; stop; start "$DETACH" "$LAN" ;;
  status)  status ;;
  logs)
    case "${2:-both}" in
      backend)  tail -f "$(logfile backend)" ;;
      frontend) tail -f "$(logfile frontend)" ;;
      *)        mkdir -p "$RUN_DIR"; touch "$(logfile backend)" "$(logfile frontend)"
                follow_logs ;;
    esac
    ;;
  -h|--help|help)
    awk 'NR>1 && /^#/ { sub(/^# ?/, ""); print; next } NR>1 { exit }' \
      "${BASH_SOURCE[0]}"
    ;;
  *) die "unknown command: $1 (try: start, stop, restart, status, logs)" ;;
esac
