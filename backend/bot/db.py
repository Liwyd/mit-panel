"""SQLite persistence for top-up requests: audit trail + idempotency guard.

A single small table, plain sqlite3 (no ORM needed). The request must survive
bot restarts because manual card-to-card review can take hours/days, and the
atomic pending->approved/rejected flip is what stops a double-tapped Approve
button from double-crediting an admin's traffic balance.
"""

from __future__ import annotations

import os
import logging
import json
import hashlib
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from backend.bot.config import bot_config


def _connect() -> sqlite3.Connection:
    directory = os.path.dirname(bot_config.sqlite_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(bot_config.sqlite_path)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """Add a column to an already-created table. There are no migrations here,
    so this is what lets an existing deployment pick up new columns on restart."""
    existing = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _enable_wal() -> None:
    """Switch the database file to WAL once (the mode is persistent).

    The monitoring agents write a sample every few seconds, and WAL keeps those
    writes from blocking the panel's readers (and the other way round). It has
    to run outside any transaction, hence its own short connection. A failure
    (for instance a writer holding the file at that instant) is harmless: the
    next start tries again."""
    conn = None
    try:
        conn = _connect()
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        logging.getLogger(__name__).warning("could not enable WAL mode", exc_info=True)
    finally:
        if conn is not None:
            conn.close()


_MON_SAMPLE_REAL = (
    "cpu cpu_user cpu_sys cpu_iowait cpu_steal load1 load5 load15 "
    "psi_cpu10 psi_mem10 psi_memfull10 psi_io10 "
    "psi_cpu60 psi_mem60 psi_memfull60 psi_io60 "
    "swapin_ps swapout_ps inode_pct disk_read_bps disk_write_bps "
    "net_rx_bps net_tx_bps tcp_retrans_pct conntrack_pct net_errs net_drops"
).split()
_MON_SAMPLE_INT = (
    "mem_total mem_avail swap_total swap_used oom_kills disk_total disk_used "
    "disk_avail net_rx_bytes net_tx_bytes tcp_estab tcp_timewait "
    "procs_running procs_blocked"
).split()


def _init_monitoring_schema(conn: sqlite3.Connection) -> None:
    """Infrastructure monitoring tables (docs/monitoring.md section 2).

    Idempotent DDL only. Rows are keyed by the id of a `servers` row; nothing
    here is a foreign key because the servers table belongs to SQLAlchemy and
    the monitoring writers must keep working on their own connections."""
    sample_cols = ",\n                ".join(
        [f"{c} REAL" for c in _MON_SAMPLE_REAL] + [f"{c} INTEGER" for c in _MON_SAMPLE_INT]
    )
    conn.executescript(
        f"""
        CREATE TABLE IF NOT EXISTS mon_samples (
            server_id INTEGER NOT NULL,
            ts TEXT NOT NULL,
            {sample_cols},
            PRIMARY KEY (server_id, ts)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS ix_mon_samples_ts ON mon_samples(ts);

        -- res is the bucket width in seconds (60, 300, 3600). For the sum-kind
        -- metrics (traffic bytes) `avg` holds the SUM over the bucket and
        -- min/max the smallest/largest per-sample value; see monitoring/store.py.
        CREATE TABLE IF NOT EXISTS mon_rollup (
            server_id INTEGER NOT NULL,
            res INTEGER NOT NULL,
            ts TEXT NOT NULL,
            metric TEXT NOT NULL,
            avg REAL,
            min REAL,
            max REAL,
            n INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (server_id, res, ts, metric)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS ix_mon_rollup_res_ts ON mon_rollup(res, ts);
        CREATE TABLE IF NOT EXISTS mon_rollup_state (
            res INTEGER PRIMARY KEY,
            watermark TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mon_state (
            server_id INTEGER PRIMARY KEY,
            boot_id TEXT,
            seq INTEGER,
            last_ts TEXT,
            agent_version TEXT,
            capabilities TEXT,
            static_json TEXT,
            docker_json TEXT,
            services_json TEXT,
            checks_json TEXT,
            top_json TEXT,
            prev_counters_json TEXT,
            updated_at TEXT,
            interval_s INTEGER,
            cpu_cores INTEGER,
            clock_skew_s REAL
        );

        CREATE TABLE IF NOT EXISTS mon_proc_samples (
            server_id INTEGER NOT NULL,
            ts TEXT NOT NULL,
            name TEXT NOT NULL,
            cpu_pct REAL,
            rss INTEGER,
            PRIMARY KEY (server_id, ts, name)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS ix_mon_proc_samples_ts ON mon_proc_samples(ts);

        CREATE TABLE IF NOT EXISTS mon_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            key TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL,
            title TEXT NOT NULL,
            detail_json TEXT,
            started_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            resolved_at TEXT,
            acked_at TEXT,
            acked_by TEXT,
            notified_at TEXT,
            notified_severity TEXT
        );
        -- One open incident per (server, kind, key): the dedup the alert
        -- engine relies on, enforced by the database as well.
        CREATE UNIQUE INDEX IF NOT EXISTS ux_mon_events_open
            ON mon_events(server_id, kind, key) WHERE resolved_at IS NULL;
        CREATE INDEX IF NOT EXISTS ix_mon_events_server ON mon_events(server_id, started_at);
        CREATE INDEX IF NOT EXISTS ix_mon_events_started ON mon_events(started_at);
        CREATE INDEX IF NOT EXISTS ix_mon_events_notified ON mon_events(server_id, kind, notified_at);

        CREATE TABLE IF NOT EXISTS mon_certs (
            server_id INTEGER NOT NULL,
            domain TEXT NOT NULL,
            source TEXT,
            path TEXT NOT NULL,
            not_after TEXT,
            not_before TEXT,
            issuer TEXT,
            sans_json TEXT,
            renewable INTEGER NOT NULL DEFAULT 0,
            auto_renew INTEGER NOT NULL DEFAULT 0,
            seen_at TEXT,
            PRIMARY KEY (server_id, domain, path)
        );

        -- Certificates the superadmin chose to stop watching. A table of its
        -- own (not a column of mon_certs) so a rescan, which upserts and
        -- deletes mon_certs rows, can never clear it.
        -- An alert closed by hand from the panel: it is not reopened until its rule
        -- sees the condition clear (resolve), or until expires_at.
        CREATE TABLE IF NOT EXISTS mon_dismissals (
            server_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            key TEXT NOT NULL DEFAULT '',
            event_id INTEGER,
            dismissed_by TEXT,
            dismissed_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            PRIMARY KEY (server_id, kind, key)
        );

        CREATE TABLE IF NOT EXISTS mon_cert_ignores (
            server_id INTEGER NOT NULL,
            domain TEXT NOT NULL,
            ignored_by TEXT,
            ignored_at TEXT NOT NULL,
            reason TEXT,
            PRIMARY KEY (server_id, domain)
        );

        CREATE TABLE IF NOT EXISTS mon_commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id INTEGER NOT NULL,
            type TEXT NOT NULL,
            args_json TEXT,
            requested_by TEXT,
            requested_at TEXT NOT NULL,
            delivered_at TEXT,
            finished_at TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            exit_code INTEGER,
            output TEXT,
            error TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_mon_commands_server ON mon_commands(server_id, status);
        CREATE INDEX IF NOT EXISTS ix_mon_commands_requested ON mon_commands(requested_at);

        CREATE TABLE IF NOT EXISTS mon_config (
            server_id INTEGER PRIMARY KEY,
            role TEXT,
            location TEXT,
            services_json TEXT,
            checks_json TEXT,
            cert_paths_json TEXT,
            ifaces_json TEXT,
            overrides_json TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            marzban_node_ids_json TEXT
        );

        -- Owner-entered network route/cost metadata and manual vendor readings.
        -- Keep only recent hourly comparisons and bounded manual snapshots.
        CREATE TABLE IF NOT EXISTS mon_overhead_config (
            server_id INTEGER PRIMARY KEY,
            role TEXT NOT NULL DEFAULT 'other',
            route_id TEXT NOT NULL DEFAULT '',
            route_mode TEXT NOT NULL DEFAULT 'shared',
            cost_per_gb REAL,
            cost_currency TEXT NOT NULL DEFAULT 'toman',
            node_coefficients_json TEXT NOT NULL DEFAULT '{{}}',
            roles_json TEXT NOT NULL DEFAULT '[]',
            route_ids_json TEXT NOT NULL DEFAULT '[]',
            rx_weight REAL NOT NULL DEFAULT 1,
            tx_weight REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS mon_overhead_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            server_id INTEGER,
            at TEXT NOT NULL,
            quota_gb REAL,
            package_gb REAL,
            counter_gb REAL
        );
        CREATE INDEX IF NOT EXISTS ix_mon_overhead_snapshots_at
            ON mon_overhead_snapshots(at);
        CREATE TABLE IF NOT EXISTS mon_overhead_node_hourly (
            panel_id INTEGER NOT NULL,
            node_id INTEGER NOT NULL,
            ts TEXT NOT NULL,
            name TEXT,
            rx_bytes INTEGER NOT NULL DEFAULT 0,
            tx_bytes INTEGER NOT NULL DEFAULT 0,
            user_rx_bytes INTEGER,
            user_tx_bytes INTEGER,
            user_used_bytes INTEGER,
            mapped_coefficients_json TEXT NOT NULL DEFAULT '{{}}',
            PRIMARY KEY(panel_id, node_id, ts)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS ix_mon_overhead_node_hourly_ts
            ON mon_overhead_node_hourly(ts);

        CREATE TABLE IF NOT EXISTS mon_topology_nodes (
            panel_id INTEGER NOT NULL,
            node_id INTEGER NOT NULL,
            name TEXT,
            address TEXT,
            port INTEGER,
            api_port INTEGER,
            protocol TEXT,
            usage_coefficient REAL,
            status TEXT,
            xray_version TEXT,
            discovery_json TEXT NOT NULL DEFAULT '{{}}',
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            removed_at TEXT,
            manual_override_json TEXT,
            manual_override_reason TEXT,
            manual_override_updated_at TEXT,
            PRIMARY KEY(panel_id, node_id)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS ix_mon_topology_nodes_seen ON mon_topology_nodes(last_seen_at);

        CREATE TABLE IF NOT EXISTS mon_topology_agents (
            server_id INTEGER PRIMARY KEY,
            topology_json TEXT NOT NULL,
            discovered_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            manual_override_json TEXT,
            manual_override_reason TEXT,
            manual_override_updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS mon_topology_routes (
            route_id TEXT PRIMARY KEY,
            source_key TEXT NOT NULL,
            target_key TEXT,
            local_port INTEGER,
            remote_address TEXT,
            remote_port INTEGER,
            protocol TEXT,
            reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mon_topology_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_type TEXT NOT NULL,
            entity_key TEXT NOT NULL,
            kind TEXT NOT NULL,
            old_json TEXT,
            new_json TEXT,
            detected_at TEXT NOT NULL,
            acknowledged_at TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_mon_topology_changes_detected ON mon_topology_changes(detected_at);

        CREATE TABLE IF NOT EXISTS mon_silences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            server_id INTEGER,
            kind TEXT,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            reason TEXT,
            created_by TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_mon_silences_ends ON mon_silences(ends_at);

        CREATE TABLE IF NOT EXISTS mon_nodes (
            node_id INTEGER NOT NULL,
            panel_id INTEGER NOT NULL,
            name TEXT,
            status TEXT,
            message TEXT,
            server_id INTEGER,
            changed_at TEXT,
            PRIMARY KEY (panel_id, node_id)
        );
        """
    )
    _ensure_column(conn, "mon_overhead_config", "roles_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "mon_overhead_config", "route_ids_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "mon_overhead_config", "rx_weight", "REAL NOT NULL DEFAULT 1")
    _ensure_column(conn, "mon_overhead_config", "tx_weight", "REAL NOT NULL DEFAULT 0")
    _ensure_column(conn, "mon_overhead_node_hourly", "user_rx_bytes", "INTEGER")
    _ensure_column(conn, "mon_overhead_node_hourly", "user_tx_bytes", "INTEGER")
    _ensure_column(conn, "mon_overhead_node_hourly", "user_used_bytes", "INTEGER")
    _ensure_column(conn, "mon_overhead_node_hourly", "mapped_coefficients_json", "TEXT NOT NULL DEFAULT '{}'")
    _ensure_column(conn, "mon_topology_agents", "manual_override_json", "TEXT")
    _ensure_column(conn, "mon_topology_agents", "manual_override_reason", "TEXT")
    _ensure_column(conn, "mon_topology_agents", "manual_override_updated_at", "TEXT")


def _init_reseller_schema(conn: sqlite3.Connection) -> None:
    """«نماینده» tier (backend/bot/reseller.py): a sub-admin promoted to run
    sub-admins of their own. Every row here is written only when the
    superadmin promotes someone; with none, nothing in the panel reads them
    to any effect."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS resellers (
            -- admin_id is the reseller's own sub-admin account (admins.id).
            admin_id INTEGER PRIMARY KEY,
            telegram_id INTEGER,
            status TEXT NOT NULL DEFAULT 'active',      -- 'active' | 'revoked'
            brand_name TEXT,
            slug TEXT UNIQUE,                            -- login link ?b=<slug>
            logo_file TEXT,                              -- file name under the logo dir
            theme TEXT NOT NULL DEFAULT 'purple',        -- purple|green|blue|gray
            bf_enabled INTEGER NOT NULL DEFAULT 0,
            bf_ends_at TEXT,
            -- Settings for the reseller's own top-up bot (their members' card).
            card_number TEXT,
            card_holder TEXT,
            min_gb REAL,
            max_gb REAL,
            price_per_gb REAL,
            -- Plain text, like the panel passwords next to it in this file.
            bot_token TEXT,
            bot_username TEXT,
            bot_enabled INTEGER NOT NULL DEFAULT 0,
            granted_by INTEGER,
            granted_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS reseller_members (
            admin_id INTEGER PRIMARY KEY,
            reseller_id INTEGER NOT NULL,
            attached_at TEXT,
            attached_by INTEGER
        );
        CREATE INDEX IF NOT EXISTS ix_reseller_members_reseller
            ON reseller_members(reseller_id);
        CREATE TABLE IF NOT EXISTS reseller_panels (
            reseller_id INTEGER NOT NULL,
            panel_name TEXT NOT NULL,
            PRIMARY KEY (reseller_id, panel_name)
        );
        CREATE TABLE IF NOT EXISTS reseller_grants (
            -- invoice_id: NULL = legacy unbilled, 0 = covered by metering,
            -- -1 = debited at transfer, positive = historical invoice id.
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reseller_id INTEGER NOT NULL,
            admin_id INTEGER NOT NULL,
            bytes INTEGER NOT NULL,
            source TEXT NOT NULL,                        -- create | grant | topup
            at TEXT NOT NULL,
            invoice_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS ix_reseller_grants_billing
            ON reseller_grants(reseller_id, invoice_id);
        CREATE TABLE IF NOT EXISTS reseller_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reseller_id INTEGER NOT NULL,
            code TEXT NOT NULL,
            percent INTEGER NOT NULL CHECK (percent BETWEEN 1 AND 90),
            enabled INTEGER NOT NULL DEFAULT 1,
            uses INTEGER NOT NULL DEFAULT 0,
            created_at TEXT,
            UNIQUE (reseller_id, code)
        );
        CREATE TABLE IF NOT EXISTS reseller_topups (
            -- A member's card-to-card top-up in their reseller's own bot. The
            -- row is the whole queue: pending until the reseller approves
            -- (volume granted in the same transaction) or rejects it.
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reseller_id INTEGER NOT NULL,
            admin_id INTEGER NOT NULL,                   -- the member's panel
            telegram_id INTEGER NOT NULL,                -- who paid
            gb REAL NOT NULL,
            amount INTEGER NOT NULL,                     -- toman, after any code
            code TEXT,
            status TEXT NOT NULL DEFAULT 'pending',      -- pending | approved | rejected
            file_id TEXT,                                -- the receipt photo, for that bot
            created_at TEXT NOT NULL,
            reviewed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_reseller_topups_queue
            ON reseller_topups(reseller_id, status);
        CREATE TABLE IF NOT EXISTS reseller_sales (
            -- A stranger's card-to-card purchase of a NEW panel in a reseller's
            -- own bot. pending until the reseller approves (the panel is then
            -- created as the reseller's member and its volume billed to them
            -- like any other grant) or rejects it. 'approving' is the claim
            -- held while the panel is being created; a row never stays there.
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reseller_id INTEGER NOT NULL,
            telegram_id INTEGER NOT NULL,                -- the buyer
            username TEXT NOT NULL,                      -- the panel login they chose
            -- Plain text, and only while the row is pending: it is set to NULL
            -- the moment the row leaves 'pending' (claimed, rejected, failed).
            password TEXT,
            panel TEXT,                                  -- filled once a panel is chosen
            gb REAL NOT NULL,
            amount INTEGER NOT NULL,                     -- toman, after code and occasion
            code TEXT,
            occasion_percent INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',      -- pending | approving | approved | rejected | failed
            file_id TEXT,                                -- the receipt photo, for that bot
            admin_id INTEGER,                            -- the panel that was created
            error TEXT,
            created_at TEXT NOT NULL,
            reviewed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_reseller_sales_queue
            ON reseller_sales(reseller_id, status);
        CREATE TABLE IF NOT EXISTS reseller_bot_users (
            -- Who has already started a reseller's own bot: the reseller is
            -- told the first time only (reseller_bots/delivery.py).
            reseller_id INTEGER NOT NULL,
            telegram_id INTEGER NOT NULL,
            first_seen_at TEXT NOT NULL,
            PRIMARY KEY (reseller_id, telegram_id)
        );
        CREATE TABLE IF NOT EXISTS reseller_meter_parts (
            -- A metered reseller is billed for their own usage plus their
            -- members'. Each member's Marzban counter is followed here so a
            -- reset of one counter can never double-count the others.
            reseller_id INTEGER NOT NULL,
            admin_id INTEGER NOT NULL,
            last_raw INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (reseller_id, admin_id)
        );
        CREATE TABLE IF NOT EXISTS reseller_holds (
            -- A lock/disable placed by a reseller on a subtree member. Records
            -- who placed it so a lower reseller can never undo an upper one's
            -- hold; the reseller who placed it (or an ancestor) may lift it.
            admin_id INTEGER NOT NULL,
            kind TEXT NOT NULL,                         -- lock | disable
            by_reseller_id INTEGER NOT NULL,
            at TEXT NOT NULL,
            PRIMARY KEY (admin_id, kind)
        );
        CREATE TABLE IF NOT EXISTS reseller_reservations (
            -- Volume reserved for a create_member call before the panel is
            -- called, so concurrent creates cannot overspend the balance. It
            -- is settled into a grant on success and refunded on failure, or
            -- refunded by recover_reservations() after an interrupted process.
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reseller_id INTEGER NOT NULL,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            panel TEXT NOT NULL,
            telegram_id INTEGER,
            bytes INTEGER NOT NULL,
            debited INTEGER NOT NULL DEFAULT 0,
            at TEXT NOT NULL
        );
        """
    )
    # Whether the reseller's members get the main panel's occasions (themes and
    # discounts). bf_enabled / bf_ends_at above are the old per-reseller switch,
    # kept in the table but no longer read.
    _ensure_column(conn, "resellers", "inherit_occasions", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "resellers", "branding_enabled", "INTEGER NOT NULL DEFAULT 1")


