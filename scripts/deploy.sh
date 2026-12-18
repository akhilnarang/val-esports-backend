#!/bin/sh
# Deploy: pull the latest, install the units/dependencies, reload the web service, and restart the cron worker.
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"

git pull --ff-only
exec "$root/scripts/install-systemd-user.sh"
