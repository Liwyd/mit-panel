import { z } from 'zod'
import type { Branding } from '@/lib/brand'

const USERNAME_REGEX = /^[a-zA-Z0-9][a-zA-Z0-9_.\-]*$/
const USERNAME_RULE = 'Only letters, numbers, underscores, dots and hyphens. Must start with a letter or number.'

// Auth Types
export interface DecodedToken {
    sub: string
    role: 'admin' | 'superadmin'
    panel: string
    exp: number
}

// Login Form
export const loginSchema = z.object({
    username: z
        .string()
        .min(1, 'Username is required')
        .min(3, 'Username must be at least 3 characters')
        .max(50, 'Username must be less than 50 characters')
        .regex(USERNAME_REGEX, USERNAME_RULE),
    password: z
        .string()
        .min(1, 'Password is required')
        .min(4, 'Password must be at least 4 characters')
        .max(100, 'Password must be less than 100 characters'),
})

export type LoginFormData = z.infer<typeof loginSchema>

// Admin Form
export const adminSchema = z.object({
    username: z
        .string()
        .min(1, 'Username is required')
        .min(3, 'Username must be at least 3 characters')
        .max(50, 'Username must be less than 50 characters')
        .regex(USERNAME_REGEX, USERNAME_RULE),

    password: z.string()
    .optional()
    .refine(
        (val) => val === undefined || val === '' || val.length >= 4,
        { message: "Password must be at least 4 characters" }
    )
    .refine(
        (val) => val === undefined || val === '' || val.length <= 100,
        { message: "Password must be less than 100 characters" }
    ),

    panel: z
        .string()
        .min(1, 'Panel selection is required'),

    inbound_id: z
        .string()
        .regex(
            /^(\d+(,\d+)*)?$/,
            'Inbound IDs must be like: 1,2,3'
        )
        .optional()
        .nullable(),

    marzban_inbounds: z
        .string()
        .optional()
        .nullable(),

    marzban_all_inbounds: z
        .boolean()
        .default(false),

    marzban_password: z
        .string()
        .optional()
        .nullable(),

    flow: z
        .string()
        .optional()
        .nullable(),

    traffic: z
        .number()
        .min(0, 'Traffic cannot be negative')
        .default(0),

    initial_traffic: z
        .number()
        .min(0, 'Total quota cannot be negative')
        .optional(),

    update_return_traffic: z
        .boolean()
        .default(false),

    delete_return_traffic: z
        .boolean()
        .default(false),

    is_active: z
        .boolean()
        .default(true),

    expiry_date: z
        .union([z.string(), z.number()])
        .nullable()
        .optional(),

    telegram_id: z
        .union([z.number(), z.null()])
        .optional(),
})
    .superRefine((val, ctx) => {
        // If panel is 3x-ui, flow must be provided (not null/empty)
        if (val.panel === '3x-ui') {
            const f = val.flow
            if (f === null || f === undefined || String(f).trim() === '') {
                ctx.addIssue({ code: z.ZodIssueCode.custom, message: 'Flow is required for 3x-ui panels', path: ['flow'] })
            }
        }
    })

export type AdminFormData = z.infer<typeof adminSchema>

export interface AdminOutput {
    id: number
    username: string
    is_active: boolean
    panel: string
    inbound_id: string | null
    marzban_inbounds: string | null
    marzban_all_inbounds?: boolean
    marzban_password: string | null
    flow?: string | null
    traffic: number
    initial_traffic: number
    update_return_traffic: boolean | false
    delete_return_traffic: boolean | false
    expiry_date: string | null
    telegram_id?: number | null
    /** Why the bot locked this admin's login; null/absent when not locked. */
    suspended_reason?: string | null
    /** «ادمین ویژه»: billed for real usage instead of a prepaid balance. */
    metered?: boolean
}