def init_db() -> None:
    _enable_wal()
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS topup_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_telegram_id INTEGER NOT NULL,
                admin_username TEXT,
                requested_gb REAL NOT NULL,
                toman_amount INTEGER NOT NULL,
                receipt_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reviewed_by INTEGER,
                reject_reason TEXT,
                created_at TEXT NOT NULL,
                reviewed_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_users (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS password_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_telegram_id INTEGER NOT NULL,
                admin_username TEXT,
                new_password TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                applied_at TEXT,
                applied_by INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS weekly_payment (
                username TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wallets (
                telegram_id INTEGER PRIMARY KEY,
                balance INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS debts (
                username TEXT PRIMARY KEY,
                telegram_id INTEGER,
                amount INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS invoices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                description TEXT,
                due_at TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                paid_at TEXT,
                last_reminded_date TEXT
            )
            """
        )
        # Every sale as it happens. None of the payment paths leave a usable
        # trail by themselves: a card sale is only an approved receipt, a wallet
        # sale moves two balances, and weekly credit becomes a debt that vanishes
        # once it is settled.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                username TEXT,
                gb REAL NOT NULL DEFAULT 0,
                amount INTEGER NOT NULL DEFAULT 0,
                method TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        # Stable source references make retried financial producers
        # idempotent without guessing from username, amount, volume or time.
        _ensure_column(conn, "sales", "source_type", "TEXT")
        _ensure_column(conn, "sales", "source_id", "TEXT")
        _ensure_column(conn, "sales", "parent_sale_id", "INTEGER")
        _ensure_column(conn, "sales", "source_event_at", "TEXT")
        _ensure_column(conn, "sales", "revenue_class", "TEXT NOT NULL DEFAULT 'legacy_unknown'")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS invoice_grant_reclassifications ("
            "invoice_id INTEGER PRIMARY KEY, source_grant_sale_id INTEGER NOT NULL UNIQUE, "
            "grant_reversal_sale_id INTEGER NOT NULL UNIQUE, invoice_sale_id INTEGER NOT NULL UNIQUE, "
            "applied_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS invoice_grant_reservations ("
            "source_grant_sale_id INTEGER PRIMARY KEY, invoice_id INTEGER NOT NULL UNIQUE, "
            "created_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS manual_invoice_allocations ("
            "invoice_id INTEGER NOT NULL, source_grant_sale_id INTEGER NOT NULL, "
            "gb REAL NOT NULL, created_at TEXT NOT NULL, applied_at TEXT, "
            "PRIMARY KEY (source_grant_sale_id, invoice_id))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS invoice_creation_keys ("
            "creation_key TEXT PRIMARY KEY, payload TEXT NOT NULL, invoice_id INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sales_source_keys ("
            "source_type TEXT NOT NULL, source_id TEXT NOT NULL, sale_id INTEGER NOT NULL, "
            "PRIMARY KEY (source_type, source_id))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS financial_operations ("
            "source_type TEXT NOT NULL, source_id TEXT NOT NULL, status TEXT NOT NULL, "
            "payload TEXT NOT NULL DEFAULT '{}', "
            "result TEXT, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "PRIMARY KEY (source_type, source_id))"
        )
        _ensure_column(conn, "financial_operations", "payload", "TEXT NOT NULL DEFAULT '{}'")
        _ensure_column(conn, "financial_operations", "result", "TEXT")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS financial_cash_receipts ("
            "source_type TEXT NOT NULL, source_id TEXT NOT NULL, amount INTEGER NOT NULL, "
            "telegram_id INTEGER, username TEXT, channel TEXT NOT NULL, "
            "purpose TEXT NOT NULL DEFAULT 'sale', created_at TEXT NOT NULL, "
            "PRIMARY KEY (source_type, source_id))"
        )
        _ensure_column(conn, "financial_cash_receipts", "purpose", "TEXT NOT NULL DEFAULT 'sale'")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS financial_reconciliations ("
            "correction_id TEXT PRIMARY KEY, source_type TEXT NOT NULL, source_id INTEGER NOT NULL, "
            "sale_id INTEGER NOT NULL UNIQUE, original_gb REAL NOT NULL, corrected_gb REAL NOT NULL, "
            "grant_sale_id INTEGER UNIQUE, applied_at TEXT NOT NULL, manifest_sha256 TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'applied', rolled_back_at TEXT, "
            "UNIQUE (source_type, source_id))"
        )
        _ensure_column(conn, "financial_reconciliations", "status", "TEXT NOT NULL DEFAULT 'applied'")
        _ensure_column(conn, "financial_reconciliations", "rolled_back_at", "TEXT")
        conn.execute(
            "INSERT OR IGNORE INTO sales_source_keys (source_type, source_id, sale_id) "
            "SELECT source_type, source_id, MIN(id) FROM sales "
            "WHERE source_type IS NOT NULL AND source_id IS NOT NULL "
            "GROUP BY source_type, source_id"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS traffic_history (
                username TEXT NOT NULL,
                date TEXT NOT NULL,
                traffic_bytes INTEGER NOT NULL,
                initial_bytes INTEGER NOT NULL,
                PRIMARY KEY (username, date)
            )
            """
        )
        _ensure_column(conn, "traffic_history", "prepaid_bytes", "INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS traffic_warnings (
                username TEXT PRIMARY KEY,
                last_bucket TEXT NOT NULL,
                notified_at TEXT NOT NULL
            )
            """
        )
        # Daily usage forecast is opt-in: only a row with enabled = 1 receives it.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS forecast_subscriptions (
                telegram_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tutorials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                content_type TEXT NOT NULL,
                text TEXT,
                file_id TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS admin_prices (
                admin_username TEXT PRIMARY KEY,
                price_per_gb REAL NOT NULL
            )
            """
        )

        # Sub-admins marked as observers (ناظر): billed by nobody. Marking one
        # freezes the weekly meter, keeps the usage sync from charging them and
        # stops every reminder, so the row exists purely as the skip list those
        # sweeps consult. Keyed by panel username because that is what the
        # invoice, debt and settlement rows are keyed by.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS observer_admins (
                admin_username TEXT PRIMARY KEY,
                marked_at TEXT NOT NULL,
                marked_by INTEGER
            )
            """
        )

        # A reseller locked out of MIT Panel's dashboard while they owe money.
        # Holds the exact pre-lock bcrypt hash, which is the only copy that can
        # put the admin back the way they were. Marzban is deliberately not
        # involved: the reseller's panel password there stays untouched.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS admin_locks (
                admin_username TEXT PRIMARY KEY,
                original_hashed_password TEXT NOT NULL,
                locked_at TEXT NOT NULL,
                reason TEXT NOT NULL
            )
            """
        )

        # Retain the previous consumption meter's historical rows.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS created_volume_baselines (
                owner TEXT PRIMARY KEY,
                week_stamp TEXT NOT NULL,
                total_bytes INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS panel_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                username TEXT,
                panel_name TEXT NOT NULL,
                traffic_gb REAL NOT NULL,
                receipt_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reject_reason TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                reviewed_at TEXT,
                reviewed_by INTEGER,
                referral_code_id INTEGER,
                desired_username TEXT,
                desired_password TEXT
            )
            """
        )
        # Presentation metadata belongs in the bot ledger rather than the
        # panel's ORM schema: deployments update this file idempotently and
        # existing admins must remain untouched.  The number is stable for a
        # Telegram account even when a panel is later deleted (gaps are OK).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS panel_metadata (
                admin_username TEXT PRIMARY KEY,
                telegram_id INTEGER NOT NULL,
                panel_number INTEGER NOT NULL,
                admin_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(telegram_id, panel_number)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_panel_metadata_owner "
            "ON panel_metadata(telegram_id, panel_number)"
        )
        _ensure_column(conn, "panel_metadata", "admin_note", "TEXT NOT NULL DEFAULT ''")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS referral_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_telegram_id INTEGER NOT NULL,
                code TEXT NOT NULL UNIQUE,
                bonus_percent REAL NOT NULL DEFAULT 12.0,
                price_per_gb REAL NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS referral_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code_id INTEGER NOT NULL,
                buyer_telegram_id INTEGER NOT NULL,
                buyer_username TEXT,
                traffic_gb REAL NOT NULL,
                bonus_granted_gb REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )

        # One row per completed Black Friday purchase or discounted settlement.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS black_friday_purchases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                username TEXT,
                kind TEXT NOT NULL,
                paid_gb REAL NOT NULL DEFAULT 0,
                gift_gb REAL NOT NULL DEFAULT 0,
                amount INTEGER NOT NULL DEFAULT 0,
                list_amount INTEGER NOT NULL DEFAULT 0,
                method TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )

        # Columns added after the tables above first shipped.
        _ensure_column(conn, "topup_requests", "kind", "TEXT NOT NULL DEFAULT 'topup'")
        _ensure_column(conn, "bot_users", "is_linked", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "tutorials", "source_chat_id", "INTEGER")
        _ensure_column(conn, "tutorials", "source_message_id", "INTEGER")
        _ensure_column(conn, "debts", "overdue_since", "TEXT")
        _ensure_column(conn, "topup_requests", "invoice_id", "INTEGER")
        # Black Friday requests: what was paid for, what was gifted, and the
        # list-price amount (a top-up) or the debt/invoice amount it settles.
        _ensure_column(conn, "topup_requests", "bf_paid_gb", "REAL")
        _ensure_column(conn, "topup_requests", "bf_gift_gb", "REAL")
        _ensure_column(conn, "topup_requests", "bf_credit_amount", "INTEGER")
        # When a non-payment warning was last sent for a bill.
        _ensure_column(conn, "invoices", "last_warned_at", "TEXT")
        _ensure_column(conn, "debts", "last_warned_at", "TEXT")
        _ensure_column(conn, "panel_requests", "desired_username", "TEXT")
        _ensure_column(conn, "panel_requests", "desired_password", "TEXT")
        # A Black Friday new-panel purchase carries its locked quote and how it
        # was paid, so an approval after the event ended honours the price and a
        # rejection knows whether to refund the wallet.
        _ensure_column(conn, "panel_requests", "bf_total", "INTEGER")
        _ensure_column(conn, "panel_requests", "bf_paid_gb", "REAL")
        _ensure_column(conn, "panel_requests", "bf_gift_gb", "REAL")
        _ensure_column(conn, "panel_requests", "bf_list_amount", "INTEGER")
        _ensure_column(conn, "panel_requests", "paid_method", "TEXT")
        # Payment mode: 'delayed' (buy now pay later) or 'consumption' (pay for actual usage)
        _ensure_column(conn, "weekly_payment", "mode", "TEXT NOT NULL DEFAULT 'delayed'")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS consumption_accounts (
                admin_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL,
                panel TEXT NOT NULL,
                available_bytes INTEGER NOT NULL DEFAULT 0 CHECK (available_bytes >= 0),
                revision INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS consumption_users (
                admin_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                generation TEXT NOT NULL,
                limit_bytes INTEGER NOT NULL,
                used_bytes INTEGER NOT NULL,
                PRIMARY KEY (admin_id, username)
            );
            CREATE TABLE IF NOT EXISTS consumption_allocations (
                admin_id INTEGER NOT NULL,
                sequence INTEGER NOT NULL,
                portion INTEGER NOT NULL DEFAULT 0,
                username TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN ('ordinary', 'open', 'invoiced', 'credit')),
                active_bytes INTEGER NOT NULL CHECK (active_bytes >= 0),
                billable_bytes INTEGER NOT NULL DEFAULT 0 CHECK (billable_bytes >= 0),
                invoice_id INTEGER,
                PRIMARY KEY (admin_id, sequence, portion)
            );
            CREATE TABLE IF NOT EXISTS consumption_returns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                invoice_id INTEGER,
                available_bytes INTEGER NOT NULL CHECK (available_bytes >= 0)
            );
            CREATE TABLE IF NOT EXISTS consumption_settlements (
                admin_id INTEGER NOT NULL,
                week_stamp TEXT NOT NULL,
                cutoff TEXT NOT NULL,
                allocated_bytes INTEGER NOT NULL,
                discount_bytes INTEGER NOT NULL,
                invoice_id INTEGER,
                PRIMARY KEY (admin_id, week_stamp)
            );
            CREATE TABLE IF NOT EXISTS consumption_mutations (
                admin_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL,
                operation TEXT NOT NULL,
                before_state TEXT,
                expected_limit INTEGER,
                started_at TEXT NOT NULL
            );
            """
        )
        _ensure_column(conn, "consumption_users", "earlier_usage", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "consumption_settlements", "notified_at", "TEXT")
        _ensure_column(conn, "consumption_settlements", "notify_after", "TEXT")
        _ensure_column(conn, "consumption_accounts", "unbilled_deficit_bytes", "INTEGER NOT NULL DEFAULT 0")
        # Which panel owes this invoice, and how much GB paying it buys back.
        # Populated by the usage sync; older invoices carry neither.
        _ensure_column(conn, "invoices", "admin_username", "TEXT")
        _ensure_column(conn, "invoices", "traffic_gb", "REAL NOT NULL DEFAULT 0")
        # The settlement week a consumption invoice bills ("2026-42"). Together
        # with admin_username it is the exact idempotency key — older invoices
        # carry neither and are matched only by the legacy description scan.
        _ensure_column(conn, "invoices", "week_stamp", "TEXT")
        # GB a paid invoice is a sale of, for costing only: the traffic a
        # weekly usage invoice bills was already used, so paying it grants
        # nothing (traffic_gb stays 0), but the profit report must still cost
        # it. Older invoices carry 0.
        _ensure_column(conn, "invoices", "usage_gb", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "invoices", "sold_gb", "REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "invoices", "billing_kind", "TEXT NOT NULL DEFAULT 'legacy_unknown'")
        _ensure_column(conn, "invoices", "source_grant_sale_id", "INTEGER")
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS ux_invoices_admin_week
            ON invoices(admin_username, week_stamp)
            WHERE week_stamp IS NOT NULL
            """
        )

        # Referral code requests (users request, superadmin approves)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS referral_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                username TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                reject_reason TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                reviewed_at TEXT,
                reviewed_by INTEGER
            )
            """
        )
        # A buyer asking for a bot of their own. The panel only records it and
        # tells the superadmin: the token and the domain are theirs to supply,
        # because the bot runs on infrastructure they control.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                username TEXT,
                admin_id INTEGER,
                status TEXT NOT NULL DEFAULT 'pending',
                reject_reason TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                reviewed_at TEXT,
                reviewed_by INTEGER
            )
            """
        )
        # Two-stage requests: a reseller's member asks the reseller first
        # (stage 'reseller'); only an approved one reaches the superadmin
        # (stage 'superadmin', which every row that existed before is).
        _ensure_column(conn, "bot_requests", "stage", "TEXT NOT NULL DEFAULT 'superadmin'")
        _ensure_column(conn, "bot_requests", "reseller_id", "INTEGER")

        # Optional bot hosting subscriptions live alongside invoices, not in the
        # ORM's bot/traffic schema. Upgrades are additive and safe to repeat.
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS maintenance_subscriptions (
                bot_id INTEGER PRIMARY KEY,
                bot_created_at TEXT NOT NULL,
                bot_url TEXT NOT NULL,
                admin_id INTEGER NOT NULL,
                admin_username TEXT NOT NULL,
                telegram_id INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                anchor_at TEXT NOT NULL,
                next_due_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_maintenance_due
                ON maintenance_subscriptions(enabled, next_due_at);
            CREATE TABLE IF NOT EXISTS maintenance_periods (
                invoice_id INTEGER PRIMARY KEY,
                bot_id INTEGER NOT NULL,
                anchor_at TEXT NOT NULL,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                bot_name TEXT NOT NULL,
                euro_price TEXT NOT NULL,
                rate_irr TEXT NOT NULL,
                quote_at TEXT NOT NULL,
                source TEXT NOT NULL,
                skipped_periods INTEGER NOT NULL DEFAULT 0,
                notified_at TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at TEXT NOT NULL,
                claim_token TEXT,
                claim_until TEXT,
                last_error TEXT,
                UNIQUE(bot_id, anchor_at, period_start)
            );
            CREATE INDEX IF NOT EXISTS ix_maintenance_bot_invoice
                ON maintenance_periods(bot_id, invoice_id);
            CREATE INDEX IF NOT EXISTS ix_maintenance_delivery
                ON maintenance_periods(notified_at, next_attempt_at);
            CREATE TABLE IF NOT EXISTS maintenance_notices (
                notice_key TEXT NOT NULL,
                chat_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                sent_at TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at TEXT NOT NULL,
                claim_token TEXT,
                claim_until TEXT,
                PRIMARY KEY(notice_key, chat_id)
            );
            CREATE INDEX IF NOT EXISTS ix_maintenance_notice_delivery
                ON maintenance_notices(sent_at, next_attempt_at);
            CREATE TABLE IF NOT EXISTS maintenance_rate_retry (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                failures INTEGER NOT NULL DEFAULT 0,
                next_attempt_at TEXT NOT NULL
            );
            """
        )

        # Older periods keep their original unrounded amounts and a NULL rate.
        _ensure_column(conn, "maintenance_periods", "rate_toman", "INTEGER")

        # Server renewals retain their original price and exchange quote even
        # when the monitored server is removed or its price changes.
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS server_renewal_config (
                server_id INTEGER PRIMARY KEY,
                server_identity TEXT NOT NULL,
                amount TEXT NOT NULL,
                currency TEXT NOT NULL,
                day INTEGER NOT NULL,
                next_due TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS server_renewals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                server_id INTEGER NOT NULL,
                server_identity TEXT NOT NULL,
                server_name TEXT NOT NULL,
                renewal_date TEXT NOT NULL,
                amount TEXT NOT NULL,
                currency TEXT NOT NULL,
                rate_toman TEXT,
                cost_toman INTEGER,
                quote_at TEXT,
                quote_fetched_at TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                UNIQUE(server_identity, renewal_date)
            );
            CREATE TABLE IF NOT EXISTS server_renewal_quotes (
                currency TEXT NOT NULL,
                renewal_date TEXT NOT NULL,
                rate_irr TEXT NOT NULL,
                quote_at TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY(currency, renewal_date)
            );
            CREATE TABLE IF NOT EXISTS server_renewal_estimate_rates (
                currency TEXT PRIMARY KEY,
                rate_irr TEXT NOT NULL,
                quote_at TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );
            """
        )

        # ── Analytics (see backend/utils/analytics.py) ─────────────────────
        # Written here rather than by alembic, like every other table in this
        # file, so an existing deployment picks them up on restart.
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admin_usage_hourly (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                hour DATETIME NOT NULL,
                used BIGINT NOT NULL DEFAULT 0,
                UNIQUE(admin_id, hour)
            );
            CREATE INDEX IF NOT EXISTS ix_admin_usage_hourly_admin_id
                ON admin_usage_hourly(admin_id);
            CREATE INDEX IF NOT EXISTS ix_admin_usage_hourly_hour
                ON admin_usage_hourly(hour);
            CREATE TABLE IF NOT EXISTS admin_traffic_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                amount BIGINT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'charge',
                created_at DATETIME NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_admin_traffic_log_admin_id
                ON admin_traffic_log(admin_id);
            CREATE INDEX IF NOT EXISTS ix_admin_traffic_log_created_at
                ON admin_traffic_log(created_at);
            -- «تحلیل مشتریان» (see backend/bot/customer_stats.py). `day` is the
            -- Tehran calendar date. The users_* columns come from the usage
            -- recorder's hourly census and are NULL on a day that only has
            -- mutation counts; created/resets/deletes count what was done
            -- through MIT Panel and are never touched by the census.
            CREATE TABLE IF NOT EXISTS customer_daily (
                day TEXT NOT NULL,
                admin TEXT NOT NULL,
                users_total INTEGER,
                users_active INTEGER,
                users_with_traffic INTEGER,
                created INTEGER NOT NULL DEFAULT 0,
                resets INTEGER NOT NULL DEFAULT 0,
                deletes INTEGER NOT NULL DEFAULT 0,
                snapshot_at TEXT,
                PRIMARY KEY (day, admin)
            );
            -- Users that exist on the panel, by the Tehran day Marzban made
            -- them. A lower bound: a user deleted before it was first seen
            -- is not in it, and a count never goes down once recorded.
            CREATE TABLE IF NOT EXISTS customer_created (
                day TEXT NOT NULL,
                admin TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (day, admin)
            );
            """
        )

        # The admins table is alembic's, not this file's: on a database this
        # module created on its own (a test's temp file) it isn't there, and an
        # ALTER against a missing table would abort the whole of init_db.
        if _table_exists(conn, "admins"):
            # Why an admin's login is locked; NULL for everyone else. Guarded
            # on purpose: this is the newest column in the file, and failing to
            # add it must not roll back everything above it or refuse to start
            # a panel that is already live. Without it the lock still works and
            # login just falls back to its generic message.
            try:
                _ensure_column(conn, "admins", "suspended_reason", "TEXT")
            except Exception as exc:
                logging.getLogger(__name__).error(
                    "could not add admins.suspended_reason: %s", exc
                )

    with _connect() as conn:
        # A sub-admin whose users the superadmin cut off over late payment,
        # and exactly which users were disabled: unsuspending turns back on
        # only these, never ones the sub-admin had disabled themselves.
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admin_suspensions (
                admin_username TEXT PRIMARY KEY,
                telegram_id INTEGER,
                panel_type TEXT NOT NULL,
                suspended_at TEXT NOT NULL,
                suspended_by INTEGER
            );
            CREATE TABLE IF NOT EXISTS metered_accounts (
                -- A sub-admin billed for the traffic their users really use
                -- («ادمین ویژه»), read from Marzban's per-admin users_usage.
                -- Effective counter = offset + last_raw; it never goes down.
                admin_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL,
                panel TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                enabled_at TEXT,
                enabled_by INTEGER,
                disabled_at TEXT,
                baseline INTEGER NOT NULL DEFAULT 0,
                "offset" INTEGER NOT NULL DEFAULT 0,
                last_raw INTEGER NOT NULL DEFAULT 0,
                last_read_at TEXT,
                billed_through INTEGER NOT NULL DEFAULT 0,
                -- Remaining quota of the users live at enabling: already paid
                -- for, so it covers usage before the balance does.
                credit INTEGER NOT NULL DEFAULT 0,
                alert_reset_at TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_metered_enabled ON metered_accounts(enabled);
            CREATE TABLE IF NOT EXISTS metered_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                bytes INTEGER NOT NULL DEFAULT 0,
                invoice_id INTEGER,
                at TEXT NOT NULL,
                note TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_metered_events_admin ON metered_events(admin_id, at);
            CREATE TABLE IF NOT EXISTS admin_suspended_users (
                admin_username TEXT NOT NULL,
                user_key TEXT NOT NULL,
                uuid TEXT,
                disabled INTEGER NOT NULL DEFAULT 0,
                restored INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (admin_username, user_key)
            );
            CREATE TABLE IF NOT EXISTS onhold_users (
                -- Marzban users a reseller created with «validity from first
                -- connection» and that have not connected yet. The daily
                -- cleanup (backend/bot/onhold_cleanup.py) removes the ones
                -- still waiting after onhold_cleanup_days and gives the
                -- volume back. A row is dropped once its user is gone,
                -- connected or no longer on hold.
                panel TEXT NOT NULL,
                username TEXT NOT NULL,
                owner TEXT NOT NULL,
                created_at TEXT NOT NULL,
                data_limit INTEGER,
                warned_at TEXT,
                PRIMARY KEY (panel, username)
            );
            CREATE TABLE IF NOT EXISTS pinned_users (
                -- Users a sub-admin pinned to the top of their dashboard list.
                -- user_key is the username exactly as the list shows it.
                admin_username TEXT NOT NULL,
                user_key TEXT NOT NULL,
                pinned_at TEXT NOT NULL,
                PRIMARY KEY (admin_username, user_key)
            );
            """
        )
        _init_reseller_schema(conn)
        _init_monitoring_schema(conn)

    # Outside the transaction above: it opens its own connection.
    backfill_sales_from_requests()
    # A reservation is a debit made before an upstream panel call. Resolve any
    # left by a previous process only after every required table exists.
    from backend.bot.reseller import recover_reservations

    recover_reservations()


@dataclass
class TopupRequest:
    id: int
    admin_telegram_id: int
    admin_username: str | None
    requested_gb: float
    toman_amount: int
    receipt_path: str
    status: str
    reviewed_by: int | None
    reject_reason: str | None
    created_at: str
    reviewed_at: str | None
    kind: str = "topup"
    invoice_id: int | None = None
    bf_paid_gb: float | None = None
    bf_gift_gb: float | None = None
    bf_credit_amount: int | None = None


def create_request(
    *,
    admin_telegram_id: int,
    admin_username: str | None,
    requested_gb: float,
    toman_amount: int,
    receipt_path: str,
    kind: str = "topup",
    invoice_id: int | None = None,
    bf_paid_gb: float | None = None,
    bf_gift_gb: float | None = None,
    bf_credit_amount: int | None = None,
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO topup_requests
                (admin_telegram_id, admin_username, requested_gb, toman_amount, receipt_path,
                 status, created_at, kind, invoice_id, bf_paid_gb, bf_gift_gb, bf_credit_amount)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)
            """,
            (
                admin_telegram_id,
                admin_username,
                requested_gb,
                toman_amount,
                receipt_path,
                now,
                kind,
                invoice_id,
                bf_paid_gb,
                bf_gift_gb,
                bf_credit_amount,
            ),
        )
        return cur.lastrowid


def get_request(request_id: int) -> TopupRequest | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM topup_requests WHERE id = ?", (request_id,)
        ).fetchone()
        return TopupRequest(**dict(row)) if row else None


