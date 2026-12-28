#!/bin/sh
# Create .env with random local passwords. If it exists, add only the variables that
# are missing, so an update that needs a new one keeps working. Never changes a value.
set -eu
cd "$(dirname "$0")/.."

umask 077
touch .env
added=
while IFS= read -r line; do
  case "$line" in
    [A-Z]*=*) ;;
    *) continue ;;
  esac
  name=${line%%=*}
  if grep -q "^$name=" .env; then continue; fi
  if [ -s .env ] && [ -n "$(tail -c 1 .env)" ]; then echo >> .env; fi
  case "$line" in
    *=GENERATE) printf '%s=%s\n' "$name" "$(openssl rand -hex 24)" >> .env ;;
    *) printf '%s\n' "$line" >> .env ;;
  esac
  added="$added $name"
done < .env.example

if [ -n "$added" ]; then echo "Added to .env:$added"; else echo ".env is complete"; fi
