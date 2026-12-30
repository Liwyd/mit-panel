import { getApiClient } from './api-client'
import { API_PREFIX } from './base'
import { v4 as uuidv4 } from 'uuid'
import {
    LoginResponse,
    DashboardData,
    AdminOutput,
    PanelOutput,
    ClientsOutput,
    ResponseModel,
    AdminFormData,
    PanelFormData,
    MarzbanOverview,
    ServerOutput,
    ServerCreatedOutput,
    AdminAnalytics,
    AnalyticsNodePeriod,
    NodeNamesPanel,
    ResellerBotRequest,
    ResellerCode,
    ResellerInvoice,
    ResellerMe,
    ResellerMember,
    ResellerMemberInput,
    ResellerSettings,
    ResellerSummary,
    ResellerAttachPreview,
} from '@/types'
import type { Branding } from '@/lib/brand'
import type {
    MonApiRange,
    MonCert,
    MonCertIgnore,
    MonCommand,
    MonEvent,
    MonEventFilters,
    MonFleet,
    MonHistory,
    MonInsights,
    MonProcesses,
    MonServerConfig,
    MonServerConfigInput,
    MonServerDetail,
    MonServerDetailWire,
    MonSettings,
    MonSettingsInput,
    MonSilence,
    MonSilenceInput,
    MonStorage,
    MonTraffic,
} from '@/types'


const api = getApiClient()

// Auth API
export const authAPI = {
    login: async (username: string, password: string): Promise<LoginResponse> => {
        const data = new URLSearchParams()
        data.append('username', username)
        data.append('password', password)

        const response = await api.post<ResponseModel<LoginResponse>>(`/login`, data, {
            headers: {
                'Content-Type': 'application/x-www-form-urlencoded',
            },
        })

        if (!response.data.success) {
            throw new Error(response.data.message || 'Login failed')
        }

        return response.data.data!
    },
}

// Dashboard API
export const dashboardAPI = {
    getDashboardData: async (): Promise<DashboardData> => {
        const response = await api.get<ResponseModel<DashboardData>>(`/dashboard/`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch dashboard data')
        }

        return response.data.data || {}
    },

    getAdmins: async (): Promise<AdminOutput[]> => {
        const response = await api.get<ResponseModel<AdminOutput[]>>(`/superadmin/admins`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch admins')
        }

        return response.data.data || []
    },

    getPanels: async (): Promise<PanelOutput[]> => {
        const response = await api.get<ResponseModel<PanelOutput[]>>(`/superadmin/panels`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch panels')
        }

        return response.data.data || []
    },

    getSystemInfo: async (): Promise<any> => {
        const response = await api.get<ResponseModel<any>>(`/superadmin/system`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch system info')
        }

        return response.data.data || {}
    },

    // Returns null rather than throwing when no Marzban panel is configured or
    // the panel is unreachable, so the dashboard just hides the section.
    getMarzbanOverview: async (
        period: string = '1d',
        force: boolean = false,
        includeAdmins: boolean = false
    ): Promise<MarzbanOverview | null> => {
        const response = await api.get<ResponseModel<MarzbanOverview | null>>(
            `/superadmin/marzban/overview`,
            { params: { period, ...(force ? { refresh: true } : {}), ...(includeAdmins ? { include_admins: true } : {}) } }
        )

        return response.data.data ?? null
    },
}

// Admin API
export const adminAPI = {
    getAdmins: async (): Promise<AdminOutput[]> => {
        const response = await api.get<ResponseModel<AdminOutput[]>>(`/superadmin/admins`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch admins')
        }

        return response.data.data || []
    },

    createAdmin: async (data: AdminFormData): Promise<AdminOutput> => {
        const response = await api.post<ResponseModel<AdminOutput>>(`/superadmin/admin`, data)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to create admin')
        }

        return response.data.data!
    },

    updateAdmin: async (adminId: number, data: AdminFormData): Promise<AdminOutput> => {
        const response = await api.put<ResponseModel<AdminOutput>>(
            `/superadmin/admin/${adminId}`,
            data
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to update admin')
        }

        return response.data.data!
    },

    deleteAdmin: async (adminId: number): Promise<void> => {
        const response = await api.delete<ResponseModel<void>>(
            `/superadmin/admin/${adminId}`
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to delete admin')
        }
    },

    toggleAdminStatus: async (adminId: number): Promise<AdminOutput> => {
        const response = await api.patch<ResponseModel<AdminOutput>>(
            `/superadmin/admin/${adminId}/status`
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to toggle admin status')
        }

        return response.data.data!
    },

    getPanelInbounds: async (panelName: string): Promise<Record<string, string[]>> => {
        const response = await api.get<ResponseModel<Record<string, string[]>>>(
            `/superadmin/panel/${panelName}/inbounds`
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch panel inbounds')
        }

        return response.data.data || {}
    },
}

// Panel API
export const panelAPI = {
    getPanels: async (): Promise<PanelOutput[]> => {
        const response = await api.get<ResponseModel<PanelOutput[]>>(`/superadmin/panels`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch panels')
        }

        return response.data.data || []
    },

    createPanel: async (data: PanelFormData): Promise<PanelOutput> => {
        const response = await api.post<ResponseModel<PanelOutput>>(`/superadmin/panel`, data)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to create panel')
        }

        return response.data.data!
    },

    updatePanel: async (panelId: number, data: PanelFormData): Promise<PanelOutput> => {
        const response = await api.put<ResponseModel<PanelOutput>>(
            `/superadmin/panel/${panelId}`,
            data
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to update panel')
        }

        return response.data.data!
    },

    deletePanel: async (panelId: number): Promise<void> => {
        const response = await api.delete<ResponseModel<void>>(
            `/superadmin/panel/${panelId}`
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to delete panel')
        }
    },

    togglePanelStatus: async (panelId: number): Promise<PanelOutput> => {
        const response = await api.patch<ResponseModel<PanelOutput>>(
            `/superadmin/panel/${panelId}/status`
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to toggle panel status')
        }

        return response.data.data!
    },
}

// SuperAdmin API
export const superadminAPI = {
    downloadBackup: async (): Promise<Blob> => {
        const response = await api.get(`/superadmin/backup`, {
            responseType: 'blob',
            params: { format: 'zip' },
        })
        return response.data
    },

    getLogs: async (): Promise<string[]> => {
        const response = await api.get<ResponseModel<string[]>>(`/superadmin/logs`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch logs')
        }

        return response.data.data || []
    },

    getNews: async (): Promise<Array<{ id: number; message: string | null; created_at: string; has_banner: boolean }>> => {
        const response = await api.get<ResponseModel<Array<{ id: number; message: string | null; created_at: string; has_banner: boolean }>>>(`/superadmin/news`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch news')
        }

        return response.data.data || []
    },

    addNews: async (message: string, image?: File | null): Promise<void> => {
        const formData = new FormData()
        if (message) formData.append('message', message)
        if (image) formData.append('image', image)

        const response = await api.post<ResponseModel<void>>(`/superadmin/news`, formData, {
            headers: { 'Content-Type': 'multipart/form-data' },
        })

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to add news')
        }
    },

    deleteNews: async (newsId: number): Promise<void> => {
        const response = await api.delete<ResponseModel<void>>(`/superadmin/news/${newsId}`)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to delete news')
        }
    },
}