def mark_reviewed(
    request_id: int, *, status: str, reviewed_by: int, reason: str | None = None
) -> bool:
    """Atomically flip a pending request to approved/rejected.

    Returns False (no-op) if the request was already handled — this is the
    guard against a redelivered/double-tapped callback double-crediting traffic.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            """
            UPDATE topup_requests
            SET status = ?, reviewed_by = ?, reviewed_at = ?, reject_reason = ?
            WHERE id = ? AND status = 'pending'
            """,
            (status, reviewed_by, now, reason, request_id),
        )
        return cur.rowcount == 1


def approve_invoice_receipt(request_id: int, reviewer_id: int) -> dict | None:
    """Atomically approve an invoice receipt, pay its invoice, and book it."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute(
            "SELECT * FROM topup_requests WHERE id = ? AND status = 'pending'",
            (request_id,),
        ).fetchone()
        if not request or request["kind"] != "invoice" or not request["invoice_id"]:
            return None
        invoice = conn.execute(
            "SELECT * FROM invoices WHERE id = ? AND status = 'pending'",
            (request["invoice_id"],),
        ).fetchone()
        if not invoice:
            return None
        # The receipt row is untrusted input.  Pin it to the invoice owner and
        # face value before touching status, quota, ledger, or cash.  A BF
        # request may pay less only when it carries the invoice face amount as
        # its locked credit quote; a bare short receipt is never a discount.
        if int(invoice["telegram_id"]) != int(request["admin_telegram_id"]):
            raise ValueError("invoice receipt belongs to another Telegram account")
        face = invoice["amount"]
        paid = request["toman_amount"]
        if isinstance(face, bool) or not isinstance(face, int) or face <= 0:
            raise ValueError("invoice face amount is invalid")
        if isinstance(paid, bool) or not isinstance(paid, int) or paid <= 0:
            raise ValueError("invoice receipt amount is invalid")
        locked_credit = request["bf_credit_amount"]
        if locked_credit is None:
            if paid != face:
                raise ValueError("invoice receipt amount does not match invoice")
        else:
            if (isinstance(locked_credit, bool) or not isinstance(locked_credit, int)
                    or locked_credit != face or paid > face):
                raise ValueError("invalid locked Black Friday invoice discount")
        grants = bool(invoice["admin_username"] and invoice["traffic_gb"] > 0)
        billing_kind = invoice["billing_kind"]
        if grants:
            gb = float(invoice["traffic_gb"])
            revenue_class = "traffic"
        elif billing_kind in ("delivered_traffic", "manual_traffic"):
            gb, revenue_class = float(invoice["sold_gb"]), "traffic"
        elif billing_kind == "nontraffic_service":
            gb, revenue_class = 0.0, "service"
        else:
            gb = float(invoice["usage_gb"] or 0.0)
            revenue_class = "traffic" if gb > 0 else "legacy_unknown"
        new_traffic_bytes = None
        if grants:
            admin = conn.execute(
                "SELECT id, traffic FROM admins WHERE telegram_id = ? AND username = ?",
                (request["admin_telegram_id"], invoice["admin_username"]),
            ).fetchone()
            if not admin:
                raise ValueError("panel is not owned by the invoice recipient")
            bytes_to_grant = int(gb * 1024**3)
            if bytes_to_grant <= 0 or int(admin["traffic"] or 0) + bytes_to_grant > 2**63 - 1:
                raise ValueError("invoice traffic quantity exceeds the supported range")
            conn.execute(
                "UPDATE admins SET traffic = COALESCE(traffic, 0) + ?, "
                "initial_traffic = COALESCE(initial_traffic, 0) + ? WHERE id = ?",
                (bytes_to_grant, bytes_to_grant, admin["id"]),
            )
            new_traffic_bytes = int(admin["traffic"] or 0) + bytes_to_grant
        conn.execute(
            "UPDATE topup_requests SET status = 'approved', reviewed_by = ?, reviewed_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (reviewer_id, now, request_id),
        )
        conn.execute(
            "UPDATE invoices SET status = 'paid', paid_at = ? WHERE id = ? AND status = 'pending'",
            (now, invoice["id"]),
        )
        _book_invoice_sale_conn(
            conn, invoice=invoice, telegram_id=request["admin_telegram_id"],
            username=invoice["admin_username"], gb=gb, amount=paid,
            source_type="invoice", source_id=str(invoice["id"]), created_at=now,
            revenue_class=revenue_class,
        )
        _record_cash_receipt_conn(
            conn, source_type="topup_request", source_id=str(request_id),
            amount=request["toman_amount"], telegram_id=request["admin_telegram_id"],
            username=invoice["admin_username"], channel="card_receipt", created_at=now,
        )
        if request["bf_credit_amount"] and request["bf_credit_amount"] > request["toman_amount"]:
            conn.execute(
                "INSERT INTO black_friday_purchases "
                "(telegram_id, username, kind, paid_gb, gift_gb, amount, list_amount, method, created_at) "
                "VALUES (?, ?, 'invoice', 0, 0, ?, ?, 'card', ?)",
                (request["admin_telegram_id"], invoice["admin_username"],
                 request["toman_amount"], request["bf_credit_amount"], now),
            )
        result = dict(request)
        result.update({"invoice": dict(invoice), "sale_gb": gb, "revenue_class": revenue_class,
                       "new_traffic_bytes": new_traffic_bytes})
        return result


def _main_bot_purchase_blocked_for_reseller_member(
    conn: sqlite3.Connection, admin_id: int
) -> bool:
    """Block all attached members' main-bot top-ups.

    Receipt and wallet/weekly paths share this transaction guard, so a stale
    keyboard or delayed approval cannot bypass the reseller's billing route.
    Root resellers have no parent membership and can buy personally; nested
    resellers are members of their parent and use that parent's route.
    """
    # A root reseller is not a member, so their personal panel remains usable
    # from the main bot. A nested reseller is also a member of its parent and
    # therefore follows the parent's billing route, including on their own ID.
    return conn.execute(
        "SELECT 1 FROM reseller_members m "
        "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
        "WHERE m.admin_id = ? LIMIT 1",
        (admin_id,),
    ).fetchone() is not None


def approve_topup_receipt(request_id: int, reviewer_id: int) -> dict | None:
    """Approve a card top-up and commit local quota, ledger, and cash together."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute(
            "SELECT * FROM topup_requests WHERE id = ? AND status = 'pending'",
            (request_id,),
        ).fetchone()
        if not request or request["kind"] not in ("topup", "bf_topup"):
            return None
        if not request["admin_username"]:
            return None
        admin = conn.execute(
            "SELECT id, traffic, initial_traffic FROM admins "
            "WHERE telegram_id = ? AND username = ?",
            (request["admin_telegram_id"], request["admin_username"]),
        ).fetchone()
        if not admin:
            raise ValueError("panel is not owned by the receipt account")
        if _main_bot_purchase_blocked_for_reseller_member(conn, admin["id"]):
            raise ValueError("reseller members must purchase through their reseller")
        if conn.execute(
            "SELECT 1 FROM metered_accounts WHERE admin_id = ? AND enabled = 1 LIMIT 1",
            (admin["id"],),
        ).fetchone():
            raise ValueError("metered panels cannot receive ordinary traffic purchases")
        is_bf = request["kind"] == "bf_topup"
        paid_gb = float(request["bf_paid_gb"] if is_bf and request["bf_paid_gb"] is not None
                        else request["requested_gb"])
        gift_gb = float((request["bf_gift_gb"] or 0.0) if is_bf else 0.0)
        total_gb = float(request["requested_gb"])
        if not (math.isfinite(paid_gb) and paid_gb > 0 and math.isfinite(gift_gb) and gift_gb >= 0):
            raise ValueError("receipt traffic quantity is invalid")
        if abs(paid_gb + gift_gb - total_gb) > 0.01:
            raise ValueError("paid and gift traffic do not match the approved request")
        bytes_to_grant = int(total_gb * 1024**3)
        if bytes_to_grant <= 0 or int(admin["traffic"] or 0) + bytes_to_grant > 2**63 - 1:
            raise ValueError("traffic quantity exceeds the supported integer range")
        conn.execute(
            "UPDATE topup_requests SET status = 'approved', reviewed_by = ?, reviewed_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (reviewer_id, now, request_id),
        )
        conn.execute(
            "UPDATE admins SET traffic = COALESCE(traffic, 0) + ?, "
            "initial_traffic = COALESCE(initial_traffic, 0) + ? WHERE id = ?",
            (bytes_to_grant, bytes_to_grant, admin["id"]),
        )
        source_type = "topup_request"
        if is_bf:
            paid_method = BF_CARD_METHOD
            sale_id = f"{request_id}:sale"
        else:
            paid_method = "card"
            sale_id = str(request_id)
        _record_sale_conn(
            conn, telegram_id=request["admin_telegram_id"], username=request["admin_username"],
            gb=paid_gb, amount=request["toman_amount"], method=paid_method,
            source_type=source_type, source_id=sale_id, created_at=now,
            source_event_at=now, revenue_class="traffic",
        )
        if gift_gb > 0:
            parent = conn.execute(
                "SELECT sale_id FROM sales_source_keys WHERE source_type = ? AND source_id = ?",
                (source_type, sale_id),
            ).fetchone()
            _record_sale_conn(
                conn, telegram_id=request["admin_telegram_id"], username=request["admin_username"],
                gb=gift_gb, amount=0, method=GRANT_METHOD, source_type=source_type,
                source_id=f"{request_id}:gift", parent_sale_id=parent["sale_id"],
                created_at=now, source_event_at=now, revenue_class="adjustment",
            )
        _record_cash_receipt_conn(
            conn, source_type=source_type, source_id=f"{request_id}:cash",
            amount=request["toman_amount"], telegram_id=request["admin_telegram_id"],
            username=request["admin_username"], channel="card_receipt", created_at=now,
        )
        if is_bf:
            conn.execute(
                "INSERT INTO black_friday_purchases "
                "(telegram_id, username, kind, paid_gb, gift_gb, amount, list_amount, method, created_at) "
                "VALUES (?, ?, 'topup', ?, ?, ?, ?, 'card', ?)",
                (request["admin_telegram_id"], request["admin_username"], paid_gb, gift_gb,
                 request["toman_amount"], request["bf_credit_amount"] or request["toman_amount"], now),
            )
        result = dict(request)
        result.update({
            "new_traffic_bytes": int(admin["traffic"] or 0) + bytes_to_grant,
            "paid_gb": paid_gb, "gift_gb": gift_gb,
        })
        return result


def approve_wallet_deposit(request_id: int, reviewer_id: int) -> dict | None:
    """Approve a wallet receipt and record wallet funding plus cash atomically."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute(
            "SELECT * FROM topup_requests WHERE id = ? AND status = 'pending' AND kind = 'wallet'",
            (request_id,),
        ).fetchone()
        if not request:
            return None
        conn.execute(
            "UPDATE topup_requests SET status='approved', reviewed_by=?, reviewed_at=? "
            "WHERE id=? AND status='pending'",
            (reviewer_id, now, request_id),
        )
        conn.execute(
            "INSERT INTO wallets (telegram_id, balance, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(telegram_id) DO UPDATE SET balance=balance+excluded.balance, "
            "updated_at=excluded.updated_at",
            (request["admin_telegram_id"], request["toman_amount"], now),
        )
        _record_sale_conn(
            conn, telegram_id=request["admin_telegram_id"], username=None, gb=0,
            amount=request["toman_amount"], method=WALLET_CHARGE_METHOD,
            source_type="topup_request", source_id=f"{request_id}:wallet_charge",
            created_at=now, source_event_at=now, revenue_class="adjustment",
        )
        _record_cash_receipt_conn(
            conn, source_type="topup_request", source_id=f"{request_id}:wallet_charge",
            amount=request["toman_amount"], telegram_id=request["admin_telegram_id"],
            username=request["admin_username"], channel="card_receipt",
            created_at=now, purpose="wallet_deposit",
        )
        result = dict(request)
        result["wallet_balance"] = int(conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id = ?",
            (request["admin_telegram_id"],),
        ).fetchone()["balance"])
        return result


def pay_invoice_from_wallet(
    *, invoice_id: int, telegram_id: int, amount: int, list_amount: int,
    source_id: str | int,
) -> dict:
    """Pay a BF invoice from wallet, granting/bookkeeping within one transaction."""
    if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0
           for value in (amount, list_amount)):
        raise ValueError("invoice payment amounts must be positive integer Toman values")
    if not source_id or not str(source_id).strip():
        raise ValueError("invoice payment requires a stable offer identity")
    source_id = str(source_id)
    source_type = "bf_wallet_invoice"
    now = datetime.now(timezone.utc).isoformat()
    payload = _operation_payload({
        "invoice_id": invoice_id, "telegram_id": telegram_id,
        "amount": amount, "list_amount": list_amount,
    })
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status,payload,result FROM financial_operations WHERE source_type=? AND source_id=?",
            (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != payload:
                raise ValueError("Black Friday invoice offer changed")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError("incomplete Black Friday invoice payment")
            result = json.loads(operation["result"])
            result["replayed"] = True
            return result
        invoice = conn.execute(
            "SELECT * FROM invoices WHERE id=? AND status='pending'", (invoice_id,)
        ).fetchone()
        if not invoice or int(invoice["telegram_id"]) != telegram_id:
            raise ValueError("invoice is no longer payable by this account")
        wallet = conn.execute(
            "UPDATE wallets SET balance=balance-?,updated_at=? WHERE telegram_id=? AND balance>=?",
            (amount, now, telegram_id, amount),
        )
        if wallet.rowcount != 1:
            raise ValueError("wallet balance is insufficient")
        grants = bool(invoice["admin_username"] and invoice["traffic_gb"] > 0)
        new_traffic = None
        if grants:
            admin = conn.execute(
                "SELECT id,telegram_id,traffic FROM admins WHERE username=?",
                (invoice["admin_username"],),
            ).fetchone()
            if not admin or admin["telegram_id"] is None or int(admin["telegram_id"]) != telegram_id:
                raise ValueError("panel is not owned by the invoice recipient")
            bytes_to_grant = int(float(invoice["traffic_gb"]) * 1024**3)
            if bytes_to_grant <= 0 or int(admin["traffic"] or 0) + bytes_to_grant > 2**63 - 1:
                raise ValueError("invoice traffic quantity exceeds the supported range")
            conn.execute(
                "UPDATE admins SET traffic=COALESCE(traffic,0)+?, "
                "initial_traffic=COALESCE(initial_traffic,0)+? WHERE id=?",
                (bytes_to_grant, bytes_to_grant, admin["id"]),
            )
            new_traffic = int(admin["traffic"] or 0) + bytes_to_grant
            gb = float(invoice["traffic_gb"])
        elif invoice["billing_kind"] in ("delivered_traffic", "manual_traffic"):
            gb = float(invoice["sold_gb"])
        elif invoice["billing_kind"] == "nontraffic_service":
            gb = 0.0
        else:
            gb = float(invoice["usage_gb"] or 0.0)
        revenue_class = (
            "service" if invoice["billing_kind"] == "nontraffic_service"
            else "traffic" if gb > 0 else "legacy_unknown"
        )
        conn.execute(
            "UPDATE invoices SET status='paid',paid_at=? WHERE id=? AND status='pending'",
            (now, invoice_id),
        )
        sale_id = _book_invoice_sale_conn(
            conn, invoice=invoice, telegram_id=telegram_id,
            username=invoice["admin_username"], gb=gb, amount=amount,
            source_type="invoice", source_id=str(invoice_id), created_at=now,
            revenue_class=revenue_class,
        )
        conn.execute(
            "INSERT INTO black_friday_purchases "
            "(telegram_id,username,kind,paid_gb,gift_gb,amount,list_amount,method,created_at) "
            "VALUES (?,?, 'invoice',0,0,?,?, 'wallet',?)",
            (telegram_id, invoice["admin_username"], amount, list_amount, now),
        )
        result = {
            "wallet_balance": int(conn.execute(
                "SELECT balance FROM wallets WHERE telegram_id=?", (telegram_id,)
            ).fetchone()["balance"]),
            "new_traffic_bytes": new_traffic, "sale_id": sale_id, "replayed": False,
        }
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type,source_id,status,payload,result,created_at,updated_at) "
            "VALUES (?,?,'completed',?,?,?,?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result


def revert_to_pending(request_id: int) -> None:
    """Roll back to pending if the panel API call failed after approval was recorded locally."""
    with _connect() as conn:
        conn.execute(
            "UPDATE topup_requests SET status = 'pending', reviewed_by = NULL, reviewed_at = NULL WHERE id = ?",
            (request_id,),
        )


def user_exists(telegram_id: int) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM bot_users WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return row is not None


def upsert_user(telegram_id: int, username: str | None, full_name: str | None) -> None:
    """Record/refresh a bot user's info — needed so a superadmin can message them later."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO bot_users (telegram_id, username, full_name, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name,
                last_seen = excluded.last_seen
            """,
            (telegram_id, username, full_name, now, now),
        )


def ensure_user(telegram_id: int) -> None:
    """Make sure a row exists without touching a name we may already know."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO bot_users (telegram_id, username, full_name, first_seen, last_seen)
            VALUES (?, NULL, NULL, ?, ?)
            ON CONFLICT(telegram_id) DO NOTHING
            """,
            (telegram_id, now, now),
        )


def list_pending_requests() -> list[TopupRequest]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM topup_requests WHERE status = 'pending' ORDER BY created_at"
        ).fetchall()
        return [TopupRequest(**dict(row)) for row in rows]


# ------------------------------------------------- «from first connection» users


def record_onhold_user(
    panel: str, username: str, owner: str, data_limit: int, created_at: str | None = None
) -> None:
    """Start tracking a just-created on-hold user. Replaces an older row of the
    same name, so a user deleted and made again starts its own 60 days."""
    stamp = created_at or datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO onhold_users
                (panel, username, owner, created_at, data_limit, warned_at)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (panel, username, owner, stamp, int(data_limit or 0)),
        )


def list_onhold_users() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM onhold_users ORDER BY panel, owner, created_at"
        ).fetchall()
        return [dict(row) for row in rows]


def mark_onhold_warned(panel: str, username: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE onhold_users SET warned_at = ? WHERE panel = ? AND username = ?",
            (datetime.now(timezone.utc).isoformat(), panel, username),
        )


def drop_onhold_user(panel: str, username: str) -> None:
    with _connect() as conn:
        conn.execute(
            "DELETE FROM onhold_users WHERE panel = ? AND username = ?", (panel, username)
        )


# ------------------------------------------------------------ pinned users

MAX_PINS_PER_ADMIN = 200


def list_pins(admin_username: str) -> list[dict]:
    """One admin's pins, the most recently pinned first."""
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT user_key, pinned_at FROM pinned_users
            WHERE admin_username = ? ORDER BY pinned_at DESC, rowid DESC
            """,
            (admin_username,),
        ).fetchall()
        return [{"user_key": row["user_key"], "pinned_at": row["pinned_at"]} for row in rows]


def add_pin(admin_username: str, user_key: str) -> bool:
    """Pin a user. Idempotent: pinning twice keeps the first pin. False only
    when the admin is at MAX_PINS_PER_ADMIN and this would be a new one."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        # One statement, so two concurrent requests cannot both pass the
        # count and overshoot the limit.
        conn.execute(
            """
            INSERT OR IGNORE INTO pinned_users (admin_username, user_key, pinned_at)
            SELECT ?, ?, ?
            WHERE (SELECT COUNT(*) FROM pinned_users WHERE admin_username = ?) < ?
            """,
            (admin_username, user_key, now, admin_username, MAX_PINS_PER_ADMIN),
        )
        row = conn.execute(
            "SELECT 1 FROM pinned_users WHERE admin_username = ? AND user_key = ?",
            (admin_username, user_key),
        ).fetchone()
        return row is not None


def remove_pin(admin_username: str, user_key: str) -> None:
    with _connect() as conn:
        conn.execute(
            "DELETE FROM pinned_users WHERE admin_username = ? AND user_key = ?",
            (admin_username, user_key),
        )


def get_setting(key: str) -> str | None:
    with _connect() as conn:
        row = conn.execute("SELECT value FROM bot_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def is_forecast_subscribed(telegram_id: int) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT enabled FROM forecast_subscriptions WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return bool(row and row["enabled"])


def set_forecast_subscribed(telegram_id: int, enabled: bool) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO forecast_subscriptions (telegram_id, enabled, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                enabled = excluded.enabled, updated_at = excluded.updated_at
            """,
            (telegram_id, 1 if enabled else 0, datetime.now(timezone.utc).isoformat()),
        )


def set_setting(key: str, value: str) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO bot_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def get_admin_price(admin_username: str) -> float | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT price_per_gb FROM admin_prices WHERE admin_username = ?",
            (admin_username,),
        ).fetchone()
        return row["price_per_gb"] if row else None


def set_admin_price(admin_username: str, price_per_gb: float) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO admin_prices (admin_username, price_per_gb) VALUES (?, ?)",
            (admin_username, price_per_gb),
        )


def remove_admin_price(admin_username: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM admin_prices WHERE admin_username = ?", (admin_username,))


def mark_observer_admin(
    admin_username: str,
    marked_by: int | None = None,
    telegram_id: int | None = None,
) -> dict:
    """Freeze billing for a sub-admin and clear what they already owe.

    One connection, so the skip row, the voided invoices and the wiped debt
    commit together: a crash half-way can never leave a panel that is exempt
    but still holds a live invoice. Idempotent — re-marking an already marked
    observer changes nothing, which is what keeps a double-tapped button from
    silently voiding invoices the superadmin has since raised by hand.

    `telegram_id` also voids invoices addressed to that person by hand, which
    carry no `admin_username` and would otherwise survive the mark.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO observer_admins (admin_username, marked_at, marked_by) "
            "VALUES (?, ?, ?)",
            (admin_username, now, marked_by),
        )
        if cur.rowcount != 1:
            return {"added": False, "invoices_cancelled": 0, "debt_cleared": 0}
        if telegram_id is not None:
            cur = conn.execute(
                "UPDATE invoices SET status = 'cancelled' "
                "WHERE status = 'pending' AND "
                "(admin_username = ? OR (admin_username IS NULL AND telegram_id = ?))",
                (admin_username, telegram_id),
            )
        else:
            cur = conn.execute(
                "UPDATE invoices SET status = 'cancelled' "
                "WHERE status = 'pending' AND admin_username = ?",
                (admin_username,),
            )
        invoices_cancelled = cur.rowcount
        conn.execute(
            "DELETE FROM invoice_grant_reservations WHERE invoice_id IN "
            "(SELECT id FROM invoices WHERE status='cancelled')"
        )
        conn.execute(
            "DELETE FROM manual_invoice_allocations WHERE applied_at IS NULL AND invoice_id IN "
            "(SELECT id FROM invoices WHERE status='cancelled')"
        )
        row = conn.execute(
            "SELECT amount FROM debts WHERE username = ?", (admin_username,)
        ).fetchone()
        debt_cleared = int(row["amount"]) if row and row["amount"] > 0 else 0
        if debt_cleared:
            conn.execute(
                "UPDATE debts SET amount = 0, overdue_since = NULL, last_warned_at = NULL, "
                "updated_at = ? WHERE username = ?",
                (now, admin_username),
            )
        return {
            "added": True,
            "invoices_cancelled": invoices_cancelled,
            "debt_cleared": debt_cleared,
        }


def unmark_observer_admin(admin_username: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM observer_admins WHERE admin_username = ?", (admin_username,)
        )
        return cur.rowcount == 1


def is_observer_admin(admin_username: str) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM observer_admins WHERE admin_username = ?", (admin_username,)
        ).fetchone()
        return row is not None


def list_observer_admins() -> list[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT admin_username FROM observer_admins ORDER BY admin_username"
        ).fetchall()
        return [r["admin_username"] for r in rows]


def upsert_admin_lock(
    admin_username: str, original_hashed_password: str, reason: str
) -> None:
    """Record a lock, keeping whichever original hash was stored first.

    Upsert (rather than insert-or-fail) so a re-run after a crash converges.
    An existing row's hash is never overwritten: the caller only ever reads
    the original out of MIT Panel while the row does not exist yet, so the
    first row written for an admin is always the good one.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO admin_locks
                (admin_username, original_hashed_password, locked_at, reason)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(admin_username) DO UPDATE SET
                locked_at = excluded.locked_at,
                reason = excluded.reason
            """,
            (admin_username, original_hashed_password, now, reason),
        )


def get_admin_lock(admin_username: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT admin_username, original_hashed_password, locked_at, reason "
            "FROM admin_locks WHERE admin_username = ?",
            (admin_username,),
        ).fetchone()
        return dict(row) if row else None


def delete_admin_lock(admin_username: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM admin_locks WHERE admin_username = ?", (admin_username,)
        )
        return cur.rowcount == 1


