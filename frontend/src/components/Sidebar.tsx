import { useState, useEffect } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { botsAPI } from '@/lib/bots-api'
import {
    BarChart3,
    LineChart,
    Users,
    Settings,
    LogOut,
    Zap,
    LifeBuoy,
    HelpCircle,
    Sun,
    Moon,
    Server,
    Bot,
    Lock,
    Calculator,
    HeartPulse,
    Activity,
    UsersRound,
    Palette,
} from 'lucide-react'
import { Button, buttonVariants } from '@/components/ui/button'
import { logout, getUserRole } from '@/lib/auth'
import { cn } from '@/lib/utils'
import { useTheme } from '@/hooks/useTheme'
import { settingsAPI } from '@/lib/api'
import { useBrand } from '@/lib/brand'
import { PATH_SLUG } from '@/lib/base'

interface SidebarProps {
    onItemClick?: () => void
}

const TOPUP_BOT_URL = 'https://t.me/mitvpnpanelbot'
const SUPPORT_URL = 'https://t.me/MITsupports'

interface NavItem {
    label: string
    href: string
    icon: typeof BarChart3
    roles: string[]
    /** Only for an active reseller («نماینده»). */
    reseller?: boolean
}

const navigationItems: NavItem[] = [
    {
        label: 'Dashboard',
        href: '/',
        icon: BarChart3,
        roles: ['admin', 'superadmin'],
    },
    {
        label: 'محاسبه سود',
        href: '/profit',
        icon: Calculator,
        roles: ['superadmin'],
    },
    {
        label: 'تحلیل مشتریان',
        href: '/customers',
        icon: HeartPulse,
        roles: ['superadmin'],
    },
    {
        label: 'مانیتورینگ زیرساخت',
        href: '/monitoring',
        icon: Activity,
        roles: ['superadmin'],
    },
    {
        label: 'Analytics',
        href: '/analytics',
        icon: LineChart,
        roles: ['admin'],
    },
    {
        label: 'مدیریت ادمین‌هایم',
        href: '/my-admins',
        icon: UsersRound,
        roles: ['admin'],
        reseller: true,
    },
    {
        label: 'مدیریت پنلم',
        href: '/my-panel',
        icon: Palette,
        roles: ['admin'],
        reseller: true,
    },
    {
        label: 'Admins',
        href: '/admins',
        icon: Users,
        roles: ['superadmin'],
    },
    {
        label: 'Panels',
        href: '/panels',
        icon: Server,
        roles: ['superadmin'],
    },
    {
        label: 'Bot',
        href: '/bots',
        icon: Bot,
        roles: ['admin', 'superadmin'],
    },
    {
        label: 'Top-up bot',
        href: '/topup-bot',
        icon: Zap,
        roles: ['superadmin'],
    },
    {
        label: 'Settings',
        href: '/settings',
        icon: Settings,
        roles: ['superadmin'],
    },
    {
        label: 'راهنما',
        href: '/help',
        icon: HelpCircle,
        roles: ['admin', 'superadmin'],
    },
]

function ThemeToggleButton() {
    const { theme, toggleTheme, locked } = useTheme()

    // Dark-only while the Black Friday theme runs; a toggle that does nothing
    // would only confuse.
    if (locked) return null

    return (
        <Button
            variant="ghost"
            className="w-full justify-start gap-3"
            onClick={toggleTheme}
        >
            {theme === 'light' ? (
                <Moon className="h-4 w-4" />
            ) : (
                <Sun className="h-4 w-4" />
            )}
            <span>{theme === 'light' ? 'Dark Mode' : 'Light Mode'}</span>
        </Button>
    )
}

// For an admin, the Bot entry shows a lock until a bot is assigned to them.
let botAccess: Promise<boolean> | null = null
function useBotLocked(role: string | null): boolean {
    const [locked, setLocked] = useState(false)
    useEffect(() => {
        if (role !== 'admin') return
        if (!botAccess) botAccess = botsAPI.list().then((l) => l.length > 0).catch(() => true)
        let live = true
        botAccess.then((has) => live && setLocked(!has))
        return () => {
            live = false
        }
    }, [role])
    return locked
}

export function Sidebar({ onItemClick }: SidebarProps) {
    const location = useLocation()
    const navigate = useNavigate()
    const userRole = getUserRole()
    const botLocked = useBotLocked(userRole)
    const { reseller, member } = useBrand()
    // A reseller's own admins deal with their reseller, never with MIT: no
    // MIT finance bot or MIT support for them.
    const underReseller = member || (PATH_SLUG !== null && !reseller)
    const [version, setVersion] = useState('')

    useEffect(() => {
        settingsAPI.getVersion().then((data) => setVersion(data.version)).catch(() => {})
    }, [])

    const filteredItems = navigationItems.filter(item =>
        userRole && item.roles.includes(userRole) && (!item.reseller || reseller)
    )

    const handleLogout = () => {
        logout()
    }

    return (
        <div className="flex flex-col min-h-full">
            <nav className="flex-1 space-y-2 p-4">
                {filteredItems.map((item) => {
                    const Icon = item.icon
                    const isActive =
                        location.pathname === item.href ||
                        (item.href !== '/' && location.pathname.startsWith(`${item.href}/`))

                    return (
                        <Button
                            key={item.href}
                            variant={isActive ? 'default' : 'ghost'}
                            className={cn(
                                'w-full justify-start gap-3 font-bold',
                                isActive && 'bg-primary shadow-none'
                            )}
                            onClick={() => {
                                navigate(item.href)
                                onItemClick?.()
                            }}
                        >
                            <Icon className="h-4 w-4" />
                            <span>{item.label}</span>
                            {item.href === '/bots' && botLocked && <Lock className="mr-auto h-3.5 w-3.5 opacity-60" />}
                        </Button>
                    )
                })}
            </nav>

            <div className="border-t p-4 space-y-2">
                <ThemeToggleButton />

                {/* Straight to the bot rather than a dialog explaining there is
                    one — topping up is the only thing this ever led to. */}
                {!underReseller && (
                    <>
                <a
                    href={TOPUP_BOT_URL}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={onItemClick}
                    className={cn(buttonVariants({ variant: 'ghost' }), 'w-full justify-start gap-3')}
                >
                    <Zap className="h-4 w-4" />
                    <span>Finance</span>
                </a>

                <a
                    href={SUPPORT_URL}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={onItemClick}
                    className={cn(buttonVariants({ variant: 'ghost' }), 'w-full justify-start gap-3')}
                >
                    <LifeBuoy className="h-4 w-4" />
                    <span>Support</span>
                </a>

                    </>
                )}

                <Button
                    variant="ghost"
                    className="w-full justify-start gap-3 text-destructive hover:text-destructive"
                    onClick={handleLogout}
                >
                    <LogOut className="h-4 w-4" />
                    <span>Logout</span>
                </Button>

                {version && (
                    <div className="text-xs text-muted-foreground text-center pt-2 font-mono">
                        v{version}
                    </div>
                )}
            </div>
        </div>
    )
}