// Helper function to generate random sub_id (16 random characters)
function generateSubId(): string {
    const chars = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
    const bytes = crypto.getRandomValues(new Uint8Array(16))
    let result = ''
    for (const b of bytes) {
        result += chars[b % chars.length]
    }
    return result
}

// Resolve an expiry value into the epoch-ms timestamp the backend expects.
// A number is an exact timestamp and is passed through untouched, so operations
// that only mean to change something else (enable/disable, traffic, ...) never
// shift the expiry. A "YYYY-MM-DD" string is anchored to local midnight.
function toExpiryTimestamp(expiryDatetime: string | number | null | undefined): number {
    if (expiryDatetime === null || expiryDatetime === undefined || expiryDatetime === '') {
        return 0
    }
    if (typeof expiryDatetime === 'number') {
        return Number.isFinite(expiryDatetime) ? Math.floor(expiryDatetime) : 0
    }
    return new Date(expiryDatetime + 'T00:00:00').getTime()
}

// User API
export const userAPI = {
    revokeSubscription: async (username: string): Promise<string> => {
        const response = await api.post<ResponseModel<{ subscription_url: string }>>(`/admin/user/${encodeURIComponent(username)}/revoke-subscription`)
        if (!response.data.success || !response.data.data) throw new Error('Could not confirm revocation; refresh before retrying')
        return response.data.data.subscription_url
    },
    // `onHoldDays` (Marzban only) starts the validity at the user's first
    // connection instead of now, for that many days.
    createUser: async (
        email: string,
        totalGb: number,
        expiryDatetime?: string | number | null,
        onHoldDays?: number | null
    ): Promise<ClientsOutput> => {
        const submitData = {
            email,
            id: uuidv4(),
            enable: true,
            expiry_time: toExpiryTimestamp(expiryDatetime),
            total: Math.round(totalGb * 1024 * 1024 * 1024),
            sub_id: generateSubId(),
            flow: '',
            ...(onHoldDays && onHoldDays > 0 ? { on_hold: true, on_hold_days: onHoldDays } : {}),
        }

        const response = await api.post<ResponseModel<ClientsOutput>>(`/admin/user`, submitData)

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to create user')
        }

        return response.data.data!
    },

    updateUser: async (
        userUuid: string,
        email: string,
        totalGb: number,
        expiryDatetime: string | number | null | undefined,
        subId: string,
        enable: boolean = true,
        flow: string = '',
        userId?: string,
        onHoldDays?: number | null
    ): Promise<ClientsOutput> => {
        // Sanitize sub_id to remove leading and trailing slashes to prevent double slashes in subscription URL
        const sanitizedSubId = subId?.replace(/^\/+|\/+$/g, '') || '';

        const submitData = {
            email,
            enable,
            expiry_time: toExpiryTimestamp(expiryDatetime),
            total: Math.round(totalGb * 1024 * 1024 * 1024),
            sub_id: sanitizedSubId,
            flow,
            // A new validity length for a user still waiting for its first connection.
            ...(onHoldDays && onHoldDays > 0 ? { on_hold_days: onHoldDays } : {}),
        }

        const identifier = (userUuid && userUuid !== '0') ? userUuid : (userId || '0')

        const response = await api.put<ResponseModel<ClientsOutput>>(
            `/admin/user/${identifier}`,
            submitData
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to update user')
        }

        return response.data.data!
    },

    deleteUser: async (userUuid: string, username?: string, userId?: string): Promise<void> => {
        // Use userUuid if available (could be uuid or username), otherwise use username, then userId
        const identifier = (userUuid && userUuid !== '0')
            ? userUuid
            : (username || userId || '0')

        const response = await api.delete<ResponseModel<void>>(
            `/admin/user/${identifier}`
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to delete user')
        }
    },

    toggleUserStatus: async (userUuid: string): Promise<ClientsOutput> => {
        const response = await api.patch<ResponseModel<ClientsOutput>>(
            `/admin/user/${userUuid}/status`
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to toggle user status')
        }

        return response.data.data!
    },

    resetUserUsage: async (email: string): Promise<void> => {
        const response = await api.put<ResponseModel<void>>(
            `/admin/user/${email}/reset`
        )

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to reset user usage')
        }
    },
}

// Pinned users: the sub-admin's own shortcut to the top of the list.
export const pinAPI = {
    pin: async (userKey: string): Promise<void> => {
        const response = await api.post<ResponseModel<void>>(`/admin/pin`, { user_key: userKey })

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to pin user')
        }
    },

    unpin: async (userKey: string): Promise<void> => {
        const response = await api.delete<ResponseModel<void>>(`/admin/pin`, {
            params: { user_key: userKey },
        })

        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to unpin user')
        }
    },
}

// Settings API
export interface BackupStatus {
    last_attempt_at?: number
    last_created_at?: number
    last_sent_at?: number
    size_bytes?: number
    oversized?: boolean
    last_size_milestone_alerted?: number | null
    message?: string
    success?: boolean
}

export interface PanelSettings {
    christmas_enabled: boolean
    login_title: string
    telegram_bot_token: string
    telegram_chat_id: string
    backup_enabled: boolean
    backup_interval_hours: number
    agent_base_url: string
    has_logo: boolean
    bot_enabled: boolean
    bot_token: string
    bot_superadmin_ids: string
    bot_media_dir: string
    bot_min_gb: number
    bot_max_gb: number
    mitseller_server: string
    mitseller_provision_token: string
    mitseller_server_cert: string
    black_friday_enabled: boolean
    black_friday_ends_at: string
    cost_per_gb: number
    traffic_multiplier: number
    fixed_monthly_cost: number
    monthly_revenue_target: number
}

export interface BlackFridayState {
    active: boolean
    ends_at: string | null
}

export interface BrandingInfo {
    christmas_enabled?: boolean
    login_title: string
    has_logo: boolean
    black_friday?: BlackFridayState
    /** Only in the answer for a reseller's login link (`?b=<slug>`). */
    brand_name?: string
    logo_url?: string | null
    theme?: string
}

export function getLogoUrl(bust = false): string {
    const base = `/${API_PREFIX}/dashboard/logo`
    return bust ? `${base}?t=${Date.now()}` : base
}

