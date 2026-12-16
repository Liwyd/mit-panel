#!/bin/bash
set -e

# ── ANSI Colors ──────────────────────────────────────────────────
RST='\033[0m'
BOLD='\033[1m'
DIM='\033[2m'
RED='\033[31m'
GRN='\033[32m'
YLW='\033[33m'
CYN='\033[36m'
WHT='\033[97M'

c()  { echo -e "${1}${2}${RST}"; }
ok() { c "$GRN" "  $1"; }
er() { c "$RED" "  $1"; }
wn() { c "$YLW" "  $1"; }
inf(){ c "$DIM" "  $1"; }

header() {
    local title="$1"
    local width=46
    local pad=$(( (width - ${#title} - 2) / 2 ))
    echo ""
    c "$CYN" "  ╔$(printf '%0.s═' $(seq 1 $width))╗"
    c "$CYN" "  ║$(printf '%0.s ' $(seq 1 $pad))${BOLD}${WHT}${title}$(printf '%0.s ' $(seq 1 $pad))║"
    c "$CYN" "  ╚$(printf '%0.s═' $(seq 1 $width))╝"
    echo ""
}

separator() { c "$CYN" "  ──────────────────────────────────────────────"; }
prompt()    { echo -ne "  ${BOLD}${CYN}$1${RST}"; }

# ── Variables ────────────────────────────────────────────────────
INSTALL_DIR="/opt/mit-panel"
REPO_URL="https://raw.githubusercontent.com/liwyd/mit-panel/main"
CONTAINER="mit-panel"
DATA="$INSTALL_DIR/data"

running() { docker ps --format '{{.Names}}' 2>/dev/null | grep -q "^${CONTAINER}$"; }
exists()  { docker ps -a --format '{{.Names}}' 2>/dev/null | grep -q "^${CONTAINER}$"; }
installed() {
    if [ -d "$INSTALL_DIR" ] && [ -f "$INSTALL_DIR/docker-compose.yml" ]; then return 0; fi
    if exists; then return 0; fi
    return 1
}

find_source_dir() {
    if [ -d "$INSTALL_DIR" ] && [ -f "$INSTALL_DIR/docker-compose.yml" ]; then
        echo "$INSTALL_DIR"
        return
    fi
    local dir
    dir=$(docker inspect "$CONTAINER" --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' 2>/dev/null || true)
    if [ -n "$dir" ] && [ -d "$dir" ]; then echo "$dir"; return; fi
    dir=$(docker inspect "$CONTAINER" --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' 2>/dev/null || true)
    if [ -n "$dir" ]; then
        dir=$(dirname "$dir")
        if [ -d "$dir" ]; then echo "$dir"; return; fi
    fi
    echo "$INSTALL_DIR"
}

get_ip() { curl -s --connect-timeout 4 ifconfig.me 2>/dev/null || echo "SERVER_IP"; }

ensure_docker() {
    if command -v docker &>/dev/null; then return; fi
    wn "Docker not found. Installing..."
    curl -fsSL https://get.docker.com | bash >/dev/null 2>&1
    systemctl enable docker >/dev/null 2>&1
    systemctl start docker >/dev/null 2>&1
    ok "Docker installed."
}

# ── Install ──────────────────────────────────────────────────────
do_install() {
    ensure_docker

    echo ""
    separator
    c "$BOLD" "  Preparing"
    separator

    inf "Cloning repository..."
    git clone --quiet "https://github.com/liwyd/mit-panel.git" "$INSTALL_DIR"
    cd "$INSTALL_DIR"
    mkdir -p "$DATA"
    ok "Repository cloned."

    configure_new

    echo ""
    separator
    c "$BOLD" "  Pulling & Starting"
    separator
    inf "Pulling latest image from Docker Hub..."
    docker compose pull >/dev/null 2>&1
    ok "Image pulled."
    inf "Starting container..."
    docker compose up -d >/dev/null 2>&1
    ok "Container started."

    install_cli
    show_done "$PORT" "$URLPATH"
}

configure_new() {
    echo ""
    separator
    c "$BOLD" "  Configuration"
    separator
    read -r -p "  Admin username [admin]: " USER </dev/tty
    USER=${USER:-admin}
    read -r -s -p "  Admin password [admin]: " PASS </dev/tty
    echo ""
    PASS=${PASS:-admin}
    read -r -p "  Panel port [8000]: " PORT </dev/tty
    PORT=${PORT:-8000}
    read -r -p "  URL path [dashboard]: " URLPATH </dev/tty
    URLPATH=${URLPATH:-dashboard}

    JWT_SECRET=$(openssl rand -hex 32)
    cp .env.example .env
    sed -i "s/^ADMIN_USERNAME=.*/ADMIN_USERNAME=$USER/" .env
    sed -i "s/^ADMIN_PASSWORD=.*/ADMIN_PASSWORD=$PASS/" .env
    sed -i "s/^PORT=.*/PORT=$PORT/" .env
    sed -i "s/^URLPATH=.*/URLPATH=$URLPATH/" .env
    sed -i "s|^JWT_SECRET_KEY=.*|JWT_SECRET_KEY=\"$JWT_SECRET\"|" .env
    ok "Configuration saved."

    echo ""
    separator
    c "$BOLD" "  Telegram Top-up Bot (optional)"
    separator
    read -r -p "  Bot token (empty to skip): " BOT_TOKEN </dev/tty
    if [ -n "$BOT_TOKEN" ]; then
        read -r -p "  Superadmin Telegram IDs (comma-separated): " BOT_IDS </dev/tty
        sed -i "s/^# BOT_TOKEN=.*/BOT_TOKEN=$BOT_TOKEN/" .env
        sed -i "s/^# BOT_SUPERADMIN_IDS=.*/BOT_SUPERADMIN_IDS=$BOT_IDS/" .env
        ok "Bot configured."
    else
        inf "Bot skipped. You can configure it later by editing .env"
    fi

}

# Import is restricted to a new installation. Archive-supplied host commands,
# Compose files and renewal hooks are retained for review and never executed.
do_import() (
    set -e
    umask 077
    if installed || [ -e "$INSTALL_DIR" ]; then
        er "Import requires a fresh installation directory."
        exit 1
    fi
    read -r -p "  Backup file (.gpg, .zip or .db): " archive </dev/tty
    archive=$(realpath -e -- "$archive")
    [ -f "$archive" ] || { er "Backup file not found."; exit 1; }
    case "${archive##*.}" in
        gpg|zip|db) ;;
        *) er "Unsupported backup extension."; exit 1 ;;
    esac
    read -r -p "  Do you trust the source of this backup? [y/N]: " trusted </dev/tty
    [[ "$trusted" =~ ^[yY]$ ]] || exit 1
    command -v python3 >/dev/null || { er "Python 3 is required."; exit 1; }
    command -v git >/dev/null || { er "Git is required."; exit 1; }
    ensure_docker
    temporary=$(mktemp -d /opt/.mit-panel-import.XXXXXXXX)
    trap 'rm -rf -- "$temporary"' EXIT
    git clone --quiet "https://github.com/liwyd/mit-panel.git" "$temporary/repo"
    mkdir -m 700 "$temporary/stage"
    if [[ "${archive##*.}" == gpg ]]; then
        # Docker bind mount syntax uses commas as separators.
        [[ "$archive" != *,* ]] || { er "Backup path cannot contain commas."; exit 1; }
        read -r -s -p "  Backup passphrase: " passphrase </dev/tty
        echo ""
        [ -n "$passphrase" ] || { er "Passphrase is required."; exit 1; }
        printf '%s' "$passphrase" > "$temporary/passphrase"
        unset passphrase
        docker pull liwyd/mit-panel:latest >/dev/null
        mkdir -m 700 "$temporary/stage/gnupg"
        docker run --rm --network none --read-only --cap-drop ALL \
            --security-opt no-new-privileges \
            --env HOME=/stage --env GNUPGHOME=/stage/gnupg --env TMPDIR=/stage \
            --mount "type=bind,src=$temporary/repo,dst=/repo,readonly" \
            --mount "type=bind,src=$archive,dst=/input/archive,readonly" \
            --mount "type=bind,src=$temporary/passphrase,dst=/input/passphrase,readonly" \
            --mount "type=bind,src=$temporary/stage,dst=/stage" \
            --entrypoint /app/.venv/bin/python liwyd/mit-panel:latest \
            /repo/scripts/recovery_install.py decrypt /input/archive /input/passphrase /stage/extracted
        [ -f "$temporary/stage/extracted/panel/.env" ] || { er "Full recovery is missing .env."; exit 1; }
    else
        python3 "$temporary/repo/scripts/recovery_install.py" database "$archive" "$temporary/stage/extracted"
    fi
    python3 "$temporary/repo/scripts/recovery_install.py" prepare "$temporary/stage/extracted" "$temporary/repo"
    cd "$temporary/repo"
    if [ ! -f .env ]; then
        configure_new
    fi
    if [[ "${archive##*.}" == gpg ]]; then
        read -r -p "  Enable scheduled encrypted backups with this passphrase? [y/N]: " enable_backup </dev/tty
        if [[ "$enable_backup" =~ ^[yY]$ ]]; then
            python3 scripts/recovery_install.py schedule "$temporary/repo" enabled
            install -m 600 "$temporary/passphrase" "$temporary/repo/recovery.passphrase"
            cat > "$temporary/repo/docker-compose.override.yml" <<'COMPOSE'
services:
  mit-panel:
    volumes:
      - ./recovery.passphrase:/run/mit-panel-backup-secret:ro
COMPOSE
        else
            python3 scripts/recovery_install.py schedule "$temporary/repo" disabled
        fi
        rm -f -- "$temporary/passphrase"
    fi
    docker compose config --quiet
    docker compose pull >/dev/null
    echo "  Backup validated. Application settings and data are ready."
    read -r -p "  Install the restored panel? [y/N]: " proceed </dev/tty
    [[ "$proceed" =~ ^[yY]$ ]] || exit 1
    [ ! -e "$INSTALL_DIR" ] || { er "Installation directory already exists."; exit 1; }
    python3 scripts/recovery_install.py install-tls "$temporary/repo" /opt/ssl
    mv -T -- "$temporary/repo" "$INSTALL_DIR"
    cd "$INSTALL_DIR"
    install_cli
    ok "Panel restored."
    if [ -d "$INSTALL_DIR/recovery-review" ]; then
        wn "Host configuration is in $INSTALL_DIR/recovery-review for review."
        wn "Review Nginx and certificate renewal settings before enabling them."
    fi
    wn "Starting the panel can activate bots and scheduled jobs."
    read -r -p "  Is the old panel stopped and are you ready to start this one? [y/N]: " start_panel </dev/tty
    if [[ "$start_panel" =~ ^[yY]$ ]]; then
        # Preserve the installed directory if startup fails.
        docker compose up -d
        ok "Panel started."
    else
        inf "Panel remains stopped. Run mit-panel start when ready."
    fi
)

show_done() {
    local IP=$(get_ip)
    echo ""
    c "$GRN" "  ╔══════════════════════════════════════════════╗"
    c "$GRN" "  ║          Installation Complete!              ║"
    c "$GRN" "  ╚══════════════════════════════════════════════╝"
    echo ""
    c "$WHT" "  Panel URL: ${CYN}http://$IP:$1/$2/login${RST}"
    echo ""
    c "$WHT" "  Command:   ${CYN}mit-panel${RST}"
    echo ""
}

install_cli() {
    local SRC
    SRC=$(find_source_dir)
    cat > /usr/local/bin/mit-panel << 'CLIEOF'
#!/bin/bash
set -e

SRC="__SRC__"
cd "$SRC"

usage() {
    echo "Usage: mit-panel <command> [options]"
    echo ""
    echo "Commands:"
    echo "  status          Show panel status"
    echo "  start           Start the panel"
    echo "  stop            Stop the panel"
    echo "  restart         Restart the panel"
    echo "  update          Update the panel (pull + restart)"
    echo "  logs            View container logs"
    echo "  settings        Show current settings"
    echo "  set-username    Change admin username"
    echo "  set-password    Change admin password"
    echo "  set-port        Change panel port"
    echo "  set-urlpath     Change URL path"
    echo "  set-bot-token   Set Telegram bot token"
    echo "  edit-env        Open .env in editor (nano)"
    echo "  uninstall       Remove the panel completely"
    echo "  help            Show this help message"
}

get_env() {
    local key="$1" default="$2"
    grep "^${key}=" "$SRC/.env" 2>/dev/null | head -1 | cut -d'=' -f2- || echo "$default"
}

set_env() {
    local key="$1" value="$2"
    if grep -q "^${key}=" "$SRC/.env" 2>/dev/null; then
        sed -i "s|^${key}=.*|${key}=${value}|" "$SRC/.env"
    else
        echo "${key}=${value}" >> "$SRC/.env"
    fi
}

case "${1:-}" in
    status)
        echo ""
        echo "Panel Status"
        echo "============"
        docker compose ps
        echo ""
        ;;
    start)
        docker compose up -d && echo "Started."
        ;;
    stop)
        docker compose down && echo "Stopped."
        ;;
    restart)
        docker compose restart && echo "Restarted."
        ;;
    update)
        echo "Pulling latest source code..."
        git pull --ff-only
        docker compose config --quiet
        echo "Pulling latest image..."
        docker compose pull mit-panel
        docker compose up -d --no-deps --pull never mit-panel
        echo "Update complete."
        ;;
    logs)
        docker compose logs -f --tail=50
        ;;
    settings)
        echo ""
        echo "Current Settings"
        echo "================"
        echo "  Username: $(get_env ADMIN_USERNAME admin)"
        echo "  Password: ****"
        echo "  Port:     $(get_env PORT 8000)"
        echo "  URL Path: $(get_env URLPATH dashboard)"
        BOT_TOK=$(get_env BOT_TOKEN "")
        if [ -n "$BOT_TOK" ]; then
            echo "  Bot:      ${CYN}enabled${RST}"
        else
            echo "  Bot:      disabled"
        fi
        echo ""
        ;;
    set-username)
        if [ -z "${2:-}" ]; then
            read -r -p "New username: " val
        else
            val="$2"
        fi
        [ -z "$val" ] && echo "Aborted." && exit 1
        set_env ADMIN_USERNAME "$val"
        echo "Username updated."
        docker compose restart >/dev/null 2>&1 && echo "Restarted."
        ;;
    set-password)
        if [ -z "${2:-}" ]; then
            read -r -s -p "New password: " val
            echo ""
        else
            val="$2"
        fi
        [ -z "$val" ] && echo "Aborted." && exit 1
        set_env ADMIN_PASSWORD "$val"
        echo "Password updated."
        docker compose restart >/dev/null 2>&1 && echo "Restarted."
        ;;
    set-port)
        if [ -z "${2:-}" ]; then
            read -r -p "New port: " val
        else
            val="$2"
        fi
        [ -z "$val" ] && echo "Aborted." && exit 1
        set_env PORT "$val"
        sed -i "s|^PORT=.*|PORT=${val}|" docker-compose.yml 2>/dev/null || true
        echo "Port updated."
        docker compose down >/dev/null 2>&1
        docker compose up -d >/dev/null 2>&1
        echo "Restarted."
        ;;
    set-urlpath)
        if [ -z "${2:-}" ]; then
            read -r -p "New URL path: " val
        else
            val="$2"
        fi
        [ -z "$val" ] && echo "Aborted." && exit 1
        set_env URLPATH "$val"
        echo "URL path updated."
        docker compose restart >/dev/null 2>&1 && echo "Restarted."
        ;;
    set-bot-token)
        if [ -z "${2:-}" ]; then
            read -r -p "Bot token (empty to disable): " val
        else
            val="$2"
        fi
        if [ -z "$val" ]; then
            set_env BOT_TOKEN ""
            echo "Bot disabled."
        else
            set_env BOT_TOKEN "$val"
            if [ -z "$(get_env BOT_SUPERADMIN_IDS "")" ]; then
                read -r -p "Superadmin Telegram IDs (comma-separated): " ids
                set_env BOT_SUPERADMIN_IDS "$ids"
            fi
            echo "Bot token updated."
        fi
        docker compose restart >/dev/null 2>&1 && echo "Restarted."
        ;;
    edit-env)
        ${EDITOR:-nano} "$SRC/.env"
        echo "Restarting..."
        docker compose restart >/dev/null 2>&1 && echo "Restarted."
        ;;
    uninstall)
        read -r -p "Are you sure? All data will be deleted! (y/N): " c
        if [ "$c" = "y" ] || [ "$c" = "Y" ]; then
            docker compose down -v
            rm -rf "$SRC"
            rm -f /usr/local/bin/mit-panel
            echo "Uninstalled."
        else
            echo "Cancelled."
        fi
        ;;
    help|-h|--help)
        usage
        ;;
    *)
        usage
        exit 1
        ;;
