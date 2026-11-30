#!/usr/bin/env bash
# Generates the DEV-ONLY secrets of the examples sandbox: the hubs' dashboard write token, which opens the processor
# controls (pause, resume, reset, replay, dead-letter retry and discard).
#
#   infra/scripts/dev-hub-pki.sh            # generate, or say that the secrets already exist
#   infra/scripts/dev-hub-pki.sh --force    # generate a new token
#   infra/scripts/dev-hub-pki.sh --dir DIR  # another target directory (default: infra/.secrets, git-ignored)
#
# `make up` runs it before starting the sandbox. Everything lands in one git-ignored directory and nothing here is
# ever committed. Files are world-readable on purpose (0644): the hub image runs as a non-root user that must read
# the bind mounts, and these secrets are worthless outside this machine's sandbox. Never reuse them anywhere else.
# The script chmods only the files it generates, and the directory only when it creates it (0755); a directory you
# point --dir at keeps its mode.
#
# The token sits in a directory of its own (hub-control/dashboard-write.token), which compose.yaml mounts into both
# hubs; hub-control.env only names the file inside the hubs (SNODRA_SERVER_DASHBOARD_WRITE_TOKEN_FILE), never the
# token. Without these files the hubs start with the controls disabled (403). A token replaced in place shows up in
# running hubs: they reload it. On Linux, `docker compose up` before this script creates the missing hub-control/ as
# root; the script then stops before writing anything and says how to fix the directory.
#
# A set in the target directory is either complete (a plain run says so and changes nothing) or generated again as a
# whole, exactly as --force does.
#
# Needs: openssl (OpenSSL or LibreSSL) and a POSIX userland.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
dir="$here/../.secrets"
force=0
while [ $# -gt 0 ]; do
  case "$1" in
    --force) force=1 ;;
    --dir) shift; dir=${1:?--dir needs a directory} ;;
    -h|--help) sed -n '2,/^set -/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done
command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 1; }

# Every file this script generates and the hubs read; the "already generated" check needs them all.
files="hub-control/dashboard-write.token hub-control.env"

# Only a directory this script creates gets a mode; an existing one (the default, or one given with --dir) is left alone.
created=0
[ -d "$dir" ] || created=1
mkdir -p "$dir"
dir=$(cd "$dir" && pwd)
[ "$created" -eq 0 ] || chmod 755 "$dir"

token() { openssl rand -hex 32; }

# A directory for generated files: created 0755 when missing; one this script cannot write stops it before anything is
# written. On Linux `docker compose up` creates a missing bind-mount source (hub-control/) owned by root.
ensure_dir() {
  [ -d "$1" ] || { mkdir -p "$1"; chmod 755 "$1"; }
  [ -w "$1" ] && return 0
  echo "cannot write to $1 (owned by $(ls -ld "$1" | awk '{print $3}')): docker compose probably created it when the hubs" >&2
  echo "started before this script ran. Fix it, then run the script again: sudo chown $(id -un) \"$1\"" >&2
  echo "(or remove it while the hubs are stopped: sudo rmdir \"$1\")" >&2
  exit 1
}

if [ "$force" -eq 0 ]; then
  missing=""
  for f in $files; do [ -s "$dir/$f" ] || missing="$missing $f"; done
  if [ -z "$missing" ]; then
    echo "secrets already generated in $dir (run with --force to regenerate)"
    exit 0
  fi
  # An incomplete set is generated again as a whole, which is what --force does too.
  [ "$missing" = " $files" ] || echo "incomplete secrets in $dir (missing:$missing): generating everything again"
fi
# Every directory the files go to must be writable before anything is generated (no half-written set).
for f in $files; do ensure_dir "$dir/$(dirname "$f")"; done

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# A random write token (256 bits).
mkdir -p "$work/hub-control"
printf %s "$(token)" > "$work/hub-control/dashboard-write.token"
# Not a secret: the path of the token inside the hubs (the mount of hub-control/ in compose.yaml).
printf '%s\n' "SNODRA_SERVER_DASHBOARD_WRITE_TOKEN_FILE=/etc/snodra-server/control/dashboard-write.token" > "$work/hub-control.env"

# Copy over the files in place (never replace the directory or the inodes): running containers keep their bind
# mounts and the hubs pick the new token up on their next reload.
for f in $files; do
  cp "$work/$f" "$dir/$f"
  chmod 644 "$dir/$f"
done

echo "generated in $dir:"
echo "  write token   hub-control/dashboard-write.token and hub-control.env: the processor controls"
echo "                (SNODRA_SERVER_DASHBOARD_WRITE_TOKEN_FILE; recreate hub and hub-2 once to pick up a new mount)"