export const settingsAPI = {
    backupStatus: async (): Promise<BackupStatus> => {
        const response = await api.get<ResponseModel<BackupStatus>>('/superadmin/settings/telegram/status')
        return response.data.data ?? {}
    },

    // `slug` is a reseller's login link; an unknown one answers with the
    // ordinary payload, so the caller tells the two apart by `brand_name`.
    getBranding: async (slug?: string): Promise<BrandingInfo> => {
        const response = await api.get<ResponseModel<BrandingInfo>>(`/dashboard/branding`, {
            params: slug ? { b: slug } : undefined,
        })
        return response.data.data || { login_title: 'MIT Panel', has_logo: false }
    },

    getSettings: async (): Promise<PanelSettings> => {
        const response = await api.get<ResponseModel<PanelSettings>>(`/superadmin/settings`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch settings')
        }
        return response.data.data!
    },

    updateSettings: async (data: Partial<PanelSettings>): Promise<PanelSettings> => {
        const response = await api.put<ResponseModel<PanelSettings>>(`/superadmin/settings`, data)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to update settings')
        }
        return response.data.data!
    },

    uploadLogo: async (file: File): Promise<void> => {
        const formData = new FormData()
        formData.append('file', file)
        const response = await api.post<ResponseModel<void>>(`/superadmin/settings/logo`, formData, {
            headers: { 'Content-Type': 'multipart/form-data' },
        })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to upload logo')
        }
    },

    testTelegram: async (): Promise<string> => {
        const response = await api.post<ResponseModel<void>>(`/superadmin/settings/telegram/test`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to send test backup')
        }
        return response.data.message || 'Test backup sent'
    },

    getBotSettings: async (): Promise<PanelSettings> => {
        const response = await api.get<ResponseModel<PanelSettings>>(`/superadmin/settings/bot`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch bot settings')
        }
        return response.data.data!
    },

    updateBotSettings: async (data: Partial<PanelSettings>): Promise<PanelSettings> => {
        const response = await api.put<ResponseModel<PanelSettings>>(`/superadmin/settings/bot`, data)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to update bot settings')
        }
        return response.data.data!
    },

    getVersion: async (): Promise<{ version: string }> => {
        const response = await api.get<ResponseModel<{ version: string }>>(`/dashboard/version`)
        return response.data.data || { version: 'unknown' }
    },

    getNodeNames: async (): Promise<NodeNamesPanel[]> => {
        const response = await api.get<ResponseModel<NodeNamesPanel[]>>(`/superadmin/node-names`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch node names')
        }
        return response.data.data || []
    },

    saveNodeNames: async (panelId: number, names: Record<string, string>): Promise<void> => {
        const response = await api.put<ResponseModel<Record<string, string>>>(`/superadmin/node-names/${panelId}`, { names })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to save node names')
        }
    },
}

// Analytics API (admin only; the endpoint enforces the role itself)
export const analyticsAPI = {
    get: async (period: AnalyticsNodePeriod = '1d'): Promise<AdminAnalytics> => {
        const response = await api.get<ResponseModel<AdminAnalytics>>(`/admin/analytics`, { params: { period } })

        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to fetch analytics')
        }

        return response.data.data
    },
}

// Server API
export const serverAPI = {
    renewal: async (id: number): Promise<ServerRenewal> => {
        return monGet<ServerRenewal>(`/superadmin/monitoring/servers/${id}/renewal`, 'دریافت تمدید')
    },
    updateRenewal: async (id: number, data: Pick<ServerRenewal, 'amount' | 'currency' | 'day'>): Promise<ServerRenewal> => {
        return monWrite<ServerRenewal>('put', `/superadmin/monitoring/servers/${id}/renewal`, 'ذخیره تمدید', data)
    },
    renewals: async (): Promise<UpcomingRenewal[]> => {
        const result = await monGet<{ items: UpcomingRenewal[] }>('/superadmin/monitoring/renewals', 'دریافت تمدیدها')
        return result.items
    },
    getServers: async (): Promise<ServerOutput[]> => {
        const response = await api.get<ResponseModel<ServerOutput[]>>(`/superadmin/servers`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to fetch servers')
        }
        return response.data.data || []
    },

    createServer: async (name: string): Promise<ServerCreatedOutput> => {
        const response = await api.post<ResponseModel<ServerCreatedOutput>>(`/superadmin/servers`, { name })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to create server')
        }
        return response.data.data!
    },

    renameServer: async (serverId: number, name: string): Promise<void> => {
        const response = await api.put<ResponseModel<void>>(`/superadmin/servers/${serverId}`, { name })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to rename server')
        }
    },

    deleteServer: async (serverId: number): Promise<void> => {
        const response = await api.delete<ResponseModel<void>>(`/superadmin/servers/${serverId}`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to delete server')
        }
    },

    rebootServer: async (serverId: number): Promise<void> => {
        const response = await api.post<ResponseModel<void>>(`/superadmin/servers/${serverId}/reboot`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to reboot server')
        }
    },

    reorderServers: async (orderedIds: number[]): Promise<void> => {
        const response = await api.put<ResponseModel<void>>(`/superadmin/servers/reorder`, { ordered_ids: orderedIds })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to reorder servers')
        }
    },
}

// ---------------------------------------------------------------------------
// Infrastructure monitoring (docs/monitoring.md §4), all superadmin-only.
// ---------------------------------------------------------------------------

/**
 * Identical GETs that are in flight at the same moment share one request: the
 * page, a card's sparkline and a tab can all ask for the same series at once.
 * A write clears the map so a read made after it never joins an older one.
 */
const inflightGets = new Map<string, Promise<unknown>>()

function queryKey(params: Record<string, unknown>): string {
    return Object.keys(params)
        .sort()
        .map((k) => `${k}=${String(params[k])}`)
        .join('&')
}

/** Drops empty values and joins lists with commas, as the endpoints expect. */
function cleanParams(params: Record<string, unknown>): Record<string, unknown> {
    const out: Record<string, unknown> = {}
    for (const [key, value] of Object.entries(params)) {
        if (value === undefined || value === null || value === '') continue
        out[key] = Array.isArray(value) ? value.join(',') : value
    }
    return out
}

/**
 * The monitoring endpoints answer with the bare payload; a `{success, message,
 * data}` envelope (the rest of the panel's API) is unwrapped too.
 */
function unwrap<T>(body: unknown, what: string): T {
    if (body && typeof body === 'object' && 'success' in body && 'message' in body) {
        const envelope = body as ResponseModel<T>
        if (!envelope.success) throw new Error(envelope.message || `Failed to ${what}`)
        return envelope.data as T
    }
    return body as T
}

function monGet<T>(url: string, what: string, params: Record<string, unknown> = {}): Promise<T> {
    const clean = cleanParams(params)
    const key = `${url}?${queryKey(clean)}`
    const shared = inflightGets.get(key)
    if (shared) return shared as Promise<T>
    const request = api
        .get<unknown>(url, { params: clean })
        .then((response) => unwrap<T>(response.data, what))
        .finally(() => {
            inflightGets.delete(key)
        })
    inflightGets.set(key, request)
    return request
}

async function monWrite<T>(
    method: 'post' | 'put' | 'delete',
    url: string,
    what: string,
    body?: unknown
): Promise<T> {
    inflightGets.clear()
    const response = await api.request<unknown>({ method, url, data: body })
    return unwrap<T>(response.data, what)
}

/** Lists arrive bare or wrapped in an object; both read the same. */
function listOf<T>(data: unknown, ...keys: string[]): T[] {
    if (Array.isArray(data)) return data as T[]
    if (data && typeof data === 'object') {
        for (const key of keys) {
            const value = (data as Record<string, unknown>)[key]
            if (Array.isArray(value)) return value as T[]
        }
    }
    return []
}

/** The API's "ok" severity means no alert: the page reads it as null. */
function normalizeFleet(raw: MonFleet): MonFleet {
    return {
        ...raw,
        servers: (raw.servers ?? []).map((server) => ({
            ...server,
            role: server.role || null,
            location: server.location || null,
            severity: (server.severity as string | null) === 'ok' ? null : server.severity ?? null,
            alerts: server.alerts ?? [],
        })),
    }
}

