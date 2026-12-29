import { useMemo } from "react";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import type {
  NetworkOverheadTopologyHost,
  NetworkOverheadTopologyNode,
  NetworkOverheadTopologyRoute,
} from "@/lib/api";

const fa = (value: number) =>
  new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 0 }).format(value);
function normalizedKey(key: string) {
  const service = /^service:(\d+):/.exec(key);
  return service ? `server:${service[1]}` : key;
}
function displayName(host: NetworkOverheadTopologyHost) {
  return host.effective?.name ? String(host.effective.name) : host.name;
}
function nodeName(node: NetworkOverheadTopologyNode) {
  return String(
    node.effective?.name ?? node.discovered?.name ?? `نود ${node.node_id}`,
  );
}
function confidenceLabel(value: string | number | null | undefined) {
  if (typeof value === "number") return `${fa(value)}٪`;
  if (value === "high") return "زیاد";
  if (value === "medium") return "متوسط";
  if (value === "low") return "کم";
  if (value === "measured") return "اندازه‌گیری‌شده";
  return "نامشخص";
}
function routeKind(value: string | null | undefined) {
  const labels: Record<string, string> = {
    backpack_client: "کلاینت BackPack",
    backpack_server: "سرور BackPack",
    backpack_l3_dial: "تانل لایه ۳",
    backpack_kernel_peer: "تانل کرنل",
    backpack_awg_dial: "AmneziaWG",
    dokodemo: "dokodemo",
    xray_tunnel: "Xray",
    passive_correlated: "شاهد اتصال دوطرفه",
  };
  return value ? labels[value] || value : "مسیر مشاهده‌شده";
}
function serviceState(value: string | null | undefined) {
  const labels: Record<string, string> = {
    active: "سرویس فعال",
    configured: "سرویس پیکربندی‌شده",
    inactive: "سرویس غیرفعال",
    unknown: "وضعیت سرویس نامعلوم",
  };
  return value ? labels[value] || value : "وضعیت سرویس نامعلوم";
}

type GraphNode = {
  key: string;
  name: string;
  detail: string;
  lane: number;
  x: number;
  y: number;
  tone: "sky" | "violet" | "slate" | "green" | "amber";
  hint: string;
};
type EdgeGroup = {
  key: string;
  source: GraphNode;
  target: GraphNode;
  routes: NetworkOverheadTopologyRoute[];
};

