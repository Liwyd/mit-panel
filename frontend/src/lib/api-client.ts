import axios, { AxiosInstance, AxiosError } from 'axios'
import { getToken, rememberLoginNotice, removeToken } from './auth'
import { formatApiError, RESELLER_LINK_MESSAGE } from './errors'
import { API_PREFIX, APP_BASE } from './base'

let apiClient: AxiosInstance | null = null

function getBaseURL(): string {
    // The prefix is wherever the server mounted the app (lib/base.ts): the
    // panel's URL path, or /r/<slug> on a reseller's address.
    // Final URL structure: {host}/{API_PREFIX}/{endpoint}

    // For production: use current host
    if (import.meta.env.MODE === 'production') {
        const protocol = window.location.protocol
        const host = window.location.host
        return `${protocol}//${host}/${API_PREFIX}`
    }

    // For development: use environment variable or default
    const apiBaseURL = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'
    return `${apiBaseURL}/${API_PREFIX}`
} export function initializeApiClient(): AxiosInstance {
    if (apiClient) return apiClient

    apiClient = axios.create({
        baseURL: getBaseURL(),
        headers: {
            'Content-Type': 'application/json',
        },
    })

    // Request interceptor
    apiClient.interceptors.request.use(
        (config) => {
            const token = getToken()
            if (token) {
                config.headers.Authorization = `Bearer ${token}`
            }
            return config
        },
        (error) => {
            return Promise.reject(error)
        }
    )

    // Response interceptor
    apiClient.interceptors.response.use(
        (response) => response,
        (error: AxiosError) => {
            // Handle 401 Unauthorized — but NOT for the login request itself,
            // so the login page can show "wrong username/password" inline.
            const reqUrl = error.config?.url || ''
            const onLoginRequest = reqUrl.includes('/login')
            if (error.response?.status === 401) {
                if (!onLoginRequest) {
                    removeToken()
                    // Always the login of the address the app is open on: a
                    // reseller's members never land on the panel's own.
                    window.location.href = `${APP_BASE}/login`
                }
            }
            // A reseller's member who reached the panel's own address (an old
            // bookmark, a saved session): signed out, told where to go in.
            const detail = (error.response?.data as { detail?: unknown } | undefined)?.detail
            if (error.response?.status === 403 && detail === 'reseller_link' && !onLoginRequest) {
                removeToken()
                rememberLoginNotice(RESELLER_LINK_MESSAGE)
                window.location.href = `${APP_BASE}/login`
            }
            // Surface a human-readable "Error <code> — <reason>" everywhere
            error.message = formatApiError(error)
            return Promise.reject(error)
        }
    )

    return apiClient
}

export function getApiClient(): AxiosInstance {
    if (!apiClient) {
        initializeApiClient()
    }
    return apiClient!
}