/** The wire detail flattened into the model the server page works with. */
function normalizeDetail(raw: MonServerDetailWire): MonServerDetail {
    const agent = raw.agent ?? { version: null, boot_id: null, capabilities: [], interval_s: null, clock_skew_s: null }
    return {
        id: raw.id,
        name: raw.name,
        role: raw.config?.role || null,
        location: raw.config?.location || null,
        status: raw.status,
        last_seen_at: raw.last_seen_at,
        agent_version: agent.version ?? null,
        capabilities: agent.capabilities ?? [],
        boot_id: agent.boot_id ?? null,
        interval_s: agent.interval_s ?? null,
        clock_skew_s: agent.clock_skew_s ?? null,
        latest: raw.sample ? { ...raw.sample, cpu_cores: raw.latest?.cores ?? null } : null,
        static: raw.static ?? null,
        docker: raw.docker ?? null,
        services: raw.services?.services ?? [],
        checks: raw.checks?.checks ?? [],
        top: raw.top ?? null,
        certs: raw.certs ?? [],
        config: raw.config,
        events: raw.events ?? [],
        renewal: raw.renewal,
    }
}

export const monitoringAPI = {
    fleet: async () => normalizeFleet(await monGet<MonFleet>('/superadmin/monitoring/fleet', 'load the fleet')),

    server: async (serverId: number) =>
        normalizeDetail(
            await monGet<MonServerDetailWire>(`/superadmin/monitoring/servers/${serverId}`, 'load the server')
        ),

    insights: (serverId: number, window: '24h' | '7d') =>
        monGet<MonInsights>(`/superadmin/monitoring/servers/${serverId}/insights`, 'load the insights', { window }),

    history: (serverIds: number[], metrics: string[], range: MonApiRange) =>
        monGet<MonHistory>('/superadmin/monitoring/history', 'load the history', {
            server_ids: serverIds,
            metrics,
            range,
        }),

    traffic: (range: '24h' | '7d' | '30d', serverIds?: number[]) =>
        monGet<MonTraffic>('/superadmin/monitoring/traffic', 'load the traffic', { range, server_ids: serverIds }),

    processes: (serverId: number, range: '24h' = '24h') =>
        monGet<MonProcesses>(`/superadmin/monitoring/processes/${serverId}`, 'load the processes', { range }),

    events: async (filters: MonEventFilters = {}): Promise<MonEvent[]> =>
        listOf<MonEvent>(
            await monGet<unknown>('/superadmin/monitoring/events', 'load the events', {
                server_id: filters.server_id,
                severity: filters.severity,
                kind: filters.kind,
                status: filters.status,
                from: filters.from,
                to: filters.to,
                limit: filters.limit ?? 200,
            }),
            'events',
            'items'
        ),

    ackEvent: (eventId: number) =>
        monWrite<MonEvent>('post', `/superadmin/monitoring/events/${eventId}/ack`, 'acknowledge the event'),

    /** Close an alert by hand; it stays closed until its condition clears (at most 24 h). */
    dismissEvent: (eventId: number) =>
        monWrite<MonEvent>('post', `/superadmin/monitoring/events/${eventId}/dismiss`, 'dismiss the alert'),

    getSettings: () => monGet<MonSettings>('/superadmin/monitoring/settings', 'load the settings'),

    /** Partial: only what is sent changes. Returns the full settings. */
    putSettings: (patch: MonSettingsInput) =>
        monWrite<MonSettings>('put', '/superadmin/monitoring/settings', 'save the settings', patch),

    getConfig: (serverId: number) =>
        monGet<MonServerConfig>(`/superadmin/monitoring/servers/${serverId}/config`, 'load the server config'),

    /** Partial: only the fields sent change. Returns the stored config. */
    putConfig: (serverId: number, config: MonServerConfigInput) =>
        monWrite<MonServerConfig>(
            'put',
            `/superadmin/monitoring/servers/${serverId}/config`,
            'save the server config',
            config
        ),

    silences: async (): Promise<MonSilence[]> =>
        listOf<MonSilence>(
            await monGet<unknown>('/superadmin/monitoring/silences', 'load the silences'),
            'silences',
            'items'
        ),

    createSilence: (input: MonSilenceInput) =>
        monWrite<MonSilence>('post', '/superadmin/monitoring/silences', 'create the silence', input),

    deleteSilence: (silenceId: number) =>
        monWrite<unknown>('delete', `/superadmin/monitoring/silences/${silenceId}`, 'delete the silence'),

    certs: async (): Promise<MonCert[]> =>
        listOf<MonCert>(await monGet<unknown>('/superadmin/monitoring/certs', 'load the certificates'), 'certs', 'items'),

    /** 409 when a command is already pending for that server; 400 for an unknown or non-renewable domain. */
    renewCert: (serverId: number, domain: string, force: boolean) =>
        monWrite<{ id: number; status: string }>(
            'post',
            `/superadmin/monitoring/servers/${serverId}/certs/renew`,
            'queue the renewal',
            { domain, force }
        ),

    /**
     * Ask the agent to take an acme.sh certificate out of auto-renewal (the files
     * stay; the panel ignores the certificate once it succeeds). 400 when the
     * source isn't acme.sh or the agent must be upgraded first; 409 while a
     * renew or remove is pending for that server.
     */
    removeCertRenewal: (serverId: number, domain: string) =>
        monWrite<{ id: number; status: string }>(
            'post',
            `/superadmin/monitoring/servers/${serverId}/certs/remove`,
            'queue the removal',
            { domain }
        ),

    /** Panel-side and instant: no alerts or fleet counts for the certificate until it is restored. */
    ignoreCert: (serverId: number, domain: string, reason?: string) =>
        monWrite<MonCertIgnore>(
            'post',
            `/superadmin/monitoring/servers/${serverId}/certs/ignore`,
            'ignore the certificate',
            reason && reason.trim() ? { domain, reason: reason.trim() } : { domain }
        ),

    unignoreCert: (serverId: number, domain: string) =>
        monWrite<{ server_id: number; domain: string; ignored: boolean; removed: boolean }>(
            'delete',
            `/superadmin/monitoring/servers/${serverId}/certs/ignore?domain=${encodeURIComponent(domain)}`,
            'restore the certificate'
        ),

    commands: async (serverId?: number): Promise<MonCommand[]> =>
        listOf<MonCommand>(
            await monGet<unknown>('/superadmin/monitoring/commands', 'load the commands', { server_id: serverId }),
            'commands',
            'items'
        ),

    storage: () => monGet<MonStorage>('/superadmin/monitoring/storage', 'load the storage figures'),
    networkOverhead: (hours = 24) =>
        monGet<NetworkOverheadData>('/superadmin/monitoring/network-overhead', 'load network overhead', { hours }),
    networkOverheadConfig: () =>
        monGet<NetworkOverheadConfig>('/superadmin/monitoring/network-overhead/config', 'load network overhead config'),
    saveNetworkOverheadConfig: (input: NetworkOverheadServerConfig) =>
        monWrite<unknown>('put', '/superadmin/monitoring/network-overhead/config', 'save network overhead config', input),
    addNetworkOverheadSnapshot: (input: NetworkOverheadSnapshotInput) =>
        monWrite<unknown>('post', '/superadmin/monitoring/network-overhead/snapshots', 'save quota calibration', input),
    networkOverheadTopology: () =>
        monGet<NetworkOverheadTopology>('/superadmin/monitoring/network-overhead/topology', 'load network topology'),
    saveNetworkOverheadNodeOverride: (input: NetworkOverheadNodeOverrideInput) =>
        monWrite<unknown>('post', '/superadmin/monitoring/network-overhead/topology/overrides', 'save node override', input),
    resetNetworkOverheadNodeOverride: (panelId: number, nodeId: number) =>
        monWrite<unknown>('delete', `/superadmin/monitoring/network-overhead/topology/overrides/${panelId}/${nodeId}`, 'reset node override'),
    addNetworkOverheadRoute: (input: NetworkOverheadRouteInput) =>
        monWrite<unknown>('post', '/superadmin/monitoring/network-overhead/topology/routes', 'add topology route', input),
    deleteNetworkOverheadRoute: (routeId: string) =>
        monWrite<unknown>('delete', `/superadmin/monitoring/network-overhead/topology/routes/${encodeURIComponent(routeId)}`, 'delete topology route'),
    saveNetworkOverheadHostOverride: (input: NetworkOverheadHostOverrideInput) =>
        monWrite<unknown>('post', '/superadmin/monitoring/network-overhead/topology/host-overrides', 'save host override', input),
    resetNetworkOverheadHostOverride: (serverId: number) =>
        monWrite<unknown>('delete', `/superadmin/monitoring/network-overhead/topology/host-overrides/${serverId}`, 'reset host override'),
}

