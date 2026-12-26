#!/usr/bin/env bash
# Install the hourly audit-chain checkpoint timer.
#
# The two units under deploy/systemd are written for the default single-server install, where
# the checkout is /opt/nexora. This script installs them, rewriting that path when the site
# lives somewhere else, so a non-default --site-root does not get a unit that runs the wrong
# interpreter and fails at 03:00 with nobody watching.
#
#   sudo scripts/install_audit_checkpoint_timer.sh
#   sudo scripts/install_audit_checkpoint_timer.sh --site-root /srv/nexora
#   scripts/install_audit_checkpoint_timer.sh --site-root /srv/nexora --dry-run
#
# After it runs, the trail is anchored once an hour. Check it with:
#   systemctl list-timers nexora-audit-checkpoint.timer
#   journalctl -u nexora-audit-checkpoint -n 20 --no-pager
#   <site-root>/.venv/bin/python scripts/verify_audit_chain.py
set -euo pipefail

SITE_ROOT="/opt/nexora"
DRY_RUN=0
UNIT_DIR="/etc/systemd/system"
CHECKOUT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

usage() {
    sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --site-root)
            [ "$#" -ge 2 ] || { echo "--site-root needs a directory" >&2; exit 2; }
            SITE_ROOT="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

case "$SITE_ROOT" in
    /*) ;;
    *) echo "--site-root must be an absolute path, got: $SITE_ROOT" >&2; exit 2 ;;
esac
SITE_ROOT="${SITE_ROOT%/}"

for unit in nexora-audit-checkpoint.service nexora-audit-checkpoint.timer; do
    if [ ! -f "$CHECKOUT/deploy/systemd/$unit" ]; then
        echo "missing $CHECKOUT/deploy/systemd/$unit; run this from the checkout it ships in" >&2
        exit 2
    fi
done

render() {
    # The unit's only installation-specific value is the checkout path. Rewritten rather than
    # templated so the file an operator reads in the repository is the file that runs on the
    # default install, with no placeholder to leave behind.
    sed "s|/opt/nexora|$SITE_ROOT|g" "$CHECKOUT/deploy/systemd/$1"
}

if [ "$DRY_RUN" -eq 1 ]; then
    for unit in nexora-audit-checkpoint.service nexora-audit-checkpoint.timer; do
        echo "===== $UNIT_DIR/$unit ====="
        render "$unit"
    done
    exit 0
fi

if [ "$(id -u)" -ne 0 ]; then
    echo "must run as root (it writes to $UNIT_DIR and enables a system unit)" >&2
    exit 2
fi

if [ ! -x "$SITE_ROOT/.venv/bin/python" ]; then
    echo "warning: $SITE_ROOT/.venv/bin/python is not executable." >&2
    echo "         The timer will fail every hour until the virtualenv exists (install kit step 4)." >&2
fi
if [ ! -f "$SITE_ROOT/.env" ]; then
    echo "warning: $SITE_ROOT/.env is missing; the unit reads its database URL from it." >&2
fi

# Which database shape is this host? The unit deliberately does not Require= postgresql.service,
# because a host can run PostgreSQL in a container, where that unit does not exist and a hard
# requirement would leave the timer installed and enabled while the anchor never runs. The
# operator still has to know which case they are in: in two of the three the first run can fail
# until the database answers.
if systemctl list-unit-files postgresql.service --no-legend 2>/dev/null | grep -q '^postgresql\.service'; then
    echo "database: PostgreSQL on this host (postgresql.service exists). The checkpoint is ordered after it."
elif command -v docker >/dev/null 2>&1 && docker ps --format '{{.Image}}' 2>/dev/null | grep -qi postgres; then
    echo "database: PostgreSQL in a container (no postgresql.service on this host). The unit does not"
    echo "          wait for a system unit; a run that finds the database still starting exits 2 and the"
    echo "          next hourly run anchors instead."
else
    echo "database: neither postgresql.service nor a running postgres container was found."
    echo "          The timer installs, and every run exits 2 until the database is reachable."
fi

for unit in nexora-audit-checkpoint.service nexora-audit-checkpoint.timer; do
    render "$unit" > "$UNIT_DIR/$unit"
    chmod 0644 "$UNIT_DIR/$unit"
done

systemctl daemon-reload
systemctl enable --now nexora-audit-checkpoint.timer

# Prove the anchor once, now, instead of waiting an hour to find out the unit cannot start.
if ! systemctl start nexora-audit-checkpoint.service; then
    echo "the first checkpoint run failed; the timer is installed and retries hourly." >&2
    echo "if the database was still starting, the next run anchors; otherwise read the reason:" >&2
    echo "  journalctl -u nexora-audit-checkpoint -n 40" >&2
    exit 1
fi

echo "Installed $UNIT_DIR/nexora-audit-checkpoint.{service,timer} for $SITE_ROOT"
systemctl list-timers nexora-audit-checkpoint.timer --no-pager || true
echo "Verify the anchor with:"
echo "  journalctl -u nexora-audit-checkpoint -n 20 --no-pager"
echo "  $SITE_ROOT/.venv/bin/python scripts/verify_audit_chain.py"
