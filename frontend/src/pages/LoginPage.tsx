import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { loginSchema, LoginFormData } from '@/types'
import { authAPI, settingsAPI } from '@/lib/api'
import { setToken, getDecodedToken, isTokenValid, takeLoginNotice } from '@/lib/auth'
import { RESELLER_LINK_MESSAGE } from '@/lib/errors'
import { LoginLogo } from '@/components/LoginLogo'
import { ChristmasDecor } from '@/components/ChristmasDecor'
import { ChristmasScene } from '@/components/ChristmasScene'
import { useChristmas } from '@/lib/christmas'
import { DecorBoundary } from '@/components/DecorBoundary'
import { brandingOnce, useBlackFriday } from '@/lib/black-friday'
import {
    applyDashboardBrand,
    brandLogoSrc,
    parseLoginBranding,
    resolveLoginSlug,
    setLoginActive,
    setLoginBranding,
    setLoginPending,
    useBrand,
    type Branding,
} from '@/lib/brand'
import { BlackFridayLogin } from '@/pages/BlackFridayLogin'

const styles = `
.nx-login-root{
  position:fixed; inset:0; z-index:0; overflow:hidden;
  background:hsl(var(--background)); color:hsl(var(--foreground));
  display:flex; align-items:center; justify-content:center; padding:24px;
  -webkit-font-smoothing:antialiased;
  background-image:radial-gradient(ellipse 70% 50% at 50% -10%, hsl(var(--brand-blue) / .12), transparent 62%);
}
/* Slow drifting colour behind the card: the panel's own red against two
   depths of crimson, so the backdrop stays inside the brand's warm half
   instead of fighting it. Blurred far past the point of any visible edge, so
   it reads as light in the room rather than as circles. */
.nx-aurora{position:absolute;border-radius:50%;filter:blur(80px);pointer-events:none;will-change:transform}
.nx-aurora-1{width:46vw;height:46vw;min-width:380px;min-height:380px;top:-14%;left:-8%;
  background:radial-gradient(circle, hsl(var(--brand-blue) / .62), transparent 70%);
  animation:nx-drift-1 24s ease-in-out infinite alternate}
.nx-aurora-2{width:40vw;height:40vw;min-width:320px;min-height:320px;bottom:-16%;right:-6%;
  background:radial-gradient(circle, hsl(var(--aurora-2) / .50), transparent 70%);
  animation:nx-drift-2 30s ease-in-out infinite alternate}
.nx-aurora-3{width:34vw;height:34vw;min-width:280px;min-height:280px;top:34%;right:22%;
  background:radial-gradient(circle, hsl(var(--aurora-3) / .42), transparent 70%);
  animation:nx-drift-3 20s ease-in-out infinite alternate}
@keyframes nx-drift-1{from{transform:translate3d(0,0,0) scale(1)}to{transform:translate3d(8vw,6vh,0) scale(1.14)}}
@keyframes nx-drift-2{from{transform:translate3d(0,0,0) scale(1.08)}to{transform:translate3d(-7vw,-5vh,0) scale(1)}}
@keyframes nx-drift-3{from{transform:translate3d(0,0,0) scale(.94)}to{transform:translate3d(-5vw,7vh,0) scale(1.12)}}
.nx-card{
  width:100%; max-width:412px;
  background:var(--surface-gradient);
  border:1px solid hsl(var(--border));
  border-radius:1.75rem; padding:36px 32px 24px;
  box-shadow:inset 0 1px 0 0 var(--surface-highlight), var(--surface-shadow);
  position:relative; overflow:hidden; z-index:1;
}
.nx-brand{display:flex;align-items:center;gap:9px;font-size:11px;font-weight:800;letter-spacing:.22em;text-transform:uppercase;color:hsl(var(--muted-foreground));margin-bottom:22px}
.nx-dot{width:8px;height:8px;border-radius:50%;background:hsl(var(--brand-blue));box-shadow:0 0 12px 1px hsl(var(--brand-blue) / .5)}
.nx-logo{display:flex;justify-content:center;margin-bottom:18px}
/* The clip and poster sit on pure white; multiply makes that white take the
   card's own colour, so no box shows around the logo. The page is light only. */
.nx-logo img,.nx-logo video{width:152px;height:152px;display:block;object-fit:contain;background:#fff;mix-blend-mode:multiply;pointer-events:none;user-select:none}
/* A reseller's own logo: shown as it is, in the same 152px box, never stretched. */
.nx-logo .nx-brandlogo{background:none;mix-blend-mode:normal}
.nx-brandmark{width:152px;height:152px;display:flex;align-items:center;justify-content:center;font-size:64px;font-weight:900;line-height:1;color:hsl(var(--primary-foreground));pointer-events:none;user-select:none}
.nx-brandmark span{width:112px;height:112px;border-radius:50%;display:flex;align-items:center;justify-content:center;background:hsl(var(--primary))}
.nx-logo-ph{width:152px;height:152px}
.nx-foot .nx-brandfoot{max-width:60%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;letter-spacing:.04em}
.nx-title{font-weight:900;font-size:28px;letter-spacing:-.02em;line-height:1.3;margin-bottom:8px;color:hsl(var(--foreground))}
.nx-sub{font-size:14px;color:hsl(var(--muted-foreground));line-height:1.8;margin-bottom:24px}
.nx-err{border:1px solid hsl(var(--destructive) / .35);color:hsl(var(--destructive));background:hsl(var(--destructive) / .08);border-radius:12px;padding:11px 13px;font-size:13px;margin-bottom:16px;line-height:1.6}
.nx-form{display:flex;flex-direction:column;gap:18px}
.nx-field{position:relative}
.nx-field label{position:absolute;top:-7px;left:12px;background:hsl(var(--card));padding:0 6px;font-size:10px;font-weight:800;letter-spacing:.14em;text-transform:uppercase;color:hsl(var(--muted-foreground))}
.nx-field input{width:100%;background:hsl(var(--card));border:1px solid hsl(var(--input));border-radius:12px;padding:15px 14px;color:hsl(var(--foreground));font-family:inherit;font-size:14px;transition:border-color .15s ease,box-shadow .15s ease}
.nx-field input:focus{outline:none;border-color:hsl(var(--brand-blue));box-shadow:0 0 0 3px hsl(var(--brand-blue) / .18)}
.nx-field input::placeholder{color:hsl(var(--muted-foreground) / .6)}
.nx-fielderr{color:hsl(var(--destructive));font-size:12px;margin-top:6px}
.nx-btn{margin-top:6px;width:100%;background:hsl(var(--primary));color:hsl(var(--primary-foreground));border:0;border-radius:12px;padding:16px;font-family:inherit;font-size:14px;font-weight:800;cursor:pointer;box-shadow:0 12px 28px rgba(19,34,56,.16);transition:transform .18s ease,background .15s ease,box-shadow .18s ease}
.nx-btn:hover{background:hsl(var(--primary) / .9);transform:translateY(-2px)}
.nx-btn:active{transform:translateY(0)}
.nx-btn:disabled{opacity:.55;cursor:default;transform:none}
.nx-foot{margin-top:24px;padding-top:16px;border-top:1px solid hsl(var(--border));display:flex;justify-content:space-between;font-size:10px;font-weight:800;letter-spacing:.14em;text-transform:uppercase;color:hsl(var(--muted-foreground))}
@media (prefers-reduced-motion:reduce){.nx-dot{animation:none}.nx-aurora{animation:none}}
`