esac
CLIEOF
    sed -i "s|__SRC__|${SRC}|g" /usr/local/bin/mit-panel
    chmod +x /usr/local/bin/mit-panel
}

# ── Actions ──────────────────────────────────────────────────────
action_update() {
    local SRC
    SRC=$(find_source_dir)
    cd "$SRC"
    echo ""
    header "Updating MIT Panel"
    inf "Pulling latest source code..."
    [ -d .git ] || { er "Git checkout required. Preserve your existing installation."; return 1; }
    git pull --ff-only --quiet
    ok "Source code updated."
    docker compose config --quiet
    inf "Pulling latest image..."
    docker compose pull mit-panel
    ok "Image pulled."

    inf "Starting container..."
    docker compose up -d --no-deps --pull never mit-panel
    ok "Container started."

    # Self-update the CLI script from the freshly pulled repo
    inf "Updating CLI script..."
    if bash "$SRC/install.sh" --install-cli 2>/dev/null; then
        ok "CLI script updated."
    else
        wn "Could not update CLI script. Run: bash $SRC/install.sh --install-cli"
    fi

    echo ""
    ok "Update complete!"
    echo ""
}

action_stop() {
    if ! running; then wn "Already stopped."; return; fi
    read -r -p "  Stop panel? [Y/n]: " c </dev/tty
    [[ "$c" =~ ^[nN] ]] && return
    cd "$(find_source_dir)"
    inf "Stopping..."
    docker compose down >/dev/null 2>&1
    ok "Stopped."
}