export type NetworkOverheadRole = 'iran_ingress' | 'gateway' | 'node' | 'other'
export type NetworkOverheadTopologyRole = NetworkOverheadRole | 'master' | 'mit'
export type NetworkOverheadQuality = number | 'high' | 'medium' | 'low' | 'measured' | 'partial' | 'missing' | null
export interface NetworkOverheadNode {
    panel_id: number
    node_id: number
    name: string
    status?: string
    rx_bytes?: number | null
    tx_bytes?: number | null
    proxy_bytes?: number | null
    user_bytes?: number | null
    usage_bytes?: number | null
    raw_user_bytes_estimate?: number | null
    weighted_bytes?: number | null
    coefficient?: number
}
export interface NetworkOverheadPoint {
    ts: string
    rx_bytes: number | null
    tx_bytes: number | null
    billed_bytes: number | null
    weighted_bytes: number | null
    raw_user_bytes?: number | null
}
export interface NetworkOverheadServer {
    server_id: number
    name: string
    roles: NetworkOverheadRole[]
    route_ids: string[]
    route: string
    route_mode: 'shared' | 'multi_node'
    rx_bytes: number | null
    tx_bytes: number | null
    billed_bytes: number | null
    host_rx_bytes?: number | null
    host_tx_bytes?: number | null
    host_billed_bytes?: number | null
    weighted_bytes: number | null
    raw_proxy_bytes: number | null
    raw_user_bytes?: number | null
    overhead_factor?: number | null
    overhead_pct?: number | null
    mapping_reason?: string | null
    mapping_source?: string | null
    host_hours?: number | null
    matched_hours?: number | null
    host_coverage?: NetworkOverheadQuality
    attribution_coverage?: NetworkOverheadQuality
    weighted_vs_billed_ratio?: number | null
    user_usage_coverage?: NetworkOverheadQuality
    cost_toman: number | null
    cost_amount?: number | null
    cost_currency: string
    confidence: NetworkOverheadQuality
    coverage: NetworkOverheadQuality
    nodes: NetworkOverheadNode[]
    hourly: NetworkOverheadPoint[]
}
export interface NetworkOverheadSnapshot {
    source: 'parsabr' | 'backpack'
    server_id: number | null
    at: string
    quota_gb: number | null
    package_gb: number | null
    counter_gb: number | null
    counter_delta_gb?: number | null
    estimated_usage_gb?: number | null
    matched_billed_bytes?: number | null
    quota_interval_start?: string | null
    reading_valid?: boolean
}
export interface NetworkOverheadData {
    generated_at: string
    period: { start: string; end: string; hours: number }
    pooled_ingress?: {
        host_billed_bytes: number | null
        raw_node_bytes: number | null
        weighted_user_bytes: number | null
        factor: number | null
        excess_bytes: number | null
        excess_gb: number | null
        overhead_pct: number | null
        matched_hours: number | null
        node_count: number | null
        weighted_coverage: 'missing' | 'partial' | 'measured'
        coverage: NetworkOverheadQuality
        scope_note: string | null
        sources: {
            raw_node_bytes: string
            weighted_user_bytes: string
            host_billed_bytes: string
        }
        servers: number[]
        hourly: {
            ts: string
            host_billed_bytes: number | null
            raw_node_bytes: number | null
            weighted_user_bytes: number | null
            factor: number | null
            excess_bytes: number | null
            excess_gb: number | null
            overhead_pct: number | null
            coverage: 'measured' | 'missing'
            weighted_coverage: 'missing' | 'measured'
        }[]
    } | null
    totals: {
        rx_bytes: number | null
        tx_bytes: number | null
        billed_bytes: number | null
        weighted_bytes: number | null
        raw_proxy_bytes: number | null
        raw_user_bytes?: number | null
        cost_toman: number | null
        confidence: NetworkOverheadQuality
        coverage: NetworkOverheadQuality
    }
    servers: NetworkOverheadServer[]
    recommendations: { kind: string; text: string; server_id?: number; confidence: NetworkOverheadQuality }[]
    snapshots: { parsabr: NetworkOverheadSnapshot[]; backpack: NetworkOverheadSnapshot[] }
}
export interface NetworkOverheadServerConfig {
    server_id: number
    roles: NetworkOverheadRole[]
    route_ids: string[]
    route_mode: 'shared' | 'multi_node'
    cost_per_gb: number | null
    cost_currency: 'toman' | 'usd' | 'eur'
    rx_weight: number
    tx_weight: number
    node_coefficients: Record<string, number>
}
export interface NetworkOverheadConfig {
    servers: NetworkOverheadServerConfig[]
    nodes: NetworkOverheadNode[]
}
export interface NetworkOverheadSnapshotInput {
    source: 'parsabr' | 'backpack'
    server_id?: number
    quota_gb?: number
    package_gb?: number
    counter_gb?: number
    at?: string
}
export interface NetworkOverheadTopologyNode {
    key: string
    panel_id: number
    panel_name: string | null
    node_id: number
    roles: NetworkOverheadTopologyRole[]
    route_ids: string[]
    evidence: string | null
    confidence: NetworkOverheadQuality
    first_seen_at: string | null
    last_seen_at: string | null
    stale: boolean
    removed_at: string | null
    confidence_note: string | null
    fallback_server_id: number | null
    fallback_server_name: string | null
    fallback_confidence: NetworkOverheadQuality
    override_reason: string | null
    override_updated_at: string | null
    matched_server_id?: number | null
    match_status?: 'matched' | 'unmatched' | 'ambiguous' | 'inactive' | 'stale' | null
    match_reason?: string | null
    match_candidates?: unknown[]
    discovered: Record<string, unknown> | null
    effective: Record<string, unknown>
    manual_override: Record<string, unknown> | null
    override_stale: boolean
}
export interface NetworkOverheadTopologyHost {
    key: string
    server_id: number
    name: string
    hostname: string | null
    addresses: string[]
    roles_discovered: NetworkOverheadTopologyRole[]
    roles_fallback: NetworkOverheadTopologyRole[]
    roles: NetworkOverheadTopologyRole[]
    role_evidence: { role: string; source: string; confidence: NetworkOverheadQuality; details?: unknown }[]
    route_ids: string[]
    confidence: NetworkOverheadQuality
    confidence_note: string | null
    agent_present: boolean
    discovered_at: string | null
    last_seen_at: string | null
    stale: boolean
    stale_after_hours: number | null
    discovered: Record<string, unknown> | null
    manual_override: Record<string, unknown> | null
    effective: Record<string, unknown>
    override_stale: boolean
    diagnostics?: unknown
    missing_evidence?: string[]
}
export interface NetworkOverheadTopologyRoute {
    id: string
    mode: 'observed' | 'manual' | 'candidate'
    source_key: string | null
    passive?: boolean
    correlation_state?: string
    direction_status?: string
    evidence_strength?: string
    observation_sides?: Array<{
        server_id: number
        interface_name?: string | null
        established_count?: number | null
        local_port?: number | null
        remote_port?: number | null
        observed_at?: string | null
    }>
    target_key: string | null
    local_port: number | null
    remote_address: string | null
    remote_port: number | null
    protocol: string | null
    evidence: string | null
    confidence: NetworkOverheadQuality
    confidence_note?: string | null
    first_seen_at: string | null
    last_seen_at: string | null
    stale: boolean
    manual_override: boolean
    kind?: string | null
    service_state?: 'active' | 'configured' | 'inactive' | 'unknown' | string | null
    resolution_status?: string | null
    resolution_reason?: string | null
}
export interface NetworkOverheadTopologyChange {
    id: number
    source_type: string
    entity_key: string
    kind: string
    old_value: unknown
    new_value: unknown
    detected_at: string
    acknowledged_at: string | null
}
export interface NetworkOverheadTopology {
    generated_at: string
    discovered_at?: string | null
    stale_after_hours: number | { marzban: number; agent: number }
    sources: unknown[]
    hosts: NetworkOverheadTopologyHost[]
    nodes: NetworkOverheadTopologyNode[]
    changes: NetworkOverheadTopologyChange[]
    routes: NetworkOverheadTopologyRoute[]
}
export interface NetworkOverheadNodeOverrideInput {
    panel_id: number
    node_id: number
    name?: string
    address?: string
    port?: number
    api_port?: number
    protocol?: string
    roles?: NetworkOverheadTopologyRole[]
    route_ids?: string[]
    reason: string
}
export interface NetworkOverheadHostOverrideInput {
    server_id: number
    name?: string
    addresses?: string[]
    roles?: NetworkOverheadTopologyRole[]
    route_ids?: string[]
    reason: string
}
export interface NetworkOverheadRouteInput {
    source_key: string
    target_key?: string
    local_port?: number
    remote_address?: string
    remote_port?: number
    protocol?: string
    reason: string
}

