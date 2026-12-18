import { Suspense, useState } from 'react'
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom'
import { ProtectedRoute } from '@/components/ProtectedRoute'
import { Sidebar } from '@/components/Sidebar'
import { BlackFridayDust } from '@/components/BlackFridayDust'
import { ChristmasDecor } from '@/components/ChristmasDecor'
import { useChristmas, useChristmasSettings } from '@/lib/christmas'
import { DecorBoundary } from '@/components/DecorBoundary'
import { BrandHeader, BrandName } from '@/components/BrandMark'
import { ResellerRoute } from '@/components/ResellerRoute'
import { lazyPage } from '@/lib/lazyPage'
import { APP_BASE } from '@/lib/base'

// Each page is its own chunk, fetched when first visited, so opening the
// panel downloads only what the current screen needs.
const LoginPage = lazyPage(() => import('@/pages/LoginPage'), 'LoginPage')
const DashboardPage = lazyPage(() => import('@/pages/DashboardPage'), 'DashboardPage')
const AnalyticsPage = lazyPage(() => import('@/pages/AnalyticsPage'), 'AnalyticsPage')
const AdminsPage = lazyPage(() => import('@/pages/AdminsPage'), 'AdminsPage')
const PanelsPage = lazyPage(() => import('@/pages/PanelsPage'), 'PanelsPage')
const SettingsPage = lazyPage(() => import('@/pages/SettingsPage'), 'SettingsPage')
const HelpPage = lazyPage(() => import('@/pages/HelpPage'), 'HelpPage')
const BotsPage = lazyPage(() => import('@/pages/BotsPage'), 'BotsPage')
const TopupBotPage = lazyPage(() => import('@/pages/TopupBotPage'), 'TopupBotPage')
const ProfitPage = lazyPage(() => import('@/pages/ProfitPage'), 'ProfitPage')
const CustomersPage = lazyPage(() => import('@/pages/CustomersPage'), 'CustomersPage')
const MonitoringPage = lazyPage(() => import('@/pages/MonitoringPage'), 'MonitoringPage')
const MyAdminsPage = lazyPage(() => import('@/pages/MyAdminsPage'), 'MyAdminsPage')
const MyPanelPage = lazyPage(() => import('@/pages/MyPanelPage'), 'MyPanelPage')
import { Menu, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { AppToaster } from '@/components/AppToaster'

// APP_BASE has no trailing slash ("/dashboard", or "/r/acme" on a reseller's
// address): React Router only strips a basename when the URL starts with it in
// full, so a trailing slash made a bare "/dashboard" match nothing and render a
// blank page. Without the slash both forms match.
const ROUTER_BASENAME = APP_BASE || '/'

function App() {
    useChristmasSettings()
    return (
        <Router basename={ROUTER_BASENAME}>
            <AppToaster />
            <Routes>
                {/* Public Routes */}
                <Route
                    path="/login"
                    element={
                        <Suspense fallback={<PageSpinner />}>
                            <LoginPage />
                        </Suspense>
                    }
                />

                {/* Protected Routes */}
                <Route
                    path="/"
                    element={
                        <ProtectedRoute>
                            <Layout>
                                <DashboardPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/analytics"
                    element={
                        <ProtectedRoute>
                            <Layout>
                                <AnalyticsPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/profit"
                    element={
                        <ProtectedRoute allowedRoles={['superadmin']}>
                            <Layout>
                                <ProfitPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/customers"
                    element={
                        <ProtectedRoute allowedRoles={['superadmin']}>
                            <Layout>
                                <CustomersPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/monitoring/:serverId?"
                    element={
                        <ProtectedRoute allowedRoles={['superadmin']}>
                            <Layout>
                                <MonitoringPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/admins"
                    element={
                        <ProtectedRoute>
                            <Layout>
                                <AdminsPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                {/* The reseller («نماینده») tier: the guard asks the server, not the token. */}
                <Route
                    path="/my-admins"
                    element={
                        <ProtectedRoute allowedRoles={['admin']}>
                            <ResellerRoute>
                                <Layout>
                                    <MyAdminsPage />
                                </Layout>
                            </ResellerRoute>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/my-panel"
                    element={
                        <ProtectedRoute allowedRoles={['admin']}>
                            <ResellerRoute>
                                <Layout>
                                    <MyPanelPage />
                                </Layout>
                            </ResellerRoute>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/panels"
                    element={
                        <ProtectedRoute>
                            <Layout>
                                <PanelsPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/bots"
                    element={
                        <ProtectedRoute>
                            <Layout>
                                <BotsPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/topup-bot"
                    element={
                        <ProtectedRoute allowedRoles={['superadmin']}>
                            <Layout>
                                <TopupBotPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/settings"
                    element={
                        <ProtectedRoute>
                            <Layout>
                                <SettingsPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                <Route
                    path="/help"
                    element={
                        <ProtectedRoute>
                            <Layout>
                                <HelpPage />
                            </Layout>
                        </ProtectedRoute>
                    }
                />

                {/* Fallback */}
                <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
        </Router>
    )
}

function Layout({ children }: { children: React.ReactNode }) {
    const [sidebarOpen, setSidebarOpen] = useState(false)
    const christmas = useChristmas()

    return (
        <div className="isolate flex h-dvh w-screen bg-background overflow-hidden">
            <DecorBoundary>
                <BlackFridayDust variant="panel" />
                {christmas && <ChristmasDecor variant="panel" />}
            </DecorBoundary>
            {/* Mobile Sidebar Overlay */}
            {sidebarOpen && (
                <div
                    className="fixed inset-0 bg-black/50 z-40 md:hidden animate-in fade-in-0 duration-200"
                    onClick={() => setSidebarOpen(false)}
                />
            )}

            {/* Mobile Sidebar */}
            <aside
                className={`fixed inset-y-0 left-0 z-50 flex w-64 flex-col bg-card border-r transform transition-transform duration-[400ms] ease-drawer md:hidden ${sidebarOpen ? 'translate-x-0' : '-translate-x-full'
                    }`}
            >
                <div className="flex items-center justify-between border-b px-4 pb-4 pt-[calc(env(safe-area-inset-top)_+_1rem)]">
                    <BrandName className="font-black text-lg tracking-tight" />
                    <Button
                        variant="ghost"
                        size="icon"
                        className="h-11 w-11"
                        onClick={() => setSidebarOpen(false)}
                    >
                        <X className="h-5 w-5" />
                    </Button>
                </div>
                <div className="min-h-0 flex-1 overflow-y-auto pb-[env(safe-area-inset-bottom)]">
                    <Sidebar onItemClick={() => setSidebarOpen(false)} />
                </div>
            </aside>

            {/* Desktop Sidebar - Hidden on mobile */}
            <aside className="nx-header hidden md:flex w-64 border-r flex-col flex-shrink-0 h-dvh overflow-hidden">
                <BrandHeader />
                <div className="flex-1 overflow-y-auto">
                    <Sidebar />
                </div>
            </aside>

            {/* Main Content */}
            <div className="flex-1 flex flex-col min-w-0 h-dvh overflow-hidden">
                {/* Mobile Header with Menu Button. The band above (status bar /
                    notch) only exists in the installed app, and env() is 0 in a
                    plain browser tab, so this costs nothing there. */}
                <header className="nx-header md:hidden relative z-30 flex items-center gap-2 border-b px-4 pb-2 pt-[calc(env(safe-area-inset-top)_+_0.5rem)] shrink-0">
                    <Button
                        variant="ghost"
                        size="icon"
                        className="h-11 w-11"
                        onClick={() => setSidebarOpen(true)}
                    >
                        <Menu className="h-5 w-5" />
                    </Button>
                    <BrandName className="font-black tracking-tight" />
                </header>

                <main className="flex-1 min-h-0 flex flex-col overflow-hidden">
                    {/* The sidebar stays put while a page's chunk loads. */}
                    <Suspense fallback={<PageSpinner />}>{children}</Suspense>
                </main>
            </div>
        </div>
    )
}

function PageSpinner() {
    return (
        <div className="flex flex-1 items-center justify-center min-h-[50vh]">
            <div className="h-8 w-8 animate-spin rounded-full border-b-2 border-primary" />
        </div>
    )
}

export default App
