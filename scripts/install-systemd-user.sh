#!/bin/sh
# Install the val-esports-backend systemd user units (one-time per host).
#
# Syncs the venv, migrates the database, copies the web and cron worker units from
# deploy/systemd/ into the user unit directory, and enables them. A running web
# service with an unchanged unit is reloaded (new worker, same socket); otherwise
# it is restarted. The cron worker is always restarted.
# Stop any independently managed process using gunicorn.sock before installation.
set -eu

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
web_unit=val-esports-backend.service
worker_unit=val-esports-backend-worker.service
unit_src=$root/deploy/systemd
unit_dir=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user

uv=$(command -v uv 2>/dev/null || echo "$HOME/.local/bin/uv")
[ -x "$uv" ] || { echo "uv not found at $uv" >&2; exit 1; }

cd "$root"
"$uv" sync --locked

# Before any service is touched: a migration that fails stops the deploy here, with
# the old code still running. The units run it again, as a no-op, before they start.
"$root/.venv/bin/python" -m app.db.migrations

web_action=restart
if cmp -s "$unit_src/$web_unit" "$unit_dir/$web_unit" && systemctl --user is-active --quiet "$web_unit"; then
    web_action=reload
fi

install -d -m 0755 "$unit_dir"
install -m 0644 "$unit_src/$web_unit" "$unit_src/$worker_unit" "$unit_dir/"
systemctl --user daemon-reload
systemctl --user enable "$web_unit" "$worker_unit"
systemctl --user "$web_action" "$web_unit"
systemctl --user restart "$worker_unit"
# Informational: the worker is legitimately inactive when no cron job is enabled.
systemctl --user --no-pager --lines=0 status "$web_unit" "$worker_unit" || true
