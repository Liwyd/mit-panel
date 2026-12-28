import { useEffect, useState } from 'react'
import { Navigate } from 'react-router-dom'
import { resellerAPI } from '@/lib/api'
import { getUsername } from '@/lib/auth'
import { applyResellerMe, useBrand } from '@/lib/brand'

/**
 * Keeps the reseller («نماینده») pages to resellers. The saved dashboard says
 * who is one, but a link opened on a fresh browser has nothing saved, so then
 * the server is asked directly (GET /reseller/me answers 403 to anyone else).
 * The server stays the real gate: every /reseller call checks the database.
 */
export function ResellerRoute({ children }: { children: React.ReactNode }) {
    const { reseller } = useBrand()
    const [state, setState] = useState<'checking' | 'ok' | 'denied'>(reseller ? 'ok' : 'checking')

    useEffect(() => {
        if (state !== 'checking') return
        let live = true
        resellerAPI
            .me()
            .then((me) => {
                if (!live) return
                applyResellerMe(getUsername() ?? '', me.branding, me.under_reseller, me.branding_enabled !== false)
                setState('ok')
            })
            .catch(() => live && setState('denied'))
        return () => {
            live = false
        }
    }, [state])

    // A page that finds the tier gone (revoked meanwhile) tells the store, which lands here.
    if (state === 'denied' || (state === 'ok' && !reseller)) return <Navigate to="/" replace />
    if (state === 'checking') {
        return (
            <div className="flex items-center justify-center min-h-screen">
                <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary"></div>
            </div>
        )
    }
    return <>{children}</>
}
