import { Coins } from 'lucide-react'
import { toast } from 'sonner'
import { settingsAPI, type PanelSettings } from '@/lib/api'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { CostHistoryDialog } from '../profit/CostHistoryDialog'

interface Props {
    settings: PanelSettings | null
    onSaved: (settings: PanelSettings) => void
}

export function ProfitCostCard({ onSaved }: Props) {
    const refresh = () => {
        settingsAPI.getSettings().then(onSaved).catch(() => toast.error('دریافت تنظیمات انجام نشد'))
    }
    return (
        <Card dir="rtl" lang="fa">
            <CardHeader>
                <CardTitle className="flex items-center gap-2">
                    <Coins className="h-5 w-5 text-primary" /> هزینه و سود
                </CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
                <p className="text-sm text-muted-foreground">
                    تاریخ شروع و هزینه هر گیگ را برای محاسبه سود و نمودارها تنظیم کنید.
                </p>
                <CostHistoryDialog onSaved={refresh} />
            </CardContent>
        </Card>
    )
}