action_start() {
    if running; then wn "Already running."; return; fi
    cd "$(find_source_dir)"
    inf "Starting..."
    docker compose up -d >/dev/null 2>&1
    ok "Started."
}

action_restart() {
    cd "$(find_source_dir)"
    inf "Restarting..."
    docker compose restart >/dev/null 2>&1
    ok "Restarted."
}

action_logs() {
    cd "$(find_source_dir)"
    docker compose logs -f --tail=50
}

action_env() {
    local SRC
    SRC=$(find_source_dir)
    echo ""
    header "Current Settings"
    local U=$(grep "^ADMIN_USERNAME=" "$SRC/.env" 2>/dev/null | head -1 | cut -d'=' -f2- || echo "admin")
    local P=$(grep "^PORT=" "$SRC/.env" 2>/dev/null | head -1 | cut -d'=' -f2- || echo "8000")
    local PP=$(grep "^URLPATH=" "$SRC/.env" 2>/dev/null | head -1 | cut -d'=' -f2- || echo "dashboard")
    c "$WHT" "  Username:  ${CYN}$U${RST}"
    c "$WHT" "  Password:  ${CYN}****${RST}"
    c "$WHT" "  Port:      ${CYN}$P${RST}"
    c "$WHT" "  URL Path:  ${CYN}$PP${RST}"
    echo ""
    echo "  1.  Change username"
    echo "  2.  Change password"
    echo "  3.  Change port"
    echo "  4.  Change URL path"
    echo "  5.  Edit .env manually (nano)"
    echo ""
    read -r -p "  Choose [0]: " c </dev/tty
    c=${c:-0}

    case "$c" in
        1)
            read -r -p "  New username: " v </dev/tty
            [ -n "$v" ] && sed -i "s|^ADMIN_USERNAME=.*|ADMIN_USERNAME=${v}|" "$SRC/.env" && ok "Updated."
            ;;
        2)
            read -r -s -p "  New password: " v </dev/tty
            echo ""
            [ -n "$v" ] && sed -i "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=${v}|" "$SRC/.env" && ok "Updated."
            ;;
        3)
            read -r -p "  New port: " v </dev/tty
            [ -n "$v" ] && sed -i "s|^PORT=.*|PORT=${v}|" "$SRC/.env" && ok "Updated."
            ;;
        4)
            read -r -p "  New URL path: " v </dev/tty
            [ -n "$v" ] && sed -i "s|^URLPATH=.*|URLPATH=${v}|" "$SRC/.env" && ok "Updated."
            ;;
        5) ${EDITOR:-nano} "$SRC/.env" ;;
        0) return ;;
    esac

    if [ "$c" != "0" ] && [ "$c" != "5" ]; then
        echo ""
        read -r -p "  Restart now? [Y/n]: " r </dev/tty
        if [[ ! "$r" =~ ^[nN] ]]; then
            cd "$SRC"
            docker compose restart >/dev/null 2>&1
            ok "Restarted."
        fi
    fi
}

