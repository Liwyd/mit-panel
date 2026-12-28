import { useSyncExternalStore } from 'react'
import { API_PREFIX, PATH_SLUG } from './base'

/**
 * Reseller («نماینده») branding: the colour theme, logo and name a reseller's
 * panel shows in place of MIT's own.
 *
 * Two independent sources feed it, and only one is live at a time:
 *  - the signed-in session: the `branding` block of GET /dashboard/ for a
 *    reseller's member (or the reseller), kept in localStorage so the first
 *    paint after a reload is already themed;
 *  - the login page: a reseller's own address (`/r/<slug>/login`) selects their
 *    brand; on the main address the older `?b=<slug>` link still does, remembered
 *    so a member returning to /login keeps seeing their reseller's brand.
 *
 * On a reseller's address the server also writes that reseller's public look
 * into index.html (`window.__BRAND__`) before anything is painted. It is the
 * brand of the whole page there: the login page, the spinners and the signed-in
 * panel start from it, and nothing on that address ever falls back to MIT's.
 *
 * Nothing here runs for an ordinary sub-admin or the superadmin: with no
 * branding the store stays empty, no class is added to <html> and the page
 * title is left alone.
 *
 * This module imports nothing from the rest of the app on purpose: auth.ts
 * (logout) and black-friday.ts (the occasion follows the brand) both depend
 * on it, and it must not depend back on them.
 */

export const BRAND_THEMES = ['purple', 'green', 'blue', 'gray'] as const
export type BrandTheme = (typeof BRAND_THEMES)[number]

// Spelled out in full on purpose: Tailwind keeps a `.theme-x` rule from
// globals.css only if that exact class name appears somewhere in the sources,
// and `theme-${name}` built at run time would never be found.
const THEME_CLASS: Record<BrandTheme, string> = {
    purple: 'theme-purple',
    green: 'theme-green',
    blue: 'theme-blue',
    gray: 'theme-gray',
}

/** The occasion a reseller's members are shown: the main panel's own, if the reseller opted in. */
export interface Occasion {
    enabled: boolean
    ends_at: string | null
}

export interface Branding {
    brand_name: string
    has_logo?: boolean
    /** Relative to the API root, e.g. `/dashboard/reseller-logo/acme?v=1700`. */
    logo_url: string | null
    theme: BrandTheme
    bf: Occasion
}

/** What the reseller sections and the guards need to know about the session. */
export interface BrandView {
    /** The signed-in admin is an active reseller. */
    reseller: boolean
    /** The signed-in admin belongs to a reseller. */
    member: boolean
    /**
     * A member or a nested reseller (or a reseller's address before anyone is
     * known to be its reseller): MIT's own support is not theirs to see.
     */
    underReseller: boolean
    /** Set for a reseller and their members, null for everyone else. */
    branding: Branding | null
    /** Whether the server has said anything yet (a saved or fresh dashboard). */
    known: boolean
    /** The login page's reseller brand, while the login page is showing. */
    login: Branding | null
    /** A login link was opened and the server has not answered about it yet. */
    loginPending: boolean
}

const DEFAULT_TITLE = 'MIT Panel'
const SESSION_KEY = 'mit:brand'
const LOGIN_KEY = 'brand-login'
const SLUG_RE = /^[a-z0-9-]{3,32}$/
const LOGO_RE = /^\/dashboard\/reseller-logo\/[a-z0-9-]{3,32}(\?v=[A-Za-z0-9_-]{0,40})?$/

// ---------------------------------------------------------------- parsing

function isTheme(value: unknown): value is BrandTheme {
    return typeof value === 'string' && (BRAND_THEMES as readonly string[]).includes(value)
}

