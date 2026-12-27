import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import {
    Download,
    Upload,
    FileText,
    Bell,
    Trash2,
    Database,
    RotateCcw,
    Eye,
    Plus,
    Image as ImageIcon,
    Send,
    Save,
    Loader2,
    Bot,
    Server,
} from 'lucide-react'
import { superadminAPI, settingsAPI, getLogoUrl, type PanelSettings, type BackupStatus } from '@/lib/api'
import { refreshChristmas } from '@/lib/christmas'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog'
import {
    AlertDialog,
    AlertDialogAction,
    AlertDialogCancel,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogHeader,
    AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { PageLayout } from '@/components/PageLayout'
import { NodeNamesCard } from './components/NodeNamesCard'
import { BlackFridayCard } from './components/BlackFridayCard'
import { ProfitCostCard } from './components/ProfitCostCard'

interface NewsItem {
    id: number
    message: string | null
    created_at: string
    has_banner: boolean
}

export function SettingsPage() {
    const [logs, setLogs] = useState<string[]>([])
    const [logsLoading, setLogsLoading] = useState(false)
    const [backupLoading, setBackupLoading] = useState(false)
    const [showLogsModal, setShowLogsModal] = useState(false)

    // News state
    const [news, setNews] = useState<NewsItem[]>([])
    const [newsLoading, setNewsLoading] = useState(false)
    const [newNewsMessage, setNewNewsMessage] = useState('')
    const [newNewsBanner, setNewNewsBanner] = useState<File | null>(null)
    const [newNewsBannerPreview, setNewNewsBannerPreview] = useState<string | null>(null)
    const [addingNews, setAddingNews] = useState(false)
    const [newsToDelete, setNewsToDelete] = useState<number | null>(null)
    const [deletingNews, setDeletingNews] = useState(false)
    const [showNewsDialog, setShowNewsDialog] = useState(false)
    const [showAddNewsDialog, setShowAddNewsDialog] = useState(false)

    // Settings (branding + telegram backup)
    const [settings, setSettings] = useState<PanelSettings | null>(null)
    const [savingSettings, setSavingSettings] = useState(false)
    const [uploadingLogo, setUploadingLogo] = useState(false)
    const [testingTelegram, setTestingTelegram] = useState(false)
    const [backupStatus, setBackupStatus] = useState<BackupStatus>({})
    const [logoVersion, setLogoVersion] = useState(0)

    // Version
    const [version, setVersion] = useState('')

    // Bot settings
    const [savingBot, setSavingBot] = useState(false)
    const [savingBotRestart, setSavingBotRestart] = useState(false)

    useEffect(() => {
        fetchNews()
        fetchSettings()
        fetchVersion()
        const refresh = () => void settingsAPI.backupStatus().then(setBackupStatus).catch(() => {})
        refresh()
        const timer = window.setInterval(refresh, 30_000)
        return () => window.clearInterval(timer)
    }, [])

    const fetchVersion = async () => {
        try {
            const data = await settingsAPI.getVersion()
            setVersion(data.version)
        } catch (err: any) {
            console.error('Failed to fetch version:', err)
        }
    }

    const fetchSettings = async () => {
        try {
            const data = await settingsAPI.getSettings()
            setSettings(data)
        } catch (err: any) {
            console.error('Failed to fetch settings:', err)
        }
    }

    const handleSaveSettings = async () => {
        if (!settings) return
        try {
            setSavingSettings(true)
            const data = await settingsAPI.updateSettings({
                christmas_enabled: settings.christmas_enabled,
                login_title: settings.login_title,
                telegram_bot_token: settings.telegram_bot_token,
                telegram_chat_id: settings.telegram_chat_id,
                backup_enabled: settings.backup_enabled,
                backup_interval_hours: Number(settings.backup_interval_hours) || 6,
                agent_base_url: settings.agent_base_url?.trim() ?? '',
                mitseller_server: settings.mitseller_server?.trim() ?? '',
                mitseller_provision_token: settings.mitseller_provision_token?.trim() ?? '',
                mitseller_server_cert: settings.mitseller_server_cert?.trim() ?? '',
            })
            setSettings(data)
            void refreshChristmas()
            toast.success('Settings saved successfully')
        } catch (err: any) {
            toast.error(err?.message || 'Failed to save settings')
        } finally {
            setSavingSettings(false)
        }
    }

    const handleSaveBotSettings = async (restart = false) => {
        if (!settings) return
        try {
            setSavingBot(true)
            if (restart) setSavingBotRestart(true)
            const data = await settingsAPI.updateBotSettings({
                bot_enabled: settings.bot_enabled,
                bot_token: settings.bot_token,
                bot_superadmin_ids: settings.bot_superadmin_ids,
                bot_media_dir: settings.bot_media_dir,
                bot_min_gb: Number(settings.bot_min_gb) || 200,
                bot_max_gb: Number(settings.bot_max_gb) || 10000,
            })
            setSettings(data)
            toast.success(restart
                ? 'Bot settings saved. Restart the panel for changes to take effect.'
                : 'Bot settings saved successfully')
        } catch (err: any) {
            toast.error(err?.message || 'Failed to save bot settings')
        } finally {
            setSavingBot(false)
            setSavingBotRestart(false)
        }
    }

    const handleLogoUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
        const file = event.target.files?.[0]
        if (!file) return
        try {
            setUploadingLogo(true)
            await settingsAPI.uploadLogo(file)
            setLogoVersion((v) => v + 1)
            await fetchSettings()
            toast.success('Logo updated successfully')
        } catch (err: any) {
            toast.error(err?.message || 'Failed to upload logo')
        } finally {
            setUploadingLogo(false)
            event.target.value = ''
        }
    }

    const handleTestTelegram = async () => {
        try {
            setTestingTelegram(true)
            const message = await settingsAPI.testTelegram()
            toast.success(message)
        } catch (err: any) {
            toast.error(err?.message || 'Failed to send test backup')
        } finally {
            setTestingTelegram(false)
            void settingsAPI.backupStatus().then(setBackupStatus).catch(() => {})
        }
    }

    const fetchNews = async () => {
        try {
            setNewsLoading(true)
            const newsData = await superadminAPI.getNews()
            setNews(newsData)
        } catch (err: any) {
            console.error('Failed to fetch news:', err)
            toast.error(err?.message || 'Failed to fetch news')
        } finally {
            setNewsLoading(false)
        }
    }

    const fetchLogs = async () => {
        try {
            setLogsLoading(true)
            const logsData = await superadminAPI.getLogs()
            setLogs(logsData)
        } catch (err: any) {
            console.error('Failed to fetch logs:', err)
            toast.error(err?.message || 'Failed to fetch logs')
        } finally {
            setLogsLoading(false)
        }
    }

    const handleDownloadBackup = async () => {
        try {
            setBackupLoading(true)
            const blob = await superadminAPI.downloadBackup()
            const url = window.URL.createObjectURL(blob)
            const a = document.createElement('a')
            a.href = url
            a.download = `backup-${new Date().toISOString().split('T')[0]}.zip`
            document.body.appendChild(a)
            a.click()
            window.setTimeout(() => window.URL.revokeObjectURL(url), 30_000)
            document.body.removeChild(a)
        } catch (err: any) {
            console.error('Failed to download backup:', err)
            toast.error(err?.message || 'Failed to download backup')
        } finally {
            setBackupLoading(false)
        }
    }

    const handleAddNews = async () => {
        if (!newNewsMessage.trim() && !newNewsBanner) {
            toast.error('Add a message, a banner image, or both')
            return
        }

        try {
            setAddingNews(true)
            await superadminAPI.addNews(newNewsMessage.trim(), newNewsBanner)
            resetNewsForm()
            fetchNews()
        } catch (err: any) {
            console.error('Failed to add news:', err)
            toast.error(err?.message || 'Failed to add news')
        } finally {
            setAddingNews(false)
        }
    }

    const resetNewsForm = () => {
        setNewNewsMessage('')
        setNewNewsBanner(null)
        if (newNewsBannerPreview) URL.revokeObjectURL(newNewsBannerPreview)
        setNewNewsBannerPreview(null)
    }

    const handleNewsBannerChange = (e: React.ChangeEvent<HTMLInputElement>) => {
        const file = e.target.files?.[0] || null
        if (newNewsBannerPreview) URL.revokeObjectURL(newNewsBannerPreview)
        setNewNewsBanner(file)
        setNewNewsBannerPreview(file ? URL.createObjectURL(file) : null)
    }

    const handleDeleteNews = async () => {
        if (!newsToDelete) return

        try {
            setDeletingNews(true)
            await superadminAPI.deleteNews(newsToDelete)
            setNewsToDelete(null)
            fetchNews()
        } catch (err: any) {
            console.error('Failed to delete news:', err)
            toast.error(err?.message || 'Failed to delete news')
        } finally {
            setDeletingNews(false)
        }
    }

    return (
        <PageLayout
            header={
                <div className="p-4 md:p-6 pb-0">
                    <div className="flex items-center gap-3">
                        <div>
                            <h1 className="text-2xl md:text-3xl font-bold tracking-tight">Settings</h1>
                            <p className="text-muted-foreground">Manage database, logs, and configuration</p>
                        </div>
                        {version && (
                            <Badge variant="secondary" className="text-xs font-mono">
                                v{version}
                            </Badge>
                        )}
                    </div>
                </div>
            }
        >
            <div className="space-y-6 p-4 md:p-6 max-w-full overflow-x-hidden">
            {/* 4 Main Boxes */}
            <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-2">
                {/* Backup Box */}
                <Card>
                    <CardHeader>
                        <CardTitle className="flex items-center gap-2">
                            <Database className="h-5 w-5 text-primary" />
                            Database Backup
                        </CardTitle>
                    </CardHeader>
                    <CardContent>
                        <p className="text-sm text-muted-foreground mb-4">
                            Download a passwordless ZIP backup of the current database. It contains panel secrets, so store the file securely. Import it with Install from backup on a fresh installation.
                        </p>
                        <Button
                            onClick={handleDownloadBackup}
                            disabled={backupLoading}
                            className="w-full bg-primary hover:bg-primary/90 text-primary-foreground"
                        >
                            <Download className="mr-2 h-4 w-4" />
                            {backupLoading ? 'Downloading...' : 'Download Backup'}
                        </Button>
                    </CardContent>
                </Card>

                {/* Restore Box */}
                <Card>
                    <CardHeader>
                        <CardTitle className="flex items-center gap-2">
                            <RotateCcw className="h-5 w-5 text-primary" />
                            Database Restore
                        </CardTitle>
                    </CardHeader>
                    <CardContent>
                        <p className="text-sm text-muted-foreground mb-4">
                            Use Install from backup in the terminal installer to import a database backup on a fresh installation.
                        </p>
                    </CardContent>
                </Card>

                {/* Logs Box */}
                <Card>
                    <CardHeader>
                        <CardTitle className="flex items-center gap-2">
                            <FileText className="h-5 w-5 text-primary" />
                            Application Logs
                        </CardTitle>
                    </CardHeader>
                    <CardContent>
                        <p className="text-sm text-muted-foreground mb-4">
                            View the latest application logs.
                        </p>
                        <Button
                            onClick={() => {
                                fetchLogs()
                                setShowLogsModal(true)
                            }}
                            disabled={logsLoading}
                            className="w-full bg-primary hover:bg-primary/90 text-primary-foreground"
                        >
                            <Eye className="mr-2 h-4 w-4" />
                            {logsLoading ? 'Loading...' : 'Show Logs'}
                        </Button>
                    </CardContent>
                </Card>

                {/* News Box */}
                <Card>
                    <CardHeader>
                        <CardTitle className="flex items-center gap-2">
                            <Bell className="h-5 w-5 text-primary" />
                            News Management
                        </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-2">
                        <p className="text-sm text-muted-foreground">
                            Manage system news and announcements.
                        </p>
                        <div className="flex gap-2">
                            <Button
                                onClick={() => {
                                    fetchNews()
                                    setShowNewsDialog(true)
                                }}
                                disabled={newsLoading}
                                className="flex-1 bg-primary hover:bg-primary/90 text-primary-foreground"
                            >
                                <Eye className="mr-2 h-4 w-4" />
                                {newsLoading ? 'Loading...' : 'Show News'}
                            </Button>
                            <Button
                                onClick={() => setShowAddNewsDialog(true)}
                                className="flex-1 bg-primary hover:bg-primary/90 text-primary-foreground"
                            >
                                <Plus className="mr-2 h-4 w-4" />
                                Create News
                            </Button>
                        </div>
                    </CardContent>
                </Card>
            </div>

            {/* Temporary seasonal theme */}
            <BlackFridayCard settings={settings} onSaved={setSettings} />

            {/* What a GB costs, for the profit report */}
            <ProfitCostCard settings={settings} onSaved={setSettings} />

            {/* Branding + Telegram Backup */}
            <div className="grid gap-6 md:grid-cols-2">
                {/* Branding */}
                <Card>
                    <CardHeader>
                        <CardTitle className="flex items-center gap-2">
                            <ImageIcon className="h-5 w-5 text-primary" />
                            Login Branding
                        </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-4">
                        <label className="flex items-center gap-2 text-sm font-medium">
                            <input
                                type="checkbox"
                                className="h-4 w-4"
                                checked={!!settings?.christmas_enabled}
                                disabled={!settings}
                                onChange={(e) => settings && setSettings({ ...settings, christmas_enabled: e.target.checked })}
                            />
                            Christmas theme
                        </label>
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Login page title</label>
                            <Input
                                placeholder="MIT Panel"
                                value={settings?.login_title ?? ''}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, login_title: e.target.value })
                                }
                                disabled={!settings}
                            />
                        </div>
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Monitoring agent URL</label>
                            <Input
                                placeholder={window.location.origin + '/dashboard'}
                                value={settings?.agent_base_url ?? ''}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, agent_base_url: e.target.value })
                                }
                                disabled={!settings}
                            />
                            <p className="text-xs text-muted-foreground">
                                The address monitored servers send their metrics to, used in the
                                install command. Leave empty to use whichever domain you opened the
                                panel on — set it when one of your domains is reachable from those
                                servers and another isn't.
                            </p>
                        </div>
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Login logo</label>
                            <div className="flex items-center gap-3 flex-wrap">
                                {settings?.has_logo && (
                                    <img
                                        src={getLogoUrl(true) + '&v=' + logoVersion}
                                        alt="logo"
                                        className="h-12 w-auto rounded border bg-muted p-1"
                                    />
                                )}
                                <Button
                                    onClick={() => document.getElementById('logo-file-input')?.click()}
                                    disabled={uploadingLogo}
                                    variant="outline"
                                >
                                    <Upload className="mr-2 h-4 w-4" />
                                    {uploadingLogo ? 'Uploading...' : 'Upload Logo'}
                                </Button>
                                <Input
                                    id="logo-file-input"
                                    type="file"
                                    accept="image/*"
                                    onChange={handleLogoUpload}
                                    className="hidden"
                                />
                            </div>
                            <p className="text-xs text-muted-foreground">
                                PNG/JPG. Shown on the login page.
                            </p>
                        </div>
                    </CardContent>
                </Card>

                {/* Telegram Backup */}
                <Card>
                    <CardHeader>
                        <CardTitle className="flex items-center gap-2">
                            <Send className="h-5 w-5 text-primary" />
                            Telegram Backup
                        </CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-4">
                        <label className="flex items-center gap-2 text-sm font-medium">
                            <input
                                type="checkbox"
                                className="h-4 w-4"
                                checked={!!settings?.backup_enabled}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, backup_enabled: e.target.checked })
                                }
                            />
                            Enable automatic backup
                        </label>
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Bot token</label>
                            <Input
                                placeholder="123456:ABC-DEF..."
                                value={settings?.telegram_bot_token ?? ''}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, telegram_bot_token: e.target.value })
                                }
                            />
                        </div>
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Chat ID (numeric)</label>
                            <Input
                                placeholder="123456789"
                                value={settings?.telegram_chat_id ?? ''}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, telegram_chat_id: e.target.value })
                                }
                            />
                        </div>
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Interval (hours)</label>
                            <Input
                                type="number"
                                min={1}
                                value={settings?.backup_interval_hours ?? 6}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, backup_interval_hours: Number(e.target.value) })
                                }
                            />
                        </div>
                        <div role="status" className="text-sm text-muted-foreground">
                            {backupStatus.last_sent_at
                                ? `Last successful Telegram backup: ${new Date(backupStatus.last_sent_at * 1000).toLocaleString()}`
                                : 'No successful Telegram backup recorded'}
                            {typeof backupStatus.size_bytes === 'number' && (
                                <p>Latest archive size: {(backupStatus.size_bytes / 1_000_000).toFixed(1)} MB</p>
                            )}
                            {backupStatus.oversized && (
                                <p>This archive exceeded the standard upload size and required the large-file upload method.</p>
                            )}
                            <p>Telegram ZIP backups are passwordless and contain panel secrets. Keep the backup and Telegram chat private.</p>
                            {backupStatus.message && <p>{backupStatus.message}</p>}
                        </div>
                        <Button
                            onClick={handleTestTelegram}
                            disabled={testingTelegram}
                            variant="outline"
                            className="w-full"
                        >
                            <Send className="mr-2 h-4 w-4" />
                            {testingTelegram ? 'Sending...' : 'Send test backup now'}
                        </Button>
                    </CardContent>
                </Card>
            </div>

            {/* mit-seller: where new bots are installed from */}
            <Card>
                <CardHeader>
                    <CardTitle className="flex items-center gap-2">
                        <Server className="h-5 w-5 text-primary" />
                        mit-seller server
                    </CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                    <p className="text-sm text-muted-foreground">
                        The mit-seller server installs the sales bots this panel manages. Run{' '}
                        <code>bash install.sh provisioner-setup</code> there, then paste the three
                        values it prints. Nothing is provisioned until all three are set.
                    </p>
                    <div className="space-y-2">
                        <label className="text-sm font-medium">Server address</label>
                        <Input
                            dir="ltr"
                            placeholder="localhost"
                            value={settings?.mitseller_server ?? ''}
                            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                settings && setSettings({ ...settings, mitseller_server: e.target.value })
                            }
                            disabled={!settings}
                        />
                        <p className="text-xs text-muted-foreground">
                            Its address, or localhost when mit-seller runs on this same server.
                        </p>
                    </div>
                    <div className="space-y-2">
                        <label className="text-sm font-medium">Provisioning token</label>
                        <Input
                            dir="ltr"
                            type="password"
                            autoComplete="off"
                            placeholder="64 hex characters"
                            value={settings?.mitseller_provision_token ?? ''}
                            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                settings && setSettings({ ...settings, mitseller_provision_token: e.target.value })
                            }
                            disabled={!settings}
                        />
                    </div>
                    <div className="space-y-2">
                        <label className="text-sm font-medium">Server certificate (PEM)</label>
                        <Textarea
                            dir="ltr"
                            rows={5}
                            placeholder="-----BEGIN CERTIFICATE-----"
                            value={settings?.mitseller_server_cert ?? ''}
                            onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) =>
                                settings && setSettings({ ...settings, mitseller_server_cert: e.target.value })
                            }
                            disabled={!settings}
                        />
                        <p className="text-xs text-muted-foreground">
                            The panel trusts this certificate and nothing else. It is what makes
                            sending a bot token to a bare address safe.
                        </p>
                    </div>
                </CardContent>
            </Card>

            {/* Top-up Bot Settings */}
            <Card>
                <CardHeader>
                    <CardTitle className="flex items-center gap-2">
                        <Bot className="h-5 w-5 text-primary" />
                        Top-up Bot
                    </CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                    <p className="text-sm text-muted-foreground">
                        Telegram bot for managing reseller traffic purchases, wallets, and invoicing. Runs inside the panel process. The <strong>Telegram Backup</strong> card above is a separate bot that sends periodic database snapshots.
                    </p>
                    <label className="flex items-center gap-2 text-sm font-medium">
                        <input
                            type="checkbox"
                            className="h-4 w-4"
                            checked={!!settings?.bot_enabled}
                            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                settings && setSettings({ ...settings, bot_enabled: e.target.checked })
                            }
                        />
                        Enable top-up bot
                    </label>
                    <div className="space-y-2">
                        <label className="text-sm font-medium">Bot Token</label>
                        <Input
                            type="password"
                            placeholder="123456:ABC-DEF..."
                            value={settings?.bot_token ?? ''}
                            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                settings && setSettings({ ...settings, bot_token: e.target.value })
                            }
                        />
                    </div>
                    <div className="space-y-2">
                        <label className="text-sm font-medium">Superadmin Telegram IDs (comma-separated)</label>
                        <Input
                            placeholder="123456789,987654321"
                            value={settings?.bot_superadmin_ids ?? ''}
                            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                settings && setSettings({ ...settings, bot_superadmin_ids: e.target.value })
                            }
                        />
                        <p className="text-xs text-muted-foreground">
                            Comma-separated list of Telegram user IDs with full bot control.
                        </p>
                    </div>
                    <div className="grid gap-4 md:grid-cols-3">
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Media Directory</label>
                            <Input
                                placeholder="data/bot_media"
                                value={settings?.bot_media_dir ?? ''}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, bot_media_dir: e.target.value })
                                }
                            />
                        </div>
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Min GB (per purchase)</label>
                            <Input
                                type="number"
                                min={1}
                                value={settings?.bot_min_gb ?? 200}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, bot_min_gb: Number(e.target.value) })
                                }
                            />
                        </div>
                        <div className="space-y-2">
                            <label className="text-sm font-medium">Max GB (per purchase)</label>
                            <Input
                                type="number"
                                min={1}
                                value={settings?.bot_max_gb ?? 10000}
                                onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                                    settings && setSettings({ ...settings, bot_max_gb: Number(e.target.value) })
                                }
                            />
                        </div>
                    </div>
                    <div className="flex gap-2">
                        <Button
                            onClick={() => handleSaveBotSettings(false)}
                            disabled={savingBot || !settings}
                            variant="outline"
                        >
                            {savingBot && !savingBotRestart ? (
                                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                            ) : (
                                <Save className="mr-2 h-4 w-4" />
                            )}
                            {savingBot && !savingBotRestart ? 'Saving...' : 'Save Bot Settings'}
                        </Button>
                        <Button
                            onClick={() => handleSaveBotSettings(true)}
                            disabled={savingBot || !settings}
                            className="bg-primary hover:bg-primary/90 text-primary-foreground"
                        >
                            {savingBotRestart ? (
                                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                            ) : (
                                <Save className="mr-2 h-4 w-4" />
                            )}
                            {savingBotRestart ? 'Saving...' : 'Save & Restart'}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <div className="flex justify-end">
                <Button
                    onClick={handleSaveSettings}
                    disabled={savingSettings || !settings}
                    className="bg-primary hover:bg-primary/90 text-primary-foreground"
                >
                    {savingSettings ? (
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    ) : (
                        <Save className="mr-2 h-4 w-4" />
                    )}
                    {savingSettings ? 'Saving...' : 'Save Settings'}
                </Button>
            </div>

            {/* Custom names for the nodes admins see on their Analytics page. */}
            <NodeNamesCard />

            {/* Logs Modal */}
            <Dialog open={showLogsModal} onOpenChange={setShowLogsModal}>
                <DialogContent className="max-w-2xl">
                    <DialogHeader>
                        <DialogTitle>Application Logs</DialogTitle>
                        <DialogDescription>
                            Latest 10 application logs
                        </DialogDescription>
                    </DialogHeader>
                    <div className="space-y-3">
                        <Button
                            onClick={fetchLogs}
                            disabled={logsLoading}
                            size="sm"
                            className="w-full bg-primary hover:bg-primary/90 text-primary-foreground"
                        >
                            <RotateCcw className="mr-2 h-4 w-4" />
                            {logsLoading ? 'Refreshing...' : 'Refresh Logs'}
                        </Button>
                        <div className="bg-muted p-4 rounded-md max-h-96 overflow-y-auto border">
                            {logs.length > 0 ? (
                                <pre className="text-xs whitespace-pre-wrap font-mono">
                                    {logs.join('\n')}
                                </pre>
                            ) : (
                                <p className="text-sm text-muted-foreground">No logs available</p>
                            )}
                        </div>
                    </div>
                </DialogContent>
            </Dialog>

            {/* News Display Modal */}
            <Dialog open={showNewsDialog} onOpenChange={setShowNewsDialog}>
                <DialogContent className="max-w-2xl">
                    <DialogHeader>
                        <DialogTitle>Current News</DialogTitle>
                        <DialogDescription>
                            All system announcements
                        </DialogDescription>
                    </DialogHeader>
                    <div className="space-y-3">
                        {news.length > 0 ? (
                            <div className="space-y-2 max-h-96 overflow-y-auto">
                                {news.map((item) => (
                                    <div
                                        key={item.id}
                                        className="p-3 bg-muted rounded-md border flex items-start justify-between gap-3"
                                    >
                                        <div className="flex-1 min-w-0">
                                            <div className="flex items-center gap-2">
                                                {item.has_banner && (
                                                    <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-semibold text-primary">
                                                        <ImageIcon className="h-3 w-3" />
                                                        Banner
                                                    </span>
                                                )}
                                                {item.message && (
                                                    <p className="text-sm break-words">{item.message}</p>
                                                )}
                                            </div>
                                            <p className="text-xs text-muted-foreground mt-1">
                                                {new Date(item.created_at).toLocaleString()}
                                            </p>
                                        </div>
                                        <Button
                                            onClick={() => setNewsToDelete(item.id)}
                                            size="sm"
                                            variant="ghost"
                                            className="shrink-0 hover:bg-destructive/10">
                                            <Trash2 className="h-4 w-4 text-red-600" />
                                        </Button>
                                    </div>
                                ))}
                            </div>
                        ) : (
                            <p className="text-sm text-muted-foreground text-center py-4">
                                No news available
                            </p>
                        )}
                    </div>
                </DialogContent>
            </Dialog>

            {/* Add News Modal */}
            <Dialog open={showAddNewsDialog} onOpenChange={setShowAddNewsDialog}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>Create News</DialogTitle>
                        <DialogDescription>
                            Add a new system announcement
                        </DialogDescription>
                    </DialogHeader>
                    <div className="space-y-4">
                        <div>
                            <label className="text-sm font-medium">
                                Message (optional if a banner is attached)
                            </label>
                            <Textarea
                                placeholder="Enter news message..."
                                value={newNewsMessage}
                                onChange={(e: React.ChangeEvent<HTMLTextAreaElement>) => setNewNewsMessage(e.target.value)}
                                className="mt-2 min-h-[100px]"
                                disabled={addingNews}
                            />
                        </div>
                        <div>
                            <label className="text-sm font-medium">Banner Image (optional)</label>
                            <div className="mt-2 space-y-2">
                                <Input
                                    type="file"
                                    accept="image/*"
                                    onChange={handleNewsBannerChange}
                                    disabled={addingNews}
                                    // Remounts when the attachment is dropped, so
                                    // picking the same file again still fires a change.
                                    key={newNewsBannerPreview ? 'banner-set' : 'banner-empty'}
                                />
                                {newNewsBannerPreview && (
                                    <div className="flex items-center gap-3">
                                        <img
                                            src={newNewsBannerPreview}
                                            alt="Banner preview"
                                            className="h-24 w-auto rounded border"
                                        />
                                        <Button
                                            type="button"
                                            variant="ghost"
                                            size="sm"
                                            onClick={() => {
                                                URL.revokeObjectURL(newNewsBannerPreview)
                                                setNewNewsBanner(null)
                                                setNewNewsBannerPreview(null)
                                            }}
                                            disabled={addingNews}
                                        >
                                            <Trash2 className="mr-1 h-4 w-4" />
                                            Remove
                                        </Button>
                                    </div>
                                )}
                            </div>
                        </div>
                        <div className="flex gap-2 justify-end">
                            <Button
                                onClick={() => {
                                    setShowAddNewsDialog(false)
                                    resetNewsForm()
                                }}
                                variant="outline"
                                disabled={addingNews}
                            >
                                Cancel
                            </Button>
                            <Button
                                onClick={handleAddNews}
                                disabled={addingNews || (!newNewsMessage.trim() && !newNewsBanner)}
                                className="bg-primary hover:bg-primary/90 text-primary-foreground"
                            >
                                <Plus className="mr-2 h-4 w-4" />
                                {addingNews ? 'Creating...' : 'Create News'}
                            </Button>
                        </div>
                    </div>
                </DialogContent>
            </Dialog>

            {/* Delete News Confirmation Dialog */}
            <AlertDialog open={!!newsToDelete} onOpenChange={() => newsToDelete && setNewsToDelete(null)}>
                <AlertDialogContent>
                    <AlertDialogHeader>
                        <AlertDialogTitle>Delete News</AlertDialogTitle>
                        <AlertDialogDescription>
                            Are you sure you want to delete this news? This action cannot be undone.
                        </AlertDialogDescription>
                    </AlertDialogHeader>
                    <div className="flex justify-end gap-3">
                        <AlertDialogCancel>Cancel</AlertDialogCancel>
                        <AlertDialogAction
                            onClick={handleDeleteNews}
                            disabled={deletingNews}
                            className="bg-red-600 hover:bg-red-700 text-white">
                            <Trash2 className="mr-2 h-4 w-4" />
                            {deletingNews ? 'Deleting...' : 'Delete'}
                        </AlertDialogAction>
                    </div>
                </AlertDialogContent>
            </AlertDialog >
        </div>
        </PageLayout>
    )
}