def list_admin_locks() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT admin_username, original_hashed_password, locked_at, reason "
            "FROM admin_locks ORDER BY admin_username"
        ).fetchall()
        return [dict(r) for r in rows]


def is_locked_admin(admin_username: str) -> bool:
    """Whether this admin is currently locked out of the dashboard.

    Consulted from the API's auth path, where an unreadable or not-yet
    initialised bot database must never lock every request out of the panel:
    any failure reads as not locked, loudly.
    """
    try:
        return get_admin_lock(admin_username) is not None
    except sqlite3.Error as exc:
        logging.getLogger(__name__).error(
            "admin lock check failed for %s: %s", admin_username, exc
        )
        return False


# Superadmin override: an admin who was unlocked by hand is not re-locked by
# the monitor until nothing is lock-worthy anymore. Keyed per admin in
# bot_settings rather than a new table — it is a flag, nothing more.
_LOCK_EXEMPT_PREFIX = "lock_exempt:"


def set_lock_exempt(admin_username: str) -> None:
    set_setting(_LOCK_EXEMPT_PREFIX + admin_username, "1")


def is_lock_exempt(admin_username: str) -> bool:
    return get_setting(_LOCK_EXEMPT_PREFIX + admin_username) == "1"


def clear_lock_exempt(admin_username: str) -> None:
    with _connect() as conn:
        conn.execute(
            "DELETE FROM bot_settings WHERE key = ?",
            (_LOCK_EXEMPT_PREFIX + admin_username,),
        )


def list_lock_exempt() -> list[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT key FROM bot_settings WHERE key LIKE ?",
            (_LOCK_EXEMPT_PREFIX + "%",),
        ).fetchall()
        return [r["key"].split(":", 1)[1] for r in rows]


def get_effective_price(admin_username: str) -> float:
    raw = get_setting("price_per_gb")
    global_price = float(raw) if raw else 0.0
    per_admin = get_admin_price(admin_username)
    if per_admin is not None:
        # A reseller's special price is a ceiling, not a fixed rate: a global
        # price set below it (e.g. a holiday sale) reaches them too, while a
        # reseller whose special price is already lower keeps it. Only the
        # moment of a new charge is priced, so existing invoices are untouched
        # and raising the global price back reverts everyone automatically. A
        # missing/zero global leaves the special price alone, so a price cut is
        # never a path to a zero bill.
        if global_price > 0:
            return min(per_admin, global_price)
        return per_admin
    return global_price


@dataclass
class PasswordRequest:
    id: int
    admin_telegram_id: int
    admin_username: str | None
    new_password: str
    status: str
    created_at: str
    applied_at: str | None
    applied_by: int | None


def create_password_request(
    *, admin_telegram_id: int, admin_username: str | None, new_password: str
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO password_requests
                (admin_telegram_id, admin_username, new_password, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
            """,
            (admin_telegram_id, admin_username, new_password, now),
        )
        return cur.lastrowid


def get_password_request(request_id: int) -> PasswordRequest | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM password_requests WHERE id = ?", (request_id,)
        ).fetchone()
        return PasswordRequest(**dict(row)) if row else None


def mark_password_applied(request_id: int, *, applied_by: int | None) -> bool:
    """Atomically flip a pending password request to applied."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            """
            UPDATE password_requests
            SET status = 'applied', applied_at = ?, applied_by = ?
            WHERE id = ? AND status = 'pending'
            """,
            (now, applied_by, request_id),
        )
        return cur.rowcount == 1


def revert_password_request(request_id: int) -> None:
    """Roll back to pending if the panel API call failed after being marked applied."""
    with _connect() as conn:
        conn.execute(
            "UPDATE password_requests SET status = 'pending', applied_at = NULL, applied_by = NULL WHERE id = ?",
            (request_id,),
        )


def get_wallet_balance(telegram_id: int) -> int:
    with _connect() as conn:
        row = conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return row["balance"] if row else 0


def wallet_totals() -> tuple[int, int]:
    """(money held in customer wallets, wallets holding any). Read-only."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(balance), 0) AS total, COUNT(*) AS n "
            "FROM wallets WHERE balance > 0"
        ).fetchone()
        return int(row["total"]), int(row["n"])


def add_wallet_balance(telegram_id: int, amount: int) -> int:
    """Credit the wallet and return the new balance."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO wallets (telegram_id, balance, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                balance = balance + excluded.balance,
                updated_at = excluded.updated_at
            """,
            (telegram_id, amount, now),
        )
        row = conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return row["balance"]


def spend_wallet(telegram_id: int, amount: int) -> bool:
    """Deduct the full amount, or nothing at all if the balance won't cover it."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE wallets SET balance = balance - ?, updated_at = ? "
            "WHERE telegram_id = ? AND balance >= ?",
            (amount, now, telegram_id, amount),
        )
        return cur.rowcount == 1


def drain_wallet(telegram_id: int, up_to: int) -> int:
    """Spend as much of `up_to` as the wallet holds; returns the amount taken."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        row = conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        available = row["balance"] if row else 0
        taken = min(available, up_to)
        if taken > 0:
            conn.execute(
                "UPDATE wallets SET balance = balance - ?, updated_at = ? WHERE telegram_id = ?",
                (taken, now, telegram_id),
            )
        return taken


def get_weekly_mode(username: str) -> str | None:
    """Return the payment mode ('delayed' or 'consumption'), or None if not enabled."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT enabled, mode FROM weekly_payment WHERE username = ?", (username,)
        ).fetchone()
        if not row or not row["enabled"]:
            return None
        return row["mode"] or "delayed"


def is_weekly_enabled(username: str) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT enabled FROM weekly_payment WHERE username = ?", (username,)
        ).fetchone()
        return bool(row["enabled"]) if row else False


def set_weekly_enabled(username: str, enabled: bool) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO weekly_payment (username, enabled) VALUES (?, ?)
            ON CONFLICT(username) DO UPDATE SET enabled = excluded.enabled
            """,
            (username, 1 if enabled else 0),
        )


def set_weekly_mode(username: str, mode: str) -> None:
    """Enable weekly payment with a specific mode ('delayed' or 'consumption')."""
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO weekly_payment (username, enabled, mode) VALUES (?, 1, ?)
            ON CONFLICT(username) DO UPDATE SET enabled = 1, mode = excluded.mode
            """,
            (username, mode),
        )


def list_weekly_enabled() -> list[str]:
    with _connect() as conn:
        rows = conn.execute("SELECT username FROM weekly_payment WHERE enabled = 1").fetchall()
        return [r["username"] for r in rows]


def list_consumption_enabled() -> list[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT username FROM weekly_payment WHERE enabled = 1 AND mode = 'consumption'"
        ).fetchall()
        return [r["username"] for r in rows]


def list_delayed_enabled() -> list[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT username FROM weekly_payment WHERE enabled = 1 AND mode = 'delayed'"
        ).fetchall()
        return [r["username"] for r in rows]


def get_debt(username: str) -> int:
    with _connect() as conn:
        row = conn.execute("SELECT amount FROM debts WHERE username = ?", (username,)).fetchone()
        return row["amount"] if row else 0


def add_debt(username: str, telegram_id: int, amount: int) -> int:
    """Add to what this panel owes and return the new total."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO debts (username, telegram_id, amount, updated_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                amount = amount + excluded.amount,
                telegram_id = excluded.telegram_id,
                updated_at = excluded.updated_at
            """,
            (username, telegram_id, amount, now),
        )
        row = conn.execute("SELECT amount FROM debts WHERE username = ?", (username,)).fetchone()
        return row["amount"]


def reduce_debt(username: str, amount: int) -> int:
    """Pay part of a debt down (never below zero); returns what's still owed."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            "UPDATE debts SET amount = MAX(0, amount - ?), updated_at = ? WHERE username = ?",
            (amount, now, username),
        )
        conn.execute(
            "UPDATE debts SET overdue_since = NULL WHERE username = ? AND amount <= 0", (username,)
        )
        row = conn.execute("SELECT amount FROM debts WHERE username = ?", (username,)).fetchone()
        return row["amount"] if row else 0


def clear_debt(username: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            "UPDATE debts SET amount = 0, overdue_since = NULL, updated_at = ? WHERE username = ?",
            (now, username),
        )


def mark_overdue(username: str) -> None:
    """Stamp a debt as past due."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            "UPDATE debts SET overdue_since = ? WHERE username = ? AND overdue_since IS NULL",
            (now, username),
        )


def list_outstanding_debts() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT username, telegram_id, amount, overdue_since, updated_at, last_warned_at "
            "FROM debts "
            "WHERE amount > 0 ORDER BY username"
        ).fetchall()
        return [dict(r) for r in rows]


@dataclass
class Invoice:
    id: int
    telegram_id: int
    amount: int
    description: str | None
    due_at: str | None
    status: str
    created_at: str
    paid_at: str | None
    last_reminded_date: str | None
    last_warned_at: str | None = None
    # Panel this invoice bills and the GB credit paying it grants. Zero/None
    # for invoices raised by hand, which credit nothing.
    admin_username: str | None = None
    traffic_gb: float = 0.0
    # GB this invoice sells for the profit report when it grants none itself
    # (a weekly usage invoice: the traffic was used before it was billed).
    usage_gb: float = 0.0
    # Persian-week stamp (settlement only): unique per (admin_username,
    # week_stamp), so a re-run can find last Friday's invoice instead of
    # raising a duplicate.
    week_stamp: str | None = None
    sold_gb: float = 0.0
    billing_kind: str = "legacy_unknown"
    source_grant_sale_id: int | None = None


def create_invoice(
    *,
    telegram_id: int,
    amount: int,
    description: str | None,
    due_at: str | None,
    admin_username: str | None = None,
    traffic_gb: float = 0.0,
    week_stamp: str | None = None,
    usage_gb: float = 0.0,
    sold_gb: float = 0.0,
    billing_kind: str = "legacy_unknown",
    source_grant_sale_id: int | None = None,
    manual_grant_allocations: list[dict] | None = None,
    creation_key: str | None = None,
) -> int:
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return insert_invoice(
            conn, telegram_id=telegram_id, amount=amount, description=description,
            due_at=due_at, admin_username=admin_username, traffic_gb=traffic_gb,
            week_stamp=week_stamp, usage_gb=usage_gb, sold_gb=sold_gb,
            billing_kind=billing_kind, source_grant_sale_id=source_grant_sale_id,
            manual_grant_allocations=manual_grant_allocations, creation_key=creation_key,
        )


def insert_invoice(
    conn: sqlite3.Connection,
    *,
    telegram_id: int,
    amount: int,
    description: str | None,
    due_at: str | None,
    admin_username: str | None = None,
    traffic_gb: float = 0.0,
    week_stamp: str | None = None,
    usage_gb: float = 0.0,
    sold_gb: float = 0.0,
    billing_kind: str = "legacy_unknown",
    source_grant_sale_id: int | None = None,
    manual_grant_allocations: list[dict] | None = None,
    creation_key: str | None = None,
) -> int:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    if billing_kind not in ("legacy_unknown", "delivered_traffic", "nontraffic_service", "usage_traffic", "manual_traffic"):
        raise ValueError("unsupported invoice billing kind")
    for value in (traffic_gb, usage_gb, sold_gb):
        if not math.isfinite(float(value)) or float(value) < 0:
            raise ValueError("invoice traffic quantities must be finite and nonnegative")
    if billing_kind == "delivered_traffic" and (sold_gb <= 0 or source_grant_sale_id is None):
        raise ValueError("delivered-traffic invoice must link a previously recorded grant")
    if billing_kind == "nontraffic_service" and (
        sold_gb != 0 or traffic_gb != 0 or usage_gb != 0 or source_grant_sale_id is not None
    ):
        raise ValueError("nontraffic service invoice cannot declare traffic or a grant source")
    if billing_kind == "delivered_traffic" and (traffic_gb != 0 or usage_gb != 0):
        raise ValueError("delivered-traffic invoice cannot also grant or bill usage GB")
    if billing_kind == "usage_traffic" and (sold_gb != 0 or source_grant_sale_id is not None):
        raise ValueError("usage invoice cannot claim a delivered-traffic grant source")
    if billing_kind == "legacy_unknown" and (sold_gb != 0 or source_grant_sale_id is not None):
        raise ValueError("legacy-unknown invoice cannot declare sold traffic")
    allocations = []
    seen = set()
    for item in manual_grant_allocations or []:
        grant_id, quantity = item["source_grant_sale_id"], float(item["gb"])
        if (isinstance(grant_id, bool) or not isinstance(grant_id, int) or grant_id <= 0
                or grant_id in seen or not math.isfinite(quantity) or quantity <= 0):
            raise ValueError("invalid or duplicate manual grant allocation")
        seen.add(grant_id)
        allocations.append({"source_grant_sale_id": grant_id, "gb": quantity})
    allocations.sort(key=lambda item: item["source_grant_sale_id"])
    if billing_kind != "manual_traffic" and allocations:
        raise ValueError("only manual traffic invoices accept allocations")
    if billing_kind == "manual_traffic" and (
        not admin_username or sold_gb <= 0 or traffic_gb != 0 or usage_gb != 0
        or source_grant_sale_id is not None or sum(a["gb"] for a in allocations) > sold_gb + 1e-9
        or isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0
        or sold_gb > (2**63 - 1) / 1024**3
    ):
        raise ValueError("invalid manual traffic invoice")
    payload = _operation_payload({
        "telegram_id": telegram_id, "amount": amount, "description": description,
        "due_at": due_at, "admin_username": admin_username, "traffic_gb": traffic_gb,
        "week_stamp": week_stamp, "usage_gb": usage_gb, "sold_gb": sold_gb,
        "billing_kind": billing_kind, "source_grant_sale_id": source_grant_sale_id,
        "manual_grant_allocations": allocations,
    })
    if creation_key is not None:
        if not isinstance(creation_key, str) or not creation_key.strip():
            raise ValueError("invoice creation requires a nonempty key")
        existing = conn.execute(
            "SELECT payload, invoice_id FROM invoice_creation_keys WHERE creation_key = ?",
            (creation_key,),
        ).fetchone()
        if existing:
            if existing["payload"] != payload:
                raise ValueError("conflicting invoice creation intent")
            return int(existing["invoice_id"])
    now = datetime.now(timezone.utc).isoformat()
    if billing_kind == "manual_traffic":
        _require_invoice_panel_owner(conn, admin_username, telegram_id)
        for allocation in allocations:
            _validate_manual_grant(conn, allocation["source_grant_sale_id"], admin_username,
                                   telegram_id, allocation["gb"])
    if billing_kind == "delivered_traffic":
        grant = conn.execute(
            "SELECT id, telegram_id, username, gb, method FROM sales WHERE id = ?",
            (source_grant_sale_id,),
        ).fetchone()
        if (not grant or grant["method"] != GRANT_METHOD or grant["username"] != admin_username
                or abs(float(grant["gb"]) - float(sold_gb)) > 0.00001):
            raise ValueError("selected grant does not match panel and declared GB")
        if grant["telegram_id"] is not None and int(grant["telegram_id"]) != int(telegram_id):
            raise ValueError("selected grant belongs to another Telegram account")
        owner = conn.execute(
            "SELECT telegram_id FROM admins WHERE username = ?", (admin_username,)
        ).fetchone() if _table_exists(conn, "admins") else None
        if not owner or owner["telegram_id"] is None or int(owner["telegram_id"]) != int(telegram_id):
            raise ValueError("panel is not currently owned by this invoice recipient")
        if conn.execute(
            "SELECT 1 FROM invoice_grant_reclassifications WHERE source_grant_sale_id = ?",
            (source_grant_sale_id,),
        ).fetchone():
            raise ValueError("selected grant was already reclassified")
        if conn.execute(
            "SELECT 1 FROM manual_invoice_allocations WHERE source_grant_sale_id = ?",
            (source_grant_sale_id,),
        ).fetchone():
            raise ValueError("selected grant has manual invoice allocations")
    cur = conn.execute(
        """
        INSERT INTO invoices
            (telegram_id, amount, description, due_at, status, created_at,
             admin_username, traffic_gb, week_stamp, usage_gb, sold_gb, billing_kind,
             source_grant_sale_id)
        VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (telegram_id, amount, description, due_at, now, admin_username, traffic_gb,
         week_stamp, usage_gb, sold_gb, billing_kind, source_grant_sale_id),
    )
    if billing_kind == "delivered_traffic":
        conn.execute(
            "INSERT INTO invoice_grant_reservations (source_grant_sale_id, invoice_id, created_at) "
            "VALUES (?, ?, ?)",
            (source_grant_sale_id, cur.lastrowid, now),
        )
    for allocation in allocations:
        conn.execute(
            "INSERT INTO manual_invoice_allocations "
            "(invoice_id, source_grant_sale_id, gb, created_at) VALUES (?, ?, ?, ?)",
            (cur.lastrowid, allocation["source_grant_sale_id"], allocation["gb"], now),
        )
    if creation_key is not None:
        conn.execute(
            "INSERT INTO invoice_creation_keys (creation_key, payload, invoice_id) VALUES (?, ?, ?)",
            (creation_key, payload, cur.lastrowid),
        )
    return cur.lastrowid


def _require_invoice_panel_owner(conn: sqlite3.Connection, username: str | None, telegram_id: int) -> None:
    owner = conn.execute(
        "SELECT telegram_id FROM admins WHERE username = ?", (username,)
    ).fetchone()
    if not owner or owner["telegram_id"] is None or int(owner["telegram_id"]) != int(telegram_id):
        raise ValueError("panel is not currently owned by this invoice recipient")


def _manual_grant_available(conn: sqlite3.Connection, grant_id: int) -> float:
    row = conn.execute(
        "SELECT s.gb, "
        "EXISTS(SELECT 1 FROM invoice_grant_reclassifications r WHERE r.source_grant_sale_id=s.id) "
        "OR EXISTS(SELECT 1 FROM invoice_grant_reservations q WHERE q.source_grant_sale_id=s.id) AS legacy_used, "
        "COALESCE((SELECT SUM(a.gb) FROM manual_invoice_allocations a "
        "JOIN invoices i ON i.id=a.invoice_id WHERE a.source_grant_sale_id=s.id "
        "AND i.status IN ('pending','paid')),0) AS allocated "
        "FROM sales s WHERE s.id=?", (grant_id,),
    ).fetchone()
    return max(0.0, float(row["gb"]) - float(row["allocated"])) if row and not row["legacy_used"] else 0.0


def _validate_manual_grant(conn: sqlite3.Connection, grant_id: int, username: str,
                           telegram_id: int, gb: float, *, reserved: bool = False) -> None:
    grant = conn.execute(
        "SELECT telegram_id, username, gb, method FROM sales WHERE id=?", (grant_id,)
    ).fetchone()
    if (not grant or grant["method"] != GRANT_METHOD or grant["username"] != username
            or grant["telegram_id"] is None or int(grant["telegram_id"]) != int(telegram_id)):
        raise ValueError("selected grant does not belong to this panel and account")
    available = _manual_grant_available(conn, grant_id)
    if reserved:
        used = conn.execute(
            "SELECT COALESCE(SUM(a.gb),0) AS gb FROM manual_invoice_allocations a "
            "JOIN invoices i ON i.id=a.invoice_id WHERE a.source_grant_sale_id=? "
            "AND i.status IN ('pending','paid')", (grant_id,),
        ).fetchone()["gb"]
        legacy = conn.execute(
            "SELECT 1 FROM invoice_grant_reclassifications WHERE source_grant_sale_id=? "
            "UNION ALL SELECT 1 FROM invoice_grant_reservations WHERE source_grant_sale_id=?",
            (grant_id, grant_id),
        ).fetchone()
        if float(grant["gb"]) <= 0 or float(used) > float(grant["gb"]) + 1e-9 or legacy:
            raise ValueError("invalid reserved grant")
    elif gb > available + 1e-9:
        raise ValueError("selected grant has insufficient unallocated traffic")


def _apply_manual_allocation(conn: sqlite3.Connection, *, invoice_id: int, grant_id: int,
                             gb: float, username: str, telegram_id: int, stamp: str) -> None:
    _record_sale_conn(
        conn, telegram_id=telegram_id, username=username, gb=-gb, amount=0,
        method=GRANT_REVERSAL_METHOD, source_type="manual_invoice_grant_reversal",
        source_id=f"{invoice_id}:{grant_id}", parent_sale_id=grant_id,
        created_at=stamp, source_event_at=stamp, revenue_class="adjustment",
    )
    conn.execute(
        "UPDATE manual_invoice_allocations SET applied_at=? "
        "WHERE invoice_id=? AND source_grant_sale_id=? AND applied_at IS NULL",
        (stamp, invoice_id, grant_id),
    )


def invoice_ledger_fields(invoice: "Invoice | None", grants_gb: bool) -> tuple[str | None, float]:
    """The panel and GB a paid invoice goes into the sales ledger with.

    Every invoice that names a panel is booked under it, so the profit report
    neither shows its money as panel-less (and 100% profit) nor leaves that
    panel looking like a loss. The GB is what the invoice sells: the credit it
    grants, or for a usage invoice the traffic it bills. A hand-written invoice
    carries neither and is booked with 0 GB: whatever traffic it is for was
    given — and costed — when it was granted.
    """
    if invoice is None:
        return None, 0.0
    if grants_gb:
        gb = invoice.traffic_gb
    elif invoice.billing_kind in ("delivered_traffic", "manual_traffic"):
        gb = invoice.sold_gb
    elif invoice.billing_kind == "nontraffic_service":
        gb = 0.0
    else:
        gb = invoice.usage_gb or 0.0
    return (invoice.admin_username or None), float(gb or 0.0)


def invoice_revenue_class(invoice: "Invoice | None", grants_gb: bool) -> str:
    if invoice is None:
        return "legacy_unknown"
    if invoice.billing_kind == "nontraffic_service":
        return "service"
    if grants_gb or invoice.billing_kind in ("delivered_traffic", "usage_traffic", "manual_traffic"):
        return "traffic"
    if invoice.usage_gb > 0:
        return "traffic"
    return "legacy_unknown"


def list_unreclassified_grants(
    username: str, *, sold_gb: float | None = None, limit: int | None = None,
) -> list[dict]:
    """Eligible existing grants, including their unallocated quantity."""
    if limit is not None:
        limit = max(1, int(limit))
    with _connect() as conn:
        query = (
            "SELECT s.id, s.username, s.gb, s.source_type, s.source_id, s.created_at "
            "FROM sales s "
            "JOIN admins a ON a.username = s.username AND a.telegram_id = s.telegram_id "
            "WHERE s.username = ? AND s.method = ? AND s.gb > 0 "
        )
        params: list = [username, GRANT_METHOD]
        if sold_gb is not None:
            if not math.isfinite(float(sold_gb)) or float(sold_gb) <= 0:
                return []
            query += "AND ABS(s.gb - ?) <= 0.00001 "
            params.append(float(sold_gb))
        query += "ORDER BY julianday(s.created_at), s.id"
        rows = conn.execute(query, params).fetchall()
        result = []
        for row in rows:
            available = _manual_grant_available(conn, row["id"])
            if available <= 1e-9:
                continue
            # The legacy exact-match path can only take an untouched grant.
            if sold_gb is not None and abs(available - float(row["gb"])) > 1e-9:
                continue
            result.append({**dict(row), "available_gb": available})
            if limit is not None and len(result) >= limit:
                break
    return result