// Panel Form
export const panelSchema = z.object({
    panel_type: z
        .string()
        .min(1, 'Panel type is required')
        .default('3x-ui'),

    name: z
        .string()
        .min(1, 'Panel name is required')
        .min(3, 'Panel name must be at least 3 characters')
        .max(100, 'Panel name must be less than 100 characters'),

    url: z
        .string()
        .min(1, 'Panel URL is required')
        .url('Must be a valid URL')
        .max(500, 'URL must be less than 500 characters'),

    sub_url: z
        .string()
        .url('Must be a valid URL if provided')
        .nullable()
        .optional(),

    username: z
        .string()
        .min(1, 'Username is required')
        .min(3, 'Username must be at least 3 characters')
        .max(50, 'Username must be less than 50 characters')
        .regex(USERNAME_REGEX, USERNAME_RULE),

    password: z
        .string()
        .min(1, 'Password is required')
        .min(4, 'Password must be at least 4 characters')
        .max(100, 'Password must be less than 100 characters'),

    token: z
        .string()
        .optional()
        .nullable(),

    is_active: z
        .boolean()
        .default(true),
})

    .superRefine((val, ctx) => {
        if (val.panel_type === '3x-ui' || val.panel_type === 'guard') {
            const token = val.token
            if (token === undefined || token === null || String(token).trim() === '') {
                ctx.addIssue({
                    code: z.ZodIssueCode.custom,
                    message: 'Token is required for 3x-ui or guard panels',
                    path: ['token'],
                })
            } else if (typeof token === 'string' && token.length > 500) {
                ctx.addIssue({
                    code: z.ZodIssueCode.custom,
                    message: 'Token must be less than 500 characters',
                    path: ['token'],
                })
            }
        }
    })

export type PanelFormData = z.infer<typeof panelSchema>

export interface PanelOutput {
    id: number
    panel_type: string
    name: string
    url: string
    is_active: boolean
}

export type ServerStatus = 'connected' | 'connecting' | 'disconnected'

export interface ServerOutput {
    id: number
    name: string
    status: ServerStatus
    last_seen_at: string | null
    cpu_percent: number | null
    cpu_cores: number | null
    ram_used: number | null
    ram_total: number | null
    swap_used: number | null
    swap_total: number | null
    disk_used: number | null
    disk_total: number | null
}

export interface ServerCreatedOutput {
    id: number
    name: string
    token: string
}

// User Form
export const userSchema = z.object({
    email: z
        .string()
        .min(1, 'Username/Email is required')
        .max(100, 'Maximum 100 characters')
        .regex(USERNAME_REGEX, USERNAME_RULE),

    totalGb: z
        .number()
        .min(0.1, 'Minimum traffic is 0.1 GB')
        .max(109951.16, 'Maximum traffic is ~107 TB'),

    expiryDatetime: z
        .union([z.string(), z.number()])
        .optional()
        .nullable(),
})

export type UserFormData = z.infer<typeof userSchema>

export interface ClientsOutput {
    id: number
    uuid: string
    username: string
    status: boolean
    is_online: boolean
    online_at?: string | null
    data_limit: number
    used_data: number
    expiry_date: string | null
    expiry_date_unix: number | null
    sub_id?: string
    flow?: string
    /** Marzban «on hold»: enabled, validity starts at the first connection. */
    on_hold?: boolean
    /** Length of that validity, in days (only for an on-hold user). */
    on_hold_days?: number | null
}

/** A user the sub-admin pinned to the top of their list. */
export interface PinnedUser {
    user_key: string
    pinned_at: string
}

// API Response Types
export interface ResponseModel<T = any> {
    success: boolean
    message: string
    data?: T
}

export interface LoginResponse {
    access_token: string
    token_type: string
    /** Only for a reseller's own login: their look, so the panel opens already branded. */
    branding?: unknown
}

export interface SystemInfo {
    total_memory: number
    used_memory: number
    cpu_percent: number
    cpu_cores?: number
    disk_total: number
    disk_used: number
    swap_total?: number
    swap_used?: number
}

export type MarzbanNodeStatus = 'connected' | 'connecting' | 'error' | 'disabled' | 'unknown'

export interface MarzbanNodeUsage {
    id: number | null
    name: string
    usage: number
    status: MarzbanNodeStatus
}

export interface MarzbanOverview {
    panel: string
    period: string
    version?: string | null
    users: {
        active: number
        total: number
        /** null when the online scan failed; the rest of the payload is still valid. */
        online: number | null
    }
    traffic: {
        incoming: number
        outgoing: number
        total: number
    }
    memory: {
        used: number
        total: number
    }
    cpu: {
        usage: number
        cores: number
    }
    nodes: {
        total: number
        items: MarzbanNodeUsage[]
    }
    admins?: {
        mit: number
        marzban_only: number
    } | null
}