action_uninstall() {
    local SRC
    SRC=$(find_source_dir)
    echo ""
    er "WARNING: All data will be deleted!"
    read -r -p "  Continue? [y/N]: " c </dev/tty
    [[ ! "$c" =~ ^[yY] ]] && return
    cd "$SRC"
    docker compose down -v >/dev/null 2>&1
    if [ "$SRC" = "$INSTALL_DIR" ]; then
        rm -rf "$INSTALL_DIR"
    fi
    rm -f /usr/local/bin/mit-panel
    ok "Uninstalled."
}

# ── Menus ────────────────────────────────────────────────────────
menu_installed() {
    local STATUS="running"
    local SCOLOR="$GRN"
    if ! running; then
        if exists; then STATUS="stopped"; SCOLOR="$YLW"; else STATUS="offline"; SCOLOR="$RED"; fi
    fi
    local SRC
    SRC=$(find_source_dir)

    header "MIT Panel Manager"
    c "$WHT" "  Status:  ${SCOLOR}${BOLD}${STATUS}${RST}"
    c "$WHT" "  Path:    ${DIM}${SRC}${RST}"
    echo ""
    separator
    c "$BOLD" "  Actions"
    separator
    echo ""
    echo "  1.  Update"
    echo "  2.  Stop"
    echo "  3.  Start"
    echo "  4.  Restart"
    echo "  5.  Logs"
    echo "  6.  Settings"
    echo "  7.  Uninstall"
    echo ""
    c "$DIM" "  0.  Exit"
    echo ""
    read -r -p "  Choose [0]: " c </dev/tty
    c=${c:-0}
    case "$c" in
        1) action_update ;;
        2) action_stop ;;
        3) action_start ;;
        4) action_restart ;;
        5) action_logs ;;
        6) action_env ;;
        7) action_uninstall ;;
        0) exit 0 ;;
    esac
}

