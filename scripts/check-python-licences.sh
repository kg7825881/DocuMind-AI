#!/bin/sh
# Fail if a dependency that ships in the product has an unapproved licence.
# Weak copyleft (LGPL, MPL) is allowed for unmodified libraries; GPL and AGPL are not.
set -eu
cd "$(dirname "$0")/../backend"

shipped=$(uv export --quiet --no-dev --no-emit-project --no-hashes --no-annotate --no-header \
  | sed 's/[ ;].*//; s/==.*//; s/\[.*//' | sort -u)

# shellcheck disable=SC2086  # one argument per package is intended
uv run pip-licenses --packages $shipped --partial-match --allow-only \
  "MIT;BSD;Apache;ISC;PSF;Python Software Foundation;MPL-2.0;Mozilla Public License 2.0;LGPL;Unlicense"
