import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

export default defineConfig({
    plugins: [react()],

    // This placeholder will be replaced at container runtime
    base: '/__URLPATH__/',

    resolve: {
        alias: {
            '@': path.resolve(__dirname, './src'),
        },
    },

    build: {
        rollupOptions: {
            output: {
                // React itself changes far less often than the app, so it gets
                // its own chunk that browsers keep across deploys.
                manualChunks: {
                    react: ['react', 'react-dom', 'react-router-dom'],
                },
            },
        },
    },

    // Lazy chunks are fetched by code, and the URL that code builds must not
    // carry the panel's own path: the same build is opened under /r/<slug>/ by
    // a reseller's members. The server writes the real mount path into
    // `window.__APP_BASE__` (see src/lib/base.ts). index.html keeps vite's
    // default: the server rewrites it per address. The CSS names its fonts
    // relative to itself, so it works wherever the assets are served from.
    experimental: {
        renderBuiltUrl(filename, { hostType }) {
            if (hostType === 'js') {
                return { runtime: `window.__APP_BASE__+"/"+${JSON.stringify(filename)}` }
            }
            if (hostType === 'css') {
                return { relative: true }
            }
            return undefined
        },
    },

    server: {
        port: 5173,
        open: true,
    },
})