// Profit page (superadmin)
export interface ProfitAdminRow {
    username: string
    revenue: number
    traffic_revenue_gross: number
    traffic_discount: number
    traffic_revenue_net: number
    service_revenue: number
    unknown_gb_revenue: number
    gb_sold: number
    gb_free: number
    gb_free_granted: number
    gb_free_reclassified: number
    gross_sales: number
    gross_discounts: number
    bf_discount: number
    debt_waiver: number
    receivable_sales: number
    settlement_collections: number
    wallet_deposits: number
    wallet_adjustments: number
    wallet_adjustments_unknown: number
    settlement_cash_received: number
    cash_received_recorded: number
    avg_price_per_gb: number | null
    cost: number
    profit: number
    margin: number | null
    share: number | null
}

export interface ProfitFigures {
    revenue: number
    traffic_revenue_gross: number
    traffic_discount: number
    traffic_revenue_net: number
    cost: number
    profit: number
    margin: number | null
    gb_sold: number
    gb_free: number
    avg_price_per_gb: number | null
    unknown_gb_revenue: number
    service_revenue: number
    bf_discount: number
    debt_waiver: number
    gross_sales: number
    gross_discounts: number
    receivable_sales: number
    settlement_collections: number
    wallet_deposits: number
    wallet_adjustments: number
    wallet_adjustments_unknown: number
    settlement_cash_received: number
    cash_received_recorded: number
    cash_receipts_complete: boolean
    gb_free_granted: number
    gb_free_reclassified: number
    fixed_cost: number
    server_cost: number
    server_actual_cost: number
    server_estimated_cost: number
    actual_net_profit: number
    manual_fixed_cost: number
    server_costs: ServerMonthlyCosts
    net_profit: number
}

export interface ProfitMonth extends ProfitFigures {
    key: string
    label_fa: string
    active_buyers: number
    new_buyers: number
    lost_buyers: number
}

export interface ProfitDay {
    day: number
    date: string
    /** Net recognised revenue of the day: cash, wallet and credit sales, less waived discounts. */
    revenue: number
    /** The part of the day's takings that was sold on credit (weekly purchases, not yet paid). */
    credit_revenue: number
    gb_sold: number
    cost: number
    profit: number
    server_actual_cost: number
    server_estimated_cost: number
    manual_fixed_cost: number
    net_profit: number
    future: boolean
}

export interface ProfitForecast {
    month_to_date: number
    days_elapsed: number
    days_total: number
    days_left: number
    projected_revenue: number
    projected_cost: number
    projected_profit: number
    projected_net_profit: number
    target_progress: number | null
    projected_target_progress: number | null
}

export interface ProfitMethod {
    key: string
    label: string
    amount: number
    count: number
    share: number | null
}

export interface ProfitPriceBand {
    key: string
    label: string
    min: number | null
    max: number | null
    gb: number
    revenue: number
    rows: number
}

export interface ProfitConsumption {
    used_gb: number
    use_to_sold: number | null
    top_panels: { username: string; used_gb: number; share: number | null }[]
}

export interface ProfitSelected extends ProfitFigures {
    key: string
    label_fa: string
    is_current: boolean
    previous: ProfitFigures & { key: string; label_fa: string }
    active_buyers: number
    new_buyers: number
    lost_buyers: number
    arpu: number | null
    net_profit_per_gb: number | null
    target: { amount: number; progress: number } | null
    break_even_gb: number | null
    break_even_reached: boolean | null
    per_admin: ProfitAdminRow[]
    concentration: { top1_share: number | null; top5_share: number | null; top1_username: string | null } | null
    daily: ProfitDay[] | null
    by_method: ProfitMethod[] | null
    price_bands: ProfitPriceBand[] | null
    forecast: ProfitForecast | null
    consumption: ProfitConsumption | null
}

export interface ProfitReceivables {
    debts_total: number
    debts_count: number
    invoices_total: number
    invoices_count: number
    total: number
    aging: { key: string; label: string; amount: number; count: number }[]
    wallet_total: number
    wallet_count: number
}

export interface ProfitBlackFriday {
    active: boolean
    ends_at: string | null
    purchases: number
    buyers: number
    paid_gb: number
    gift_gb: number
    amount: number
    discount: number
    settlements: number
    settlements_amount: number
    settlements_discount: number
    card_amount: number
    wallet_amount: number
    cost: number
    profit: number
}