export function NetworkTopologyGraph({
  hosts,
  nodes,
  routes,
  selectedRoute,
  onSelectRoute,
  onDeleteRoute,
}: {
  hosts: NetworkOverheadTopologyHost[];
  nodes: NetworkOverheadTopologyNode[];
  routes: NetworkOverheadTopologyRoute[];
  selectedRoute: string | null;
  onSelectRoute: (id: string | null) => void;
  onDeleteRoute: (route: NetworkOverheadTopologyRoute) => void;
}) {
  const { graphNodes, disconnected } = useMemo(() => {
    const rawHosts: GraphNode[] = hosts.map((host) => {
      const roles = host.roles ?? [];
      const lane = roles.includes("iran_ingress")
        ? 0
        : roles.includes("gateway")
          ? 1
          : 2;
      return {
        key: normalizedKey(host.key),
        name: displayName(host),
        detail: host.hostname || host.addresses?.[0] || "نشانی ثبت نشده",
        lane,
        x: 0,
        y: 0,
        tone:
          host.stale || host.override_stale
            ? "amber"
            : lane === 0
              ? "sky"
              : lane === 1
                ? "violet"
                : "slate",
        hint: [
          !host.agent_present ? "بدون عامل" : "",
          host.stale ? "داده قدیمی" : "",
          host.override_stale ? "اختلاف override" : "",
        ]
          .filter(Boolean)
          .join(" · "),
      };
    });
    const rawNodes: GraphNode[] = nodes.map((node) => ({
      key: normalizedKey(node.key),
      name: nodeName(node),
      detail: `${node.panel_name || "پنل نامشخص"} · ${String(node.effective?.address ?? node.discovered?.address ?? "بدون نشانی")}`,
      lane: 3,
      x: 0,
      y: 0,
      tone: node.stale || node.override_stale ? "amber" : "green",
      hint: [
        node.match_status === "matched"
          ? `متصل به سرور ${node.matched_server_id}`
          : "",
        node.match_status && node.match_status !== "matched"
          ? node.match_reason || node.match_status
          : "",
        node.stale ? "داده قدیمی" : "",
        node.override_stale ? "اختلاف override" : "",
      ]
        .filter(Boolean)
        .join(" · "),
    }));
    const known = new Map(
      [...rawHosts, ...rawNodes].map((node) => [node.key, node] as const),
    );
    const used = new Set<string>();
    for (const route of routes) {
      if (route.source_key) used.add(normalizedKey(route.source_key));
      if (route.target_key) used.add(normalizedKey(route.target_key));
    }
    const external = new Map<string, GraphNode>();
    for (const route of routes) {
      const target = route.target_key ? normalizedKey(route.target_key) : "";
      if (target && known.has(target)) continue;
      if (!route.remote_address) continue;
      const key = `external:${route.remote_address}:${route.remote_port ?? "?"}`;
      if (!external.has(key)) {
        const node: GraphNode = {
          key,
          name: route.remote_address,
          detail: `پورت ${route.remote_port ?? "نامشخص"} · مقصد بیرونی`,
          lane: 4,
          x: 0,
          y: 0,
          tone: "amber",
          hint: "مقصد با موجودی سرورها تطبیق ندارد",
        };
        external.set(key, node);
        used.add(key);
      }
    }
    const all = [...rawHosts, ...rawNodes, ...external.values()];
    const active = all.filter((node) => used.has(node.key));
    const detached = all.filter((node) => !used.has(node.key));
    const activeLaneIds = [...new Set(active.map((node) => node.lane))].sort(
      (a, b) => a - b,
    );
    const laneX = new Map(
      activeLaneIds.map((lane, index) => [lane, 115 + index * 250]),
    );
    const placed = activeLaneIds.flatMap((lane) =>
      active
        .filter((node) => node.lane === lane)
        .sort((a, b) => a.name.localeCompare(b.name, "fa"))
        .map((node, row) => ({
          ...node,
          x: laneX.get(lane)!,
          y: 100 + row * 92,
        })),
    );
    return {
      graphNodes: placed,
      disconnected: detached,
    };
  }, [hosts, nodes, routes]);

  const lanes = useMemo(() => {
    const ids = [...new Set(graphNodes.map((node) => node.lane))].sort(
      (a, b) => a - b,
    );
    const names: Record<number, string> = {
      0: "ورودی ایران",
      1: "گیت‌وی",
      2: "سرورهای مسیر",
      3: "نودهای پنل",
      4: "مقصد بیرونی",
    };
    return ids.map((id) => ({ id, name: names[id] }));
  }, [graphNodes]);
  const edgeGroups = useMemo(() => {
    const byKey = new Map(graphNodes.map((node) => [node.key, node] as const));
    const groups = new Map<string, EdgeGroup>();
    for (const route of routes) {
      const source = byKey.get(normalizedKey(route.source_key || ""));
      const targetKey = route.target_key ? normalizedKey(route.target_key) : "";
      const externalKey = route.remote_address
        ? `external:${route.remote_address}:${route.remote_port ?? "?"}`
        : "";
      const target = byKey.get(targetKey) || byKey.get(externalKey);
      if (!source || !target) continue;
      const key = `${source.key}→${target.key}`;
      const existing = groups.get(key);
      if (existing) existing.routes.push(route);
      else groups.set(key, { key, source, target, routes: [route] });
    }
    return [...groups.values()];
  }, [graphNodes, routes]);
  const height = Math.max(320, ...graphNodes.map((node) => node.y + 100));
  const focusedGroup = edgeGroups.find((group) =>
    group.routes.some((route) => route.id === selectedRoute),
  );
  const disconnectedHosts = disconnected.filter((node) => node.lane < 3);
  const disconnectedNodes = disconnected.filter((node) => node.lane === 3);

  const edgeDetails = (group: EdgeGroup) => {
    const selected = group.routes.some((route) => route.id === selectedRoute);
    const protocols = [
      ...new Set(group.routes.map((route) => route.protocol || "نامشخص")),
    ];
    return (
      <details
        key={group.key}
        className={`rounded-xl border bg-card ${selected ? "border-amber-500 ring-1 ring-amber-500/30" : "border-border"}`}
      >
        <summary className="cursor-pointer list-none p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <bdi className="min-w-0 flex-1 truncate pf-caption font-black">
              {group.source.name} <span className="text-primary">→</span>{" "}
              {group.target.name}
            </bdi>
            <span className="pf-caption text-muted-foreground">
              {fa(group.routes.length)} مسیر · {protocols.join("، ")}
            </span>
          </div>
          <div className="mt-1 truncate pf-caption text-muted-foreground">
            {group.source.detail} → {group.target.detail}
          </div>
        </summary>
        <div className="divide-y divide-border border-t border-border">
          {group.routes.map((route) => (
            <div
              key={route.id}
              className={`flex flex-col gap-2 p-3 md:flex-row md:items-center md:justify-between ${route.id === selectedRoute ? "bg-amber-500/5" : ""}`}
            >
              <button
                type="button"
                className="min-w-0 text-right"
                onClick={() =>
                  onSelectRoute(route.id === selectedRoute ? null : route.id)
                }
              >
                <span className="flex flex-wrap items-center gap-x-3 gap-y-1 pf-caption font-bold">
                  <bdi dir="ltr">
                    {route.local_port ?? "—"} → {route.remote_port ?? "—"}
                  </bdi>
                  <bdi dir="ltr">{route.protocol || "انتقال نامشخص"}</bdi>
                  <span>
                    {route.mode === "manual" ? "دستی" : "مشاهده‌شده"}
                    {route.stale ? " · قدیمی" : ""}
                  </span>
                  <span>اطمینان {confidenceLabel(route.confidence)}</span>
                </span>
                <span className="mt-1 block break-words pf-caption text-muted-foreground">
                  {route.confidence_note || ""}
                  {route.evidence ? ` · شاهد: ${route.evidence}` : ""}
                  {route.resolution_reason
                    ? ` · دلیل تطبیق: ${route.resolution_reason}`
                    : ""}
                </span>
                <span className="mt-1 block break-words text-[11px] text-muted-foreground">
                  {routeKind(route.kind)} · {serviceState(route.service_state)}
                  {route.resolution_status
                    ? ` · نتیجه: ${route.resolution_status}`
                    : ""}
                </span>
              </button>
              {route.mode === "manual" && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => onDeleteRoute(route)}
                  className="shrink-0 gap-1 self-end text-destructive md:self-auto"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  حذف
                </Button>
              )}
            </div>
          ))}
        </div>
      </details>
    );
  };

  return (
    <section className="space-y-4" aria-label="نقشه و مسیرهای شبکه">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-muted/20 px-3 py-2 pf-caption">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span className="font-black">نمای کلی مسیرهای متصل</span>
          <span>{fa(hosts.length)} سرور</span>
          <span>{fa(nodes.length)} نود</span>
          <span>{fa(edgeGroups.length)} اتصال گروه‌بندی‌شده</span>
        </div>
        <span className="text-muted-foreground">
          {fa(disconnected.length)} گره بدون مسیر
        </span>
      </div>
      <div className="space-y-2 sm:hidden">
        {edgeGroups.map((group) => (
          <article
            key={group.key}
            className={`rounded-xl border bg-card p-3 ${group.routes.some((route) => route.id === selectedRoute) ? "border-amber-500 ring-1 ring-amber-500/30" : "border-border"}`}
          >
            <button
              type="button"
              className="w-full text-right"
              onClick={() => onSelectRoute(group.routes[0]?.id ?? null)}
            >
              <span className="flex items-center justify-between gap-2 pf-caption font-black">
                <bdi className="min-w-0 truncate">
                  {group.source.name} <span className="text-primary">→</span>{" "}
                  {group.target.name}
                </bdi>
                <span className="shrink-0 rounded-full bg-muted px-2 py-1">
                  {fa(group.routes.length)} مسیر
                </span>
              </span>
              <span className="mt-1 block truncate pf-caption text-muted-foreground">
                {group.source.detail} → {group.target.detail}
              </span>
            </button>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {group.routes.map((route) => (
                <button
                  key={route.id}
                  type="button"
                  onClick={() =>
                    onSelectRoute(route.id === selectedRoute ? null : route.id)
                  }
                  className={`rounded-md border px-2 py-1 text-[11px] ${route.id === selectedRoute ? "border-amber-500 bg-amber-500/10" : "border-border bg-muted/30"}`}
                >
                  <bdi dir="ltr">
                    {route.local_port ?? "—"} → {route.remote_port ?? "—"}
                  </bdi>{" "}
                  · {route.protocol || "—"}
                </button>
              ))}
            </div>
            <details className="mt-2 rounded-lg border border-border/70">
              <summary className="cursor-pointer px-2 py-1.5 text-[11px] font-bold text-muted-foreground">
                شواهد و وضعیت مسیرها
              </summary>
              <div className="divide-y divide-border/70 border-t border-border/70">
                {group.routes.map((route) => (
                  <div key={route.id} className="space-y-1 p-2 text-[11px]">
                    <div className="flex flex-wrap gap-x-3 gap-y-1 font-bold">
                      <span>{routeKind(route.kind)}</span>
                      <span>{serviceState(route.service_state)}</span>
                      <span>اطمینان {confidenceLabel(route.confidence)}</span>
                      {route.stale && (
                        <span className="text-amber-700">داده قدیمی</span>
                      )}
                    </div>
                    <p className="break-words text-muted-foreground">
                      {route.confidence_note || ""}
                      {route.evidence ? ` · شاهد: ${route.evidence}` : ""}
                      {route.resolution_reason
                        ? ` · دلیل تطبیق: ${route.resolution_reason}`
                        : ""}
                    </p>
                    {route.mode === "manual" && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onDeleteRoute(route)}
                        className="h-7 gap-1 px-2 text-destructive"
                      >
                        <Trash2 className="h-3 w-3" />
                        حذف مسیر
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            </details>
          </article>
        ))}
        {!edgeGroups.length && (
          <p className="rounded-xl border border-dashed p-4 text-center pf-caption text-muted-foreground">
            مسیر جهت‌داری برای نمایش وجود ندارد.
          </p>
        )}
      </div>
      {graphNodes.length > 0 && (
        <div
          dir="ltr"
          className="hidden overflow-x-auto rounded-2xl border border-border bg-background sm:block"
        >
          <div
            className="relative mx-auto"
            style={{ width: Math.max(680, lanes.length * 250 + 30), height }}
          >
            <div
              className="absolute inset-x-0 top-3 flex justify-around text-center pf-caption font-black text-muted-foreground"
              aria-hidden
            >
              {lanes.map((lane) => (
                <span key={lane.id} className="w-[220px]">
                  {lane.name}
                </span>
              ))}
            </div>
            <svg
              className="pointer-events-none absolute inset-0 h-full w-full"
              viewBox={`0 0 ${Math.max(680, lanes.length * 250 + 30)} ${height}`}
              preserveAspectRatio="none"
              aria-label="نمودار جهت‌دار توپولوژی"
            >
              <defs>
                <marker
                  id="topology-route-arrow"
                  markerWidth="8"
                  markerHeight="8"
                  refX="6"
                  refY="3"
                  orient="auto"
                >
                  <path
                    d="M0 0 L0 6 L7 3 z"
                    fill="currentColor"
                    className="text-primary"
                  />
                </marker>
                <marker
                  id="topology-route-arrow-active"
                  markerWidth="8"
                  markerHeight="8"
                  refX="6"
                  refY="3"
                  orient="auto"
                >
                  <path
                    d="M0 0 L0 6 L7 3 z"
                    fill="currentColor"
                    className="text-amber-500"
                  />
                </marker>
              </defs>
              {edgeGroups.map((group) => {
                const { source, target, routes: members } = group;
                const forward = source.x <= target.x;
                const sx = source.x + (forward ? 100 : -100);
                const tx = target.x + (forward ? -100 : 100);
                const mid = (sx + tx) / 2;
                const route =
                  members.find((item) => item.id === selectedRoute) ||
                  members[0];
                const selected = members.some(
                  (item) => item.id === selectedRoute,
                );
                const stale = members.some((item) => item.stale);
                const bend = Math.max(
                  -35,
                  Math.min(35, (target.y - source.y) * 0.18),
                );
                const path = `M ${sx} ${source.y} C ${mid} ${source.y + bend}, ${mid} ${target.y - bend}, ${tx} ${target.y}`;
                return (
                  <g key={group.key}>
                    <path
                      d={path}
                      fill="none"
                      stroke="currentColor"
                      className={
                        selected
                          ? "text-amber-500"
                          : stale
                            ? "text-amber-500/50"
                            : "text-primary/45"
                      }
                      strokeWidth={
                        selected
                          ? 4
                          : Math.min(
                              3.2,
                              1.7 + Math.log2(members.length + 1) * 0.45,
                            )
                      }
                      strokeDasharray={
                        members.every((item) => item.mode === "manual")
                          ? "7 5"
                          : undefined
                      }
                      markerEnd={`url(#topology-route-arrow${selected ? "-active" : ""})`}
                      vectorEffect="non-scaling-stroke"
                    />
                    <path
                      d={path}
                      fill="none"
                      stroke="transparent"
                      strokeWidth="16"
                      className="pointer-events-auto cursor-pointer"
                      role="button"
                      tabIndex={0}
                      aria-label={`${members.length} مسیر از ${source.name} به ${target.name}`}
                      onClick={() => onSelectRoute(selected ? null : route.id)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          onSelectRoute(selected ? null : route.id);
                        }
                      }}
                    >
                      <title>
                        {members.length} مسیر ·{" "}
                        {route.protocol || "انتقال نامشخص"}
                      </title>
                    </path>
                    {members.length > 1 && (
                      <g
                        transform={`translate(${mid} ${(source.y + target.y) / 2})`}
                        aria-hidden="true"
                      >
                        <circle
                          r="12"
                          className="fill-background stroke-border"
                        />
                        <text
                          textAnchor="middle"
                          dominantBaseline="central"
                          className="fill-foreground"
                          fontSize="10"
                        >
                          {fa(members.length)}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}
            </svg>
            {graphNodes.map((node) => {
              const involved =
                focusedGroup?.source.key === node.key ||
                focusedGroup?.target.key === node.key;
              const tone = {
                sky: "border-sky-500/40 bg-sky-500/5",
                violet: "border-violet-500/40 bg-violet-500/5",
                slate: "border-border bg-card",
                green: "border-emerald-500/40 bg-emerald-500/5",
                amber: "border-amber-500/40 bg-amber-500/5",
              }[node.tone];
              return (
                <button
                  key={node.key}
                  type="button"
                  className={`absolute z-10 flex h-[68px] w-[200px] flex-col justify-center rounded-xl border px-3 text-left shadow-sm transition hover:shadow-md ${tone} ${involved ? "ring-2 ring-amber-500/50" : ""}`}
                  style={{ left: node.x - 100, top: node.y - 34 }}
                  aria-label={`${node.name}، ${node.detail}`}
                  onClick={() => {
                    const group = edgeGroups.find(
                      (item) =>
                        item.source.key === node.key ||
                        item.target.key === node.key,
                    );
                    onSelectRoute(group?.routes[0]?.id ?? null);
                  }}
                >
                  <span className="block truncate pf-caption font-black text-foreground">
                    {node.name}
                  </span>
                  <span
                    className="mt-0.5 block truncate pf-caption text-muted-foreground"
                    dir="auto"
                  >
                    {node.detail}
                  </span>
                  {node.hint && (
                    <span
                      className="mt-0.5 block truncate text-[10px] font-bold text-amber-700"
                      dir="auto"
                    >
                      {node.hint}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      )}
      {focusedGroup && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3 pf-caption">
          برجسته‌شده:{" "}
          <bdi>
            {focusedGroup.source.name} → {focusedGroup.target.name}
          </bdi>{" "}
          · {fa(focusedGroup.routes.length)} مسیر موازی
        </div>
      )}
      {edgeGroups.length > 0 && (
        <div className="hidden space-y-2 sm:block">
          <h3 className="pf-body font-black">جزئیات اتصال‌ها و پورت‌ها</h3>
          {edgeGroups.map(edgeDetails)}
        </div>
      )}
      {(disconnectedHosts.length > 0 || disconnectedNodes.length > 0) && (
        <details className="rounded-xl border border-border bg-muted/10">
          <summary className="cursor-pointer list-none p-3 pf-caption font-black">
            سرورها و نودهای بدون مسیر ·{" "}
            {fa(disconnectedHosts.length + disconnectedNodes.length)}
          </summary>
          <div className="grid gap-2 border-t border-border p-3 sm:grid-cols-2 lg:grid-cols-3">
            {[...disconnectedHosts, ...disconnectedNodes].map((node) => (
              <div
                key={node.key}
                className="min-w-0 rounded-lg border border-dashed border-border bg-card p-3"
              >
                <b className="block truncate pf-caption">{node.name}</b>
                <span className="mt-1 block truncate pf-caption text-muted-foreground">
                  {node.detail}
                </span>
                <span className="mt-1 block truncate text-[11px] font-bold text-amber-700">
                  {node.hint || "هیچ مسیر جهت‌داری به این گره ثبت نشده"}
                </span>
              </div>
            ))}
          </div>
        </details>
      )}
    </section>
  );
}