menu_fresh() {
    if exists; then
        header "Existing Container Detected"
        inf "A mit-panel container was found on this system."
        echo ""
        echo "  1.  Manage existing panel"
        echo "  2.  Fresh install (new)"
        echo ""
        c "$DIM" "  0.  Exit"
        echo ""
        read -r -p "  Choose [0]: " c </dev/tty
        c=${c:-0}
        case "$c" in
            1) return ;;
            2) do_install ;;
            0) exit 0 ;;
        esac
    else
        header "MIT Panel Installer"
        inf "MIT Panel is not installed yet."
        echo ""
        echo "  1.  Install"
        echo "  2.  Install from backup"
        echo ""
        c "$DIM" "  0.  Exit"
        echo ""
        read -r -p "  Choose [0]: " c </dev/tty
        c=${c:-0}
        case "$c" in
            1) do_install ;;
            2) do_import ;;
            0) exit 0 ;;
        esac
    fi
}

main() {
    if [[ $EUID -ne 0 ]]; then
        er "Error: This script must be run as root."
        er "Run with: sudo bash install.sh"
        exit 1
    fi

    clear
    while true; do
        if installed; then menu_installed; else menu_fresh; fi
    done
}

if [[ "${1:-}" == "--install-cli" ]]; then
    install_cli
else
    main "$@"
fi