export interface ProfitSettings {
    /** As saved: what one GB of real traffic costs. */
    cost_per_gb: number
    /** Credit used per unit of real traffic (1.4 → 1 MB used costs 1.4 MB of credit). */
    traffic_multiplier: number
    /** cost_per_gb / traffic_multiplier: what one GB of credit sold really costs. */
    cost_per_credit_gb: number
    fixed_monthly_cost: number
    server_monthly_cost: number
    total_fixed_monthly_cost: number
    cost_per_gb_history: CostHistoryEntry[]
    monthly_revenue_target: number
}

export interface CostHistoryEntry {
    start_date: string
    cost_per_gb: number
}

export interface CostHistory {
    history: CostHistoryEntry[]
    baseline_cost_per_gb: number
}

export type BillingCurrency = 'TOMAN' | 'USD' | 'EUR'
export type RenewalStatus = 'scheduled' | 'recorded' | 'pending' | 'disabled'

export interface ServerRenewal {
    amount: number | null
    currency: BillingCurrency
    day: number | null
    next_renewal_date: string | null
    days_until: number | null
    due_soon: boolean
    rate_toman?: number | null
    cost_toman?: number | null
    quote_at?: string | null
    quote_fetched_at?: string | null
    status: RenewalStatus
}

export interface UpcomingRenewal extends ServerRenewal {
    server_id: number
    server_name: string
}

export interface ServerMonthlyCosts {
    total_toman: number
    estimated_total_toman: number
    pending_count: number
    items: {
        server_id: number
        server_name: string
        renewal_date: string
        currency: BillingCurrency
        amount: number
        rate_toman: number | null
        cost_toman: number | null
        quote_at: string | null
        quote_fetched_at: string | null
        estimated_cost_toman: number | null
        estimate_rate_toman: number | null
        estimate_quote_at: string | null
        estimate_fetched_at: string | null
        status: RenewalStatus
    }[]
}

/** Every section may be null: the server returns null for one that failed. */
export interface ProfitOverview {
    settings: ProfitSettings
    months: ProfitMonth[] | null
    selected: ProfitSelected | null
    receivables: ProfitReceivables | null
    black_friday: ProfitBlackFriday | null
}

export const profitAPI = {
    costHistory: async (): Promise<CostHistory> => {
        const response = await api.get<ResponseModel<CostHistory>>('/superadmin/profit/cost-history')
        if (!response.data.success || !response.data.data) throw new Error(response.data.message || 'خطا در دریافت تاریخچه')
        return response.data.data
    },
    updateCostHistory: async (history: CostHistoryEntry[]): Promise<CostHistoryEntry[]> => {
        const response = await api.put<ResponseModel<{ history: CostHistoryEntry[] }>>('/superadmin/profit/cost-history', { history })
        if (!response.data.success || !response.data.data) throw new Error(response.data.message || 'خطا در ذخیره تاریخچه')
        return response.data.data.history
    },
    overview: async (months = 12, month?: string | null): Promise<ProfitOverview> => {
        const response = await api.get<ResponseModel<ProfitOverview>>(`/superadmin/profit/overview`, {
            params: { months, ...(month ? { month } : {}) },
        })
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to load the profit overview')
        }
        return response.data.data
    },
}

// ---------------------------------------------------------------------------
// Customers («تحلیل مشتریان»): GET /superadmin/customers
// ---------------------------------------------------------------------------

export type CustomerHealth =
    | 'insufficient'
    | 'new'
    | 'returned'
    | 'inactive'
    | 'churn_risk'
    | 'severe_drop'
    | 'drop'
    | 'strong_growth'
    | 'growth'
    | 'stable'

export type CustomerMetricKey =
    | 'revenue'
    | 'profit'
    | 'gb_sold'
    | 'credit_purchases'
    | 'collections'
    | 'purchases'
    | 'consumption_gb'
    | 'users_active'
    | 'created'
    | 'created_mit'
    | 'resets'
    | 'deletes'

/** `insufficient`: a side has no data (shown as a dash, never 0); `new`: it was 0 and is not;
 *  `inactive`: 0 in both; `no_pct`: a negative or zero baseline, only the absolute change is meaningful. */
export type CustomerChangeState = 'ok' | 'new' | 'inactive' | 'no_pct' | 'insufficient'
export type CustomerChangeClass =
    | 'stable'
    | 'up'
    | 'strong_up'
    | 'down'
    | 'strong_down'
    | 'severe_down'
    | 'new'
    | 'inactive'
    | null

export interface CustomerChange {
    cur: number | null
    prev: number | null
    abs: number | null
    pct: number | null
    state: CustomerChangeState
    cls: CustomerChangeClass
}

export interface CustomerTrendPoint {
    key: string
    label_fa: string
    revenue: number | null
    profit: number | null
    gb_sold: number | null
    consumption_gb: number | null
}

export interface CustomerRow {
    username: string
    health: CustomerHealth
    health_label: string
    health_reasons: string[]
    payment_risk: boolean
    payment_note: string | null
    priority: number
    metrics: Record<CustomerMetricKey, CustomerChange>
    trend: CustomerTrendPoint[]
    consecutive: { direction: 'up' | 'down' | 'flat'; months: number; metric: string }
    last_purchase_at: string | null
    remaining_gb: number | null
    debt: number
    insight: string
}

export interface CustomersCoverage {
    ledger_from: string | null
    consumption_from: string | null
    snapshots_from: string | null
    mutations_from: string | null
}

export interface CustomersReport {
    month: { key: string; label_fa: string; is_current: boolean; mtd: boolean; fraction: number }
    compare: { key: string; label_fa: string }
    threshold: number
    coverage: CustomersCoverage
    /** The same dates as Persian text, ready to print. */
    coverage_fa: Record<keyof CustomersCoverage, string | null>
    summary: {
        total: number
        counts: Record<CustomerHealth, number>
        payment_risk: number
        revenue_up_total: number
        /** Zero or negative. */
        revenue_down_total: number
        net_revenue_change: number
        net_profit_change: number
    }
    health_labels: Record<CustomerHealth, string>
    metric_labels: { key: CustomerMetricKey; label_fa: string; unit: 'toman' | 'gb' | 'count' }[]
    customers: CustomerRow[]
    months: { key: string; label_fa: string }[]
}

export const customersAPI = {
    report: async (month?: string | null, compare?: string | null, signal?: AbortSignal): Promise<CustomersReport> => {
        const response = await api.get<ResponseModel<CustomersReport>>(`/superadmin/customers`, {
            params: { ...(month ? { month } : {}), ...(compare ? { compare } : {}) },
            signal,
        })
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to load the customer report')
        }
        return response.data.data
    },

    /** The «stable» band of the report, in percent (1-50). */
    setThreshold: async (value: number): Promise<void> => {
        const response = await api.put<ResponseModel<unknown>>(`/superadmin/settings`, {
            customer_change_threshold: value,
        })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to save the threshold')
        }
    },
}


