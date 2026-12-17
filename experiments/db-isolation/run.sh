#!/usr/bin/env bash
# Start a throwaway Postgres (own name, 127.0.0.1, a free port, random password, no volume), run run.py, remove it.
# Never touches pierre_vc, the pierre_pgdata volume, port 55432 or any container that was already running.
set -euo pipefail
unset ANTHROPIC_API_KEY
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="$HERE/.venv/bin/python"
IMAGE=postgres:16
docker info >/dev/null 2>&1 || { echo "docker not running"; exit 3; }
NAME="pierre-dbiso-${SCHED_JOB:-manual}-$$"
PORT=$("$PY" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
case "$PORT" in 55432|5432|5532) echo "refusing port $PORT"; exit 4;; esac
PASSWORD=$("$PY" -c 'import secrets; print(secrets.token_hex(16))')
cleanup() { docker rm -f -v "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT INT TERM
docker run -d --name "$NAME" -e POSTGRES_PASSWORD="$PASSWORD" -p "127.0.0.1:$PORT:5432" "$IMAGE" >/dev/null
for _ in $(seq 1 60); do
  docker exec "$NAME" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1 && break; sleep 1
done
sleep 1
export DBISO_PORT="$PORT" DBISO_PASSWORD="$PASSWORD" DBISO_IMAGE="$IMAGE"
export DBISO_DIGEST="$(docker image inspect "$IMAGE" --format '{{index .RepoDigests 0}}')"
docker exec "$NAME" psql -U postgres -qc "CREATE DATABASE dbiso_shared"
echo "container $NAME on 127.0.0.1:$PORT ($DBISO_DIGEST)"
"$PY" "$HERE/run.py" "$@"