def list_outstanding_manual_traffic(username: str) -> list[dict]:
    """Pending or paid manual invoices awaiting explicit traffic delivery, oldest first."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT i.id, i.telegram_id, i.sold_gb, i.status, i.created_at, "
            "i.sold_gb - COALESCE(SUM(a.gb),0) AS outstanding_gb "
            "FROM invoices i JOIN admins owner ON owner.username=i.admin_username "
            "AND owner.telegram_id=i.telegram_id "
            "LEFT JOIN manual_invoice_allocations a ON a.invoice_id=i.id "
            "WHERE i.admin_username=? AND i.billing_kind='manual_traffic' "
            "AND i.status IN ('pending','paid') GROUP BY i.id "
            "HAVING outstanding_gb > 0.000000001 ORDER BY julianday(i.created_at), i.id",
            (username,),
        ).fetchall()
    return [dict(row) for row in rows]


def _book_invoice_sale_conn(
    conn: sqlite3.Connection, *, invoice, telegram_id: int | None,
    username: str | None, gb: float, amount: int, created_at: str,
    source_type: str, source_id: str | int, revenue_class: str,
) -> int:
    parent_sale_id = None
    if invoice["billing_kind"] == "manual_traffic":
        if telegram_id is None or int(telegram_id) != int(invoice["telegram_id"]):
            raise ValueError("invoice belongs to another account")
        username = invoice["admin_username"]
        _require_invoice_panel_owner(conn, username, invoice["telegram_id"])
        gb, revenue_class = float(invoice["sold_gb"]), "traffic"
        allocations = conn.execute(
            "SELECT * FROM manual_invoice_allocations WHERE invoice_id=?", (invoice["id"],)
        ).fetchall()
        if sum(float(a["gb"]) for a in allocations) > gb + 1e-9:
            raise ValueError("manual invoice is overallocated")
        for allocation in allocations:
            if allocation["applied_at"] is not None:
                raise ValueError("manual invoice allocation already applied")
            _validate_manual_grant(conn, allocation["source_grant_sale_id"], username,
                                   invoice["telegram_id"], allocation["gb"], reserved=True)
            _apply_manual_allocation(
                conn, invoice_id=invoice["id"], grant_id=allocation["source_grant_sale_id"],
                gb=allocation["gb"], username=username, telegram_id=telegram_id, stamp=created_at,
            )
        if len(allocations) == 1:
            parent_sale_id = int(allocations[0]["source_grant_sale_id"])
    if invoice["billing_kind"] == "delivered_traffic":
        grant_id = invoice["source_grant_sale_id"]
        reservation = conn.execute(
            "SELECT invoice_id FROM invoice_grant_reservations WHERE source_grant_sale_id = ?",
            (grant_id,),
        ).fetchone()
        grant = conn.execute(
            "SELECT telegram_id, username, gb, method FROM sales WHERE id = ?", (grant_id,)
        ).fetchone()
        if (not reservation or int(reservation["invoice_id"]) != int(invoice["id"])
                or not grant or grant["method"] != GRANT_METHOD
                or grant["username"] != username
                or abs(float(grant["gb"]) - float(gb)) > 0.00001):
            raise ValueError("invoice grant reservation no longer matches its source")
        owner = conn.execute(
            "SELECT telegram_id FROM admins WHERE username = ?", (username,)
        ).fetchone() if _table_exists(conn, "admins") else None
        if (not owner or owner["telegram_id"] is None
                or int(owner["telegram_id"]) != int(invoice["telegram_id"])
                or grant["telegram_id"] is not None
                and int(grant["telegram_id"]) != int(invoice["telegram_id"])):
            raise ValueError("invoice panel ownership changed after grant selection")
        if conn.execute(
            "SELECT 1 FROM invoice_grant_reclassifications WHERE invoice_id = ? OR source_grant_sale_id = ?",
            (invoice["id"], grant_id),
        ).fetchone():
            raise ValueError("source grant has already been reclassified")
        _record_sale_conn(
            conn, telegram_id=telegram_id, username=username, gb=-float(gb), amount=0,
            method=GRANT_REVERSAL_METHOD,
            source_type="invoice_grant_reversal", source_id=str(invoice["id"]),
            parent_sale_id=int(grant_id), created_at=created_at,
            source_event_at=created_at, revenue_class="adjustment",
        )
        parent_sale_id = int(grant_id)
    _record_sale_conn(
        conn, telegram_id=telegram_id, username=username, gb=gb, amount=amount,
        method="invoice", source_type=source_type, source_id=str(source_id),
        parent_sale_id=parent_sale_id, created_at=created_at,
        source_event_at=created_at, revenue_class=revenue_class,
    )
    sale = conn.execute(
        "SELECT sale_id FROM sales_source_keys WHERE source_type = ? AND source_id = ?",
        (source_type, str(source_id)),
    ).fetchone()
    if invoice["billing_kind"] == "delivered_traffic" and parent_sale_id is not None:
        conn.execute(
            "INSERT INTO invoice_grant_reclassifications "
            "(invoice_id, source_grant_sale_id, grant_reversal_sale_id, invoice_sale_id, applied_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (invoice["id"], parent_sale_id,
             conn.execute("SELECT sale_id FROM sales_source_keys WHERE source_type='invoice_grant_reversal' AND source_id=?",
                          (str(invoice["id"]),)).fetchone()["sale_id"],
             sale["sale_id"], created_at),
        )
        conn.execute(
            "DELETE FROM invoice_grant_reservations WHERE invoice_id = ?", (invoice["id"],)
        )
    return int(sale["sale_id"])


def get_invoice(invoice_id: int) -> Invoice | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        return Invoice(**dict(row)) if row else None


def list_pending_invoices(telegram_id: int | None = None) -> list[Invoice]:
    query = "SELECT * FROM invoices WHERE status = 'pending'"
    params: tuple = ()
    if telegram_id is not None:
        query += " AND telegram_id = ?"
        params = (telegram_id,)
    query += " ORDER BY created_at"
    with _connect() as conn:
        return [Invoice(**dict(r)) for r in conn.execute(query, params).fetchall()]


def consumption_invoice_exists(admin_username: str, week_stamp: str) -> bool:
    """Whether this week's settlement already billed this panel.

    Matched on the structured columns, not the description text: a substring
    scan on free text both missed paid invoices and matched usernames that
    merely appeared inside another panel's name.
    """
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM invoices WHERE admin_username = ? AND week_stamp = ? LIMIT 1",
            (admin_username, week_stamp),
        ).fetchone()
    return row is not None


def revert_invoice_to_pending(invoice_id: int) -> bool:
    """Put a settled invoice back when granting its GB failed.

    The approval that paid it is reverted separately, so this only has to
    undo the status flip — otherwise nobody could ever pay the invoice again.
    """
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE invoices SET status = 'pending', paid_at = NULL "
            "WHERE id = ? AND status = 'paid' AND billing_kind != 'manual_traffic'",
            (invoice_id,),
        )
        return cur.rowcount == 1


def mark_invoice_paid(invoice_id: int) -> bool:
    """Atomically settle a pending invoice; False if it was already handled."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        invoice = conn.execute("SELECT * FROM invoices WHERE id=? AND status='pending'",
                               (invoice_id,)).fetchone()
        if not invoice:
            return False
        cur = conn.execute(
            "UPDATE invoices SET status = 'paid', paid_at = ? WHERE id = ? AND status = 'pending'",
            (now, invoice_id),
        )
        if cur.rowcount == 1 and invoice["billing_kind"] == "manual_traffic":
            _book_invoice_sale_conn(
                conn, invoice=invoice, telegram_id=invoice["telegram_id"],
                username=invoice["admin_username"], gb=invoice["sold_gb"], amount=invoice["amount"],
                source_type="invoice", source_id=str(invoice_id), created_at=now,
                revenue_class="traffic",
            )
        return cur.rowcount == 1


def mark_invoice_paid_and_record_sale(
    invoice_id: int, *, telegram_id: int | None, username: str | None,
    gb: float, amount: int, source_type: str, source_id: str | int,
    revenue_class: str | None = None, cash_received_amount: int = 0,
    cash_channel: str = "manual_confirmed",
) -> bool:
    """Mark an invoice paid and write its sale row in the same transaction."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        invoice = conn.execute(
            "SELECT * FROM invoices WHERE id = ?", (invoice_id,)
        ).fetchone()
        if not invoice or invoice["status"] != "pending":
            return False
        conn.execute(
            "UPDATE invoices SET status = 'paid', paid_at = ? WHERE id = ? AND status = 'pending'",
            (now, invoice_id),
        )
        _book_invoice_sale_conn(
            conn, invoice=invoice, telegram_id=telegram_id, username=username,
            gb=gb, amount=amount, source_type=source_type, source_id=str(source_id),
            created_at=now, revenue_class=revenue_class or invoice_revenue_class(invoice, False),
        )
        if cash_received_amount:
            _record_cash_receipt_conn(
                conn, source_type=source_type, source_id=str(source_id),
                amount=cash_received_amount, telegram_id=telegram_id,
                username=username, channel=cash_channel, created_at=now,
            )
        return True


def cancel_invoice(invoice_id: int) -> bool:
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE invoices SET status = 'cancelled' WHERE id = ? AND status = 'pending'",
            (invoice_id,),
        )
        if cur.rowcount == 1:
            conn.execute("DELETE FROM invoice_grant_reservations WHERE invoice_id = ?", (invoice_id,))
            conn.execute("DELETE FROM manual_invoice_allocations WHERE invoice_id = ? AND applied_at IS NULL",
                         (invoice_id,))
        return cur.rowcount == 1


def set_invoice_reminded(invoice_id: int, date_stamp: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE invoices SET last_reminded_date = ? WHERE id = ?",
            (date_stamp, invoice_id),
        )


def mark_invoice_warned(invoice_id: int) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("UPDATE invoices SET last_warned_at = ? WHERE id = ?", (now, invoice_id))


def mark_debt_warned(username: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("UPDATE debts SET last_warned_at = ? WHERE username = ?", (now, username))


def get_debt_record(username: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT username, telegram_id, amount, overdue_since, updated_at, last_warned_at "
            "FROM debts WHERE username = ?",
            (username,),
        ).fetchone()
        return dict(row) if row else None


def has_billing_account(telegram_id: int) -> bool:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT 1 FROM bot_users WHERE telegram_id = ? AND is_linked = 1
            UNION ALL SELECT 1 FROM invoices WHERE telegram_id = ?
            UNION ALL SELECT 1 FROM debts WHERE telegram_id = ?
            LIMIT 1
            """,
            (telegram_id, telegram_id, telegram_id),
        ).fetchone()
        return row is not None


def record_traffic_snapshot(
    username: str, date_stamp: str, traffic_bytes: int, initial_bytes: int
) -> None:
    """Store today's reading, overwriting any earlier one for the same day."""
    from backend.bot.reseller import PREPAID_COVERED

    with _connect() as conn:
        # The warning scan may have fetched this admin before a transfer.
        # Read both the current balance and cumulative transfers together.
        # Reservations count until they either become grants or are refunded.
        prepaid = 0
        if _table_exists(conn, "admins"):
            row = conn.execute(
                """SELECT a.traffic, a.initial_traffic,
                       COALESCE((SELECT SUM(bytes) FROM reseller_grants
                                 WHERE reseller_id = a.id AND invoice_id = ?), 0)
                     + COALESCE((SELECT SUM(debited) FROM reseller_reservations
                                 WHERE reseller_id = a.id), 0) AS prepaid
                   FROM admins a JOIN resellers r ON r.admin_id = a.id WHERE a.username = ?""",
                (PREPAID_COVERED, username),
            ).fetchone()
            if row:
                traffic_bytes, initial_bytes, prepaid = row
        conn.execute(
            """
            INSERT INTO traffic_history (username, date, traffic_bytes, initial_bytes, prepaid_bytes)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(username, date) DO UPDATE SET
                traffic_bytes = excluded.traffic_bytes,
                initial_bytes = excluded.initial_bytes,
                prepaid_bytes = excluded.prepaid_bytes
            """,
            (username, date_stamp, traffic_bytes or 0, initial_bytes or 0, prepaid),
        )


def get_traffic_history(username: str, since_date: str) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT date, traffic_bytes, initial_bytes, prepaid_bytes FROM traffic_history "
            "WHERE username = ? AND date >= ? ORDER BY date",
            (username, since_date),
        ).fetchall()
        return [dict(r) for r in rows]


def prune_traffic_history(before_date: str) -> None:
    """Only a rolling window is ever used, so older rows are dead weight."""
    with _connect() as conn:
        conn.execute("DELETE FROM traffic_history WHERE date < ?", (before_date,))


def list_requests_for(telegram_id: int, limit: int = 10) -> list[TopupRequest]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM topup_requests WHERE admin_telegram_id = ? "
            "ORDER BY created_at DESC LIMIT ?",
            (telegram_id, limit),
        ).fetchall()
        return [TopupRequest(**dict(r)) for r in rows]


def deduct_wallet(telegram_id: int, amount: int) -> int:
    """Superadmin correction: take up to `amount`, never past zero."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            "UPDATE wallets SET balance = MAX(0, balance - ?), updated_at = ? WHERE telegram_id = ?",
            (amount, now, telegram_id),
        )
        row = conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return row["balance"] if row else 0


def get_warning_bucket(username: str) -> str | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT last_bucket FROM traffic_warnings WHERE username = ?", (username,)
        ).fetchone()
        return row["last_bucket"] if row else None


def set_warning_bucket(username: str, bucket: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO traffic_warnings (username, last_bucket, notified_at) VALUES (?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                last_bucket = excluded.last_bucket,
                notified_at = excluded.notified_at
            """,
            (username, bucket, now),
        )


def clear_warning_bucket(username: str) -> None:
    """Called once a panel is topped back up, so the next drop warns again."""
    with _connect() as conn:
        conn.execute("DELETE FROM traffic_warnings WHERE username = ?", (username,))


def set_user_linked(telegram_id: int, linked: bool) -> None:
    """Mark that this account owns a panel. Deliberately one-way."""
    with _connect() as conn:
        conn.execute(
            "UPDATE bot_users SET is_linked = MAX(is_linked, ?) WHERE telegram_id = ?",
            (1 if linked else 0, telegram_id),
        )


def get_user(telegram_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT telegram_id, username, full_name FROM bot_users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        return dict(row) if row else None


def is_user_linked(telegram_id: int) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT is_linked FROM bot_users WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return bool(row["is_linked"]) if row else False


def list_known_users() -> list[int]:
    """Telegram IDs of everyone who has ever started the bot."""
    with _connect() as conn:
        rows = conn.execute("SELECT telegram_id FROM bot_users").fetchall()
        return [r["telegram_id"] for r in rows]


def list_linked_users() -> list[int]:
    """Telegram IDs of the users who own a panel (is_linked), read-only."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT telegram_id FROM bot_users WHERE is_linked = 1"
        ).fetchall()
        return [r["telegram_id"] for r in rows]


@dataclass
class Tutorial:
    id: int
    title: str
    content_type: str
    text: str | None
    file_id: str | None
    created_at: str
    source_chat_id: int | None = None
    source_message_id: int | None = None


def add_tutorial(
    *,
    title: str,
    content_type: str,
    text: str | None,
    file_id: str | None,
    source_chat_id: int | None = None,
    source_message_id: int | None = None,
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO tutorials
                (title, content_type, text, file_id, created_at, source_chat_id, source_message_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (title, content_type, text, file_id, now, source_chat_id, source_message_id),
        )
        return cur.lastrowid


def delete_tutorial(tutorial_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM tutorials WHERE id = ?", (tutorial_id,))
        return cur.rowcount == 1


def list_tutorials() -> list[Tutorial]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM tutorials ORDER BY created_at").fetchall()
        return [Tutorial(**dict(row)) for row in rows]


def get_tutorial(tutorial_id: int) -> Tutorial | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM tutorials WHERE id = ?", (tutorial_id,)
        ).fetchone()
        return Tutorial(**dict(row)) if row else None


# ---------------------------------------------------------------------------
# Panel requests (shop purchases)
# ---------------------------------------------------------------------------

def create_panel_request(
    telegram_id: int,
    panel_name: str,
    traffic_gb: float,
    receipt_path: str,
    referral_code_id: int | None = None,
    desired_username: str | None = None,
    desired_password: str | None = None,
) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO panel_requests (telegram_id, panel_name, traffic_gb, receipt_path, referral_code_id, desired_username, desired_password) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (telegram_id, panel_name, traffic_gb, receipt_path, referral_code_id, desired_username, desired_password),
        )
        return cur.lastrowid


def get_pending_panel_request(telegram_id: int) -> dict | None:
    """The one outstanding shop purchase for an account, if any."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM panel_requests WHERE telegram_id = ? AND status IN ('pending', 'provisioning') "
            "ORDER BY id DESC LIMIT 1",
            (telegram_id,),
        ).fetchone()
        return dict(row) if row else None


def claim_panel_request(request_id: int, reviewed_by: int) -> bool:
    """Make one approver the sole provisioner for a request.

    Provisioning calls an external Marzban service and cannot be wrapped in a
    SQLite transaction.  This atomic state transition prevents two admins from
    both creating the same panel after tapping Approve at the same time.
    """
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE panel_requests SET status = 'provisioning', reviewed_by = ? "
            "WHERE id = ? AND status = 'pending'",
            (reviewed_by, request_id),
        )
        return cur.rowcount == 1


def create_panel_request_if_unowned(
    telegram_id: int, panel_name: str, traffic_gb: float, receipt_path: str,
    referral_code_id: int | None = None, desired_username: str | None = None,
    desired_password: str | None = None,
    *,
    bf_total: int | None = None, bf_paid_gb: float | None = None,
    bf_gift_gb: float | None = None, bf_list_amount: int | None = None,
    paid_method: str | None = None,
) -> int | None:
    """Atomically enforce one open request per account while inserting it.

    The optional Black Friday fields go into the same INSERT, so the row is
    complete the moment it exists."""
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT id FROM panel_requests WHERE telegram_id = ? "
            "AND status IN ('pending', 'provisioning') LIMIT 1", (telegram_id,)
        ).fetchone()
        if existing:
            return None
        cur = conn.execute(
            "INSERT INTO panel_requests "
            "(telegram_id, panel_name, traffic_gb, receipt_path, referral_code_id, desired_username, "
            "desired_password, bf_total, bf_paid_gb, bf_gift_gb, bf_list_amount, paid_method) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (telegram_id, panel_name, traffic_gb, receipt_path, referral_code_id,
             desired_username, desired_password, bf_total, bf_paid_gb, bf_gift_gb,
             bf_list_amount, paid_method),
        )
        return cur.lastrowid


def create_wallet_panel_request_if_unowned(
    *, telegram_id: int, panel_name: str, traffic_gb: float, receipt_path: str,
    desired_username: str | None = None, desired_password: str | None = None,
    bf_total: int, bf_paid_gb: float, bf_gift_gb: float, bf_list_amount: int,
    source_id: str | int,
) -> int | None:
    """Debit a wallet and create a BF panel request in one idempotent tx.

    The offer id is the durable identity of the callback.  A repeated callback
    returns the already-created request without charging the wallet again.  A
    pending request for a different offer is rejected before any debit.
    """
    if isinstance(bf_total, bool) or not isinstance(bf_total, int) or bf_total <= 0:
        raise ValueError("wallet panel price must be a positive integer Toman value")
    if not source_id or not str(source_id).strip():
        raise ValueError("wallet panel payment requires a stable offer identity")
    try:
        traffic_gb = float(traffic_gb)
        bf_paid_gb = float(bf_paid_gb)
        bf_gift_gb = float(bf_gift_gb)
    except (TypeError, ValueError):
        raise ValueError("wallet panel traffic quantities are invalid") from None
    if (not math.isfinite(traffic_gb) or traffic_gb <= 0
            or not math.isfinite(bf_paid_gb) or bf_paid_gb <= 0
            or not math.isfinite(bf_gift_gb) or bf_gift_gb < 0
            or abs(bf_paid_gb + bf_gift_gb - traffic_gb) > 0.01):
        raise ValueError("wallet panel traffic quantities are inconsistent")
    if (isinstance(bf_list_amount, bool) or not isinstance(bf_list_amount, int)
            or bf_list_amount < bf_total):
        raise ValueError("wallet panel list price is invalid")
    if (not isinstance(panel_name, str) or not isinstance(desired_username, str)
            or not isinstance(desired_password, str)
            or not panel_name or not desired_username or not desired_password):
        raise ValueError("wallet panel request is missing panel credentials")
    source_type, source_id = "bf_wallet_panel", str(source_id)
    now = datetime.now(timezone.utc).isoformat()
    payload = _operation_payload({
        "telegram_id": telegram_id, "panel_name": panel_name,
        "traffic_gb": traffic_gb, "desired_username": desired_username,
        "password_sha256": hashlib.sha256(desired_password.encode("utf-8")).hexdigest(),
        "bf_total": bf_total,
        "bf_paid_gb": bf_paid_gb, "bf_gift_gb": bf_gift_gb,
        "bf_list_amount": bf_list_amount,
    })
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status,payload,result FROM financial_operations "
            "WHERE source_type=? AND source_id=?", (source_type, source_id)
        ).fetchone()
        if operation:
            if operation["payload"] != payload:
                raise ValueError("Black Friday panel offer changed")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError("incomplete Black Friday panel payment")
            request_id = int(json.loads(operation["result"])["request_id"])
            current = conn.execute(
                "SELECT status FROM panel_requests WHERE id=?", (request_id,)
            ).fetchone()
            # A callback replay after review must not present a rejected or
            # approved request as a fresh successful checkout.
            return request_id if current and current["status"] in ("pending", "provisioning") else None

        existing = conn.execute(
            "SELECT id FROM panel_requests WHERE telegram_id=? "
            "AND status IN ('pending','provisioning') LIMIT 1", (telegram_id,)
        ).fetchone()
        if existing:
            return None
        debit = conn.execute(
            "UPDATE wallets SET balance=balance-?,updated_at=? "
            "WHERE telegram_id=? AND balance>=?",
            (bf_total, now, telegram_id, bf_total),
        )
        if debit.rowcount != 1:
            raise ValueError("wallet balance is insufficient")
        cur = conn.execute(
            "INSERT INTO panel_requests "
            "(telegram_id,panel_name,traffic_gb,receipt_path,desired_username,desired_password,"
            "bf_total,bf_paid_gb,bf_gift_gb,bf_list_amount,paid_method) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (telegram_id, panel_name, traffic_gb, receipt_path, desired_username,
             desired_password, bf_total, bf_paid_gb, bf_gift_gb, bf_list_amount, "wallet"),
        )
        result = {"request_id": int(cur.lastrowid), "wallet_balance": int(conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id=?", (telegram_id,)
        ).fetchone()["balance"])}
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type,source_id,status,payload,result,created_at,updated_at) "
            "VALUES (?,?,'completed',?,?,?,?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result["request_id"]