// Reseller («نماینده») panel API: /reseller/*, open only to an active reseller
// (the server reads that from the database on every call). A refusal throws
// with the interceptor's Persian "خطای <code> — <reason>" message.
export const resellerAPI = {
    me: async (): Promise<ResellerMe> => {
        const response = await api.get<ResponseModel<ResellerMe>>(`/reseller/me`)
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to load the reseller profile')
        }
        return response.data.data
    },

    /** Only the keys given are changed. */
    saveSettings: async (
        patch: Partial<Omit<ResellerSettings, 'main_occasion'>>
    ): Promise<{ settings: ResellerSettings; branding: Branding }> => {
        const response = await api.put<ResponseModel<{ settings: ResellerSettings; branding: Branding }>>(
            `/reseller/settings`,
            patch
        )
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to save the settings')
        }
        return response.data.data
    },

    uploadLogo: async (file: File): Promise<Branding> => {
        const formData = new FormData()
        formData.append('file', file)
        const response = await api.post<ResponseModel<{ branding: Branding }>>(`/reseller/logo`, formData, {
            headers: { 'Content-Type': 'multipart/form-data' },
        })
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to upload the logo')
        }
        return response.data.data.branding
    },

    deleteLogo: async (): Promise<Branding> => {
        const response = await api.delete<ResponseModel<{ branding: Branding }>>(`/reseller/logo`)
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to remove the logo')
        }
        return response.data.data.branding
    },

    members: async (): Promise<ResellerMember[]> => {
        const response = await api.get<ResponseModel<ResellerMember[]>>(`/reseller/members`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to load the members')
        }
        return response.data.data || []
    },

    createMember: async (body: ResellerMemberInput): Promise<ResellerMember> => {
        const response = await api.post<ResponseModel<ResellerMember>>(`/reseller/members`, body)
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to create the member')
        }
        return response.data.data
    },

    grant: async (memberId: number, gb: number): Promise<{ username: string; new_traffic_bytes: number; added_bytes: number }> => {
        const response = await api.post<ResponseModel<{ username: string; new_traffic_bytes: number; added_bytes: number }>>(
            `/reseller/members/${memberId}/grant`,
            { gb }
        )
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to add the volume')
        }
        return response.data.data
    },

    /** lock / unlock / enable / disable: one POST, no body. */
    memberAction: async (memberId: number, action: 'lock' | 'unlock' | 'enable' | 'disable'): Promise<void> => {
        const response = await api.post<ResponseModel<void>>(`/reseller/members/${memberId}/${action}`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'The action failed')
        }
    },

    resetPassword: async (memberId: number, password: string): Promise<void> => {
        const response = await api.post<ResponseModel<void>>(`/reseller/members/${memberId}/password`, { password })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to change the password')
        }
    },

    /** Make a direct member a reseller under the caller, on a choice of the caller's panels. */
    promoteMember: async (memberId: number, panels: string[]): Promise<void> => {
        const response = await api.post<ResponseModel<void>>(`/reseller/members/${memberId}/promote`, { panels })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to appoint the reseller')
        }
    },

    /** End a direct member's tier; their members move up to the caller. */
    demoteMember: async (memberId: number): Promise<void> => {
        const response = await api.post<ResponseModel<void>>(`/reseller/members/${memberId}/demote`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to remove the reseller')
        }
    },

    memberUsers: async (memberId: number): Promise<ClientsOutput[]> => {
        const response = await api.get<ResponseModel<ClientsOutput[]>>(`/reseller/members/${memberId}/users`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to load the users')
        }
        return response.data.data || []
    },

    codes: async (): Promise<ResellerCode[]> => {
        const response = await api.get<ResponseModel<ResellerCode[]>>(`/reseller/codes`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to load the discount codes')
        }
        return response.data.data || []
    },

    createCode: async (code: string, percent: number): Promise<ResellerCode> => {
        const response = await api.post<ResponseModel<ResellerCode>>(`/reseller/codes`, { code, percent })
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to create the code')
        }
        return response.data.data
    },

    updateCode: async (code: string, patch: { percent?: number; enabled?: boolean }): Promise<ResellerCode> => {
        const response = await api.put<ResponseModel<ResellerCode>>(`/reseller/codes/${encodeURIComponent(code)}`, patch)
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to update the code')
        }
        return response.data.data
    },

    deleteCode: async (code: string): Promise<void> => {
        const response = await api.delete<ResponseModel<void>>(`/reseller/codes/${encodeURIComponent(code)}`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to delete the code')
        }
    },

    invoices: async (): Promise<ResellerInvoice[]> => {
        const response = await api.get<ResponseModel<ResellerInvoice[]>>(`/reseller/invoices`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to load the invoices')
        }
        return response.data.data || []
    },

    /** The members' mit-seller bot requests that wait for this reseller. */
    botRequests: async (): Promise<ResellerBotRequest[]> => {
        const response = await api.get<ResponseModel<ResellerBotRequest[]>>(`/reseller/bot-requests`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to load the bot requests')
        }
        return response.data.data || []
    },

    /** Approving passes the request on to the superadmin; rejecting closes it. */
    decideBotRequest: async (requestId: number, decision: 'approve' | 'reject'): Promise<void> => {
        const response = await api.post<ResponseModel<void>>(`/reseller/bot-requests/${requestId}/${decision}`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to answer the request')
        }
    },
}

// Superadmin side of the reseller tier. A reseller's own bot stays in the
// Telegram bot (it needs the BotFather token conversation); the panel lists,
// promotes, sets panels, attaches, detaches and revokes.
export const superadminResellerAPI = {
    list: async (): Promise<ResellerSummary[]> => {
        const response = await api.get<ResponseModel<ResellerSummary[]>>(`/superadmin/resellers`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to load the resellers')
        }
        return response.data.data || []
    },

    attachPreview: async (resellerId: number, adminId: number): Promise<ResellerAttachPreview> => {
        const response = await api.post<ResponseModel<ResellerAttachPreview>>(
            `/superadmin/resellers/${resellerId}/attach-preview`, { admin_id: adminId }
        )
        if (!response.data.success || !response.data.data) {
            throw new Error(response.data.message || 'Failed to preview the transfer')
        }
        return response.data.data
    },

    attach: async (resellerId: number, adminId: number, confirmTransfer = false): Promise<void> => {
        const response = await api.post<ResponseModel<unknown>>(`/superadmin/resellers/${resellerId}/attach`, {
            admin_id: adminId,
            ...(confirmTransfer ? { confirm_transfer: true } : {}),
        })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to attach the admin')
        }
    },

    detach: async (resellerId: number, adminId: number): Promise<void> => {
        const response = await api.post<ResponseModel<unknown>>(`/superadmin/resellers/${resellerId}/detach`, {
            admin_id: adminId,
        })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to detach the admin')
        }
    },

    promote: async (adminId: number, panels: string[]): Promise<void> => {
        const response = await api.post<ResponseModel<unknown>>(`/superadmin/resellers`, { admin_id: adminId, panels })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to appoint the reseller')
        }
    },

    setPanels: async (resellerId: number, panels: string[]): Promise<void> => {
        const response = await api.put<ResponseModel<unknown>>(`/superadmin/resellers/${resellerId}/panels`, { panels })
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to save the panels')
        }
    },

    revoke: async (resellerId: number): Promise<void> => {
        const response = await api.post<ResponseModel<unknown>>(`/superadmin/resellers/${resellerId}/revoke`)
        if (!response.data.success) {
            throw new Error(response.data.message || 'Failed to revoke the reseller')
        }
    },
}
