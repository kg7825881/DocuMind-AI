#!/bin/sh
# Walk through signing in on a running, disposable stack: operator command, invite,
# proxy, cookie, permissions and deactivation. It leaves a test organization behind,
# so CI runs it, and you should not run it against data you want to keep.
set -eu
cd "$(dirname "$0")/.."

web="http://localhost:${WEB_PORT:-$(sed -n 's/^WEB_PORT=//p' .env)}"
api="$web/api/v1"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
password="marble otter climbing lanterns"

# expect STATUS METHOD PATH TOKEN [JSON]: the response body is left in $work/body.
expect() {
  wanted=$1 method=$2 path=$3 token=$4 body=${5:-}
  set -- -X "$method" -H "Origin: $web" -H "Authorization: Bearer $token"
  if [ -n "$body" ]; then set -- "$@" -H "Content-Type: application/json" -d "$body"; fi
  status=$(curl -s -b "$work/cookies" -c "$work/cookies" -o "$work/body" -w '%{http_code}' "$@" "$api$path") || true
  if [ "$status" != "$wanted" ]; then echo "FAIL  $method $path: $status, expected $wanted"; exit 1; fi
  echo "ok    $method $path: $status"
}
field() { sed -n "s/.*\"$1\":\"\([^\"]*\)\".*/\1/p" "$work/body"; }
join() { expect 204 POST /auth/invites/accept "" "{\"token\":\"$1\",\"password\":\"$password\",\"display_name\":\"Test\"}"; }
login() { expect 200 POST /auth/login "" "{\"email\":\"$1\",\"password\":\"$password\"}"; }

id=$(date +%s)
join "$(make -s organization NAME="Test $id" ADMIN="admin$id@example.com" | sed -n "s/.*#//p")"
join "$(make -s reset-link EMAIL="admin$id@example.com" | sed -n "s/.*#//p")"
login "admin$id@example.com"
admin=$(field access_token)
expect 200 POST /auth/refresh ""

expect 201 POST /users/invites "$admin" "{\"email\":\"user$id@example.com\"}"
join "$(field token)"
login "user$id@example.com"
user=$(field access_token)
expect 200 GET /me "$user"
user_id=$(sed -n 's/^{"id":"\([^"]*\)".*/\1/p' "$work/body")
expect 403 GET /users "$user"
expect 200 PATCH "/users/$user_id" "$admin" '{"is_active":false}'
expect 401 GET /me "$user"
expect 401 POST /auth/refresh ""