/** Anything unusable (wrong shape, unknown theme) is no branding at all. */
export function parseBranding(raw: unknown): Branding | null {
    if (!raw || typeof raw !== 'object') return null
    const b = raw as Record<string, unknown>
    if (typeof b.brand_name !== 'string' || !b.brand_name.trim() || !isTheme(b.theme)) return null
    const bf = (b.bf && typeof b.bf === 'object' ? b.bf : {}) as Record<string, unknown>
    return {
        brand_name: b.brand_name.trim().slice(0, 80),
        has_logo: b.has_logo === true,
        logo_url: typeof b.logo_url === 'string' && LOGO_RE.test(b.logo_url) ? b.logo_url : null,
        theme: b.theme,
        bf: {
            enabled: bf.enabled === true,
            ends_at: typeof bf.ends_at === 'string' ? bf.ends_at : null,
        },
    }
}

/** The login page's `/dashboard/branding` answer as a Branding, or null for MIT's own. */
export function parseLoginBranding(raw: unknown): Branding | null {
    if (!raw || typeof raw !== 'object') return null
    const b = raw as Record<string, unknown>
    if (typeof b.brand_name !== 'string') return null
    const occasion = (b.black_friday && typeof b.black_friday === 'object' ? b.black_friday : {}) as Record<string, unknown>
    return parseBranding({
        brand_name: b.brand_name,
        has_logo: b.has_logo,
        logo_url: b.logo_url,
        theme: b.theme,
        bf: { enabled: occasion.active, ends_at: occasion.ends_at },
    })
}

/**
 * The reseller's public look as the server wrote it into index.html, on
 * `/r/<slug>/` only. Parsed once, synchronously, before the first render; null
 * on the main address and whenever the server wrote nothing usable.
 */
const injected: Branding | null = PATH_SLUG ? parseBranding(window.__BRAND__) : null

/** The URL an <img> can load a reseller's logo from, or null. */
export function brandLogoSrc(branding: Pick<Branding, 'logo_url'> | null | undefined): string | null {
    const path = branding?.logo_url
    if (!path || !LOGO_RE.test(path)) return null
    // Same root the API client uses; in dev the API may be on another origin.
    const origin = import.meta.env.MODE === 'production' ? '' : import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'
    return `${origin}/${API_PREFIX}${path}`
}

// ---------------------------------------------------------------- state

interface Session {
    owner: string
    reseller: boolean
    member: boolean
    /** A reseller that itself sits under one; null until a dashboard or profile has said. */
    under: boolean | null
    branding: Branding | null
}

function readSession(): Session | null {
    try {
        const raw = localStorage.getItem(SESSION_KEY)
        if (!raw) return null
        const s = JSON.parse(raw) as Record<string, unknown> | null
        if (!s || s.v !== 1 || typeof s.owner !== 'string') return null
        // Saved on one address, read only on that address: a reseller's world
        // never starts from another's (or from the main panel's) look.
        if ((typeof s.slug === 'string' ? s.slug : null) !== PATH_SLUG) return null
        const branding = parseBranding(s.branding)
        // A look saved before this field existed was never a nested reseller's.
        const under = s.under === null ? null : s.under === true
        return { owner: s.owner, reseller: s.reseller === true, member: s.member === true, under, branding }
    } catch {
        return null
    }
}

function writeSession(next: Session | null) {
    try {
        if (next) localStorage.setItem(SESSION_KEY, JSON.stringify({ v: 1, ...next, ...(PATH_SLUG ? { slug: PATH_SLUG } : {}) }))
        else localStorage.removeItem(SESSION_KEY)
    } catch {
        // Only the first-paint shortcut is lost.
    }
}

function readLogin(): { slug: string; branding: Branding } | null {
    // On a reseller's address the page's own brand is the login brand; what
    // this browser remembered from another link is of no interest there.
    if (PATH_SLUG) return injected ? { slug: PATH_SLUG, branding: injected } : null
    try {
        const raw = localStorage.getItem(LOGIN_KEY)
        if (!raw) return null
        const s = JSON.parse(raw) as Record<string, unknown> | null
        const branding = parseBranding(s?.branding)
        if (!s || typeof s.slug !== 'string' || !SLUG_RE.test(s.slug) || !branding) return null
        return { slug: s.slug, branding }
    } catch {
        return null
    }
}

