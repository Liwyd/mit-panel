#!/usr/bin/env bash
# Installs, upgrades or rolls back the MIT Panel monitoring agent (systemd service).
#
# Fresh install:
#   curl -fsSL https://raw.githubusercontent.com/liwyd/mit-panel/main/agent/install.sh \
#     | sudo bash -s -- --url "https://panel.example.com/dashboard" --token "<agent-token>"
#
# Upgrade in place (reuses the URL / token / interval of the existing unit):
#   curl -fsSL https://raw.githubusercontent.com/liwyd/mit-panel/main/agent/install.sh \
#     | sudo bash -s -- --upgrade
#
# Roll back to the previous binary:
#   curl -fsSL https://raw.githubusercontent.com/liwyd/mit-panel/main/agent/install.sh \
#     | sudo bash -s -- --rollback
#
# Options:
#   --url URL        panel base URL (required on first install)
#   --token TOKEN    agent token (required on first install)
#   --interval N     initial heartbeat interval in seconds; only written to the unit
#                    when given (the panel's config takes over after the first beat)
#   --ref REF        branch or tag of liwyd/mit-panel to build from (default: main)
#   --upgrade        rebuild and replace the binary; fails if no unit exists yet
#   --rollback       restore the previous binary (/usr/local/bin/mit-agent.prev)
#
# If /etc/systemd/system/mit-agent.service already exists and --url / --token are
# omitted, the values in that unit are reused, so a plain re-run is an upgrade.
#
# Must run as root: the agent needs privilege to reboot the machine and to renew
# certificates, and the systemd unit installs to /etc/systemd/system.
#
# Testing hooks (not for production use): MIT_AGENT_ROOT=<dir> prefixes every
# installed path and skips the root check; MIT_AGENT_SRC=<dir> builds from a local
# copy of the agent sources instead of downloading them.

set -euo pipefail

REPO="liwyd/mit-panel"
# Fallback file list, used only when the tarball cannot be fetched or unpacked.
# Keep in sync with the non-test .go files of this directory.
AGENT_FILES=(
  main.go agent.go certs.go checks.go collect_disk.go collect_docker.go collect_net.go
  collect_services.go collect_sys.go collect_top.go commands.go execx.go fast.go
  procfs.go static.go
)

ROOT="${MIT_AGENT_ROOT:-}"
UNIT_BIN="/usr/local/bin/mit-agent"        # path written into ExecStart
BIN_PATH="$ROOT$UNIT_BIN"
PREV_PATH="$BIN_PATH.prev"
SERVICE_PATH="$ROOT/etc/systemd/system/mit-agent.service"

PANEL_URL=""
AGENT_TOKEN=""
INTERVAL=""
REF="main"
MODE="install"

die() { echo "Error: $*" >&2; exit 1; }
warn() { echo "Warning: $*" >&2; }

usage() {
  sed -n '2,/^$/{/^#/s/^# \{0,1\}//p}' "$0" 2>/dev/null || true
  echo "Usage: install.sh [--url <panel-url> --token <agent-token>] [--interval N] [--ref <branch|tag>] [--upgrade|--rollback]" >&2
}

need_value() { [[ $# -ge 2 && -n "$2" ]] || die "$1 needs a value"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --url) need_value "$@"; PANEL_URL="$2"; shift 2 ;;
    --token) need_value "$@"; AGENT_TOKEN="$2"; shift 2 ;;
    --interval) need_value "$@"; INTERVAL="$2"; shift 2 ;;
    --ref) need_value "$@"; REF="$2"; shift 2 ;;
    --upgrade) MODE="upgrade"; shift ;;
    --rollback) MODE="rollback"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage; exit 1 ;;
  esac
done

if [[ -z "$ROOT" && "$EUID" -ne 0 ]]; then
  die "run this script as root (needed for the reboot / cert-renew capabilities and the systemd unit)."
fi

# systemd treats % in unit files as a specifier, so it is written as %%.
unit_escape() { printf '%s' "${1//%/%%}"; }
unit_unescape() { printf '%s' "${1//%%/%}"; }

# Reads KEY from an Environment= line of the existing unit (empty if absent).
unit_env() {
  [[ -f "$SERVICE_PATH" ]] || return 0
  local v
  v="$(sed -n -e "s/^Environment=\"$1=\(.*\)\"\$/\1/p" -e "s/^Environment=$1=//p" "$SERVICE_PATH" | head -n 1)"
  unit_unescape "$v"
}

