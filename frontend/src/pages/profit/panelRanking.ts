export type PanelRankingMetric = 'gb_sold' | 'revenue' | 'profit'

/**
 * "Largest panel" means the one that bought the most paid GB. Revenue and
 * profit are separate rankings the user switches to; they are never the
 * default, and gift GB never counts towards size.
 */
export const DEFAULT_PANEL_RANKING_METRIC: PanelRankingMetric = 'gb_sold'

export interface PanelRankingRow {
    username: string
    gb_sold: number
    revenue: number
    profit: number
}

/** Return the top panels for one metric. Each metric is ranked on its own: a
 * panel high on revenue can be low on paid GB (a higher price per GB), and the
 * other way round. */
export function rankPanels<T extends PanelRankingRow>(
    rows: readonly T[],
    metric: PanelRankingMetric,
    limit = 5,
): T[] {
    const count = Math.max(0, Math.floor(limit))
    return rows
        .filter((row) => row.username !== '—' && row[metric] !== 0)
        .slice()
        .sort((a, b) => b[metric] - a[metric] || a.username.localeCompare(b.username))
        .slice(0, count)
}
