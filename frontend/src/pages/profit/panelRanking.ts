export type PanelRankingMetric = 'gb_sold' | 'revenue' | 'profit'

export interface PanelRankingRow {
    username: string
    gb_sold: number
    revenue: number
    profit: number
}

/** Return the largest panels for the selected accounting metric. */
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