export const MARZBAN_PERIODS = ['1h', '7h', '1d', '3d', '1w', '1m', '3m'] as const
export type MarzbanPeriod = typeof MARZBAN_PERIODS[number]

export interface NewsFeedItem {
    id: number
    message: string | null
    has_banner: boolean
}

/** «ادمین ویژه»: billed for real usage (backend/bot/metering.py). GB only. */
export interface MeteredUsage {
    since: string | null
    used_bytes: number
    unsettled_bytes: number
    prepaid_bytes: number
    read_at: string | null
}

export interface DashboardData {
    can_revoke_subscription?: boolean
    /** The admin's panel software ('marzban', '3x-ui', ...). */
    panel_type?: string
    /** The caller's pinned users, most recently pinned first. */
    pinned?: PinnedUser[]
    metered?: MeteredUsage
    /** Reseller («نماینده») tier: present for a reseller's members and the reseller. */
    branding?: Branding
    /** The signed-in sub-admin is an active reseller. */
    reseller?: boolean
    /** The signed-in sub-admin is under a reseller (a member or a nested reseller); absent otherwise. */
    under_reseller?: boolean
    remaining_traffic?: number
    initial_traffic?: number
    expiry_time?: string
    news?: NewsFeedItem[]
    sub_url?: string
    users?: ClientsOutput[]
    admins?: AdminOutput[]
    panels?: PanelOutput[]
    system?: SystemInfo
}

/** The node-ranking window the Analytics page offers. */
export type AnalyticsNodePeriod = '1d' | '7d' | '30d'

/** What GET /admin/analytics returns (backend/utils/analytics.py). */
export interface AdminAnalytics {
    generated_at: string
    utc_offset_minutes: number
    remaining: number
    initial: number
    usage: {
        today: number
        yesterday: number
        /** Last 24 local hours, oldest first; `label` is the local "HH:00". */
        hourly: { start: string; label: string; used: number }[]
        /** Last 7 local days, oldest first, today last. */
        daily: { start: string; date: string; used: number }[]
        /** When usage started being recorded, null before the first reading. */
        since: string | null
    }
    sales: {
        daily: { start: string; date: string; sold: number }[]
        window_days: number
        window_total: number
        per_day: number
        /** Sales of the last `tomorrow_window_hours`, as tomorrow's forecast. */
        tomorrow: number
        tomorrow_window_hours: number
        /** null when nothing was sold lately (the balance isn't running down). */
        days_left: number | null
        runs_out_at: string | null
        days_covered: number
    }
    nodes: {
        period: AnalyticsNodePeriod
        /** null when Marzban couldn't be read. */
        items: { id: number | null; name: string; used: number }[] | null
        total: number
    }
}

/** One Marzban panel's nodes and the custom names set for them. */
export interface NodeNamesPanel {
    panel_id: number
    panel_name: string
    /** false when the node list couldn't be read from Marzban. */
    reachable: boolean
    /** key is Marzban's node id, or "master"; name is '' when not renamed. */
    nodes: { key: string; marzban_name: string; name: string }[]
}

// ---------------------------------------------------------------------------
// Infrastructure monitoring («مانیتورینگ زیرساخت»): docs/monitoring.md §4.
// The monitoring endpoints answer with the bare payload (no success/message
// wrapper). A missing number is `null`/absent, never zero.
// ---------------------------------------------------------------------------

export type MonServerStatus = 'online' | 'stale' | 'offline' | 'connecting'
export type MonSeverity = 'info' | 'warning' | 'critical'
/** Ranges the history API accepts. «زنده» is a UI mode, not an API range. */
export type MonApiRange = '1h' | '6h' | '24h' | '7d' | '30d' | '90d'
export type MonRange = 'live' | MonApiRange

export interface MonFleetSummary {
    total: number
    online: number
    offline: number
    warning: number
    critical: number
    no_data: number
    alerts: number
    oom_24h: number
    unhealthy_services: number
    certs_expiring: number
    stale?: number
    connecting?: number
}