def reject_panel_request_and_refund(
    request_id: int, reviewed_by: int, reason: str | None = None,
) -> dict | None:
    """Reject a pending panel request and refund a BF wallet payment atomically."""
    now = datetime.now(timezone.utc).isoformat()
    source_type, source_id = "panel_request_rejection", str(request_id)
    payload = _operation_payload({"request_id": request_id, "reviewed_by": reviewed_by,
                                  "reason": reason})
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute(
            "SELECT * FROM panel_requests WHERE id=? AND status='pending'", (request_id,)
        ).fetchone()
        if not request:
            return None
        operation = conn.execute(
            "SELECT status,payload,result FROM financial_operations "
            "WHERE source_type=? AND source_id=?", (source_type, source_id)
        ).fetchone()
        if operation:
            if operation["payload"] != payload:
                raise ValueError("conflicting panel rejection")
            return json.loads(operation["result"]) if operation["result"] else None
        refunded = 0
        if request["paid_method"] == "wallet" and request["bf_total"]:
            refunded = int(request["bf_total"])
            conn.execute(
                "INSERT INTO wallets (telegram_id,balance,updated_at) VALUES (?,?,?) "
                "ON CONFLICT(telegram_id) DO UPDATE SET balance=balance+excluded.balance, "
                "updated_at=excluded.updated_at",
                (request["telegram_id"], refunded, now),
            )
        changed = conn.execute(
            "UPDATE panel_requests SET status='rejected',reject_reason=?,reviewed_at=?,"
            "reviewed_by=? WHERE id=? AND status='pending'",
            (reason, now, reviewed_by, request_id),
        )
        if changed.rowcount != 1:
            raise RuntimeError("panel request changed while rejecting and refunding")
        wallet = conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id=?", (request["telegram_id"],)
        ).fetchone()
        result = {"request_id": request_id, "refunded": refunded,
                  "wallet_balance": int(wallet["balance"]) if wallet else 0}
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type,source_id,status,payload,result,created_at,updated_at) "
            "VALUES (?,?,'completed',?,?,?,?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result


def set_panel_request_bf(
    request_id: int, *, total: int, paid_gb: float, gift_gb: float,
    list_amount: int, paid_method: str,
) -> bool:
    """Stamp an existing panel request with its Black Friday quote."""
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE panel_requests SET bf_total = ?, bf_paid_gb = ?, bf_gift_gb = ?, "
            "bf_list_amount = ?, paid_method = ? WHERE id = ?",
            (total, paid_gb, gift_gb, list_amount, paid_method, request_id),
        )
        return cur.rowcount == 1


def release_panel_request_claim(request_id: int) -> bool:
    """Return a failed provisioning attempt to the review queue."""
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE panel_requests SET status = 'pending', reviewed_by = NULL "
            "WHERE id = ? AND status = 'provisioning'",
            (request_id,),
        )
        return cur.rowcount == 1


def get_panel_request(request_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM panel_requests WHERE id = ?", (request_id,)).fetchone()
        return dict(row) if row else None


def list_pending_panel_requests() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM panel_requests WHERE status = 'pending' ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]


def mark_panel_request_reviewed(
    request_id: int, status: str, reviewed_by: int, reason: str | None = None
) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE panel_requests SET status = ?, reject_reason = ?, reviewed_at = datetime('now'), reviewed_by = ? WHERE id = ? AND status IN ('pending', 'provisioning')",
            (status, reason, reviewed_by, request_id),
        )
        return cur.rowcount == 1


def ensure_panel_metadata(telegram_id: int, usernames: list[str]) -> dict[str, dict]:
    """Return stable numbers for an owner's panels, allocating missing ones.

    Callers supply the authoritative panel list from the main database.  A
    short IMMEDIATE transaction serializes allocations for concurrent shop
    approvals without coupling the two databases into an unsafe pseudo-
    transaction.
    """
    if not usernames:
        return {}
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for username in usernames:
            existing = conn.execute(
                "SELECT 1 FROM panel_metadata WHERE admin_username = ?", (username,)
            ).fetchone()
            if existing:
                continue
            next_number = conn.execute(
                "SELECT COALESCE(MAX(panel_number), 0) + 1 FROM panel_metadata "
                "WHERE telegram_id = ?",
                (telegram_id,),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO panel_metadata (admin_username, telegram_id, panel_number) "
                "VALUES (?, ?, ?)",
                (username, telegram_id, next_number),
            )
        rows = conn.execute(
            "SELECT admin_username, telegram_id, panel_number, admin_note "
            "FROM panel_metadata WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchall()
        return {row["admin_username"]: dict(row) for row in rows}


def list_panel_metadata(telegram_id: int) -> dict[str, dict]:
    """The owner's metadata rows as they stand, allocating nothing."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT admin_username, telegram_id, panel_number, admin_note "
            "FROM panel_metadata WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchall()
        return {row["admin_username"]: dict(row) for row in rows}


def get_panel_metadata(admin_username: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT admin_username, telegram_id, panel_number, admin_note "
            "FROM panel_metadata WHERE admin_username = ?",
            (admin_username,),
        ).fetchone()
        return dict(row) if row else None


def set_panel_admin_note(admin_username: str, note: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE panel_metadata SET admin_note = ? WHERE admin_username = ?",
            (note, admin_username),
        )
        return cur.rowcount == 1


# ---------------------------------------------------------------------------
# Referral codes
# ---------------------------------------------------------------------------

def get_referral_code(code_str: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM referral_codes WHERE code = ? AND enabled = 1", (code_str,)
        ).fetchone()
        return dict(row) if row else None


def get_referral_code_by_owner(telegram_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM referral_codes WHERE owner_telegram_id = ? AND enabled = 1",
            (telegram_id,),
        ).fetchone()
        return dict(row) if row else None


def create_referral_code(telegram_id: int, code: str, bonus_percent: float, price_per_gb: float) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO referral_codes (owner_telegram_id, code, bonus_percent, price_per_gb) VALUES (?, ?, ?, ?)",
            (telegram_id, code, bonus_percent, price_per_gb),
        )
        return cur.lastrowid


def disable_referral_code(code_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE referral_codes SET enabled = 0 WHERE id = ?", (code_id,)
        )
        return cur.rowcount == 1


def list_referral_codes() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM referral_codes ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]


def create_referral_usage(
    code_id: int, buyer_tg_id: int, buyer_username: str | None, traffic_gb: float, bonus_gb: float
) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO referral_usage (code_id, buyer_telegram_id, buyer_username, traffic_gb, bonus_granted_gb) VALUES (?, ?, ?, ?, ?)",
            (code_id, buyer_tg_id, buyer_username, traffic_gb, bonus_gb),
        )
        return cur.lastrowid


def get_referral_owner(code_id: int) -> int | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT owner_telegram_id FROM referral_codes WHERE id = ?", (code_id,)
        ).fetchone()
        return row["owner_telegram_id"] if row else None


def get_referral_panels(owner_telegram_id: int) -> list[dict]:
    """Return all panels purchased via this owner's referral codes."""
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT ru.buyer_username, ru.buyer_telegram_id, ru.traffic_gb,
                   ru.bonus_granted_gb, ru.created_at, rc.code
            FROM referral_usage ru
            JOIN referral_codes rc ON rc.id = ru.code_id
            WHERE rc.owner_telegram_id = ?
            ORDER BY ru.created_at DESC
            """,
            (owner_telegram_id,),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Referral requests
# ---------------------------------------------------------------------------

def create_referral_request(telegram_id: int, username: str | None = None) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO referral_requests (telegram_id, username) VALUES (?, ?)",
            (telegram_id, username),
        )
        return cur.lastrowid


def get_pending_referral_request(telegram_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM referral_requests WHERE telegram_id = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
            (telegram_id,),
        ).fetchone()
        return dict(row) if row else None


def list_pending_referral_requests() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM referral_requests WHERE status = 'pending' ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]


def mark_referral_request_reviewed(
    request_id: int, status: str, reviewed_by: int, reason: str | None = None
) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE referral_requests SET status = ?, reject_reason = ?, reviewed_at = datetime('now'), reviewed_by = ? WHERE id = ? AND status = 'pending'",
            (status, reason, reviewed_by, request_id),
        )
        return cur.rowcount == 1


# ------------------------------------------- bot requests
#
# A buyer tapping «درخواست ربات تلگрамی» lands here. Nothing is provisioned by
# itself — the panel records the ask and tells the superadmin, who then runs
# the create-bot flow with a token and a domain of their own.


def create_bot_request(
    telegram_id: int,
    username: str | None = None,
    *,
    stage: str = "superadmin",
    reseller_id: int | None = None,
) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO bot_requests (telegram_id, username, stage, reseller_id) VALUES (?, ?, ?, ?)",
            (telegram_id, username, stage, reseller_id),
        )
        return cur.lastrowid


def get_pending_bot_request(telegram_id: int) -> dict | None:
    """Their open request in whichever stage: one at a time, never two."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM bot_requests WHERE telegram_id = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
            (telegram_id,),
        ).fetchone()
        return dict(row) if row else None


def get_bot_request(request_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM bot_requests WHERE id = ?", (request_id,)).fetchone()
        return dict(row) if row else None


def list_pending_bot_requests(stage: str = "superadmin", reseller_id: int | None = None) -> list[dict]:
    """The open requests of one stage. The superadmin's list is the default and
    shows only the 'superadmin' stage, so a request still waiting for its
    reseller is invisible to them."""
    sql, params = "SELECT * FROM bot_requests WHERE status = 'pending' AND stage = ?", [stage]
    if reseller_id is not None:
        sql += " AND reseller_id = ?"
        params.append(reseller_id)
    with _connect() as conn:
        rows = conn.execute(sql + " ORDER BY created_at, id", params).fetchall()
        return [dict(r) for r in rows]


def promote_bot_request(request_id: int, reseller_id: int, next_reseller_id: int | None = None) -> bool:
    """A reseller passes their member's request on. With `next_reseller_id` it
    stays waiting for the reseller above (stage 'reseller'); without it, a
    level-1 approval moves it to the superadmin. True only for the one call
    that moved it, so a double tap notifies the next party once."""
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if next_reseller_id is not None:
            if not conn.execute(
                "SELECT 1 FROM reseller_members m "
                "JOIN resellers r ON r.admin_id = m.reseller_id AND r.status = 'active' "
                "WHERE m.admin_id = ? AND m.reseller_id = ?",
                (reseller_id, next_reseller_id),
            ).fetchone():
                return False
            cur = conn.execute(
                "UPDATE bot_requests SET reseller_id = ? "
                "WHERE id = ? AND reseller_id = ? AND stage = 'reseller' AND status = 'pending'",
                (next_reseller_id, request_id, reseller_id),
            )
        else:
            cur = conn.execute(
                "UPDATE bot_requests SET stage = 'superadmin' "
                "WHERE id = ? AND reseller_id = ? AND stage = 'reseller' AND status = 'pending'",
                (request_id, reseller_id),
            )
        return cur.rowcount == 1


def mark_bot_request_reviewed(
    request_id: int,
    status: str,
    reviewed_by: int,
    reason: str | None = None,
    admin_id: int | None = None,
    *,
    stage: str | None = None,
    reseller_id: int | None = None,
) -> bool:
    """Close an open request. `stage` / `reseller_id`, when given, are part of
    the match: a reseller can only close a request of their own that is still
    waiting for them."""
    sql = (
        "UPDATE bot_requests SET status = ?, reject_reason = ?, admin_id = ?, "
        "reviewed_at = datetime('now'), reviewed_by = ? WHERE id = ? AND status = 'pending'"
    )
    params: list = [status, reason, admin_id, reviewed_by, request_id]
    if stage is not None:
        sql += " AND stage = ?"
        params.append(stage)
    if reseller_id is not None:
        sql += " AND reseller_id = ?"
        params.append(reseller_id)
    with _connect() as conn:
        return conn.execute(sql, params).rowcount == 1


# A payment towards a panel's weekly credit. It shares the sales ledger so the
# reports can find it, but it is not a sale: the credit was already counted as a
# "weekly" sale the day the traffic was handed over, so adding this to the
# takings would count the same money twice.
SETTLEMENT_METHOD = "settlement"
# Money put into someone's wallet — by an approved receipt or by the superadmin
# by hand. Money in, but not a sale: spending it later is recorded as a "wallet"
# sale, so counting it here too would count the same money twice.
WALLET_CHARGE_METHOD = "wallet_charge"
# Traffic the superadmin handed over without charging: part of a panel's
# history, but not a sale.
METERED_CAPACITY_METHOD = "metered_capacity"
GRANT_METHOD = "grant"
GRANT_REVERSAL_METHOD = "grant_reversal"
# Black Friday purchases: real takings, kept apart from "card"/"wallet" so the
# event can be reported on its own.
BF_CARD_METHOD = "bf_card"
BF_WALLET_METHOD = "bf_wallet"
# What a Black Friday settlement waived: a negative ledger row so profit can be
# worked out, never takings.
BF_DISCOUNT_METHOD = "bf_discount"
# A debt explicitly waived by the superadmin; it reverses recognized credit
# revenue just like an event discount, but carries no settlement payment.
DEBT_WAIVER_METHOD = "debt_waiver"
# Ledger entries that are payments rather than sales, kept out of the takings.
PAYMENT_METHODS = (SETTLEMENT_METHOD, WALLET_CHARGE_METHOD)
# Everything in the ledger that isn't takings.
NOT_SALES = (METERED_CAPACITY_METHOD, GRANT_METHOD, GRANT_REVERSAL_METHOD, *PAYMENT_METHODS, BF_DISCOUNT_METHOD, DEBT_WAIVER_METHOD)


@dataclass
class Sale:
    id: int
    telegram_id: int | None
    username: str | None
    gb: float
    amount: int
    method: str
    created_at: str
    source_type: str | None = None
    source_id: str | None = None
    parent_sale_id: int | None = None
    source_event_at: str | None = None
    revenue_class: str = "legacy_unknown"


def record_sale(
    *, telegram_id: int | None, username: str | None, gb: float, amount: int, method: str,
    source_type: str | None = None, source_id: str | int | None = None,
    parent_sale_id: int | None = None, source_event_at: str | None = None,
    created_at: str | None = None, revenue_class: str | None = None,
) -> bool:
    """Append one ledger row, optionally guarded by a stable source identity.

    Source IDs are exact references to durable source events. Rows without
    them retain the historical append behavior; no value-based deduplication
    is attempted because identical purchases can be legitimate.
    """
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return _record_sale_conn(
            conn, telegram_id=telegram_id, username=username, gb=gb, amount=amount,
            method=method, source_type=source_type, source_id=source_id,
            parent_sale_id=parent_sale_id, source_event_at=source_event_at,
            created_at=created_at, revenue_class=revenue_class,
        )


def _record_sale_conn(
    conn: sqlite3.Connection, *, telegram_id: int | None, username: str | None,
    gb: float, amount: int, method: str, source_type: str | None = None,
    source_id: str | int | None = None, parent_sale_id: int | None = None,
    source_event_at: str | None = None, created_at: str | None = None,
    revenue_class: str | None = None,
) -> bool:
    if (source_type is None) != (source_id is None):
        raise ValueError("source_type and source_id must be supplied together")
    source_id = str(source_id) if source_id is not None else None
    if revenue_class is None:
        revenue_class = "traffic" if gb > 0 else (
            "adjustment" if method in NOT_SALES else "legacy_unknown"
        )
    if revenue_class not in ("traffic", "service", "adjustment", "legacy_unknown"):
        raise ValueError("unsupported sales revenue class")
    now = datetime.now(timezone.utc).isoformat()
    if source_type is not None:
        existing = conn.execute(
            "SELECT s.telegram_id, s.username, s.gb, s.amount, s.method, s.parent_sale_id, "
            "s.revenue_class "
            "FROM sales_source_keys k JOIN sales s ON s.id = k.sale_id "
            "WHERE k.source_type = ? AND k.source_id = ?",
            (source_type, source_id),
        ).fetchone()
        if existing:
            requested = (telegram_id, username, gb, amount, method, parent_sale_id, revenue_class)
            recorded = tuple(existing)
            if recorded != requested:
                raise ValueError(
                    f"conflicting sales payload for source {source_type}:{source_id}"
                )
            return False
    cur = conn.execute(
        "INSERT INTO sales (telegram_id, username, gb, amount, method, created_at, "
        "source_type, source_id, parent_sale_id, source_event_at, revenue_class) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (telegram_id, username, gb, amount, method, created_at or now, source_type,
         source_id, parent_sale_id, source_event_at, revenue_class),
    )
    if source_type is not None:
        conn.execute(
            "INSERT INTO sales_source_keys (source_type, source_id, sale_id) VALUES (?, ?, ?)",
            (source_type, source_id, cur.lastrowid),
        )
    return True


def _record_cash_receipt_conn(
    conn: sqlite3.Connection, *, source_type: str, source_id: str | int,
    amount: int, telegram_id: int | None, username: str | None,
    channel: str, created_at: str | None = None, purpose: str = "sale",
) -> bool:
    if not source_type or not str(source_id).strip():
        raise ValueError("cash receipt requires a stable source identity")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise ValueError("cash receipt amount must be a positive integer")
    if channel not in ("card_receipt", "manual_confirmed"):
        raise ValueError("unsupported cash receipt channel")
    if purpose not in ("sale", "wallet_deposit", "settlement"):
        raise ValueError("unsupported cash receipt purpose")
    source_id = str(source_id)
    existing = conn.execute(
        "SELECT amount, telegram_id, username, channel, purpose FROM financial_cash_receipts "
        "WHERE source_type = ? AND source_id = ?",
        (source_type, source_id),
    ).fetchone()
    expected = (amount, telegram_id, username, channel, purpose)
    if existing:
        if tuple(existing) != expected:
            raise ValueError(f"conflicting cash receipt for {source_type}:{source_id}")
        return False
    conn.execute(
        "INSERT INTO financial_cash_receipts "
        "(source_type, source_id, amount, telegram_id, username, channel, purpose, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (source_type, source_id, amount, telegram_id, username, channel, purpose,
         created_at or datetime.now(timezone.utc).isoformat()),
    )
    return True


def record_cash_receipt(
    *, source_type: str, source_id: str | int, amount: int,
    telegram_id: int | None, username: str | None, channel: str,
    created_at: str | None = None, purpose: str = "sale",
) -> bool:
    """Record independently verified external money received, once."""
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return _record_cash_receipt_conn(
            conn, source_type=source_type, source_id=source_id, amount=amount,
            telegram_id=telegram_id, username=username, channel=channel,
            created_at=created_at, purpose=purpose,
        )


def list_cash_receipts_since(stamp: str) -> list[dict]:
    with _connect() as conn:
        if stamp:
            rows = conn.execute(
                "SELECT * FROM financial_cash_receipts "
                "WHERE julianday(created_at) >= julianday(?) ORDER BY julianday(created_at), source_type, source_id",
                (stamp,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM financial_cash_receipts "
                "ORDER BY julianday(created_at), source_type, source_id"
            ).fetchall()
    return [dict(row) for row in rows]


def complete_topup_purchase(
    *, telegram_id: int, username: str, paid_gb: float, gift_gb: float = 0,
    amount: int, method: str, source_type: str, source_id: str | int,
    wallet_debit: bool = False, credit_debt: bool = False,
    bf_purchase: dict | None = None, cash_received_amount: int = 0,
    cash_channel: str = "card_receipt",
) -> dict:
    """Atomically grant local quota, settle its funding, and book the ledger.

    The MIT Panel grant is a local `admins` update, not a remote Marzban call.
    Keeping that update with wallet/debt and sales rows in one SQLite transaction
    removes the crash window between provisioning and accounting. A repeated
    exact source event returns the stored result; reusing an event ID with a
    changed payload is rejected.
    """
    try:
        paid_gb, gift_gb = float(paid_gb), float(gift_gb)
    except (TypeError, ValueError):
        raise ValueError("traffic quantities must be numeric") from None
    if not (math.isfinite(paid_gb) and paid_gb > 0 and math.isfinite(gift_gb) and gift_gb >= 0):
        raise ValueError("paid GB must be positive and gift GB nonnegative")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise ValueError("sale amount must be a positive integer Toman amount")
    if not username or not source_type or source_id is None or not str(source_id).strip():
        raise ValueError("panel username and stable source identity are required")
    if method not in ("wallet", "weekly", BF_CARD_METHOD, BF_WALLET_METHOD):
        raise ValueError("unsupported local topup payment method")
    if (wallet_debit, credit_debt) not in ((False, False), (True, False), (False, True)):
        raise ValueError("topup funding mode is invalid")
    if credit_debt and method != "weekly":
        raise ValueError("credit debt is only valid for weekly sales")
    if (method == "weekly") != credit_debt:
        raise ValueError("weekly sales must create and record receivable debt")
    if wallet_debit and method not in ("wallet", BF_WALLET_METHOD):
        raise ValueError("wallet debit is only valid for wallet purchases")
    if (method in ("wallet", BF_WALLET_METHOD)) != wallet_debit:
        raise ValueError("wallet purchases must debit the wallet atomically")
    if cash_received_amount:
        if isinstance(cash_received_amount, bool) or not isinstance(cash_received_amount, int) or cash_received_amount != amount:
            raise ValueError("cash receipt must match the full card-funded sale")
        if method != BF_CARD_METHOD:
            raise ValueError("only a card-funded BF sale can record cash here")
    elif cash_channel != "card_receipt":
        raise ValueError("cash channel requires a receipt amount")
    if gift_gb and method not in (BF_CARD_METHOD, BF_WALLET_METHOD):
        raise ValueError("gift traffic is only valid for Black Friday purchases")

    source_id = str(source_id)
    stamp = datetime.now(timezone.utc).isoformat()
    payload = {
        "telegram_id": int(telegram_id), "username": username, "paid_gb": paid_gb,
        "gift_gb": gift_gb, "amount": amount, "method": method,
        "wallet_debit": wallet_debit, "credit_debt": credit_debt,
        "bf_purchase": bf_purchase, "cash_received_amount": cash_received_amount,
        "cash_channel": cash_channel,
    }
    encoded = _operation_payload(payload)
    bytes_to_grant = int((paid_gb + gift_gb) * 1024**3)
    if bytes_to_grant <= 0 or bytes_to_grant > 2**63 - 1:
        raise ValueError("traffic quantity exceeds the supported integer range")

    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status, payload, result FROM financial_operations "
            "WHERE source_type = ? AND source_id = ?",
            (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != encoded:
                raise ValueError(f"conflicting intent for {source_type}:{source_id}")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError(f"incomplete local topup operation {source_type}:{source_id}")
            result = json.loads(operation["result"])
            result["replayed"] = True
            return result

        admin = conn.execute(
            "SELECT id, traffic, initial_traffic FROM admins "
            "WHERE telegram_id = ? AND username = ?",
            (telegram_id, username),
        ).fetchone()
        if admin is None:
            raise ValueError("panel is not owned by this Telegram account")
        if _main_bot_purchase_blocked_for_reseller_member(conn, admin["id"]):
            raise ValueError("reseller members must purchase through their reseller")
        if conn.execute(
            "SELECT 1 FROM metered_accounts WHERE admin_id = ? AND enabled = 1 LIMIT 1",
            (admin["id"],),
        ).fetchone():
            raise ValueError("metered panels cannot receive ordinary traffic purchases")
        if credit_debt and conn.execute(
            "SELECT 1 FROM observer_admins WHERE admin_username = ? LIMIT 1", (username,)
        ).fetchone():
            raise ValueError("observer panels cannot receive traffic purchases")

        weekly_mode = conn.execute(
            "SELECT enabled, mode FROM weekly_payment WHERE username = ?", (username,)
        ).fetchone()
        if credit_debt:
            mode = weekly_mode
            if not mode or not mode["enabled"] or (mode["mode"] or "delayed") != "delayed":
                raise ValueError("delayed-payment credit is not enabled for this panel")
        if wallet_debit:
            wallet = conn.execute(
                "UPDATE wallets SET balance = balance - ?, updated_at = ? "
                "WHERE telegram_id = ? AND balance >= ?",
                (amount, stamp, telegram_id, amount),
            )
            if wallet.rowcount != 1:
                raise ValueError("wallet balance is insufficient")
        if credit_debt:
            conn.execute(
                "INSERT INTO debts (username, telegram_id, amount, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(username) DO UPDATE SET amount = amount + excluded.amount, "
                "telegram_id = excluded.telegram_id, updated_at = excluded.updated_at",
                (username, telegram_id, amount, stamp),
            )

        conn.execute(
            "UPDATE admins SET traffic = COALESCE(traffic, 0) + ?, "
            "initial_traffic = COALESCE(initial_traffic, 0) + ? WHERE id = ?",
            (bytes_to_grant, bytes_to_grant, admin["id"]),
        )
        new_traffic = int(admin["traffic"] or 0) + bytes_to_grant
        sale_key = f"{source_id}:sale"
        _record_sale_conn(
            conn, telegram_id=telegram_id, username=username, gb=paid_gb, amount=amount,
            method=method, source_type=source_type, source_id=sale_key, source_event_at=stamp,
            created_at=stamp,
        )
        sale = conn.execute(
            "SELECT sale_id AS id FROM sales_source_keys WHERE source_type = ? AND source_id = ?",
            (source_type, sale_key),
        ).fetchone()
        if gift_gb > 0:
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=gift_gb, amount=0,
                method=GRANT_METHOD, source_type=source_type, source_id=f"{source_id}:gift",
                parent_sale_id=sale["id"], source_event_at=stamp, created_at=stamp,
            )
        if bf_purchase:
            expected_bf = {"paid_gb": paid_gb, "gift_gb": gift_gb, "amount": amount}
            if any(bf_purchase.get(key) != value for key, value in expected_bf.items()):
                raise ValueError("Black Friday purchase details do not match the topup")
            if bf_purchase.get("kind") not in ("topup", "new_panel"):
                raise ValueError("unsupported Black Friday purchase kind")
            if bf_purchase.get("method") not in ("card", "wallet"):
                raise ValueError("unsupported Black Friday purchase method")
            conn.execute(
                "INSERT INTO black_friday_purchases "
                "(telegram_id, username, kind, paid_gb, gift_gb, amount, list_amount, method, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (telegram_id, username, bf_purchase["kind"], paid_gb, gift_gb, amount,
                 int(bf_purchase["list_amount"]), bf_purchase["method"], stamp),
            )
        if cash_received_amount:
            _record_cash_receipt_conn(
                conn, source_type=source_type, source_id=source_id,
                amount=cash_received_amount, telegram_id=telegram_id,
                username=username, channel=cash_channel, created_at=stamp,
            )

        wallet_row = conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        debt_row = conn.execute("SELECT amount FROM debts WHERE username = ?", (username,)).fetchone()
        result = {
            "new_traffic_bytes": new_traffic,
            "wallet_balance": int(wallet_row["balance"]) if wallet_row else 0,
            "debt": int(debt_row["amount"]) if debt_row else 0,
            "sale_id": int(sale["id"]), "replayed": False,
        }
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type, source_id, status, payload, result, created_at, updated_at) "
            "VALUES (?, ?, 'completed', ?, ?, ?, ?)",
            (source_type, source_id, encoded, json.dumps(result, sort_keys=True), stamp, stamp),
        )
        return result