const onLoginPath = () => /\/login\/?$/.test(window.location.pathname)

let session: Session | null = readSession()
let login = readLogin()
let loginActive = onLoginPath()
let loginPending = false
let preview: BrandTheme | null = null
let titleSet = false
let view: BrandView = computeView()
const listeners = new Set<() => void>()

function computeView(): BrandView {
    return {
        reseller: session?.reseller === true,
        member: session?.member === true,
        underReseller:
        session?.member === true ||
            (session?.reseller === true && session.under !== false) ||
            (PATH_SLUG !== null && session?.reseller !== true),
        branding: session ? session.branding : injected,
        known: session !== null,
        login: login?.branding ?? null,
        loginPending,
    }
}

/** The brand whose look is on screen right now. */
function activeBranding(): Branding | null {
    return loginActive ? login?.branding ?? injected : session ? session.branding : injected
}

function syncDom() {
    const root = document.documentElement
    const brand = activeBranding()
    const theme = preview ?? brand?.theme ?? null
    for (const t of BRAND_THEMES) root.classList.toggle(THEME_CLASS[t], t === theme)
    if (brand) {
        document.title = brand.brand_name
        titleSet = true
    } else if (titleSet) {
        document.title = DEFAULT_TITLE
        titleSet = false
    }
    syncIcons(brand ? brandLogoSrc(brand) : null)
}

// The page's own icons, remembered the first time they are touched, so a
// branded session can hand them back unchanged when it ends.
let originalIcons: Map<HTMLLinkElement, string> | null = null

/** A reseller's logo as the tab and home-screen icon; MIT's otherwise. */
function syncIcons(logo: string | null) {
    const links = Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel="icon"], link[rel="apple-touch-icon"]'))
    if (!links.length) return
    if (!originalIcons) {
        if (!logo) return
        originalIcons = new Map(links.map((link) => [link, link.getAttribute('href') ?? '']))
    }
    for (const link of links) {
        const href = logo ?? originalIcons.get(link) ?? link.getAttribute('href') ?? ''
        if (link.getAttribute('href') !== href) {
            link.setAttribute('href', href)
            link.removeAttribute('type')
        }
    }
}

function commit() {
    view = computeView()
    syncDom()
    listeners.forEach((fn) => fn())
}

syncDom()

export function subscribeBrand(listener: () => void): () => void {
    listeners.add(listener)
    return () => {
        listeners.delete(listener)
    }
}

export function getBrandView(): BrandView {
    return view
}

export function useBrand(): BrandView {
    return useSyncExternalStore(subscribeBrand, getBrandView)
}

/**
 * The occasion that replaces MIT's own while a reseller's world is on screen:
 * a member's dashboard follows their reseller's switch, and a reseller's login
 * link follows theirs. null means MIT's own applies (ordinary admins, the
 * superadmin, the reseller themselves, the plain login page).
 */
export function scopedOccasion(): Occasion | null {
    // A reseller's own address is that reseller's world from the first byte.
    if (injected) return activeBranding()?.bf ?? injected.bf
    if (loginActive) {
        if (login) return login.branding.bf
        return loginPending ? { enabled: false, ends_at: null } : null
    }
    return session?.member ? session.branding?.bf ?? { enabled: false, ends_at: null } : null
}

// ---------------------------------------------------------------- session

interface DashboardBrand {
    branding?: unknown
    reseller?: boolean
    under_reseller?: boolean
}

/**
 * Called with every fresh sub-admin dashboard payload. A payload that carries
 * no `branding` is an ordinary sub-admin: any saved brand is dropped.
 * `provisional` is the login answer, which says nothing about `under_reseller`.
 */
export function applyDashboardBrand(owner: string, data: DashboardBrand, provisional = false): void {
    const branding = parseBranding(data.branding)
    const reseller = data.reseller === true
    const under = provisional ? null : data.under_reseller === true
    const next: Session = { owner, reseller, member: !!under && !reseller, under, branding }
    if (
        session &&
        session.owner === owner &&
        session.reseller === next.reseller &&
        session.member === next.member &&
        session.under === next.under &&
        JSON.stringify(session.branding) === JSON.stringify(next.branding)
    ) {
        return
    }
    session = next
    writeSession(session)
    // Someone with no reseller must not keep seeing one's login link either.
    if (!branding && login) setLoginBranding(null, null)
    commit()
}