/** The newest sample of one server (null when it has never reported). */
export interface MonFleetLatest {
    ts?: string | null
    cpu: number | null
    cores: number | null
    mem_used_pct: number | null
    /** Bytes. */
    mem_avail: number | null
    /** Bytes. */
    swap_used: number | null
    disk_pct: number | null
    /** Bytes per second (the same convention as disk_read_bps); shown as bits/s. */
    net_rx_bps: number | null
    net_tx_bps: number | null
    psi_cpu10: number | null
    load1: number | null
    /** True when the server is not online: these numbers are not live. */
    stale?: boolean
    /** Optional extras: a table column is shown only when some server has a value. */
    swap_io_ps?: number | null
    tcp_retrans_pct?: number | null
}

export interface MonFleetAlert {
    kind: string
    severity: MonSeverity
    title: string
}

export interface MonFleetServer {
    id: number
    name: string
    role: string | null
    location: string | null
    status: MonServerStatus
    last_seen_at: string | null
    agent_version: string | null
    /** The worst active alert; null when there is none (the API's "ok"). */
    severity: MonSeverity | null
    latest: MonFleetLatest | null
    alerts: MonFleetAlert[]
    services_bad: number
    /** Days until the nearest certificate expires; null when none is known. */
    certs_min_days: number | null
    renewal?: import('@/lib/api').ServerRenewal
}

/** An incident that belongs to no monitored server (a Marzban node not mapped to one). */
export interface MonNodeAlert {
    kind: string
    severity: MonSeverity
    title: string
    key?: string | null
    text?: string | null
}

export interface MonFleet {
    generated_at: string
    summary: MonFleetSummary
    servers: MonFleetServer[]
    node_alerts?: MonNodeAlert[]
}

/** One row of mon_samples (every column nullable: NULL = unknown, not zero). */
export interface MonSample {
    ts: string | null
    cpu: number | null
    cpu_user: number | null
    cpu_sys: number | null
    cpu_iowait: number | null
    cpu_steal: number | null
    load1: number | null
    load5: number | null
    load15: number | null
    psi_cpu10: number | null
    psi_mem10: number | null
    psi_memfull10: number | null
    psi_io10: number | null
    mem_total: number | null
    mem_avail: number | null
    swap_total: number | null
    swap_used: number | null
    swapin_ps: number | null
    swapout_ps: number | null
    oom_kills: number | null
    disk_total: number | null
    disk_used: number | null
    disk_avail: number | null
    inode_pct: number | null
    disk_read_bps: number | null
    disk_write_bps: number | null
    net_rx_bps: number | null
    net_tx_bps: number | null
    tcp_retrans_pct: number | null
    tcp_estab: number | null
    tcp_timewait: number | null
    conntrack_pct: number | null
    net_errs: number | null
    net_drops: number | null
    procs_running: number | null
    procs_blocked: number | null
    /** From the server's state row, not the sample. */
    cpu_cores?: number | null
}

export interface MonStaticInfo {
    ts?: string | null
    hostname?: string | null
    kernel?: string | null
    os?: string | null
    arch?: string | null
    cpu_model?: string | null
    virt?: string | null
    tcp_cc?: string | null
    qdisc?: string | null
    ipv4?: boolean | null
    ipv6?: boolean | null
    ifaces_default?: string | null
}

export interface MonContainer {
    id: string
    name: string
    image?: string | null
    state: string
    status?: string | null
    restart_count?: number | null
    oom_killed?: boolean | null
    health?: 'healthy' | 'unhealthy' | 'starting' | 'none' | string | null
    started_at?: string | null
    cpu_pct?: number | null
    mem?: number | null
    log_bytes?: number | null
}

export interface MonDocker {
    ts?: string | null
    available: boolean
    containers?: MonContainer[]
    images?: number | null
    volumes?: number | null
}

export interface MonService {
    name: string
    load?: string | null
    active: string
    sub?: string | null
    restarts?: number | null
    since?: string | null
}

export interface MonCheckResult {
    id: string
    ok: boolean
    ms?: number | null
    error?: string | null
}

/** A top process. The agent never sends command lines, and none is typed here. */
export interface MonTopProcess {
    pid: number
    name: string
    cpu_pct: number | null
    rss: number | null
    uptime_s?: number | null
    container?: string | null
}

export interface MonMount {
    path: string
    fs?: string | null
    total: number | null
    used: number | null
    avail: number | null
    inodes_total?: number | null
    inodes_used?: number | null
}

