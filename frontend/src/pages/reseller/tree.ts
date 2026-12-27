import type { ResellerMember } from '@/types'

/** The caller's own member (an older server's list holds nothing else). */
export function isDirect(member: ResellerMember): boolean {
    return member.direct ?? (member.depth ?? 1) <= 1
}

export interface MemberRow {
    member: ResellerMember
    /** 0 for a direct member. */
    indent: number
    /** How many admins sit right beneath this one. */
    children: number
    open: boolean
}

export function matchesMember(member: ResellerMember, query: string): boolean {
    return [member.username, member.panel, member.telegram_id?.toString()].some((field) =>
        field?.toLowerCase().includes(query)
    )
}

/**
 * The server's flat subtree as the rows to draw, each reseller's admins right
 * under it. While searching, the matches and the resellers above them are shown
 * whatever is collapsed. A member whose parent is not in the list, or one caught
 * in a loop, is still shown, at the top level.
 */
export function memberRows(members: ResellerMember[], collapsed: ReadonlySet<number>, query: string): MemberRow[] {
    const byId = new Map(members.map((m) => [m.admin_id, m]))
    const childrenOf = new Map<number, ResellerMember[]>()
    const roots: ResellerMember[] = []
    for (const m of members) {
        if (!isDirect(m) && m.parent_id !== undefined && byId.has(m.parent_id)) {
            const list = childrenOf.get(m.parent_id)
            if (list) list.push(m)
            else childrenOf.set(m.parent_id, [m])
        } else {
            roots.push(m)
        }
    }

    let wanted: Set<number> | null = null
    if (query) {
        wanted = new Set()
        for (const m of members) {
            if (!matchesMember(m, query)) continue
            let current: ResellerMember | undefined = m
            while (current && !wanted.has(current.admin_id)) {
                wanted.add(current.admin_id)
                current = isDirect(current) || current.parent_id === undefined ? undefined : byId.get(current.parent_id)
            }
        }
    }

    const rows: MemberRow[] = []
    const seen = new Set<number>()
    const skip = (m: ResellerMember) => {
        for (const child of childrenOf.get(m.admin_id) ?? []) {
            if (seen.has(child.admin_id)) continue
            seen.add(child.admin_id)
            skip(child)
        }
    }
    const visit = (m: ResellerMember, indent: number) => {
        if (seen.has(m.admin_id)) return
        seen.add(m.admin_id)
        if (wanted && !wanted.has(m.admin_id)) return
        const children = childrenOf.get(m.admin_id) ?? []
        const open = wanted !== null || !collapsed.has(m.admin_id)
        rows.push({ member: m, indent, children: children.length, open })
        if (open) children.forEach((child) => visit(child, indent + 1))
        else skip(m)
    }
    roots.forEach((m) => visit(m, 0))
    members.forEach((m) => visit(m, 0))
    return rows
}