/** The reseller's own pages learned the account's reseller state first-hand. */
export function applyResellerMe(owner: string, branding: unknown | null, underReseller?: boolean, enabled = true): void {
    const parsed = parseBranding(branding)
    if (parsed || !enabled) {
        session = {
            owner,
            reseller: true,
            member: false,
            under: underReseller === true,
            branding: enabled ? parsed : null,
        }
    } else {
        // Not (or no longer) a reseller; a member keeps the reseller state
        // learned from the dashboard, and a demoted nested reseller is still a member.
        const member = session?.member === true || session?.under === true
        session = { owner, reseller: false, member, under: member, branding: member ? (session?.branding ?? null) : null }
    }
    writeSession(session)
    commit()
}

/** The reseller saved their brand: the sidebar and the theme follow at once. */
export function updateOwnBranding(branding: unknown, enabled = true): void {
    const parsed = parseBranding(branding)
    if (!parsed || !session?.reseller) return
    session = { ...session, branding: enabled ? parsed : null }
    writeSession(session)
    preview = null
    commit()
}

/** Try a theme on the open page without saving it; null puts the saved one back. */
export function previewTheme(theme: BrandTheme | null): void {
    preview = theme
    syncDom()
}

/** Logout and every 401: nothing of the signed-in brand outlives the session. */
export function clearSessionBrand(): void {
    preview = null
    if (!session) return
    session = null
    writeSession(null)
    commit()
}

/** A different account signed in: the previous one's brand is not theirs. */
export function forgetBrandUnlessOwner(owner: string): void {
    if (session && session.owner !== owner) clearSessionBrand()
}

// ---------------------------------------------------------------- login page

/** A reseller's login link: their own address, else `?b=<slug>`, else the one remembered on this browser. */
export function resolveLoginSlug(): string | null {
    if (PATH_SLUG) return PATH_SLUG
    try {
        const fromUrl = new URLSearchParams(window.location.search).get('b')?.trim().toLowerCase()
        if (fromUrl && SLUG_RE.test(fromUrl)) return fromUrl
    } catch {
        // No usable URL: fall through to what was remembered.
    }
    return login?.slug ?? null
}

/** The login page is on screen (or not): it, not the session, decides the look. */
export function setLoginActive(active: boolean): void {
    if (loginActive === active) return
    loginActive = active
    commit()
}

/** A login link was opened and its brand is being fetched. */
export function setLoginPending(pending: boolean): void {
    if (loginPending === pending) return
    loginPending = pending
    commit()
}

/** The server answered for `slug`: remember its brand, or forget it (null = MIT's own). */
export function setLoginBranding(slug: string | null, branding: Branding | null): void {
    loginPending = false
    // On a reseller's own address the page was given its brand: a missing answer
    // (a failed or odd response) keeps it, MIT's own is never shown there, and
    // nothing is remembered for the other addresses (the main login page must
    // not turn into one reseller's because someone once opened their link).
    if (PATH_SLUG) {
        if (slug && branding) login = { slug, branding }
        commit()
        return
    }
    if (slug && branding) {
        login = { slug, branding }
        try {
            localStorage.setItem(LOGIN_KEY, JSON.stringify(login))
        } catch {
            // The first paint of the next visit is unbranded; nothing else.
        }
    } else {
        login = null
        try {
            localStorage.removeItem(LOGIN_KEY)
        } catch {
            // Nothing to forget when storage is unavailable.
        }
    }
    commit()
}

// ---------------------------------------------------------------- helpers

/** `<origin>/r/<slug>/login`: the link a reseller hands to their members. */
export function loginLinkFor(slug: string): string {
    return `${window.location.origin}/r/${encodeURIComponent(slug)}/login`
}