restart_service() {
  systemctl daemon-reload
  systemctl enable mit-agent >/dev/null 2>&1 || systemctl enable mit-agent
  # restart, not "enable --now": re-running the installer with a new URL or token
  # rewrites the unit, but --now leaves an already-running agent on the old one.
  systemctl restart mit-agent
}

check_running() {
  sleep 2
  if systemctl is-active --quiet mit-agent; then
    echo "mit-agent is running (systemctl status mit-agent; journalctl -u mit-agent -f)."
  else
    warn "mit-agent is not active after the restart. Inspect: journalctl -u mit-agent -n 50"
    [[ -f "$PREV_PATH" ]] && warn "To go back to the previous binary: install.sh --rollback"
    return 1
  fi
}

# ---------------------------------------------------------------- rollback ---
if [[ "$MODE" == "rollback" ]]; then
  [[ -f "$PREV_PATH" ]] || die "no previous binary at $PREV_PATH, nothing to roll back to."
  [[ -x "$PREV_PATH" ]] || chmod 0755 "$PREV_PATH"
  # The previous binary may be a v1 agent that has no -version flag, so it is
  # not executed here; it only has to be a non-empty file.
  [[ -s "$PREV_PATH" ]] || die "$PREV_PATH is empty."
  install -m 0755 "$PREV_PATH" "$BIN_PATH.new"
  mv -f "$BIN_PATH.new" "$BIN_PATH"
  echo "Restored $PREV_PATH -> $BIN_PATH"
  restart_service
  check_running
  exit 0
fi

# ------------------------------------------------- settings from the unit ---
HAVE_UNIT=0
[[ -f "$SERVICE_PATH" ]] && HAVE_UNIT=1
if [[ "$MODE" == "upgrade" && "$HAVE_UNIT" -eq 0 ]]; then
  die "--upgrade needs an existing install ($SERVICE_PATH not found); use --url and --token for a fresh install."
fi
if [[ "$HAVE_UNIT" -eq 1 ]]; then
  [[ -n "$PANEL_URL" ]] || PANEL_URL="$(unit_env PANEL_URL)"
  [[ -n "$AGENT_TOKEN" ]] || AGENT_TOKEN="$(unit_env AGENT_TOKEN)"
  [[ -n "$INTERVAL" ]] || INTERVAL="$(unit_env INTERVAL_SECONDS)"
fi

if [[ -z "$PANEL_URL" || -z "$AGENT_TOKEN" ]]; then
  usage
  die "--url and --token are required (no existing unit to take them from)."