def grant_admin_traffic(
    *, username: str, amount_gb: float, source_type: str, source_id: str | int,
    actor_telegram_id: int | None = None,
    allocate_invoice_id: int | None = None, allocate_outstanding: bool = False,
    expected_telegram_id: int | None = None, expected_outstanding: list[dict] | None = None,
) -> dict:
    """Record manual traffic as a gift or metered capacity in the same transaction."""
    try:
        amount_gb = float(amount_gb)
    except (TypeError, ValueError):
        raise ValueError("traffic quantity must be numeric") from None
    if not math.isfinite(amount_gb) or amount_gb <= 0:
        raise ValueError("traffic quantity must be finite and positive")
    if amount_gb > (2**63 - 1) / 1024**3:
        raise ValueError("traffic quantity exceeds the supported integer range")
    if not username or not source_type or source_id is None or not str(source_id).strip():
        raise ValueError("panel username and stable grant identity are required")
    source_id = str(source_id)
    bytes_to_grant = int(amount_gb * 1024**3)
    if bytes_to_grant <= 0 or bytes_to_grant > 2**63 - 1:
        raise ValueError("traffic quantity exceeds the supported integer range")
    if allocate_invoice_id is not None and allocate_outstanding:
        raise ValueError("choose one invoice or FIFO allocation")
    if (allocate_invoice_id is not None or allocate_outstanding) and source_type != "manual_grant":
        raise ValueError("only manual grants can allocate invoice traffic")
    intent = {"username": username, "amount_gb": amount_gb,
              "actor_telegram_id": actor_telegram_id}
    if allocate_invoice_id is not None or allocate_outstanding:
        intent.update(allocate_invoice_id=allocate_invoice_id, allocate_outstanding=allocate_outstanding)
    if expected_telegram_id is not None:
        intent["expected_telegram_id"] = expected_telegram_id
    if expected_outstanding is not None:
        intent["expected_outstanding"] = [
            {"id": int(row["id"]), "outstanding_gb": float(row["outstanding_gb"])}
            for row in expected_outstanding
        ]
    payload = _operation_payload(intent)
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status, payload, result FROM financial_operations "
            "WHERE source_type = ? AND source_id = ?", (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != payload:
                raise ValueError(f"conflicting grant intent for {source_type}:{source_id}")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError(f"incomplete local grant {source_type}:{source_id}")
            result = json.loads(operation["result"])
            result["replayed"] = True
            return result
        admin = conn.execute(
            "SELECT id, telegram_id, traffic FROM admins WHERE username = ?", (username,)
        ).fetchone()
        if not admin:
            raise ValueError("panel does not exist")
        if expected_telegram_id is not None and admin["telegram_id"] != expected_telegram_id:
            raise ValueError("panel owner changed since grant confirmation")
        if int(admin["traffic"] or 0) + bytes_to_grant > 2**63 - 1:
            raise ValueError("traffic quantity exceeds the supported integer range")
        conn.execute(
            "UPDATE admins SET traffic = COALESCE(traffic, 0) + ?, "
            "initial_traffic = COALESCE(initial_traffic, 0) + ? WHERE id = ?",
            (bytes_to_grant, bytes_to_grant, admin["id"]),
        )
        # A manual limit increase under a usage meter is capacity. Counting
        # it as a free gift would cost the same traffic again on settlement.
        capacity = allocate_invoice_id is None and not allocate_outstanding and conn.execute(
            "SELECT 1 FROM reseller_meter_parts p JOIN metered_accounts m "
            "ON m.admin_id=p.reseller_id AND m.enabled=1 WHERE p.admin_id=?",
            (admin["id"],),
        ).fetchone() is not None
        _record_sale_conn(
            conn, telegram_id=admin["telegram_id"], username=username, gb=amount_gb,
            amount=0, method=METERED_CAPACITY_METHOD if capacity else GRANT_METHOD, source_type=source_type,
            source_id=source_id, created_at=now, source_event_at=now,
            revenue_class="adjustment",
        )
        allocations = []
        if allocate_invoice_id is not None or allocate_outstanding:
            if admin["telegram_id"] is None:
                raise ValueError("panel has no owner")
            rows = conn.execute(
                "SELECT i.id, i.status, i.sold_gb, COALESCE(SUM(a.gb),0) AS allocated "
                "FROM invoices i LEFT JOIN manual_invoice_allocations a ON a.invoice_id=i.id "
                "WHERE i.admin_username=? AND i.telegram_id=? AND i.billing_kind='manual_traffic' "
                "AND i.status IN ('pending','paid') AND (? IS NULL OR i.id=?) "
                "GROUP BY i.id ORDER BY julianday(i.created_at), i.id",
                (username, admin["telegram_id"], allocate_invoice_id, allocate_invoice_id),
            ).fetchall()
            if expected_outstanding is not None:
                actual = [
                    {"id": int(row["id"]),
                     "outstanding_gb": max(0.0, float(row["sold_gb"]) - float(row["allocated"]))}
                    for row in rows
                    if float(row["sold_gb"]) - float(row["allocated"]) > 1e-9
                ]
                if actual != intent["expected_outstanding"]:
                    raise ValueError("outstanding invoices changed since grant confirmation")
            if allocate_invoice_id is not None and not rows:
                raise ValueError("invoice is not eligible for this panel")
            grant_id = conn.execute(
                "SELECT sale_id FROM sales_source_keys WHERE source_type=? AND source_id=?",
                (source_type, source_id),
            ).fetchone()["sale_id"]
            remaining = amount_gb
            for row in rows:
                outstanding = max(0.0, float(row["sold_gb"]) - float(row["allocated"]))
                quantity = min(remaining, outstanding)
                if quantity <= 1e-9:
                    continue
                conn.execute(
                    "INSERT INTO manual_invoice_allocations "
                    "(invoice_id,source_grant_sale_id,gb,created_at) VALUES (?,?,?,?)",
                    (row["id"], grant_id, quantity, now),
                )
                if row["status"] == "paid":
                    _apply_manual_allocation(
                        conn, invoice_id=row["id"], grant_id=grant_id, gb=quantity,
                        username=username, telegram_id=admin["telegram_id"], stamp=now,
                    )
                allocations.append({"invoice_id": row["id"], "gb": quantity})
                remaining -= quantity
                if remaining <= 1e-9:
                    break
            if not allocations:
                raise ValueError("no outstanding manual invoice traffic")
        result = {"new_traffic_bytes": int(admin["traffic"] or 0) + bytes_to_grant,
                  "telegram_id": admin["telegram_id"],
                  "replayed": False}
        if allocations:
            result["allocations"] = allocations
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type, source_id, status, payload, result, created_at, updated_at) "
            "VALUES (?, ?, 'completed', ?, ?, ?, ?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result


def grant_wallet_balance(
    telegram_id: int, amount: int, *, source_type: str,
    source_id: str | int, actor_telegram_id: int,
) -> dict:
    """Apply an administrative wallet credit with its nonrevenue ledger row."""
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise ValueError("wallet credit must be a positive integer Toman amount")
    if not source_type or source_id is None or not str(source_id).strip():
        raise ValueError("wallet credit requires a stable source identity")
    source_id = str(source_id)
    now = datetime.now(timezone.utc).isoformat()
    payload = _operation_payload({"telegram_id": telegram_id, "amount": amount,
                                  "actor_telegram_id": actor_telegram_id})
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status,payload,result FROM financial_operations WHERE source_type=? AND source_id=?",
            (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != payload:
                raise ValueError(f"conflicting wallet credit intent {source_type}:{source_id}")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError("incomplete administrative wallet credit")
            result = json.loads(operation["result"])
            result["replayed"] = True
            return result
        conn.execute(
            "INSERT INTO wallets (telegram_id,balance,updated_at) VALUES (?,?,?) "
            "ON CONFLICT(telegram_id) DO UPDATE SET balance=balance+excluded.balance, "
            "updated_at=excluded.updated_at",
            (telegram_id, amount, now),
        )
        _record_sale_conn(
            conn, telegram_id=telegram_id, username=None, gb=0, amount=amount,
            method=WALLET_CHARGE_METHOD, source_type=source_type,
            source_id=source_id, created_at=now, source_event_at=now,
            revenue_class="adjustment",
        )
        result = {"wallet_balance": int(conn.execute(
            "SELECT balance FROM wallets WHERE telegram_id=?", (telegram_id,)
        ).fetchone()["balance"]), "replayed": False}
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type,source_id,status,payload,result,created_at,updated_at) "
            "VALUES (?,?,'completed',?,?,?,?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result


def record_sales_batch(rows: list[dict]) -> int:
    """Append related ledger rows in one SQLite transaction.

    If any source conflicts or an insert fails, the whole batch rolls back.
    """
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return sum(_record_sale_conn(conn, **row) for row in rows)


def _operation_payload(payload: dict | None) -> str:
    return json.dumps(payload or {}, sort_keys=True, separators=(",", ":"))


def claim_financial_operation(
    source_type: str, source_id: str | int, *, payload: dict | None = None
) -> bool:
    """Durably claim one external financial operation before side effects."""
    now = datetime.now(timezone.utc).isoformat()
    encoded = _operation_payload(payload)
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "INSERT OR IGNORE INTO financial_operations "
            "(source_type, source_id, status, payload, created_at, updated_at) "
            "VALUES (?, ?, 'pending', ?, ?, ?)",
            (source_type, str(source_id), encoded, now, now),
        )
        if cur.rowcount == 0:
            existing = conn.execute(
                "SELECT payload FROM financial_operations WHERE source_type = ? AND source_id = ?",
                (source_type, str(source_id)),
            ).fetchone()
            if existing and existing["payload"] != encoded:
                raise ValueError(f"conflicting intent for {source_type}:{source_id}")
        return cur.rowcount == 1