export interface MonIface {
    name: string
    up?: boolean | null
    speed_mbps?: number | null
    mtu?: number | null
    qdisc?: string | null
    tcp_cc?: string | null
}

export interface MonCert {
    server_id?: number
    server_name?: string | null
    domain: string
    sans?: string[]
    source: 'acme.sh' | 'certbot' | 'file' | string
    path?: string | null
    not_before?: string | null
    not_after: string | null
    issuer?: string | null
    renewable: boolean
    auto_renew: boolean
    days_left?: number | null
    /** The superadmin stopped watching it: no alerts, left out of the fleet counts. */
    ignored?: boolean
    ignored_at?: string | null
    /** A username, or «auto: removed from acme.sh» after a remove-from-renewal. */
    ignored_by?: string | null
    ignored_reason?: string | null
}

/** The row `POST …/certs/ignore` answers with. */
export interface MonCertIgnore {
    server_id: number
    domain: string
    ignored_by: string | null
    ignored_at: string
    reason: string | null
}

export interface MonEvent {
    id: number
    server_id: number | null
    server_name?: string | null
    kind: string
    key?: string | null
    severity: MonSeverity
    title: string
    detail?: Record<string, unknown> | string | null
    started_at: string
    updated_at?: string | null
    resolved_at: string | null
    acked_at: string | null
    acked_by?: string | null
}

/** One evidence line of an insight: a label and the figure it rests on. */
export interface MonEvidence {
    label: string
    value: string
}

/** A finding of the analysis layer, with the numbers that back it (GET /servers/{id}/insights). */
export interface MonInsight {
    kind: string
    severity: 'info' | 'warning'
    title_fa: string
    detail_fa: string
    evidence: MonEvidence[]
    /** The window the evidence covers: "24h" or "7d". */
    window: string
}

export interface MonInsights {
    window: string
    from: string
    to: string
    /** Share (0-1) of the window that has data. */
    coverage: number
    /** Set when less than half of the window has data: the only insight is that. */
    insufficient?: boolean
    insights: MonInsight[]
}

export interface MonCheckConfig {
    id: string
    type: 'tcp' | 'http'
    target: string
    timeout_ms: number
}

/** What reaches Telegram for one rule: every message, only the critical ones, or nothing (the page still records it). */
export type MonNotifyLevel = 'all' | 'critical' | 'none'

/** Alert-rule values: {rule: {parameter: number | boolean}}; `notify` is the rule's MonNotifyLevel. */
export type MonRuleValues = Record<string, Record<string, number | boolean | string>>

export interface MonServerConfig {
    role: string
    location: string
    services: string[]
    checks: MonCheckConfig[]
    cert_paths: string[]
    /** Empty = every interface. */
    ifaces: string[]
    overrides: MonRuleValues
    /** "<panel id>:<node id>" or just "<node id>". */
    marzban_node_ids: string[]
    version: number
}

/** The body of PUT /servers/{id}/config: any subset of the editable fields. */
export type MonServerConfigInput = Partial<Omit<MonServerConfig, 'version'>>

/** GET /servers/{id} as the API sends it. */
export interface MonServerDetailWire {
    id: number
    name: string
    status: MonServerStatus
    severity?: string | null
    last_seen_at: string | null
    agent: {
        version: string | null
        boot_id: string | null
        capabilities: string[]
        interval_s: number | null
        clock_skew_s: number | null
    }
    latest: MonFleetLatest | null
    sample: MonSample | null
    static: MonStaticInfo | null
    docker: MonDocker | null
    services: { ts?: string | null; services: MonService[] } | null
    checks: { ts?: string | null; checks: MonCheckResult[] } | null
    top: { ts?: string | null; processes: MonTopProcess[] } | null
    certs: MonCert[]
    config: MonServerConfig
    events: MonEvent[]
    renewal?: import('@/lib/api').ServerRenewal
}

