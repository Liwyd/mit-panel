/**
 * Where this copy of the app lives on the server.
 *
 * The server writes `window.__APP_BASE__` into index.html before any script
 * runs: the panel's own URL path on the main address (`/panel`), and
 * `/r/<slug>` on a reseller's address, which must never show the panel's path.
 * Every URL the app builds (router basename, API root, logo, redirects) starts
 * from here, never from a path baked into the build.
 *
 * Only `npm run dev` has no server in front of it; there the dev server's own
 * base stands in. That fallback is left out of the production build on purpose,
 * so the bundle itself carries no URL path either.
 */

declare global {
    interface Window {
        __APP_BASE__?: unknown
        /** The reseller's public look, injected on `/r/<slug>/` (see lib/brand.ts). */
        __BRAND__?: unknown
    }
}

const BASE_RE = /^\/[A-Za-z0-9/_-]+$/

function resolveAppBase(): string {
    const injected = typeof window === 'undefined' ? undefined : window.__APP_BASE__
    if (typeof injected === 'string' && BASE_RE.test(injected)) return injected.replace(/\/+$/, '')
    if (import.meta.env.DEV) return import.meta.env.BASE_URL.replace(/\/+$/, '')
    // Belt and braces for production: should the server ever not have written
    // the base, read it off the address bar rather than talk to the site root.
    const path = typeof window === 'undefined' ? '' : window.location.pathname
    const fromPath = /^\/r\/[a-z0-9-]{3,32}(?=\/|$)/.exec(path)?.[0] ?? /^\/[A-Za-z0-9_-]+(?=\/|$)/.exec(path)?.[0]
    return fromPath ?? ''
}

/** The path the app is mounted on, without a trailing slash: `/panel` or `/r/acme`. */
export const APP_BASE = resolveAppBase()

/** `APP_BASE` without its leading slash, for building API URLs: `panel` or `r/acme`. */
export const API_PREFIX = APP_BASE.replace(/^\/+/, '')

/** The reseller slug when the app is open on `/r/<slug>/`, else null. */
export const PATH_SLUG: string | null = /^\/r\/([a-z0-9-]{3,32})$/.exec(APP_BASE)?.[1] ?? null