def list_pending_financial_operations() -> list[dict]:
    """Read-only recovery queue; pending means external outcome is uncertain."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT source_type, source_id, payload, created_at, updated_at "
            "FROM financial_operations WHERE status = 'pending' ORDER BY created_at"
        ).fetchall()
    return [dict(row) for row in rows]


def finish_financial_operation(
    source_type: str, source_id: str | int, *, status: str = "completed"
) -> bool:
    if status not in ("completed", "failed"):
        raise ValueError("financial operation status must be completed or failed")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE financial_operations SET status = ?, updated_at = ? "
            "WHERE source_type = ? AND source_id = ? AND status = 'pending'",
            (status, now, source_type, str(source_id)),
        )
        return cur.rowcount == 1


def finalize_sale_operation(
    *, telegram_id: int | None, username: str | None, gb: float, amount: int, method: str,
    source_type: str, source_id: str | int, revenue_class: str | None = None,
    expected_payload: dict | None = None,
) -> bool:
    """Atomically append the sale row and complete its claimed operation."""
    source_id = str(source_id)
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status, payload FROM financial_operations WHERE source_type = ? AND source_id = ?",
            (source_type, source_id),
        ).fetchone()
        if not operation or operation["status"] != "pending":
            raise ValueError("financial operation is not pending")
        if expected_payload is not None and operation["payload"] != _operation_payload(expected_payload):
            raise ValueError(f"conflicting intent for {source_type}:{source_id}")
        inserted = _record_sale_conn(
            conn, telegram_id=telegram_id, username=username, gb=gb, amount=amount,
            method=method, source_type=source_type, source_id=source_id,
            created_at=now, source_event_at=now, revenue_class=revenue_class,
        )
        conn.execute(
            "UPDATE financial_operations SET status = 'completed', updated_at = ? "
            "WHERE source_type = ? AND source_id = ? AND status = 'pending'",
            (now, source_type, source_id),
        )
        return inserted


def finalize_sales_operation(
    source_type: str, source_id: str | int, rows: list[dict], *,
    expected_payload: dict, bf_purchase: dict | None = None,
    result: dict | None = None, cash_received_amount: int = 0,
    cash_channel: str = "card_receipt",
) -> tuple[int, bool]:
    """Finalize externally provisioned, related ledger rows atomically.

    The operation must have been claimed with the same immutable payload. All
    ledger rows, optional BF stats, and operation completion share one SQLite
    transaction, so a retry cannot leave only half of a paid/gift pair.
    """
    if not rows:
        raise ValueError("at least one ledger row is required")
    source_id = str(source_id)
    encoded = _operation_payload(expected_payload)
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status, payload FROM financial_operations "
            "WHERE source_type = ? AND source_id = ?",
            (source_type, source_id),
        ).fetchone()
        if not operation or operation["status"] != "pending":
            raise ValueError("financial operation is not pending")
        if operation["payload"] != encoded:
            raise ValueError(f"conflicting intent for {source_type}:{source_id}")
        inserted = 0
        for row in rows:
            prepared = dict(row)
            if prepared.get("method") == GRANT_METHOD and prepared.get("parent_sale_id") is None:
                grant_source = str(prepared.get("source_id", ""))
                if grant_source.endswith(":gift"):
                    paid_source = grant_source[:-5] + ":sale"
                    parent = conn.execute(
                        "SELECT sale_id FROM sales_source_keys "
                        "WHERE source_type = ? AND source_id = ?",
                        (prepared.get("source_type"), paid_source),
                    ).fetchone()
                    if parent:
                        prepared["parent_sale_id"] = parent["sale_id"]
            inserted += _record_sale_conn(conn, **prepared)
        if bf_purchase:
            required = {"kind", "paid_gb", "gift_gb", "amount", "list_amount", "method"}
            if not required.issubset(bf_purchase):
                raise ValueError("Black Friday purchase metadata is incomplete")
            if bf_purchase["kind"] not in ("topup", "new_panel"):
                raise ValueError("unsupported Black Friday purchase kind")
            if bf_purchase["method"] not in ("card", "wallet"):
                raise ValueError("unsupported Black Friday purchase method")
            conn.execute(
                "INSERT INTO black_friday_purchases "
                "(telegram_id, username, kind, paid_gb, gift_gb, amount, list_amount, method, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (expected_payload.get("telegram_id"), expected_payload.get("username"),
                 bf_purchase["kind"], bf_purchase["paid_gb"], bf_purchase["gift_gb"],
                 bf_purchase["amount"], bf_purchase["list_amount"], bf_purchase["method"], now),
            )
        if cash_received_amount:
            _record_cash_receipt_conn(
                conn, source_type=source_type, source_id=f"{source_id}:cash",
                amount=cash_received_amount,
                telegram_id=expected_payload.get("telegram_id"),
                username=expected_payload.get("username"),
                channel=cash_channel, created_at=now,
            )
        conn.execute(
            "UPDATE financial_operations SET status = 'completed', result = ?, updated_at = ? "
            "WHERE source_type = ? AND source_id = ? AND status = 'pending'",
            (_operation_payload(result), now, source_type, source_id),
        )
        return inserted, True


def settle_weekly_debt(
    *, telegram_id: int | None, username: str, payment_amount: int,
    source_type: str, source_id: str | int, cash_received_amount: int = 0,
    cash_channel: str = "card_receipt", request_id: int | None = None,
    reviewer_id: int | None = None,
) -> tuple[int, int, int]:
    """Apply a payment to weekly debt and ledger it in one transaction.

    Returns (remaining debt, amount collected against debt, wallet excess).
    A repeated stable source ID is a no-op, while a new legitimate partial
    payment has a distinct ID.
    """
    source_id = str(source_id)
    if not source_type or not source_id.strip() or not username:
        raise ValueError("stable settlement identity and username are required")
    if isinstance(payment_amount, bool) or not isinstance(payment_amount, int) or payment_amount < 0:
        raise ValueError("payment amount must be a nonnegative integer")
    if cash_received_amount:
        if isinstance(cash_received_amount, bool) or not isinstance(cash_received_amount, int) or cash_received_amount <= 0:
            raise ValueError("cash receipt amount must be a positive integer")
        if cash_received_amount != payment_amount:
            raise ValueError("cash receipt must match the full settlement payment")
    elif cash_channel != "card_receipt":
        raise ValueError("cash channel requires a receipt amount")
    now = datetime.now(timezone.utc).isoformat()
    encoded = _operation_payload({
        "telegram_id": telegram_id, "username": username,
        "payment_amount": payment_amount,
        "cash_received_amount": cash_received_amount, "cash_channel": cash_channel,
        "request_id": request_id, "reviewer_id": reviewer_id,
    })
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status, payload, result FROM financial_operations "
            "WHERE source_type = ? AND source_id = ?",
            (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != encoded:
                raise ValueError(f"conflicting settlement intent for {source_type}:{source_id}")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError(f"incomplete settlement operation {source_type}:{source_id}")
            saved = json.loads(operation["result"])
            return (int(saved["remaining"]), int(saved["applied"]), int(saved["excess"]))
        request = None
        if request_id is not None:
            request = conn.execute(
                "SELECT * FROM topup_requests WHERE id=? AND status='pending' AND kind='settlement'",
                (request_id,),
            ).fetchone()
            if (not request or request["admin_username"] != username
                    or request["admin_telegram_id"] != telegram_id
                    or request["toman_amount"] != payment_amount):
                raise ValueError("settlement receipt no longer matches the pending debt payment")
        row = conn.execute("SELECT amount FROM debts WHERE username = ?", (username,)).fetchone()
        owed = int(row["amount"]) if row else 0
        applied = min(payment_amount, owed)
        excess = payment_amount - applied
        if applied:
            conn.execute(
                "UPDATE debts SET amount = amount - ?, updated_at = ? WHERE username = ?",
                (applied, now, username),
            )
            conn.execute(
                "UPDATE debts SET overdue_since = NULL WHERE username = ? AND amount <= 0",
                (username,),
            )
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=0, amount=applied,
                method=SETTLEMENT_METHOD, source_type=source_type, source_id=source_id,
                created_at=now,
            )
        if excess and telegram_id is None:
            raise ValueError("Telegram account is required to credit payment excess")
        if excess and telegram_id is not None:
            conn.execute(
                "INSERT INTO wallets (telegram_id, balance, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(telegram_id) DO UPDATE SET balance = balance + excluded.balance, "
                "updated_at = excluded.updated_at",
                (telegram_id, excess, now),
            )
        if cash_received_amount:
            _record_cash_receipt_conn(
                conn, source_type=source_type, source_id=source_id,
                amount=cash_received_amount, telegram_id=telegram_id,
                username=username, channel=cash_channel, created_at=now,
                purpose="settlement" if source_type in ("settlement_request", "manual_weekly_payment") else "sale",
            )
        if request_id is not None:
            conn.execute(
                "UPDATE topup_requests SET status='approved', reviewed_by=?, reviewed_at=? "
                "WHERE id=? AND status='pending'",
                (reviewer_id, now, request_id),
            )
        remaining_row = conn.execute(
            "SELECT amount FROM debts WHERE username = ?", (username,)
        ).fetchone()
        remaining = int(remaining_row["amount"]) if remaining_row else 0
        result = {"remaining": remaining, "applied": applied, "excess": excess}
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type, source_id, status, payload, result, created_at, updated_at) "
            "VALUES (?, ?, 'completed', ?, ?, ?, ?)",
            (source_type, source_id, encoded, json.dumps(result, sort_keys=True), now, now),
        )
        return (remaining, applied, excess)


def settle_black_friday_debt(
    *, telegram_id: int, username: str, paid: int, credit: int, method: str,
    source_type: str, source_id: str | int, cash_received_amount: int = 0,
    request_id: int | None = None, reviewer_id: int | None = None,
) -> dict:
    """Atomically settle BF-priced debt, wallet excess, discount and receipt."""
    if method not in ("card", "wallet"):
        raise ValueError("unsupported Black Friday settlement method")
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (paid, credit)):
        raise ValueError("settlement amounts must be nonnegative integer Toman values")
    if paid <= 0 or not username or not source_type or source_id is None or not str(source_id).strip():
        raise ValueError("settlement amount and stable source identity are required")
    if cash_received_amount:
        if method != "card" or cash_received_amount != paid:
            raise ValueError("cash receipt must match a card settlement payment")
    source_id = str(source_id)
    now = datetime.now(timezone.utc).isoformat()
    payload = _operation_payload({
        "telegram_id": telegram_id, "username": username, "paid": paid,
        "credit": credit, "method": method, "cash_received_amount": cash_received_amount,
        "request_id": request_id, "reviewer_id": reviewer_id,
    })
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status,payload,result FROM financial_operations WHERE source_type=? AND source_id=?",
            (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != payload:
                raise ValueError(f"conflicting Black Friday settlement {source_type}:{source_id}")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError("incomplete Black Friday settlement")
            return json.loads(operation["result"])
        if request_id is not None:
            request = conn.execute(
                "SELECT * FROM topup_requests WHERE id=? AND status='pending' AND kind='bf_settlement'",
                (request_id,),
            ).fetchone()
            if (not request or request["admin_username"] != username
                    or request["admin_telegram_id"] != telegram_id
                    or request["toman_amount"] != paid):
                raise ValueError("Black Friday receipt no longer matches its debt payment")
            if request["bf_credit_amount"] is not None and int(request["bf_credit_amount"]) != credit:
                raise ValueError("Black Friday receipt credit does not match the approved quote")
        debt = conn.execute("SELECT amount FROM debts WHERE username=?", (username,)).fetchone()
        owed = int(debt["amount"]) if debt else 0
        credit = credit if credit > 0 else paid
        cancelled = min(owed, credit)
        applied = paid if cancelled >= credit else min(paid, math.ceil(cancelled * paid / credit))
        excess = paid - applied
        discount = max(0, cancelled - applied)
        remaining = owed - cancelled
        if debt and cancelled:
            conn.execute(
                "UPDATE debts SET amount=?, overdue_since=CASE WHEN ?=0 THEN NULL ELSE overdue_since END, "
                "updated_at=? WHERE username=?",
                (remaining, remaining, now, username),
            )
        if excess:
            conn.execute(
                "INSERT INTO wallets (telegram_id,balance,updated_at) VALUES (?,?,?) "
                "ON CONFLICT(telegram_id) DO UPDATE SET balance=balance+excluded.balance, "
                "updated_at=excluded.updated_at",
                (telegram_id, excess, now),
            )
        if applied:
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=0, amount=applied,
                method=SETTLEMENT_METHOD, source_type=source_type,
                source_id=f"{source_id}:settlement", created_at=now,
                source_event_at=now, revenue_class="adjustment",
            )
        if discount:
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=0, amount=-discount,
                method=BF_DISCOUNT_METHOD, source_type=source_type,
                source_id=f"{source_id}:discount", created_at=now,
                source_event_at=now, revenue_class="adjustment",
            )
            conn.execute(
                "INSERT INTO black_friday_purchases "
                "(telegram_id,username,kind,paid_gb,gift_gb,amount,list_amount,method,created_at) "
                "VALUES (?,?,'settlement',0,0,?,?,?,?)",
                (telegram_id, username, applied, cancelled, method, now),
            )
        if cash_received_amount:
            _record_cash_receipt_conn(
                conn, source_type=source_type, source_id=f"{source_id}:cash",
                amount=cash_received_amount, telegram_id=telegram_id,
                username=username, channel="card_receipt", created_at=now,
                purpose="settlement",
            )
        if request_id is not None:
            conn.execute(
                "UPDATE topup_requests SET status='approved',reviewed_by=?,reviewed_at=? "
                "WHERE id=? AND status='pending'",
                (reviewer_id, now, request_id),
            )
        result = {"cancelled": cancelled, "applied": applied, "excess": excess,
                  "remaining": remaining, "discount": discount}
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type,source_id,status,payload,result,created_at,updated_at) "
            "VALUES (?,?,'completed',?,?,?,?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result


def drain_wallet_into_weekly_debt(telegram_id: int, username: str) -> dict | None:
    """Atomically transfer available wallet balance to one weekly receivable."""
    now = datetime.now(timezone.utc).isoformat()
    source_type = "auto_wallet_debt_drain"
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        wallet = conn.execute(
            "SELECT balance,updated_at FROM wallets WHERE telegram_id=?", (telegram_id,)
        ).fetchone()
        debt = conn.execute(
            "SELECT amount,updated_at FROM debts WHERE username=? AND telegram_id=?",
            (username, telegram_id),
        ).fetchone()
        if not wallet or not debt:
            return None
        balance, owed = int(wallet["balance"]), int(debt["amount"])
        paid = min(balance, owed)
        if paid <= 0:
            return None
        source_id = f"{username}:{wallet['updated_at']}:{debt['updated_at']}"
        payload = _operation_payload({
            "telegram_id": telegram_id, "username": username,
            "wallet_balance": balance, "debt": owed, "paid": paid,
        })
        existing = conn.execute(
            "SELECT status,payload,result FROM financial_operations WHERE source_type=? AND source_id=?",
            (source_type, source_id),
        ).fetchone()
        if existing:
            if existing["payload"] != payload:
                raise ValueError("wallet/debt state changed for a drain source")
            return json.loads(existing["result"])
        conn.execute(
            "UPDATE wallets SET balance=balance-?,updated_at=? WHERE telegram_id=? AND balance>=?",
            (paid, now, telegram_id, paid),
        )
        remaining = owed - paid
        conn.execute(
            "UPDATE debts SET amount=?,overdue_since=CASE WHEN ?=0 THEN NULL ELSE overdue_since END, "
            "updated_at=? WHERE username=?",
            (remaining, remaining, now, username),
        )
        _record_sale_conn(
            conn, telegram_id=telegram_id, username=username, gb=0, amount=paid,
            method=SETTLEMENT_METHOD, source_type=source_type,
            source_id=f"{source_id}:settlement", created_at=now,
            source_event_at=now, revenue_class="adjustment",
        )
        result = {"username": username, "paid": paid, "remaining": remaining}
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type,source_id,status,payload,result,created_at,updated_at) "
            "VALUES (?,?,'completed',?,?,?,?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result


def settle_black_friday_wallet_debt(
    *, telegram_id: int, username: str, paid: int, credit: int,
    source_id: str | int,
) -> dict:
    """Debit a BF wallet payment and apply debt discount atomically."""
    if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in (paid, credit)):
        raise ValueError("wallet debt payment and quote must be positive integer Toman values")
    if not username or source_id is None or not str(source_id).strip():
        raise ValueError("stable wallet settlement identity is required")
    source_type, source_id = "bf_wallet_settlement", str(source_id)
    now = datetime.now(timezone.utc).isoformat()
    payload = _operation_payload({"telegram_id": telegram_id, "username": username,
                                  "paid": paid, "credit": credit})
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status,payload,result FROM financial_operations WHERE source_type=? AND source_id=?",
            (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != payload:
                raise ValueError("Black Friday wallet debt offer changed")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError("incomplete Black Friday wallet settlement")
            result = json.loads(operation["result"])
            result["replayed"] = True
            return result
        wallet = conn.execute(
            "UPDATE wallets SET balance=balance-?,updated_at=? WHERE telegram_id=? AND balance>=?",
            (paid, now, telegram_id, paid),
        )
        if wallet.rowcount != 1:
            raise ValueError("wallet balance is insufficient")
        debt = conn.execute("SELECT amount FROM debts WHERE username=?", (username,)).fetchone()
        owed = int(debt["amount"]) if debt else 0
        cancelled = min(owed, credit)
        applied = paid if cancelled >= credit else min(paid, math.ceil(cancelled * paid / credit))
        excess = paid - applied
        discount = max(0, cancelled - applied)
        remaining = owed - cancelled
        if debt and cancelled:
            conn.execute(
                "UPDATE debts SET amount=?,overdue_since=CASE WHEN ?=0 THEN NULL ELSE overdue_since END, "
                "updated_at=? WHERE username=?",
                (remaining, remaining, now, username),
            )
        if excess:
            conn.execute(
                "UPDATE wallets SET balance=balance+?,updated_at=? WHERE telegram_id=?",
                (excess, now, telegram_id),
            )
        if applied:
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=0, amount=applied,
                method=SETTLEMENT_METHOD, source_type=source_type,
                source_id=f"{source_id}:settlement", created_at=now,
                source_event_at=now, revenue_class="adjustment",
            )
        if discount:
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=0, amount=-discount,
                method=BF_DISCOUNT_METHOD, source_type=source_type,
                source_id=f"{source_id}:discount", created_at=now,
                source_event_at=now, revenue_class="adjustment",
            )
            conn.execute(
                "INSERT INTO black_friday_purchases "
                "(telegram_id,username,kind,paid_gb,gift_gb,amount,list_amount,method,created_at) "
                "VALUES (?,?,'settlement',0,0,?,?, 'wallet',?)",
                (telegram_id, username, applied, cancelled, now),
            )
        result = {"cancelled": cancelled, "applied": applied, "excess": excess,
                  "remaining": remaining, "discount": discount,
                  "wallet_balance": int(conn.execute(
                      "SELECT balance FROM wallets WHERE telegram_id=?", (telegram_id,)
                  ).fetchone()["balance"]), "replayed": False}
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type,source_id,status,payload,result,created_at,updated_at) "
            "VALUES (?,?,'completed',?,?,?,?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result


def drain_wallet_into_black_friday_debt(
    *, telegram_id: int, username: str, original: int, needed: int,
) -> dict | None:
    """Drain a wallet into an event-priced debt with one local transaction."""
    if any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in (original, needed)):
        raise ValueError("Black Friday debt quote must be positive integer Toman values")
    now = datetime.now(timezone.utc).isoformat()
    source_type = "auto_bf_wallet_debt_drain"
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        wallet = conn.execute(
            "SELECT balance,updated_at FROM wallets WHERE telegram_id=?", (telegram_id,)
        ).fetchone()
        debt = conn.execute(
            "SELECT amount,updated_at FROM debts WHERE username=? AND telegram_id=?",
            (username, telegram_id),
        ).fetchone()
        if not wallet or not debt:
            return None
        balance, owed = int(wallet["balance"]), int(debt["amount"])
        paid = min(balance, needed)
        if paid <= 0 or owed <= 0:
            return None
        source_id = f"{username}:{wallet['updated_at']}:{debt['updated_at']}:{original}:{needed}"
        payload = _operation_payload({
            "telegram_id": telegram_id, "username": username,
            "wallet_balance": balance, "debt": owed,
            "original": original, "needed": needed, "paid": paid,
        })
        operation = conn.execute(
            "SELECT status,payload,result FROM financial_operations WHERE source_type=? AND source_id=?",
            (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != payload:
                raise ValueError("Black Friday wallet/debt drain source changed")
            return json.loads(operation["result"])
        credit = original if paid >= needed else min(original, math.ceil(paid * original / needed))
        cancelled = min(owed, credit)
        applied = paid if cancelled >= credit else min(paid, math.ceil(cancelled * paid / credit))
        excess = paid - applied
        discount = max(0, cancelled - applied)
        remaining = owed - cancelled
        conn.execute(
            "UPDATE wallets SET balance=balance-?,updated_at=? WHERE telegram_id=? AND balance>=?",
            (paid, now, telegram_id, paid),
        )
        if debt and cancelled:
            conn.execute(
                "UPDATE debts SET amount=?,overdue_since=CASE WHEN ?=0 THEN NULL ELSE overdue_since END, "
                "updated_at=? WHERE username=?",
                (remaining, remaining, now, username),
            )
        if excess:
            conn.execute(
                "UPDATE wallets SET balance=balance+?,updated_at=? WHERE telegram_id=?",
                (excess, now, telegram_id),
            )
        if applied:
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=0, amount=applied,
                method=SETTLEMENT_METHOD, source_type=source_type,
                source_id=f"{source_id}:settlement", created_at=now,
                source_event_at=now, revenue_class="adjustment",
            )
        if discount:
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=0, amount=-discount,
                method=BF_DISCOUNT_METHOD, source_type=source_type,
                source_id=f"{source_id}:discount", created_at=now,
                source_event_at=now, revenue_class="adjustment",
            )
            conn.execute(
                "INSERT INTO black_friday_purchases "
                "(telegram_id,username,kind,paid_gb,gift_gb,amount,list_amount,method,created_at) "
                "VALUES (?,?,'settlement',0,0,?,?, 'wallet',?)",
                (telegram_id, username, applied, cancelled, now),
            )
        result = {"username": username, "paid": applied, "remaining": remaining,
                  "cancelled": cancelled, "discount": discount, "excess": excess}
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type,source_id,status,payload,result,created_at,updated_at) "
            "VALUES (?,?,'completed',?,?,?,?)",
            (source_type, source_id, payload, json.dumps(result, sort_keys=True), now, now),
        )
        return result


def waive_weekly_debt(
    *, telegram_id: int | None, username: str, source_type: str, source_id: str | int
) -> int:
    """Write off a weekly debt and reverse its recognized revenue atomically."""
    source_id = str(source_id)
    if not source_type or not source_id.strip() or not username:
        raise ValueError("stable waiver identity and username are required")
    now = datetime.now(timezone.utc).isoformat()
    encoded = _operation_payload({"telegram_id": telegram_id, "username": username})
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        operation = conn.execute(
            "SELECT status, payload, result FROM financial_operations "
            "WHERE source_type = ? AND source_id = ?",
            (source_type, source_id),
        ).fetchone()
        if operation:
            if operation["payload"] != encoded:
                raise ValueError(f"conflicting waiver intent for {source_type}:{source_id}")
            if operation["status"] != "completed" or not operation["result"]:
                raise RuntimeError(f"incomplete waiver operation {source_type}:{source_id}")
            return int(json.loads(operation["result"]).get("waived", 0))
        existing = conn.execute(
            "SELECT 1 FROM sales_source_keys WHERE source_type = ? AND source_id = ?",
            (source_type, source_id),
        ).fetchone()
        if existing:
            raise ValueError(f"source key already belongs to a different waiver event")
        row = conn.execute("SELECT amount FROM debts WHERE username = ?", (username,)).fetchone()
        waived = int(row["amount"]) if row else 0
        if waived > 0:
            conn.execute(
                "UPDATE debts SET amount = 0, overdue_since = NULL, updated_at = ? WHERE username = ?",
                (now, username),
            )
            _record_sale_conn(
                conn, telegram_id=telegram_id, username=username, gb=0, amount=-waived,
                method=DEBT_WAIVER_METHOD, source_type=source_type, source_id=source_id,
                created_at=now,
            )
        conn.execute(
            "INSERT INTO financial_operations "
            "(source_type, source_id, status, payload, result, created_at, updated_at) "
            "VALUES (?, ?, 'completed', ?, ?, ?, ?)",
            (source_type, source_id, encoded, json.dumps({"waived": waived}), now, now),
        )
        return waived


def list_sales_since(stamp: str) -> list[Sale]:
    with _connect() as conn:
        # Historical rows may use SQLite's naive UTC form
        # (YYYY-MM-DD HH:MM:SS), while current rows and the caller's boundary
        # use ISO-8601 with a T/offset. Comparing those TEXT values lexically
        # can drop rows at the same boundary date. julianday normalizes both
        # forms and interprets offset-free SQLite datetimes as UTC. The empty
        # string is the established "all history" sentinel used by overview.
        if stamp:
            rows = conn.execute(
                "SELECT * FROM sales WHERE julianday(created_at) >= julianday(?) "
                "ORDER BY julianday(created_at), id",
                (stamp,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM sales ORDER BY julianday(created_at), id"
            ).fetchall()
        return [Sale(**dict(r)) for r in rows]


def list_weekly_sales_for(username: str, limit: int | None = 1000) -> list[Sale]:
    """One panel's delayed-credit purchases, newest first. A weekly debt is
    made of exactly these, so they tell what each toman of it was priced at."""
    with _connect() as conn:
        if limit is None:
            rows = conn.execute(
                "SELECT * FROM sales WHERE username = ? AND method = 'weekly' "
                "ORDER BY created_at DESC, id DESC", (username,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM sales WHERE username = ? AND method = 'weekly' "
                "ORDER BY created_at DESC, id DESC LIMIT ?",
                (username, limit),
            ).fetchall()
        return [Sale(**dict(r)) for r in rows]


def list_sales_for(username: str, limit: int = 20) -> list[Sale]:
    """One panel's traffic history, newest first. Debt payments add no traffic,
    so they stay out of it."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM sales WHERE username = ? AND method NOT IN (?, ?) "
            "ORDER BY created_at DESC LIMIT ?",
            (username, SETTLEMENT_METHOD, BF_DISCOUNT_METHOD, limit),
        ).fetchall()
        return [Sale(**dict(r)) for r in rows]


@dataclass
class BlackFridayPurchase:
    id: int
    telegram_id: int | None
    username: str | None
    kind: str  # 'topup' | 'settlement' | 'invoice'
    paid_gb: float
    gift_gb: float
    amount: int  # money actually paid
    list_amount: int  # what it would have cost at the admin's own price
    method: str  # 'card' | 'wallet'
    created_at: str


def insert_black_friday_purchase(
    *,
    telegram_id: int | None,
    username: str | None,
    kind: str,
    paid_gb: float,
    gift_gb: float,
    amount: int,
    list_amount: int,
    method: str,
) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO black_friday_purchases "
            "(telegram_id, username, kind, paid_gb, gift_gb, amount, list_amount, method, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (telegram_id, username, kind, paid_gb, gift_gb, amount, list_amount, method, now),
        )
        return cur.lastrowid


def list_black_friday_purchases(since: str | None = None) -> list[BlackFridayPurchase]:
    query = "SELECT * FROM black_friday_purchases"
    params: tuple = ()
    if since is not None:
        query += " WHERE created_at >= ?"
        params = (since,)
    query += " ORDER BY created_at, id"
    with _connect() as conn:
        return [BlackFridayPurchase(**dict(r)) for r in conn.execute(query, params).fetchall()]


def backfill_sales_from_requests() -> int:
    """Seed the ledger once from approved card receipts.

    Those are the only past sales written down anywhere. Wallet and weekly-credit
    purchases made before the ledger existed cannot be recovered — nothing
    recorded them — so the report only counts those from here on.
    """
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM bot_settings WHERE key = 'sales_backfilled'"
        ).fetchone():
            return 0
        # If a pre-existing ledger row has no durable source identity, it is
        # impossible to tell whether an approved receipt is already present
        # without guessing by amount/name/date. Leave the one-time marker
        # unset and require an auditable review rather than risking duplicate
        # historical revenue.
        if conn.execute(
            "SELECT 1 FROM sales WHERE source_type IS NULL OR source_id IS NULL LIMIT 1"
        ).fetchone():
            logging.getLogger(__name__).warning(
                "sales backfill skipped: ledger has source-less rows; "
                "review approved receipts before backfilling"
            )
            return 0
        rows = conn.execute(
            "SELECT id, admin_telegram_id, admin_username, requested_gb, toman_amount, "
            "COALESCE(reviewed_at, created_at) AS at FROM topup_requests "
            "WHERE status = 'approved' AND kind = 'topup'"
        ).fetchall()
        inserted = 0
        for row in rows:
            existing = conn.execute(
                "SELECT s.telegram_id, s.username, s.gb, s.amount, s.method "
                "FROM sales_source_keys k JOIN sales s ON s.id = k.sale_id "
                "WHERE k.source_type = 'topup_request' AND k.source_id = ?",
                (str(row["id"]),),
            ).fetchone()
            expected = (
                row["admin_telegram_id"], row["admin_username"], row["requested_gb"],
                row["toman_amount"], "card",
            )
            if existing:
                if tuple(existing) != expected:
                    raise ValueError(
                        f"conflicting sales payload for topup request {row['id']}"
                    )
                continue
            cur = conn.execute(
                "INSERT INTO sales (telegram_id, username, gb, amount, method, created_at, "
                "source_type, source_id) VALUES (?, ?, ?, ?, 'card', ?, 'topup_request', ?)",
                (row["admin_telegram_id"], row["admin_username"], row["requested_gb"],
                 row["toman_amount"], row["at"], str(row["id"])),
            )
            conn.execute(
                "INSERT INTO sales_source_keys (source_type, source_id, sale_id) "
                "VALUES ('topup_request', ?, ?)",
                (str(row["id"]), cur.lastrowid),
            )
            inserted += 1
        conn.execute("INSERT INTO bot_settings (key, value) VALUES ('sales_backfilled', '1')")
        return inserted


# ---------------------------------------------------------------------------
# Sub-admin suspensions (late payment)
# ---------------------------------------------------------------------------


def get_suspension(admin_username: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM admin_suspensions WHERE admin_username = ?", (admin_username,)
        ).fetchone()
        return dict(row) if row else None


def start_suspension(
    admin_username: str, telegram_id: int | None, panel_type: str, suspended_by: int | None
) -> None:
    """Record the suspension; a second call keeps the first one's date."""
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO admin_suspensions"
            " (admin_username, telegram_id, panel_type, suspended_at, suspended_by)"
            " VALUES (?, ?, ?, ?, ?)",
            (admin_username, telegram_id, panel_type, now, suspended_by),
        )


def record_suspended_user(admin_username: str, user_key: str, uuid: str | None = None) -> None:
    """Note a user about to be disabled, before the panel is asked to.

    Written first so that a crash between the two can only leave a user that is
    recorded but still active (unsuspend then just re-enables it), never one
    that is disabled with nothing to bring it back.
    """
    with _connect() as conn:
        conn.execute(
            "INSERT INTO admin_suspended_users (admin_username, user_key, uuid, disabled, restored)"
            " VALUES (?, ?, ?, 0, 0)"
            " ON CONFLICT(admin_username, user_key) DO UPDATE SET uuid = excluded.uuid, restored = 0",
            (admin_username, user_key, uuid),
        )


def mark_user_disabled(admin_username: str, user_key: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE admin_suspended_users SET disabled = 1"
            " WHERE admin_username = ? AND user_key = ?",
            (admin_username, user_key),
        )


def drop_suspended_user(admin_username: str, user_key: str) -> None:
    """Forget a user whose disable call failed: it was never turned off."""
    with _connect() as conn:
        conn.execute(
            "DELETE FROM admin_suspended_users WHERE admin_username = ? AND user_key = ?",
            (admin_username, user_key),
        )


def pending_suspended_users(admin_username: str) -> list[dict]:
    """Users recorded for this suspension that are not yet re-enabled."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT user_key, uuid FROM admin_suspended_users"
            " WHERE admin_username = ? AND restored = 0 ORDER BY user_key",
            (admin_username,),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_user_restored(admin_username: str, user_key: str) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE admin_suspended_users SET restored = 1"
            " WHERE admin_username = ? AND user_key = ?",
            (admin_username, user_key),
        )


def end_suspension(admin_username: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM admin_suspended_users WHERE admin_username = ?", (admin_username,))
        conn.execute("DELETE FROM admin_suspensions WHERE admin_username = ?", (admin_username,))


def list_suspensions() -> list[dict]:
    """Every suspended sub-admin with how many of their users are still off."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM admin_suspended_users u"
            "  WHERE u.admin_username = s.admin_username AND u.restored = 0) AS pending"
            " FROM admin_suspensions s ORDER BY s.suspended_at"
        ).fetchall()
        return [dict(r) for r in rows]