/** The server page's model: the wire shape flattened for the tabs. */
export interface MonServerDetail {
    id: number
    name: string
    role: string | null
    location: string | null
    status: MonServerStatus
    last_seen_at: string | null
    agent_version: string | null
    capabilities: string[]
    boot_id: string | null
    interval_s: number | null
    /** Agent clock minus panel clock, seconds. */
    clock_skew_s: number | null
    /** The newest full sample, plus the core count from the state row. */
    latest: MonSample | null
    static: MonStaticInfo | null
    docker: MonDocker | null
    services: MonService[]
    checks: MonCheckResult[]
    top: { processes: MonTopProcess[]; ts?: string | null } | null
    certs: MonCert[]
    config: MonServerConfig
    /** Active (unresolved) events. */
    events: MonEvent[]
    renewal?: import('@/lib/api').ServerRenewal
}

/** [timestamp, avg, min, max]; the timestamp is an ISO string (or epoch seconds). */
export type MonHistoryPoint = [number | string, number | null, number | null, number | null]

export interface MonHistorySeries {
    server_id: number
    metric: string
    kind?: 'avg' | 'sum'
    points: MonHistoryPoint[]
}

export interface MonHistory {
    range?: string
    /** Seconds per point (after any coarsening to stay within 2000 points). */
    res: number
    source?: 'raw' | 'rollup'
    from: number | string
    to: number | string
    series: MonHistorySeries[]
}

export interface MonTrafficDay {
    /** UTC day, yyyy-mm-dd. */
    day: string
    rx: number
    tx: number
}

export interface MonTraffic {
    range?: string
    from?: string
    to?: string
    tz?: string
    servers: { server_id: number; days: MonTrafficDay[]; rx_total?: number; tx_total?: number }[]
}

export interface MonProcessAgg {
    name: string
    container?: string | null
    avg_cpu: number | null
    max_cpu: number | null
    max_rss: number | null
    avg_rss?: number | null
    samples?: number | null
}

export interface MonProcesses {
    range?: string
    processes: MonProcessAgg[]
}

export interface MonEventFilters {
    server_id?: number | null
    severity?: MonSeverity | null
    kind?: string | null
    status?: 'active' | 'resolved' | 'all'
    from?: string | null
    to?: string | null
    limit?: number
}

export interface MonSettings {
    interval_s: number
    top_interval_s: number
    docker_interval_s: number
    notify: {
        enabled: boolean
        severities: MonSeverity[]
        cooldown_min: number
        recovery: boolean
    }
    retention: {
        raw_hours: number
        m1_days: number
        m5_days: number
        h1_days: number
        procs_days: number
        events_days: number
        commands_days: number
    }
    /** {alert kind: {parameter: default}}; a parameter is a number or `enabled`. */
    rules: MonRuleValues
}

/** PUT /settings takes any subset of the settings. */
export interface MonSettingsInput {
    interval_s?: number
    top_interval_s?: number
    docker_interval_s?: number
    notify?: Partial<MonSettings['notify']>
    retention?: Partial<MonSettings['retention']>
    rules?: MonRuleValues
}

export interface MonSilence {
    id: number
    server_id: number | null
    kind: string | null
    starts_at: string
    ends_at: string
    reason: string | null
    created_by?: string | null
}

export interface MonSilenceInput {
    server_id: number | null
    kind: string | null
    minutes: number
    reason: string
}

export type MonCommandStatus = 'pending' | 'delivered' | 'ok' | 'failed' | 'rejected' | 'expired'

export interface MonCommand {
    id: number
    server_id: number
    type: 'reboot' | 'cert_renew' | 'cert_remove' | string
    args?: Record<string, unknown> | null
    requested_by?: string | null
    requested_at: string
    delivered_at?: string | null
    finished_at?: string | null
    status: MonCommandStatus
    exit_code?: number | null
    output?: string | null
    error?: string | null
}

export interface MonStorage {
    tables?: { table: string; rows: number; bytes: number | null }[]
    db_bytes?: number | null
    wal_bytes?: number | null
    retention?: Record<string, number>
}


// ---------------------------------------------------------------------------
// Reseller («نماینده») tier (backend/api/reseller, backend/api/superadmin/resellers)
// ---------------------------------------------------------------------------

