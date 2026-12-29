import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import {
  CircleDashed,
  Clock3,
  Network,
  Plus,
  RotateCcw,
  Save,
} from "lucide-react";
import {
  monitoringAPI,
  type NetworkOverheadHostOverrideInput,
  type NetworkOverheadNodeOverrideInput,
  type NetworkOverheadTopologyRole,
  type NetworkOverheadTopologyHost,
  type NetworkOverheadTopology,
  type NetworkOverheadTopologyNode,
  type NetworkOverheadTopologyRoute,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { SectionCard } from "./profit/parts";
import { NetworkTopologyGraph } from "./NetworkTopologyGraph";

const fa = (value: number) =>
  new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 }).format(value);
const roles: NetworkOverheadTopologyRole[] = [
  "iran_ingress",
  "gateway",
  "node",
  "master",
  "mit",
  "other",
];
const roleLabel: Record<NetworkOverheadTopologyRole, string> = {
  iran_ingress: "ورودی ایران",
  gateway: "گیت‌وی",
  node: "نود",
  master: "مستر",
  mit: "MIT",
  other: "سایر",
};

function valueOf(node: NetworkOverheadTopologyNode, key: string): unknown {
  return (
    node.effective?.[key] ??
    node.discovered?.[key] ??
    (node as unknown as Record<string, unknown>)[key]
  );
}
function nodeName(node: NetworkOverheadTopologyNode): string {
  return textOf(valueOf(node, "name")) || `نود ${node.node_id}`;
}
function textOf(value: unknown): string {
  return typeof value === "string" || typeof value === "number"
    ? String(value)
    : "";
}
function evidenceText(value: unknown): string {
  if (typeof value === "string") return value;
  if (Array.isArray(value))
    return value.map(evidenceText).filter(Boolean).join("، ");
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return textOf(record.evidence ?? record.service_key ?? record.endpoint_key);
  }
  return "";
}
function quality(value: unknown): string {
  if (typeof value === "number") return `${fa(value)}٪`;
  if (value === "high") return "زیاد";
  if (value === "medium") return "متوسط";
  if (value === "low") return "کم";
  if (value === "measured") return "اندازه‌گیری‌شده";
  if (value === "missing") return "ناموجود";
  return "نامشخص";
}
function matchStatus(value: string | null | undefined): string {
  const labels: Record<string, string> = {
    matched: "تطبیق یکتا و تازه",
    unmatched: "بدون تطبیق قطعی",
    ambiguous: "چند میزبان محتمل",
    inactive: "نود غیرفعال",
    stale: "اطلاعات تطبیق قدیمی",
  };
  return value ? (labels[value] ?? value) : "وضعیت تطبیق نامعلوم";
}
function serviceState(value: string | null | undefined): string {
  const labels: Record<string, string> = {
    active: "فعال",
    configured: "پیکربندی‌شده",
    inactive: "غیرفعال",
    unknown: "نامشخص",
  };
  return value ? (labels[value] ?? value) : "نامشخص";
}
function isUnconfirmed(route: NetworkOverheadTopologyRoute) {
  return (
    route.mode === "candidate" ||
    route.resolution_status === "direction_unknown" ||
    route.resolution_status === "failover_candidate"
  );
}
function normalizedKey(key: string): string {
  const service = /^service:(\d+):/.exec(key);
  return service ? `server:${service[1]}` : key;
}
function age(value: string | null, staleAfter: number): string {
  if (!value) return "هنوز مشاهده نشده";
  const hours = Math.max(
    0,
    (Date.now() - new Date(value).getTime()) / 3_600_000,
  );
  return hours < 1
    ? "کمتر از یک ساعت"
    : `${fa(hours)} ساعت پیش${hours > staleAfter ? " · قدیمی" : ""}`;
}

