#!/bin/sh
set -eu

python -m storage.bootstrap
unset ANALYSIS_DB_ADMIN_URL

exec "$@"