/** One of a reseller's sub-admins, as GET /reseller/members lists them. */
export interface ResellerMember {
    admin_id: number
    username: string
    panel: string
    is_active: boolean
    /** Volume left, in bytes. */
    traffic: number
    /** Volume ever granted, in bytes. */
    initial_traffic: number
    /** What was spent of it (initial minus left), in bytes. */
    used_traffic: number
    telegram_id: number | null
    expiry_date: string | null
    suspended_reason: string | null
    attached_at: string
    reseller_id: number
    locked: boolean
    /** 'reseller' for a lock the reseller set; anything else is a billing lock. */
    lock_reason: string | null
    last_activity: string | null
    /** Users MIT Panel has accounted to the member. */
    users_count: number
    // The multi-level fields; absent from an older server's answer.
    parent_id?: number
    parent_username?: string
    /** 1 = the caller's own direct member. */
    depth?: number
    direct?: boolean
    is_reseller?: boolean
    /** A reseller above the caller locked or disabled it; only they can undo that. */
    held_by_upper?: boolean
}

/** How handed-out volume is paid for (see GET /reseller/me). */
export type ResellerBilling = 'metered' | 'prepaid' | 'billed_later'

export interface ResellerSettings {
    brand_name: string
    theme: string
    /** Whether this reseller's members use its branded address and appearance. */
    branding_enabled: boolean
    /** Whether members get the main panel's occasions (themes and discounts). */
    inherit_occasions: boolean
    /** The main panel's occasion right now, whether or not this reseller follows it. */
    main_occasion?: { active: boolean; ends_at: string | null }
    card_number: string | null
    card_holder: string | null
    min_gb: number | null
    max_gb: number | null
    price_per_gb: number | null
}

export interface ResellerStats {
    members: number
    active_members: number
    locked_members: number
    disabled_members: number
    members_remaining_bytes: number
    /** Granted volume the next weekly invoice will bill. */
    uninvoiced_grant_bytes: number
}

export interface ResellerMe {
    reseller: {
        admin_id: number
        username: string
        telegram_id: number | null
        slug: string
        status: string
        granted_at: string
    }
    settings: ResellerSettings
    branding: Branding
    branding_enabled?: boolean
    bot: { enabled: boolean; username: string | null }
    /** Panels the reseller may create sub-admins on. */
    panels: string[]
    stats: ResellerStats
    login_links: string[]
    main_login_links?: string[]
    // The multi-level fields; absent from an older server's answer.
    level?: number
    can_appoint?: boolean
    /** Level 1 only: own bot, its payment settings, codes and invoices. */
    has_bot_features?: boolean
    under_reseller?: boolean
    parent_brand?: string | null
    billing?: ResellerBilling
    /** Volume the reseller can still hand out; null unless prepaid. */
    balance_bytes?: number | null
}

export interface ResellerCode {
    code: string
    percent: number
    enabled: boolean
    uses: number
    created_at: string
}

export interface ResellerInvoice {
    id: number
    amount: number
    description: string | null
    due_at: string | null
    status: 'pending' | 'paid' | 'cancelled' | string
    created_at: string
    paid_at: string | null
    week_stamp: string | null
    admin_username: string | null
    usage_gb: number
    traffic_gb: number
}

/** A member's mit-seller bot request waiting for the reseller (GET /reseller/bot-requests). */
export interface ResellerBotRequest {
    id: number
    telegram_id: number
    telegram_username: string | null
    /** Full name when the bot knows it, else the @username or the id. */
    name: string
    /** The reseller's panels this Telegram account owns. */
    members: string[]
    created_at: string | null
}

export interface ResellerMemberInput {
    username: string
    password: string
    panel: string
    gb: number
    telegram_id?: number | null
}

/** What GET /superadmin/resellers lists per reseller (the bot token is never in it). */
export interface ResellerSummary {
    admin_id: number
    username: string
    status: string
    slug: string | null
    brand_name: string | null
    theme: string | null
    member_count?: number
    own_panel: string | null
    bot_username: string | null
    has_token: boolean
    panels: string[]
    members: ResellerMember[]
    stats: ResellerStats
    login_links: string[]
    // The multi-level fields; absent from an older server's answer.
    level?: number
    parent_id?: number | null
    parent_username?: string | null
    subtree_admins?: number
    subtree_granted_gb?: number
}

export interface ResellerAttachPreview {
    username: string
    initial_bytes: number
    traffic_bytes: number
    weekly_mode: string | null
    debt_toman: number
    pending_invoices_toman: number
    blockers: string[]
    can_attach: boolean
    billing: string
    shared_telegram: boolean
}