function TopologyState({
  children,
  tone = "muted",
}: {
  children: ReactNode;
  tone?: "muted" | "warn";
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 pf-caption font-bold ${tone === "warn" ? "bg-amber-500/10 text-amber-700" : "bg-muted text-muted-foreground"}`}
    >
      <CircleDashed className="h-3 w-3" />
      {children}
    </span>
  );
}

export function NetworkTopologySection() {
  const [data, setData] = useState<NetworkOverheadTopology | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [selectedRoute, setSelectedRoute] = useState<string | null>(null);
  const load = useCallback(async () => {
    setBusy(true);
    setError("");
    try {
      setData(await monitoringAPI.networkOverheadTopology());
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "دریافت نقشه‌ی شبکه ناموفق بود",
      );
    } finally {
      setBusy(false);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  const nodes = useMemo(() => data?.nodes ?? [], [data?.nodes]);
  const hosts = useMemo(() => data?.hosts ?? [], [data?.hosts]);
  const paths = useMemo(
    () =>
      (data?.routes ?? []).filter(
        (r) => !r.passive && !isUnconfirmed(r) && r.source_key,
      ),
    [data?.routes],
  );
  const unconfirmed = (data?.routes ?? []).filter(
    (r) => !r.passive && isUnconfirmed(r),
  );
  const observations = (data?.routes ?? []).filter((r) => r.passive);
  const nodeStaleAfter =
    typeof data?.stale_after_hours === "number"
      ? data.stale_after_hours
      : (data?.stale_after_hours.marzban ?? 24);
  const staleHostCount = hosts.filter((host) => host.stale).length;
  const staleNodeCount = nodes.filter((node) => node.stale).length;
  const overrideConflictCount =
    hosts.filter((host) => host.override_stale).length +
    nodes.filter((node) => node.override_stale).length;
  const missingAgentCount = hosts.filter((host) => !host.agent_present).length;
  const saveNode = async (input: NetworkOverheadNodeOverrideInput) => {
    setError("");
    setNotice("");
    try {
      await monitoringAPI.saveNetworkOverheadNodeOverride(input);
      setNotice(
        `تنظیمات ${input.node_id} ذخیره شد؛ داده‌ی خودکار و override جدا نگهداری می‌شوند.`,
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "ذخیره‌ی override ناموفق بود");
    }
  };
  const resetNode = async (node: NetworkOverheadTopologyNode) => {
    setError("");
    setNotice("");
    try {
      await monitoringAPI.resetNetworkOverheadNodeOverride(
        node.panel_id,
        node.node_id,
      );
      setNotice(
        `override نود ${nodeName(node)} پاک شد و مقدار خودکار دوباره فعال است.`,
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "بازنشانی override ناموفق بود");
    }
  };
  const saveHost = async (input: NetworkOverheadHostOverrideInput) => {
    setError("");
    setNotice("");
    try {
      await monitoringAPI.saveNetworkOverheadHostOverride(input);
      setNotice(`تنظیمات سرور ${input.name || input.server_id} ذخیره شد.`);
      await load();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "ذخیره‌ی override سرور ناموفق بود",
      );
    }
  };
  const resetHost = async (host: NetworkOverheadTopologyHost) => {
    setError("");
    setNotice("");
    try {
      await monitoringAPI.resetNetworkOverheadHostOverride(host.server_id);
      setNotice(
        `override سرور ${host.name} پاک شد و داده‌ی کشف‌شده دوباره فعال است.`,
      );
      await load();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "بازنشانی override سرور ناموفق بود",
      );
    }
  };
  const addRoute = async (
    input: Parameters<typeof monitoringAPI.addNetworkOverheadRoute>[0],
  ) => {
    setError("");
    setNotice("");
    try {
      await monitoringAPI.addNetworkOverheadRoute(input);
      setNotice(
        "مسیر دستی ذخیره شد؛ به‌عنوان مسیر کشف‌شده نمایش داده نمی‌شود.",
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "ثبت مسیر دستی ناموفق بود");
    }
  };
  const deleteRoute = async (route: NetworkOverheadTopologyRoute) => {
    setError("");
    setNotice("");
    try {
      await monitoringAPI.deleteNetworkOverheadRoute(route.id);
      setNotice("مسیر دستی حذف شد.");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "حذف مسیر ناموفق بود");
    }
  };
  return (
    <SectionCard
      title="نقشه‌ی توپولوژی و مسیرها"
      subtitle="مسیرهای مشاهده‌شده از داده‌ی واقعی جدا از مسیرهای دستی نمایش داده می‌شوند"
      action={
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => void load()}
          className="gap-2"
        >
          <Network className={`h-4 w-4 ${busy ? "animate-pulse" : ""}`} />
          تازه‌سازی
        </Button>
      }
    >
      {error && (
        <div
          role="alert"
          className="mb-4 rounded-lg border border-destructive/30 bg-destructive/5 p-3 pf-caption text-destructive"
        >
          {error}
        </div>
      )}
      {notice && (
        <div
          role="status"
          className="mb-4 rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 pf-caption text-emerald-700"
        >
          {notice}
        </div>
      )}
      {!data && !error ? (
        <div className="py-10 text-center pf-body text-muted-foreground">
          در حال دریافت داده‌های توپولوژی…
        </div>
      ) : null}
      {data && (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-2 pf-caption text-muted-foreground">
            <span className="inline-flex items-center gap-1">
              <Clock3 className="h-3.5 w-3.5" />
              آخرین کشف:{" "}
              {data.discovered_at
                ? new Date(data.discovered_at).toLocaleString("fa-IR")
                : "ثبت نشده"}
            </span>
            <span>·</span>
            <span>
              پس از {fa(nodeStaleAfter)} ساعت بدون مشاهده، داده قدیمی است
            </span>
            <span>·</span>
            <span>{fa(data.sources?.length ?? 0)} منبع</span>
          </div>
          {(staleHostCount > 0 ||
            staleNodeCount > 0 ||
            overrideConflictCount > 0 ||
            missingAgentCount > 0) && (
            <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-3 pf-caption text-amber-800">
              وضعیت داده: {fa(staleHostCount)} میزبان و {fa(staleNodeCount)} نود
              قدیمی · {fa(overrideConflictCount)} اختلاف override با کشف ·{" "}
              {fa(missingAgentCount)} میزبان بدون عامل. این موارد در نقشه با
              برچسب مشخص شده‌اند.
            </div>
          )}
          <NetworkTopologyGraph
            hosts={hosts}
            nodes={nodes}
            routes={paths}
            selectedRoute={selectedRoute}
            onSelectRoute={setSelectedRoute}
            onDeleteRoute={(route) => void deleteRoute(route)}
          />
          {unconfirmed.length > 0 && (
            <details className="rounded-xl border border-border p-3">
              <summary className="cursor-pointer pf-body font-bold">
                مسیرهای جایگزین و اتصال‌های بدون جهت قطعی ·{" "}
                {fa(unconfirmed.length)}
              </summary>
              <p className="my-3 pf-caption text-muted-foreground">
                این موارد در تنظیمات پیدا شده‌اند. تا مشخص شدن مسیر عبور
                کاربران، روی نقشه فلش ندارند و در محاسبهٔ سربار استفاده نمی‌شوند.
              </p>
              <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                {unconfirmed.map((route) => {
                  const sid = Number(route.id.split(":")[1]);
                  const port = route.remote_port ?? route.local_port;
                  return (
                    <article
                      key={route.id}
                      className="min-w-0 break-words rounded-lg bg-muted/40 p-3 pf-caption"
                    >
                      <div className="flex flex-wrap justify-between gap-2">
                        <bdi>
                          {hosts.find((h) => h.server_id === sid)?.name ||
                            "میزبان نامشخص"}
                        </bdi>
                        <span>
                          {route.mode === "candidate"
                            ? "مسیر جایگزین"
                            : "جهت نامشخص"}
                          {route.stale ? " · قدیمی" : ""}
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-2">
                        <bdi dir="ltr">{route.protocol || "نامشخص"}</bdi>
                        <bdi dir="ltr">
                          {route.remote_address || "محلی"}
                          {port ? " · " + port : ""}
                        </bdi>
                        <span>{serviceState(route.service_state)}</span>
                      </div>
                    </article>
                  );
                })}
              </div>
            </details>
          )}
          {observations.length > 0 && (
            <details className="rounded-xl border border-border p-3">
              <summary className="cursor-pointer pf-body font-bold">
                شواهد اتصال · {fa(observations.length)} مشاهده ·{" "}
                {fa(
                  observations.filter(
                    (r) => r.correlation_state === "correlated",
                  ).length,
                )}{" "}
                تطبیق دوطرفه
              </summary>
              <p className="my-3 pf-caption text-muted-foreground">
                تعداد اتصال‌های TCP و رابط خروجی برای بررسی مسیر هستند. این
                اعداد در محاسبهٔ حجم و سربار جمع نمی‌شوند. تطبیق پورت به‌تنهایی
                مسیر فعال را ثابت نمی‌کند.
              </p>
              <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                {observations.map((r) => (
                  <article
                    key={r.id}
                    className="min-w-0 break-words rounded-lg bg-muted/40 p-3 pf-caption"
                  >
                    <div className="mb-2 flex flex-wrap justify-between gap-2">
                      <b>
                        {r.stale
                          ? "قدیمی"
                          : r.correlation_state === "ambiguous"
                            ? "چند تطبیق احتمالی"
                            : r.evidence_strength === "destination_listener"
                              ? "پورت مقصد تطبیق دارد"
                              : r.correlation_state === "correlated"
                                ? "تطبیق دو سمت"
                                : "مشاهدهٔ یک سمت"}
                      </b>
                      <bdi dir="ltr">{r.protocol || "—"}</bdi>
                    </div>
                    {(r.observation_sides ?? []).map((side, i) => (
                      <div
                        key={i}
                        className="mt-1 flex flex-wrap items-center gap-2"
                      >
                        <bdi>
                          {hosts.find((h) => h.server_id === side.server_id)
                            ?.name ?? fa(side.server_id)}
                        </bdi>
                        {side.interface_name && (
                          <bdi dir="ltr">{side.interface_name}</bdi>
                        )}
                        <bdi dir="ltr">
                          {side.remote_port ?? side.local_port ?? "—"}
                        </bdi>
                        {side.established_count != null && (
                          <span>{fa(side.established_count)} اتصال</span>
                        )}
                        {side.observed_at && (
                          <time dateTime={side.observed_at}>
                            {new Date(side.observed_at).toLocaleTimeString(
                              "fa-IR",
                            )}
                          </time>
                        )}
                      </div>
                    ))}
                  </article>
                ))}
              </div>
            </details>
          )}
          <details className="rounded-xl border border-border">
            <summary className="cursor-pointer list-none p-3 pf-body font-bold">
              <span className="inline-flex items-center gap-2">
                <Plus className="h-4 w-4" />
                افزودن مسیر دستی جهت‌دار
              </span>
            </summary>
            <div className="border-t border-border p-3">
              <ManualRouteForm
                endpoints={[
                  ...hosts.map((host) => ({
                    key: normalizedKey(host.key),
                    name: host.name,
                    detail: host.hostname || host.addresses[0] || "سرور",
                  })),
                  ...nodes.map((node) => ({
                    key: normalizedKey(node.key),
                    name: nodeName(node),
                    detail: node.panel_name || "پنل",
                  })),
                ]}
                onSave={addRoute}
              />
            </div>
          </details>
          <div>
            <h3 className="mb-3 pf-body font-black">
              سرورها و نقش‌های توپولوژی
            </h3>
            {hosts.length ? (
              <div className="space-y-2">
                {hosts.map((host) => (
                  <HostEditor
                    key={`${host.key}:${data.generated_at}`}
                    host={host}
                    onSave={saveHost}
                    onReset={resetHost}
                  />
                ))}
              </div>
            ) : (
              <p className="rounded-xl border border-dashed border-border p-6 text-center pf-body text-muted-foreground">
                اطلاعات میزبان سرورها در API موجود نیست.
              </p>
            )}
          </div>
          <div>
            <h3 className="mb-3 pf-body font-black">
              نودها و وضعیت خودکار / override
            </h3>
            {nodes.length ? (
              <div className="space-y-2">
                {nodes.map((node) => (
                  <NodeEditor
                    key={`${node.key}:${data.generated_at}`}
                    node={node}
                    staleAfter={nodeStaleAfter}
                    onSave={saveNode}
                    onReset={resetNode}
                  />
                ))}
              </div>
            ) : (
              <p className="rounded-xl border border-dashed border-border p-6 text-center pf-body text-muted-foreground">
                هنوز نودی از منابع مانیتورینگ کشف نشده است.
              </p>
            )}
          </div>
          {(data.changes ?? []).length > 0 && (
            <div>
              <h3 className="mb-2 pf-body font-black">تغییرهای مشاهده‌شده</h3>
              <div className="divide-y divide-border rounded-xl border border-border">
                {data.changes.slice(0, 8).map((change) => (
                  <div
                    key={change.id}
                    className="flex flex-wrap justify-between gap-2 p-3 pf-caption"
                  >
                    <span>
                      {change.source_type} · {change.entity_key} · {change.kind}
                    </span>
                    <span className="text-muted-foreground">
                      {new Date(change.detected_at).toLocaleString("fa-IR")}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </SectionCard>
  );
}

function HostEditor({
  host,
  onSave,
  onReset,
}: {
  host: NetworkOverheadTopologyHost;
  onSave: (input: NetworkOverheadHostOverrideInput) => Promise<void>;
  onReset: (host: NetworkOverheadTopologyHost) => Promise<void>;
}) {
  const [name, setName] = useState(textOf(host.effective?.name) || host.name);
  const [addresses, setAddresses] = useState(
    Array.isArray(host.effective?.addresses)
      ? host.effective.addresses.map(String).join(", ")
      : host.addresses.join(", "),
  );
  const [hostRoles, setHostRoles] = useState<NetworkOverheadTopologyRole[]>(
    host.roles ?? [],
  );
  const [routeIds, setRouteIds] = useState((host.route_ids ?? []).join(", "));
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const hasOverride = Boolean(host.manual_override);
  const toggleRole = (role: NetworkOverheadTopologyRole) =>
    setHostRoles((current) =>
      current.includes(role)
        ? current.filter((r) => r !== role)
        : [...current, role],
    );
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!reason.trim()) return;
    setSaving(true);
    await onSave({
      server_id: host.server_id,
      name: name.trim(),
      addresses: addresses
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean),
      roles: hostRoles,
      route_ids: routeIds
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean),
      reason: reason.trim(),
    });
    setSaving(false);
  };
  return (
    <details className="group rounded-xl border border-border">
      <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-3 p-3">
        <span className="min-w-0">
          <b className="pf-body">{host.name}</b>
          <span className="mr-2 pf-caption text-muted-foreground">
            {host.key} ·{" "}
            {host.hostname || host.addresses.join(", ") || "بدون نشانی"}
          </span>
        </span>
        <span className="flex flex-wrap gap-2">
          <TopologyState
            tone={host.stale || host.override_stale ? "warn" : "muted"}
          >
            {host.stale
              ? "کشف قدیمی"
              : host.agent_present
                ? "داده‌ی تازه"
                : "عامل متصل نیست"}
            {host.override_stale ? " · اختلاف با override" : ""}
          </TopologyState>
          {hasOverride && <TopologyState>override فعال</TopologyState>}
        </span>
      </summary>
      <div className="space-y-3 border-t border-border p-3">
        <div className="rounded-lg bg-muted/30 p-3 pf-caption">
          <b>داده‌ی مشاهده‌شده‌ی خودکار</b>
          <div className="mt-1 break-words text-muted-foreground">
            {host.discovered?.hostname
              ? String(host.discovered.hostname)
              : host.hostname || "نام میزبان ثبت نشده"}{" "}
            ·{" "}
            {(Array.isArray(host.discovered?.addresses)
              ? host.discovered.addresses.map(String)
              : host.addresses
            ).join(", ") || "نشانی ثبت نشده"}
          </div>
          <div className="mt-1 text-muted-foreground">
            آخرین مشاهده: {age(host.last_seen_at, host.stale_after_hours ?? 24)}{" "}
            · اطمینان: {quality(host.confidence_note || host.confidence)}
          </div>
          {host.role_evidence?.length > 0 && (
            <div className="mt-1 text-muted-foreground">
              شواهد نقش:{" "}
              {host.role_evidence
                .map((item) => {
                  const details = evidenceText(item.details);
                  return `${item.role} (${item.source}${details ? `: ${details}` : ""})`;
                })
                .join("، ")}
            </div>
          )}
          {host.missing_evidence?.length ? (
            <div className="mt-1 text-amber-700">
              داده‌های موجود نیست: {host.missing_evidence.join("، ")}
            </div>
          ) : null}
        </div>
        <form onSubmit={(e) => void submit(e)} className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <TextField
              label="نام نمایشی دستی"
              value={name}
              onChange={setName}
            />
            <TextField
              label="نشانی‌ها (با ویرگول جدا کنید)"
              value={addresses}
              onChange={setAddresses}
            />
          </div>
          <div>
            <p className="mb-2 pf-caption font-bold">نقش‌های دستی</p>
            <div className="flex flex-wrap gap-2">
              {roles.map((role) => (
                <label
                  key={role}
                  className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 pf-caption"
                >
                  <input
                    type="checkbox"
                    checked={hostRoles.includes(role)}
                    onChange={() => toggleRole(role)}
                  />
                  {roleLabel[role]}
                </label>
              ))}
            </div>
          </div>
          <TextField
            label="شناسه مسیرها (با ویرگول جدا کنید)"
            value={routeIds}
            onChange={setRouteIds}
          />
          <TextField
            label="دلیل override (اجباری)"
            value={reason}
            onChange={setReason}
          />
          <div className="flex justify-end gap-2">
            <Button
              type="submit"
              disabled={saving || !reason.trim()}
              className="gap-2"
            >
              <Save className="h-4 w-4" />
              ذخیره override سرور
            </Button>
            {hasOverride && (
              <Button
                type="button"
                variant="outline"
                disabled={saving}
                onClick={() => void onReset(host)}
                className="gap-2"
              >
                <RotateCcw className="h-4 w-4" />
                بازنشانی خودکار
              </Button>
            )}
          </div>
        </form>
      </div>
    </details>
  );
}

function NodeEditor({
  node,
  staleAfter,
  onSave,
  onReset,
}: {
  node: NetworkOverheadTopologyNode;
  staleAfter: number;
  onSave: (input: NetworkOverheadNodeOverrideInput) => Promise<void>;
  onReset: (node: NetworkOverheadTopologyNode) => Promise<void>;
}) {
  const effectiveRoles = Array.isArray(node.roles) ? node.roles : [];
  const [name, setName] = useState(nodeName(node));
  const [address, setAddress] = useState(textOf(valueOf(node, "address")));
  const [port, setPort] = useState(textOf(valueOf(node, "port")));
  const [apiPort, setApiPort] = useState(textOf(valueOf(node, "api_port")));
  const [protocol, setProtocol] = useState(textOf(valueOf(node, "protocol")));
  const [nodeRoles, setNodeRoles] =
    useState<NetworkOverheadTopologyRole[]>(effectiveRoles);
  const [routeIds, setRouteIds] = useState((node.route_ids ?? []).join(", "));
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const discovered = node.discovered ?? {};
  const hasOverride = Boolean(node.manual_override);
  const toggleRole = (role: NetworkOverheadTopologyRole) =>
    setNodeRoles((current) =>
      current.includes(role)
        ? current.filter((r) => r !== role)
        : [...current, role],
    );
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!reason.trim()) return;
    setSaving(true);
    await onSave({
      panel_id: node.panel_id,
      node_id: node.node_id,
      name: name.trim(),
      address: address.trim(),
      ...(port ? { port: Number(port) } : {}),
      ...(apiPort ? { api_port: Number(apiPort) } : {}),
      ...(protocol.trim() ? { protocol: protocol.trim() } : {}),
      roles: nodeRoles,
      route_ids: routeIds
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean),
      reason: reason.trim(),
    });
    setSaving(false);
  };
  return (
    <details className="group rounded-xl border border-border">
      <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-3 p-3">
        <span className="min-w-0">
          <b className="pf-body">{nodeName(node)}</b>
          <span className="mr-2 pf-caption text-muted-foreground">
            {node.panel_name} · {node.key}
          </span>
          <span className="mr-2 pf-caption text-muted-foreground">
            {textOf(valueOf(node, "status")) || "وضعیت نامشخص"}
          </span>
        </span>
        <span className="flex flex-wrap gap-2">
          <TopologyState
            tone={node.stale || node.override_stale ? "warn" : "muted"}
          >
            {node.stale ? "کشف قدیمی" : "کشف تازه"}
            {node.override_stale ? " · اختلاف با override" : ""}
          </TopologyState>
          {hasOverride && <TopologyState>override فعال</TopologyState>}
        </span>
      </summary>
      <div className="space-y-3 border-t border-border p-3">
        <div className="flex flex-wrap gap-x-4 gap-y-1 pf-caption text-muted-foreground">
          <span>
            پروتکل فعلی: {textOf(valueOf(node, "protocol")) || "نامشخص"}
          </span>
          <span>پورت نود: {textOf(valueOf(node, "port")) || "—"}</span>
          <span>پورت API: {textOf(valueOf(node, "api_port")) || "—"}</span>
          <span>مشاهده: {age(node.last_seen_at, staleAfter)}</span>
          <span>اطمینان: {quality(node.confidence)}</span>
          <span>تطبیق سرور: {matchStatus(node.match_status)}</span>
          {node.matched_server_id != null && (
            <span>شناسه میزبان منطبق: {node.matched_server_id}</span>
          )}
          {node.match_reason && <span>دلیل: {node.match_reason}</span>}
          {node.match_candidates?.length ? (
            <span>
              میزبان‌های محتمل: {node.match_candidates.map(String).join("، ")}
            </span>
          ) : null}
        </div>
        <div className="rounded-lg bg-muted/30 p-3 pf-caption">
          <b>مقدار مشاهده‌شده‌ی خودکار</b>
          <div className="mt-1 break-words text-muted-foreground">
            {textOf(discovered.address) || "آدرس ناموجود"}
            {textOf(discovered.port)
              ? `:${textOf(discovered.port)}`
              : ""} ·{" "}
            {textOf(discovered.protocol) || "پروتکل از Marzban ارائه نشده"}
          </div>
          <div className="mt-1 text-muted-foreground">
            منبع: {node.evidence || "نامشخص"} ·{" "}
            {node.confidence_note || "اطمینان/روش کشف ثبت نشده"}
            {node.override_updated_at
              ? ` · تغییر آخر: ${new Date(node.override_updated_at).toLocaleString("fa-IR")}`
              : ""}
          </div>
        </div>
        <form onSubmit={(e) => void submit(e)} className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            <TextField label="نام نمایشی" value={name} onChange={setName} />
            <TextField
              label="آدرس override"
              value={address}
              onChange={setAddress}
            />
            <TextField
              label="پورت نود"
              value={port}
              onChange={setPort}
              type="number"
            />
            <TextField
              label="پورت API"
              value={apiPort}
              onChange={setApiPort}
              type="number"
            />
            <TextField
              label="پروتکل override"
              value={protocol}
              onChange={setProtocol}
            />
          </div>
          <div>
            <p className="mb-2 pf-caption font-bold">نقش‌های دستی</p>
            <div className="flex flex-wrap gap-2">
              {roles.map((role) => (
                <label
                  key={role}
                  className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 pf-caption"
                >
                  <input
                    type="checkbox"
                    checked={nodeRoles.includes(role)}
                    onChange={() => toggleRole(role)}
                  />
                  {roleLabel[role]}
                </label>
              ))}
            </div>
          </div>
          <TextField
            label="شناسه مسیرها (با ویرگول جدا کنید)"
            value={routeIds}
            onChange={setRouteIds}
          />
          <TextField
            label="دلیل override (اجباری)"
            value={reason}
            onChange={setReason}
          />
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              type="submit"
              disabled={saving || !reason.trim()}
              className="gap-2"
            >
              <Save className="h-4 w-4" />
              ذخیره override
            </Button>
            {hasOverride && (
              <Button
                type="button"
                variant="outline"
                disabled={saving}
                onClick={() => void onReset(node)}
                className="gap-2"
              >
                <RotateCcw className="h-4 w-4" />
                بازنشانی به مقدار خودکار
              </Button>
            )}
          </div>
        </form>
      </div>
    </details>
  );
}

function ManualRouteForm({
  endpoints,
  onSave,
}: {
  endpoints: { key: string; name: string; detail: string }[];
  onSave: (
    input: Parameters<typeof monitoringAPI.addNetworkOverheadRoute>[0],
  ) => Promise<void>;
}) {
  const [sourceKey, setSourceKey] = useState(endpoints[0]?.key ?? "");
  const [targetKey, setTargetKey] = useState("");
  const [localPort, setLocalPort] = useState("");
  const [remoteAddress, setRemoteAddress] = useState("");
  const [remotePort, setRemotePort] = useState("");
  const [protocol, setProtocol] = useState("");
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const canSave = Boolean(
    sourceKey &&
    reason.trim() &&
    (targetKey || (remoteAddress.trim() && remotePort)),
  );
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSave) return;
    setSaving(true);
    await onSave({
      source_key: sourceKey,
      ...(targetKey
        ? { target_key: targetKey }
        : {
            remote_address: remoteAddress.trim(),
            remote_port: Number(remotePort),
          }),
      ...(localPort ? { local_port: Number(localPort) } : {}),
      ...(protocol.trim() ? { protocol: protocol.trim() } : {}),
      reason: reason.trim(),
    });
    setSaving(false);
  };
  return (
    <form
      onSubmit={(e) => void submit(e)}
      className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4"
    >
      <label className="pf-caption">
        مبدأ
        <select
          className="mt-1 h-10 w-full rounded-lg border border-input bg-card px-3 pf-body"
          value={sourceKey}
          onChange={(e) => setSourceKey(e.target.value)}
        >
          <option value="">انتخاب مبدأ</option>
          {endpoints.map((endpoint) => (
            <option key={endpoint.key} value={endpoint.key}>
              {endpoint.name} · {endpoint.detail}
            </option>
          ))}
        </select>
      </label>
      <label className="pf-caption">
        مقصد کشف‌شده (اختیاری)
        <select
          className="mt-1 h-10 w-full rounded-lg border border-input bg-card px-3 pf-body"
          value={targetKey}
          onChange={(e) => setTargetKey(e.target.value)}
        >
          <option value="">مقصد بیرونی / دستی</option>
          {endpoints
            .filter((endpoint) => endpoint.key !== sourceKey)
            .map((endpoint) => (
              <option key={endpoint.key} value={endpoint.key}>
                {endpoint.name} · {endpoint.detail}
              </option>
            ))}
        </select>
      </label>
      <TextField
        label="پورت محلی"
        value={localPort}
        onChange={setLocalPort}
        type="number"
      />
      {!targetKey && (
        <>
          <TextField
            label="آدرس مقصد"
            value={remoteAddress}
            onChange={setRemoteAddress}
          />
          <TextField
            label="پورت مقصد"
            value={remotePort}
            onChange={setRemotePort}
            type="number"
          />
        </>
      )}
      <TextField label="پروتکل" value={protocol} onChange={setProtocol} />
      <TextField
        label="دلیل مسیر دستی (اجباری)"
        value={reason}
        onChange={setReason}
      />
      <div className="flex items-end">
        <Button disabled={!canSave || saving} className="w-full gap-2">
          <Plus className="h-4 w-4" />
          ذخیره مسیر دستی
        </Button>
      </div>
      <p className="pf-caption text-muted-foreground sm:col-span-2 xl:col-span-4">
        مسیر دستی از مسیر مشاهده‌شده جدا می‌ماند؛ مقصد نود فقط با تطبیق دقیق
        آدرس و پورت به‌عنوان نود شناخته می‌شود.
      </p>
    </form>
  );
}

function TextField({
  label,
  value,
  onChange,
  type = "text",
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: "text" | "number";
}) {
  return (
    <label className="pf-caption">
      {label}
      <input
        type={type}
        min={type === "number" ? 1 : undefined}
        step={type === "number" ? 1 : undefined}
        className="mt-1 h-10 w-full rounded-lg border border-input bg-card px-3 pf-body"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}