/** A reseller's logo for the login card; their first letter when none is set. */
function BrandLoginLogo({ brand }: { brand: Branding }) {
    const src = brandLogoSrc(brand)
    const [failed, setFailed] = useState(false)
    return (
        <div className="nx-logo" role="img" aria-label={brand.brand_name}>
            {src && !failed ? (
                <img className="nx-brandlogo" src={src} width={152} height={152} alt="" aria-hidden="true" onError={() => setFailed(true)} />
            ) : (
                <div className="nx-brandmark" aria-hidden="true">
                    <span>{Array.from(brand.brand_name)[0]}</span>
                </div>
            )}
        </div>
    )
}

export function LoginPage() {
    const navigate = useNavigate()
    const blackFriday = useBlackFriday()
    const christmas = useChristmas()
    // A reseller's login link (their own address /r/<slug>/, the older
    // `?b=<slug>`, or the one this browser remembers): their logo, name and
    // colour replace MIT's until the server says the link is not one (then MIT's
    // own comes back and the link is forgotten). On a reseller's own address the
    // server already wrote their look into the page, so it is there from the
    // first paint and is never given up.
    const { login: brand, loginPending } = useBrand()
    const [slug] = useState(resolveLoginSlug)
    const brandPending = !!slug && !brand && loginPending
    // A sign-out the user did not ask for explains itself here (once).
    const [serverError, setServerError] = useState<string | null>(takeLoginNotice)
    const [branding, setBranding] = useState<{ login_title: string; has_logo: boolean }>({
        login_title: 'MIT Panel',
        has_logo: false,
    })

    // While this page is up, its look (theme, occasion, title) is the login
    // brand's, not the signed-in session's.
    useEffect(() => {
        setLoginActive(true)
        return () => setLoginActive(false)
    }, [])

    useEffect(() => {
        if (!slug) {
            brandingOnce().then(setBranding).catch(() => { })
            return
        }
        let live = true
        setLoginPending(true)
        settingsAPI
            .getBranding(slug)
            .then((info) => {
                if (!live) return
                const branded = parseLoginBranding(info)
                setLoginBranding(branded ? slug : null, branded)
                // Not a reseller's link after all: the payload is MIT's own.
                if (!branded) setBranding(info)
            })
            .catch(() => {
                if (live) setLoginPending(false)
            })
        return () => {
            live = false
        }
    }, [slug])

    // The usual login uses the light palette. During Christmas, retain the
    // visitor's saved colour scheme so the winter scene works by day and night.
    useEffect(() => {
        const root = document.documentElement
        const wasDark = root.classList.contains('dark')
        let dark = false
        if (christmas) {
            try {
                const saved = localStorage.getItem('theme')
                dark = saved === 'dark' || (saved !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches)
            } catch {
                dark = wasDark
            }
        }
        root.classList.toggle('dark', dark)
        return () => { root.classList.toggle('dark', wasDark) }
    }, [christmas])

    useEffect(() => {
        if (isTokenValid()) {
            navigate('/', { replace: true })
        }
    }, [navigate])

    const {
        register,
        handleSubmit,
        formState: { errors, isSubmitting },
    } = useForm<LoginFormData>({
        resolver: zodResolver(loginSchema),
    })

    const onSubmit = async (data: LoginFormData) => {
        setServerError(null)
        try {
            const response = await authAPI.login(data.username, data.password)
            setToken(response.access_token)
            const decoded = getDecodedToken()
            // A reseller's own look is known the moment they are in, so the
            // panel never shows MIT's colours while its first page loads.
            if (response.branding && decoded?.sub) {
                applyDashboardBrand(decoded.sub, { branding: response.branding, reseller: true }, true)
            }
            if (decoded?.role) {
                navigate('/', { replace: true })
            } else {
                setServerError('نقش کاربر مشخص نشد')
            }
        } catch (error: any) {
            console.error('Login error:', error)
            setServerError(
                error?.response?.data?.detail === 'reseller_link'
                    ? RESELLER_LINK_MESSAGE
                    : error?.message || 'ورود ناموفق بود. اطلاعات ورود را بررسی کنید.'
            )
        }
    }

    const title = brand ? brand.brand_name : branding.login_title

    if (!christmas && blackFriday.active && blackFriday.endsAt) {
        return (
            <BlackFridayLogin
                title={title}
                brand={brand}
                endsAt={blackFriday.endsAt}
                serverError={serverError}
                register={register}
                errors={errors}
                isSubmitting={isSubmitting}
                onSubmit={handleSubmit(onSubmit)}
            />
        )
    }

    return (
        <div className="nx-login-root">
            <style>{styles}</style>
            {christmas && (
                <DecorBoundary>
                    <ChristmasDecor variant="login" />
                    <ChristmasScene />
                </DecorBoundary>
            )}
            <div className="nx-aurora nx-aurora-1" aria-hidden="true" />
            <div className="nx-aurora nx-aurora-2" aria-hidden="true" />
            <div className="nx-aurora nx-aurora-3" aria-hidden="true" />
            <main className="nx-card">
                <div className="nx-brand"><span className="nx-dot" /> Panel Access</div>

                {brand ? (
                    <BrandLoginLogo key={brand.logo_url ?? brand.brand_name} brand={brand} />
                ) : brandPending ? (
                    <div className="nx-logo" aria-hidden="true"><div className="nx-logo-ph" /></div>
                ) : (
                    <LoginLogo label={branding.login_title} />
                )}

                <h1 className="nx-title">Sign in</h1>
                <p className="nx-sub">
                    {brandPending ? (
                        'Enter your credentials to continue.'
                    ) : (
                        <>Enter your credentials to access <bdi>{title}</bdi>.</>
                    )}
                </p>

                {serverError && (
                    <div className="nx-err" dir="auto">{serverError}</div>
                )}

                <form className="nx-form" onSubmit={handleSubmit(onSubmit)}>
                    <div className="nx-field">
                        <label>User</label>
                        <input
                            type="text"
                            placeholder="username"
                            autoCapitalize="off"
                            spellCheck={false}
                            disabled={isSubmitting}
                            {...register('username')}
                        />
                        {errors.username && (
                            <div className="nx-fielderr">{errors.username.message}</div>
                        )}
                    </div>

                    <div className="nx-field">
                        <label>Pass</label>
                        <input
                            type="password"
                            placeholder="password"
                            disabled={isSubmitting}
                            {...register('password')}
                        />
                        {errors.password && (
                            <div className="nx-fielderr">{errors.password.message}</div>
                        )}
                    </div>

                    <button className="nx-btn" type="submit" disabled={isSubmitting}>
                        {isSubmitting ? 'Signing in…' : 'Sign in'}
                    </button>
                </form>

                <div className="nx-foot">
                    <span>Status · Ready</span>
                    {brand ? <span className="nx-brandfoot" dir="auto">{brand.brand_name}</span> : <span>MIT</span>}
                </div>
            </main>
        </div>
    )
}
