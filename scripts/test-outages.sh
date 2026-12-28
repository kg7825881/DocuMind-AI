#!/bin/sh
# Prove how the running stack behaves when a dependency is down.
# Stops and restarts containers of this project only. Data is kept.
set -eu
cd "$(dirname "$0")/.."

port=${WEB_PORT:-$(sed -n 's/^WEB_PORT=//p' .env)}
trap 'docker compose start postgres redis >/dev/null 2>&1' EXIT

# Prints 000 when nothing answers. Must not fail, or the loop below would stop early.
status() { curl -s -o /dev/null -m 10 -w '%{http_code}' "http://127.0.0.1:$port$1" || true; }

expect() { # description, path, expected status, seconds allowed
  deadline=$(($(date +%s) + $4))
  while actual=$(status "$2"); [ "$actual" != "$3" ]; do
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "FAIL  $1: $2 returned $actual, expected $3"
      exit 1
    fi
    sleep 0.5
  done
  echo "ok    $1"
}

expect "healthy stack is ready" /health/ready 200 10

docker compose stop -t 5 redis >/dev/null 2>&1
expect "without Redis the API stays ready" /health/ready 200 1
docker compose start redis >/dev/null 2>&1

docker compose stop -t 5 postgres >/dev/null 2>&1
expect "without PostgreSQL the API is not ready" /health/ready 503 5
expect "without PostgreSQL the API process stays alive" /health/live 200 1
docker compose start postgres >/dev/null 2>&1
expect "the API recovers without a restart" /health/ready 200 30

docker compose exec -T api documind check