fi
[[ "$PANEL_URL" =~ ^https?://[^[:space:]\"\'\\]+$ ]] || die "--url must be an http(s) URL without spaces or quotes."
[[ "$AGENT_TOKEN" =~ ^[^[:space:]\"\'\\]+$ ]] || die "--token must not contain spaces, quotes or backslashes."
[[ -z "$INTERVAL" || "$INTERVAL" =~ ^[0-9]+$ ]] || die "--interval must be a number of seconds."
[[ "$REF" =~ ^[A-Za-z0-9._/-]+$ && "$REF" != *..* ]] || die "--ref contains characters that are not allowed in a branch or tag name."

command -v curl >/dev/null 2>&1 || [[ -n "${MIT_AGENT_SRC:-}" ]] || die "curl is required."

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
SRC="$WORK/src"
mkdir -p "$SRC"

# ------------------------------------------------------------ fetch sources ---
fetch_tarball() {
  command -v tar >/dev/null 2>&1 || return 1
  local tgz="$WORK/agent.tar.gz" r top
  for r in "refs/heads/$REF" "refs/tags/$REF" "$REF"; do
    rm -f "$tgz"
    curl -fsSL --retry 2 "https://codeload.github.com/$REPO/tar.gz/$r" -o "$tgz" 2>/dev/null || continue
    # The archive has one top-level directory (repo-ref); extract only its agent/.
    top="$( (tar -tzf "$tgz" 2>/dev/null || true) | head -n 1)"
    top="${top%%/*}"
    [[ -n "$top" ]] || continue
    rm -rf "$SRC"; mkdir -p "$SRC"
    tar -xzf "$tgz" -C "$SRC" --strip-components=2 "$top/agent" 2>/dev/null || continue
    [[ -f "$SRC/main.go" && -f "$SRC/go.mod" ]] && return 0
  done
  return 1
}

fetch_files() {
  rm -rf "$SRC"; mkdir -p "$SRC"
  local f
  for f in go.mod "${AGENT_FILES[@]}"; do
    curl -fsSL --retry 2 "https://raw.githubusercontent.com/$REPO/$REF/agent/$f" -o "$SRC/$f" \
      || return 1
  done
}

if [[ -n "${MIT_AGENT_SRC:-}" ]]; then
  echo "Using local sources from $MIT_AGENT_SRC"
  cp "$MIT_AGENT_SRC"/*.go "$MIT_AGENT_SRC/go.mod" "$SRC/"
  rm -f "$SRC"/*_test.go
else
  echo "Fetching agent sources ($REF)..."
  if fetch_tarball; then
    :
  else
    echo "Tarball unavailable, falling back to individual files..."
    fetch_files || die "could not download the agent sources for ref '$REF'."
  fi
fi

# --------------------------------------------------------------- toolchain ---
go_version_ok() {
  local v
  v="$("$1" version 2>/dev/null | awk '{print $3}')"
  [[ "$v" =~ ^go([0-9]+)\.([0-9]+) ]] || return 1
  (( BASH_REMATCH[1] > 1 || (BASH_REMATCH[1] == 1 && BASH_REMATCH[2] >= 18) ))
}

GO_BIN="$(command -v go || true)"
if [[ -z "$GO_BIN" ]]; then
  echo "Go toolchain not found, installing it via the system package manager..."
  if command -v apt-get &>/dev/null; then
    apt-get update -qq </dev/null && apt-get install -y golang-go </dev/null
  elif command -v dnf &>/dev/null; then
    dnf install -y golang </dev/null
  elif command -v yum &>/dev/null; then
    yum install -y golang </dev/null
  elif command -v apk &>/dev/null; then
    apk add --no-cache go </dev/null
  elif command -v pacman &>/dev/null; then
    pacman -Sy --noconfirm go </dev/null
  else
    echo "No supported package manager found (apt/dnf/yum/apk/pacman)." >&2
    echo "Install a Go toolchain (1.18 or newer) manually, then re-run this script." >&2
    exit 1
  fi
  hash -r
  GO_BIN="$(command -v go)"
fi
go_version_ok "$GO_BIN" || die "$("$GO_BIN" version) is too old: the agent needs Go 1.18 or newer (e.g. from https://go.dev/dl/)."

# ------------------------------------------------------------------- build ---
echo "Building agent with $("$GO_BIN" version)..."
NEW_BIN="$WORK/mit-agent"
# Everything Go writes stays in the temp dir: no dependency on $HOME, nothing left behind.
(
  cd "$SRC"
  export GOCACHE="$WORK/gocache" GOPATH="$WORK/gopath" GOFLAGS="-buildvcs=false" CGO_ENABLED=0 GOTOOLCHAIN=local
  "$GO_BIN" build -trimpath -ldflags="-s -w" -o "$NEW_BIN" . </dev/null
)

NEW_VERSION="$("$NEW_BIN" -version 2>/dev/null || true)"
[[ -n "$NEW_VERSION" ]] || die "the freshly built binary does not run (-version printed nothing); not installing it."
echo "Built mit-agent $NEW_VERSION ($(wc -c < "$NEW_BIN" | tr -d ' ') bytes)."

# ----------------------------------------------------------------- install ---
mkdir -p "$(dirname "$BIN_PATH")" "$(dirname "$SERVICE_PATH")"
if [[ -f "$BIN_PATH" ]] && ! cmp -s "$BIN_PATH" "$NEW_BIN"; then
  # Keep the running binary as .prev (copy + rename, so .prev is never half-written).
  cp -p "$BIN_PATH" "$PREV_PATH.tmp"
  mv -f "$PREV_PATH.tmp" "$PREV_PATH"
fi
install -m 0755 "$NEW_BIN" "$BIN_PATH.new"
mv -f "$BIN_PATH.new" "$BIN_PATH"   # atomic: the old inode keeps running until the restart

{
  cat <<EOF
[Unit]
Description=MIT Panel monitoring agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=$UNIT_BIN
Environment=PANEL_URL=$(unit_escape "$PANEL_URL")
Environment=AGENT_TOKEN=$(unit_escape "$AGENT_TOKEN")
EOF
  [[ -z "$INTERVAL" ]] || echo "Environment=INTERVAL_SECONDS=$INTERVAL"
  cat <<EOF
Restart=always
RestartSec=5
User=root
MemoryMax=32M
Nice=10

[Install]
WantedBy=multi-user.target
EOF
} > "$SERVICE_PATH.new"
chmod 0600 "$SERVICE_PATH.new"   # the unit holds the agent token
mv -f "$SERVICE_PATH.new" "$SERVICE_PATH"

restart_service
check_running
[[ -f "$PREV_PATH" ]] && echo "Previous binary kept at $PREV_PATH (install.sh --rollback restores it)."
echo "MIT Panel agent $NEW_VERSION installed."
