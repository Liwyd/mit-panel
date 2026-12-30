import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowLeft,
  AlertTriangle,
  ArrowDownToLine,
  ArrowUpFromLine,
  Gauge,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import {
  monitoringAPI,
  type NetworkOverheadConfig,
  type NetworkOverheadData,
  type NetworkOverheadNode,
  type NetworkOverheadRole,
  type NetworkOverheadSnapshot,
  type NetworkOverheadServerConfig,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { PageLayout } from "@/components/PageLayout";
import { SectionCard } from "./profit/parts";
import { NetworkTopologySection } from "./NetworkTopologySection";

type NetworkOverheadPageProps = { onBack: () => void };

const fa = (n: number) =>
  new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 }).format(n);
const gb = (bytes: number) => bytes / 1_000_000_000;
const gbText = (bytes: number | null | undefined) =>
  bytes === null || bytes === undefined ? "—" : fa(gb(bytes));
const qualityText = (value: number | string | null | undefined) => {
  if (typeof value === "number") return `${fa(value)}٪`;
  if (value === "high") return "زیاد";
  if (value === "medium") return "متوسط";
  if (value === "low") return "کم";
  if (value === "measured") return "اندازه‌گیری‌شده";
  if (value === "partial") return "ناقص";
  if (value === "missing") return "داده موجود نیست";
  if (value === "missing_nodes_or_host_data") return "داده‌ی نود یا میزبان ناقص است";
  return "—";
};
const mappingReasonText = (value: string | null | undefined) => {
  const labels: Record<string, string> = {
    shared_node: "نود مشترک؛ انتساب یکتا ممکن نیست",
    incomplete_route: "تعریف مسیر کامل نیست",
    unstable_route: "مسیر در بازه ناپایدار بوده",
    missing_data: "داده‌ی لازم موجود نیست",
    insufficient_samples: "ساعت‌های منطبق کافی نیست",
    ready: "نگاشت آماده‌ی محاسبه است",
    invalid_coefficient: "ضریب نگاشت معتبر نیست",
    missing_agent: "عامل این میزبان داده‌ای نفرستاده",
  };
  return value ? (labels[value] ?? value.replace(/_/g, " ")) : "علت ثبت نشده";
};
const mappingSourceText = (value: string | null | undefined) =>
  value === "auto" ? "خودکار" : value === "manual" ? "دستی" : "بدون نگاشت";
const ratioText = (
  numerator: number | null | undefined,
  denominator: number | null | undefined,
) => {
  if (
    numerator === null ||
    numerator === undefined ||
    denominator === null ||
    denominator === undefined ||
    denominator <= 0
  )
    return "—";
  const ratio = numerator / denominator;
  const delta = (ratio - 1) * 100;
  const factor = new Intl.NumberFormat("fa-IR", {
    maximumFractionDigits: 3,
    minimumFractionDigits: 2,
  }).format(ratio);
  return `${factor}× (${delta > 0 ? "+" : ""}${fa(delta)}٪)`;
};
const roleNames: Record<NetworkOverheadRole, string> = {
  iran_ingress: "ورودی ایران",
  gateway: "گیت‌وی",
  node: "نود",
  other: "سایر",
};
const roleColors: Record<NetworkOverheadRole, string> = {
  iran_ingress: "bg-sky-500",
  gateway: "bg-violet-500",
  node: "bg-emerald-500",
  other: "bg-slate-400",
};
const fallbackRoles: NetworkOverheadRole[] = [
  "iran_ingress",
  "gateway",
  "node",
  "other",
];

function Metric({
  label,
  value,
  unit,
  icon: Icon,
  tone = "text-primary",
}: {
  label: string;
  value: string;
  unit: string;
  icon: typeof Activity;
  tone?: string;
}) {
  return (
    <Card className="p-4 sm:p-5">
      <div className="flex items-center justify-between">
        <span className="pf-caption text-muted-foreground">{label}</span>
        <Icon className={`h-4 w-4 ${tone}`} />
      </div>
      <div className="mt-2 text-xl font-black tabular-nums" dir="ltr">
        {value}{" "}
        <span className="text-xs font-semibold text-muted-foreground">
          {unit}
        </span>
      </div>
    </Card>
  );
}

function Trend({ servers }: { servers: NetworkOverheadData["servers"] }) {
  const [serverId, setServerId] = useState<number | null>(null);
  const selected = servers.find((server) => server.server_id === serverId)
    ?? servers.find((server) => server.roles.includes("iran_ingress"))
    ?? servers[0];
  const points = useMemo(
    () => [...(selected?.hourly ?? [])].sort((a, b) => a.ts.localeCompare(b.ts)),
    [selected],
  );
  const max = Math.max(1, ...points.flatMap((p) =>
    [p.rx_bytes, p.tx_bytes, p.billed_bytes, p.weighted_bytes]
      .filter((v): v is number => v !== null && v !== undefined),
  ));
  const line = (key: "rx_bytes" | "tx_bytes" | "billed_bytes" | "weighted_bytes") => {
    let active = false;
    return points.map((point, i) => {
      const value = point[key];
      if (value === null || value === undefined) {
        active = false;
        return "";
      }
      const x = points.length < 2 ? 50 : (i * 100) / (points.length - 1);
      const y = 98 - (value / max) * 88;
      const command = active ? "L" : "M";
      active = true;
      return `${command}${x},${y}`;
    }).filter(Boolean).join(" ");
  };
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-4 pf-caption">
        <label className="flex items-center gap-2">
          سرور
          <select aria-label="سرور روند ترافیک" className="rounded border border-input bg-card px-2 py-1" value={selected?.server_id ?? ""} onChange={(e) => setServerId(Number(e.target.value))}>
            {servers.map((server) => <option key={server.server_id} value={server.server_id}>{server.name}</option>)}
          </select>
        </label>
        <span className="flex items-center gap-1.5"><i className="h-2 w-5 rounded bg-sky-500" />ورودی خام</span>
        <span className="flex items-center gap-1.5"><i className="h-2 w-5 rounded bg-emerald-500" />خروجی خام</span>
        <span className="flex items-center gap-1.5"><i className="h-2 w-5 rounded bg-amber-500" />صورتحسابی</span>
        <span className="flex items-center gap-1.5"><i className="h-2 w-5 rounded bg-violet-500" />وزن‌دار</span>
      </div>
      <p className="mb-2 pf-caption text-muted-foreground">ترافیک خام از شمارنده‌ی همان میزبان است. خط وزن‌دار فقط در ساعت‌های دارای انتساب کامل نمایش داده می‌شود؛ فاصله‌ی خط یعنی داده‌ی آن ساعت اندازه‌گیری یا محاسبه نشده است.</p>
      {!points.length ? (
        <p className="pf-caption py-10 text-center text-muted-foreground">برای این سرور در بازه‌ی انتخاب‌شده داده‌ی ساعتی موجود نیست.</p>
      ) : <>
      <div className="mb-1 flex justify-end pf-caption text-muted-foreground">بیشینه‌ی نمودار: {fa(gb(max))} GB</div>
      <svg
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        className="h-48 w-full overflow-visible rounded-xl bg-muted/30 p-2"
        role="img"
        aria-label={`روند ساعتی ترافیک سرور ${selected?.name ?? ""}`}
      >
        {(["rx_bytes", "tx_bytes", "billed_bytes", "weighted_bytes"] as const).map((key, index) => (
          <g key={key} className={["text-sky-500", "text-emerald-500", "text-amber-500", "text-violet-500"][index]}>
            <path d={line(key)} fill="none" stroke="currentColor" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
            {points.map((point, i) => {
              const value = point[key];
              if (value === null || value === undefined) return null;
              const x = points.length < 2 ? 50 : (i * 100) / (points.length - 1);
              const y = 98 - (value / max) * 88;
              return <circle key={`${point.ts}:${key}`} cx={x} cy={y} r="0.8" fill="currentColor"><title>{new Date(point.ts).toLocaleString("fa-IR")} · {fa(gb(value))} GB</title></circle>;
            })}
          </g>
        ))}
      </svg>
      <div className="mt-2 flex justify-between pf-caption text-muted-foreground">
        <span>{new Date(points[0].ts).toLocaleString("fa-IR")}</span>
        <span>
          {new Date(points[points.length - 1].ts).toLocaleString("fa-IR")}
        </span>
      </div>
      </>}
    </div>
  );
}

type PooledIngress = NonNullable<NetworkOverheadData["pooled_ingress"]>;
type PooledPoint = PooledIngress["hourly"][number];

const tehranTime = (ts: string) =>
  new Date(ts).toLocaleString("fa-IR", { timeZone: "Asia/Tehran" });
const pctText = (value: number | null | undefined) =>
  value == null ? "—" : `${value > 0 ? "+" : ""}${fa(value)}٪`;
const factorText = (value: number | null | undefined) =>
  value == null ? "—" : new Intl.NumberFormat("fa-IR", { minimumFractionDigits: 2, maximumFractionDigits: 3 }).format(value);
const sourceLabel = (value: string | null | undefined) => {
  const labels: Record<string, string> = {
    marzban_nodes_usage: "Marzban · شمارنده‌ی RX + TX نودهای یکتا",
    marzban_users_usage: "Marzban · مصرف کاربر با ضریب ثبت‌شده",
    agent_host_network_rollup: "عامل مانیتورینگ · شمارنده‌ی RX/TX میزبان",
  };
  return value ? (labels[value] ?? value) : "منبع ثبت نشده";
};

function PooledTrend({ points, windowHours }: { points: PooledPoint[]; windowHours: number }) {
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  const chartRef = useRef<HTMLDivElement>(null);
  const [chartWidth, setChartWidth] = useState(0);
  useEffect(() => {
    const element = chartRef.current;
    if (!element) return;
    const measure = () => setChartWidth(element.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [points.length]);
  if (!points.length) {
    return (
      <p className="pf-caption py-5 text-center text-muted-foreground">
        برای نمودار تجمیعی، ساعت‌های منطبق کافی در دسترس نیست.
      </p>
    );
  }
  const max = Math.max(
    1,
    ...points.flatMap((point) => [
      point.raw_node_bytes,
      point.weighted_user_bytes,
      point.host_billed_bytes,
    ]).filter((value): value is number => value !== null && value !== undefined),
  );
  const maxPct = Math.max(1, ...points.flatMap((point) => point.overhead_pct == null ? [] : [Math.abs(point.overhead_pct)]));
  const keys = ["raw_node_bytes", "weighted_user_bytes", "host_billed_bytes", "overhead_pct"] as const;
  const labels = ["ترافیک خام نودهای Marzban", "مصرف وزن‌دار کاربران", "حجم تخمینی مرکز داده", "سربار نسبت به خام"];
  const colors = ["text-sky-500", "text-violet-500", "text-emerald-500", "text-rose-500"];
  const width = chartWidth || 800;
  const plotLeft = 8;
  const plotRight = Math.max(plotLeft + 1, width - 58);
  const xFor = (index: number) => points.length < 2
    ? (plotLeft + plotRight) / 2
    : plotLeft + (index * (plotRight - plotLeft)) / (points.length - 1);
  const formatMetric = (value: number | null, percent = false) =>
    value === null ? "—" : percent ? pctText(value) : `${fa(gb(value))} GB`;
  const tooltip = (point: PooledPoint) =>
    `${tehranTime(point.ts)} · خام ${formatMetric(point.raw_node_bytes)} · وزن‌دار ${formatMetric(point.weighted_user_bytes)} · مرکز داده ${formatMetric(point.host_billed_bytes)} · اختلاف ${formatMetric(point.excess_bytes)} · سربار ${pctText(point.overhead_pct)} · ضریب ${point.factor == null ? "—" : `${factorText(point.factor)}×`}`;
  const lastMeasuredIndex = points.map((point) => point.raw_node_bytes !== null).lastIndexOf(true);
  const activePoint = points[Math.min(selectedIndex ?? Math.max(0, lastMeasuredIndex), points.length - 1)];
  const line = (key: (typeof keys)[number]) => {
    let active = false;
    return points.map((point, index) => {
      const value = point[key];
      if (value === null || value === undefined) {
        active = false;
        return "";
      }
      const x = xFor(index);
      const y = key === "overhead_pct" ? 54 - (value / maxPct) * 42 : 98 - (value / max) * 88;
      const command = active ? "L" : "M";
      active = true;
      return `${command}${x},${y}`;
    }).filter(Boolean).join(" ");
  };
  return (
    <div className="mt-4 rounded-xl border border-border p-3 sm:p-4">
      <div className="mb-2 flex flex-wrap items-center gap-4 pf-caption">
        <b>مقایسه‌ی ساعتی؛ چهار سنجه روی یک محور زمان</b>
        {keys.map((key, index) => (
          <span key={key} className="flex items-center gap-1.5">
            <i className={`h-2 w-5 rounded ${colors[index].replace("text-", "bg-")}`} />
            {labels[index]}
          </span>
        ))}
      </div>
      <div className="mb-1 flex justify-between gap-3 pf-caption text-muted-foreground">
        <span>حجم · محور چپ · بیشینه {fa(gb(max))} GB</span>
        <span>سربار · محور راست · ±{fa(maxPct)}٪</span>
      </div>
      <div ref={chartRef}>
      <svg viewBox={`0 0 ${width} 100`} preserveAspectRatio="none" className="h-44 w-full rounded-xl bg-muted/30 p-2 sm:h-52" role="img" aria-label="روند ساعتی ترافیک خام، مصرف وزن‌دار، حجم تخمینی مرکز داده و درصد سربار">
        <path d={`M${plotLeft},10 H${plotRight} M${plotLeft},54 H${plotRight} M${plotLeft},98 H${plotRight}`} fill="none" stroke="currentColor" className="text-border" strokeWidth="0.35" vectorEffect="non-scaling-stroke" />
        <text x={plotRight + 8} y="12" fontSize="5" fill="currentColor" className="text-muted-foreground" direction="ltr" textAnchor="start">+{fa(maxPct)}٪</text>
        <text x={plotRight + 8} y="55" fontSize="5" fill="currentColor" className="text-muted-foreground" direction="ltr" textAnchor="start">۰٪</text>
        <text x={plotRight + 8} y="98" fontSize="5" fill="currentColor" className="text-muted-foreground" direction="ltr" textAnchor="start">−{fa(maxPct)}٪</text>
        {keys.map((key, index) => (
          <g key={key} className={colors[index]}>
            <path d={line(key)} fill="none" stroke="currentColor" strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
            {points.map((point, pointIndex) => {
              const value = point[key];
              if (value === null || value === undefined) return null;
              const x = xFor(pointIndex);
              const y = key === "overhead_pct" ? 54 - (value / maxPct) * 42 : 98 - (value / max) * 88;
              return <circle key={`${point.ts}:${key}`} cx={x} cy={y} r="1" fill="currentColor" tabIndex={0} role="button" aria-label={tooltip(point)} onPointerEnter={() => setSelectedIndex(pointIndex)} onFocus={() => setSelectedIndex(pointIndex)} onClick={() => setSelectedIndex(pointIndex)}><title>{tooltip(point)}</title></circle>;
            })}
          </g>
        ))}
      </svg>
      </div>
      <div className="mt-2 flex justify-between pf-caption text-muted-foreground">
        <span>{tehranTime(points[0].ts)}</span>
        <span>{tehranTime(points[points.length - 1].ts)}</span>
      </div>
      <div className="mt-2 rounded-lg bg-muted/40 px-3 py-2 pf-caption" aria-live="polite">
        <b>{tehranTime(activePoint.ts)}</b>
        <span className="ms-2">خام {formatMetric(activePoint.raw_node_bytes)} · وزن‌دار {formatMetric(activePoint.weighted_user_bytes)} · مرکز داده {formatMetric(activePoint.host_billed_bytes)} · اختلاف {formatMetric(activePoint.excess_bytes)} · سربار {pctText(activePoint.overhead_pct)} · ضریب {activePoint.factor == null ? "—" : `${factorText(activePoint.factor)}×`}</span>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {keys.map((key, index) => {
          const present = points.filter((point) => point[key] !== null && point[key] !== undefined).length;
          return <div key={key} className="rounded-lg bg-muted/30 px-2.5 py-2 pf-caption"><span className={colors[index]}>{labels[index]}</span><div className="mt-0.5 font-bold tabular-nums">{fa(present)} از {fa(windowHours)} ساعت</div></div>;
        })}
      </div>
      <p className="mt-2 pf-caption text-muted-foreground">ساعت‌های بدون داده با فاصله در خط دیده می‌شوند؛ درصد سربار با محور راست محاسبه شده است. ساعت‌ها به وقت تهران نمایش داده می‌شوند.</p>
    </div>
  );
}

function emptyConfig(id: number): NetworkOverheadServerConfig {
  return {
    server_id: id,
    roles: ["other"],
    route_ids: [],
    route_mode: "shared",
    cost_per_gb: 0,
    cost_currency: "toman",
    rx_weight: 1,
    tx_weight: 0,
    node_coefficients: {},
  };
}

export default function NetworkOverheadPage({
  onBack,
}: NetworkOverheadPageProps) {
  const [hours, setHours] = useState(24);
  const [data, setData] = useState<NetworkOverheadData | null>(null);
  const [config, setConfig] = useState<NetworkOverheadConfig | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [snapshot, setSnapshot] = useState({
    source: "parsabr" as "parsabr" | "backpack",
    server_id: "",
    quota_gb: "",
    package_gb: "",
    counter_gb: "",
  });
  const load = useCallback(async () => {
    setBusy(true);
    setError("");
    try {
      const [nextData, nextConfig] = await Promise.all([
        monitoringAPI.networkOverhead(hours),
        monitoringAPI.networkOverheadConfig(),
      ]);
      setData(nextData);
      setConfig(nextConfig);
    } catch (e) {
      setError(e instanceof Error ? e.message : "دریافت اطلاعات ناموفق بود");
    } finally {
      setBusy(false);
    }
  }, [hours]);
  useEffect(() => {
    void load();
  }, [load]);
  const byId = useMemo(
    () => new Map((config?.servers ?? []).map((s) => [s.server_id, s])),
    [config],
  );
  const saveConfig = async (server: NetworkOverheadServerConfig) => {
    try {
      setSaved("");
      await monitoringAPI.saveNetworkOverheadConfig(server);
      setConfig((old) =>
        old
          ? {
              ...old,
              servers: [
                ...old.servers.filter((s) => s.server_id !== server.server_id),
                server,
              ],
            }
          : old,
      );
      setSaved(
        `تنظیمات ${data?.servers.find((s) => s.server_id === server.server_id)?.name ?? ""} ذخیره شد`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "ذخیره تنظیمات ناموفق بود");
    }
  };
  const saveSnapshot = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setError("");
    setSaved("");
    try {
      await monitoringAPI.addNetworkOverheadSnapshot({
        source: snapshot.source,
        ...(snapshot.server_id
          ? { server_id: Number(snapshot.server_id) }
          : {}),
        ...(snapshot.quota_gb ? { quota_gb: Number(snapshot.quota_gb) } : {}),
        ...(snapshot.package_gb
          ? { package_gb: Number(snapshot.package_gb) }
          : {}),
        ...(snapshot.counter_gb
          ? { counter_gb: Number(snapshot.counter_gb) }
          : {}),
      });
      setSaved("ثبت دستی سهمیه انجام شد");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "ثبت سهمیه ناموفق بود");
    }
  };
  const totals = data?.totals;
  const pooledServerNames = (data?.pooled_ingress?.servers ?? []).map(
    (id) => data?.servers.find((server) => server.server_id === id)?.name ?? `سرور ${fa(id)}`,
  );
  return (
    <PageLayout>
      <main
        dir="rtl"
        lang="fa"
        className="profit-page mx-auto w-full max-w-[1400px] space-y-5 p-4 md:space-y-6 md:p-6"
      >
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <button
              type="button"
              onClick={onBack}
              className="mb-2 inline-flex items-center gap-2 rounded-full bg-primary/10 px-3 py-1 pf-caption font-bold text-primary transition hover:bg-primary/15"
            >
              <ArrowLeft className="h-4 w-4" />
              بازگشت به مانیتورینگ
            </button>
            <h1 className="text-2xl font-black md:text-3xl">
              تحلیل سربار شبکه
            </h1>
            <p className="pf-body mt-1 text-muted-foreground">
              تفکیک ترافیک ورودی، مسیر چندنودی و حجم مبنای صورتحساب با سطح
              اطمینان قابل‌مشاهده
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <select
              aria-label="بازه گزارش"
              className="h-10 rounded-lg border border-input bg-card px-3 text-sm font-bold"
              value={hours}
              onChange={(e) => setHours(Number(e.target.value))}
            >
              <option value={24}>۲۴ ساعت</option>
              <option value={48}>۴۸ ساعت</option>
            </select>
            <Button
              variant="outline"
              onClick={() => void load()}
              disabled={busy}
              className="gap-2"
            >
              <RefreshCw className={`h-4 w-4 ${busy ? "animate-spin" : ""}`} />
              تازه‌سازی
            </Button>
          </div>
        </header>
        {error && (
          <div
            role="alert"
            className="rounded-xl border border-destructive/30 bg-destructive/5 p-3 pf-body text-destructive"
          >
            {error}
          </div>
        )}
        {saved && (
          <div
            role="status"
            className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-3 pf-body text-emerald-700"
          >
            {saved}
          </div>
        )}
        {totals && (
          <>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
              <Metric
                label="ورودی خام"
                value={gbText(totals.rx_bytes)}
                unit="GB"
                icon={ArrowDownToLine}
                tone="text-sky-500"
              />
              <Metric
                label="خروجی خام"
                value={gbText(totals.tx_bytes)}
                unit="GB"
                icon={ArrowUpFromLine}
                tone="text-emerald-500"
              />
              <Metric
                label="حجم صورتحسابی"
                value={gbText(totals.billed_bytes)}
                unit="GB"
                icon={Gauge}
                tone="text-amber-500"
              />
              <Metric
                label="حجم وزن‌دار"
                value={gbText(totals.weighted_bytes)}
                unit="GB"
                icon={Activity}
                tone="text-violet-500"
              />
              <Metric
                label="ضریب سربار صورتحسابی / مصرف کاربر"
                value={ratioText(totals.billed_bytes, totals.raw_user_bytes)}
                unit="برابر"
                icon={Gauge}
                tone="text-rose-500"
              />
            </div>
            <SectionCard
              title="مقایسه‌ی تجمیعی ترافیک (برآورد)"
              subtitle="چهار سنجه‌ی هم‌زمان در بازه‌ی انتخاب‌شده؛ برای مقایسه‌ی مجموعه‌ی نودهای یکتا و سرورهای ورودی"
            >
              <div className="grid grid-cols-2 gap-2 sm:gap-3 xl:grid-cols-4">
                <Card className="min-w-0 border-sky-500/20 bg-sky-500/[0.03] p-4">
                  <span className="pf-caption text-muted-foreground">ترافیک خام نودهای Marzban</span>
                  <div className="mt-2 text-xl font-black tabular-nums" dir="ltr">{gbText(data?.pooled_ingress?.raw_node_bytes)} GB</div>
                  <div className="mt-1 pf-caption text-muted-foreground">RX + TX نودهای یکتا · {sourceLabel(data?.pooled_ingress?.sources?.raw_node_bytes)}</div>
                </Card>
                <Card className="min-w-0 border-violet-500/20 bg-violet-500/[0.03] p-4">
                  <span className="pf-caption text-muted-foreground">مصرف وزن‌دار کاربران</span>
                  <div className="mt-2 text-xl font-black tabular-nums" dir="ltr">{gbText(data?.pooled_ingress?.weighted_user_bytes)} GB</div>
                  <div className="mt-1 pf-caption text-muted-foreground">حجم ثبت‌شده با ضریب کاربر · {sourceLabel(data?.pooled_ingress?.sources?.weighted_user_bytes)}</div>
                </Card>
                <Card className="min-w-0 border-emerald-500/20 bg-emerald-500/[0.03] p-4">
                  <span className="pf-caption text-muted-foreground">حجم تخمینی پرداخت دیتاسنتر</span>
                  <div className="mt-2 text-xl font-black tabular-nums" dir="ltr">{gbText(data?.pooled_ingress?.host_billed_bytes)} GB</div>
                  <div className="mt-1 pf-caption text-muted-foreground">RX/TX میزبان × ضرایب مسیر · {sourceLabel(data?.pooled_ingress?.sources?.host_billed_bytes)}</div>
                </Card>
                <Card className="min-w-0 border-rose-500/20 bg-rose-500/[0.03] p-4">
                  <span className="pf-caption text-muted-foreground">سربار تخمینی نسبت به ترافیک خام</span>
                  <div className="mt-2 text-xl font-black tabular-nums">{pctText(data?.pooled_ingress?.overhead_pct)}</div>
                  <div className="mt-1 pf-caption text-muted-foreground">
                    اختلاف {data?.pooled_ingress?.excess_gb == null ? "—" : `${data.pooled_ingress.excess_gb > 0 ? "+" : ""}${fa(data.pooled_ingress.excess_gb)} GB`}
                    {" · "}ضریب {data?.pooled_ingress?.factor == null ? "—" : `${factorText(data.pooled_ingress.factor)}×`}
                  </div>
                </Card>
              </div>
              <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 pf-caption text-muted-foreground">
                <span>پوشش خام + میزبان: {data?.pooled_ingress?.matched_hours == null ? "—" : `${fa(data.pooled_ingress.matched_hours)} از ${fa(data?.period.hours ?? hours)} ساعت`}</span>
                <span>نود یکتا: {data?.pooled_ingress?.node_count == null ? "—" : fa(data.pooled_ingress.node_count)}</span>
                <span>وضعیت خام + میزبان: {qualityText(data?.pooled_ingress?.coverage)}</span>
                <span>وضعیت مصرف وزن‌دار: {qualityText(data?.pooled_ingress?.weighted_coverage)}</span>
                <span>سرورها: {pooledServerNames.join("، ") || "—"}</span>
              </div>
              <p className="mt-2 flex gap-2 pf-caption text-amber-700">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                این برآورد برای مجموع ورودی‌هاست. اختلاف می‌تواند شامل ترافیک جانبی باشد و میزان قطعی پکت‌لاس یا مبلغ فاکتور نیست.
              </p>
              <PooledTrend points={data?.pooled_ingress?.hourly ?? []} windowHours={data?.period.hours ?? hours} />
            </SectionCard>
            <div className="grid gap-4 xl:grid-cols-[1.4fr_1fr]">
              <SectionCard
                title="روند ترافیک"
                subtitle="داده‌ی ساعتی سرور انتخاب‌شده؛ برای جلوگیری از جمع‌زدن شمارنده‌های هم‌پوشان"
              >
                <Trend servers={data?.servers ?? []} />
              </SectionCard>
              <SectionCard
                title="جمع‌بندی هزینه و کیفیت"
                subtitle={`بازه‌ی ${fa(data?.period.hours ?? hours)} ساعت؛ کیفیت داده بر اساس ساعت‌های مشترک نود و میزبان`}
              >
                <div className="grid grid-cols-2 gap-3">
                  <div className="rounded-xl bg-muted/40 p-4">
                    <span className="pf-caption text-muted-foreground">
                      هزینه‌ی برآوردی
                    </span>
                    <div className="mt-2 text-xl font-black">
                      {totals.cost_toman === null ? "—" : fa(totals.cost_toman)}{" "}
                      <small className="text-xs text-muted-foreground">
                        تومان
                      </small>
                    </div>
                  </div>
                  <div className="rounded-xl bg-muted/40 p-4">
                    <span className="pf-caption text-muted-foreground">
                      ترافیک خام نود پروکسی
                    </span>
                    <div className="mt-2 text-xl font-black" dir="ltr">
                      {gbText(totals.raw_proxy_bytes)}{" "}
                      <small className="text-xs text-muted-foreground">
                        GB
                      </small>
                    </div>
                  </div>
                  <div className="rounded-xl bg-muted/40 p-4">
                    <span className="pf-caption text-muted-foreground">
                      مصرف خام کاربران انتخاب‌شده
                    </span>
                    <div className="mt-2 text-xl font-black" dir="ltr">
                      {gbText(totals.raw_user_bytes)}{" "}
                      <small className="text-xs text-muted-foreground">
                        GB
                      </small>
                    </div>
                  </div>
                  <div className="rounded-xl bg-muted/40 p-4">
                    <span className="pf-caption text-muted-foreground">
                      اطمینان برآورد
                    </span>
                    <div className="mt-2 text-xl font-black">
                      {qualityText(totals.confidence)}
                    </div>
                  </div>
                  <div className="rounded-xl bg-muted/40 p-4">
                    <span className="pf-caption text-muted-foreground">
                      پوشش داده
                    </span>
                    <div className="mt-2 text-xl font-black">
                      {qualityText(totals.coverage)}
                    </div>
                  </div>
                </div>
                <p className="mt-4 flex gap-2 pf-caption text-muted-foreground">
                  <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600" />{" "}
                  اعداد وزن‌دار بر اساس ضرایب مسیر ذخیره‌شده‌اند؛ مقدار خام و
                  صورتحسابی جداگانه حفظ می‌شوند.
                </p>
                <p className="mt-2 flex gap-2 pf-caption text-muted-foreground">
                  <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
                  فقط ساعت‌های کامل و منطبق در جمع سربار وارد می‌شوند. مسیر یا
                  نود مشترک به یک میزبان خاص نسبت داده نمی‌شود؛ «بدون نگاشت»
                  یعنی علت محاسبه‌نشدن جداگانه نمایش داده خواهد شد.
                </p>
              </SectionCard>
            </div>
            <NetworkTopologySection />
            <SectionCard
              title="مقایسه‌ی سرورها و مسیرها"
              subtitle="تفکیک نودها و ضریب هر نود برای مسیر چندنودی"
            >
              <div className="overflow-x-auto">
                <table className="w-full min-w-[900px] text-right pf-body">
                  <thead>
                    <tr className="border-b border-border text-muted-foreground">
                      <th className="p-3">سرور / مسیر</th>
                      <th>نقش</th>
                      <th>ورودی خام میزبان</th>
                      <th>خام نود پروکسی</th>
                      <th>خام مصرف کاربران</th>
                      <th>سربار صورتحسابی / کاربران</th>
                      <th>هزینه / حجم وزن‌دار</th>
                      <th>خروجی خام میزبان</th>
                      <th>صورتحسابیِ ساعت منطبق</th>
                      <th>وزن‌دار</th>
                      <th>اطمینان</th>
                      <th>پوشش مصرف کاربران</th>
                      <th>هزینه</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.servers ?? []).map((s) => (
                      <tr
                        key={s.server_id}
                        className="border-b border-border/70 align-top"
                      >
                        <td className="p-3 font-bold">
                          {s.name}
                          <div className="pf-caption text-muted-foreground">
                            {(s.route_ids ?? []).join("، ") || "بدون مسیر"}
                          </div>
                          {s.roles?.includes("iran_ingress") ? (
                            <div className="mt-2 rounded-lg bg-muted/40 p-2 pf-caption font-normal">
                              <span className="font-bold">وضعیت انتساب: </span>
                              {mappingReasonText(s.mapping_reason)}
                              <div className="mt-1 text-muted-foreground">
                                پوشش میزبان: {qualityText(s.host_coverage)} ·
                                ساعت دارای شمارنده {s.host_hours == null ? "—" : fa(s.host_hours)}
                              </div>
                              <div className="mt-1 text-muted-foreground">
                                منبع {mappingSourceText(s.mapping_source)} ·
                                ساعت منطبق برای انتساب{" "}
                                {s.matched_hours == null
                                  ? "—"
                                  : fa(s.matched_hours)}
                              </div>
                            </div>
                          ) : (
                            <div className="mt-2 pf-caption font-normal text-muted-foreground">
                              محاسبه‌ی سربار برای نقش غیرورودی اعمال نمی‌شود.
                            </div>
                          )}
                          {s.roles?.includes("iran_ingress") &&
                            s.route_mode === "shared" && (
                              <div className="mt-1 pf-caption font-normal text-amber-700">
                                مسیر مشترک؛ ترافیک آن به این سرور به‌تنهایی قابل
                                انتساب نیست.
                              </div>
                            )}
                        </td>
                        <td>
                          {(s.roles ?? [])
                            .map((r) => roleNames[r])
                            .join("، ") || roleNames.other}
                        </td>
                        <td dir="ltr">{gbText(s.host_rx_bytes)} GB</td>
                        <td dir="ltr">{gbText(s.raw_proxy_bytes)} GB</td>
                        <td dir="ltr">{gbText(s.raw_user_bytes)} GB</td>
                        <td dir="ltr">
                          {ratioText(s.billed_bytes, s.raw_user_bytes)}
                        </td>
                        <td dir="ltr">
                          {s.cost_amount !== null &&
                          s.cost_amount !== undefined &&
                          s.weighted_bytes !== null &&
                          s.weighted_bytes > 0
                            ? `${fa(s.cost_amount / gb(s.weighted_bytes))} ${s.cost_currency}/GB`
                            : "—"}
                        </td>
                        <td dir="ltr">{gbText(s.host_tx_bytes)} GB</td>
                        <td dir="ltr">{gbText(s.billed_bytes)} GB</td>
                        <td dir="ltr">{gbText(s.weighted_bytes)} GB</td>
                        <td>
                          {qualityText(s.confidence)}{" "}
                          <span className="pf-caption text-muted-foreground">
                            / پوشش {qualityText(s.coverage)}
                          </span>
                        </td>
                        <td>{qualityText(s.user_usage_coverage)}</td>
                        <td>
                          {s.cost_amount === null || s.cost_amount === undefined
                            ? "—"
                            : `${fa(s.cost_amount)} ${s.cost_currency === "toman" ? "تومان" : s.cost_currency}`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {(data?.servers ?? []).some((s) => s.nodes?.length) && (
                <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                  {data?.servers.flatMap((s) =>
                    (s.nodes ?? []).map((n) => (
                      <div
                        key={`${s.server_id}:${n.panel_id}:${n.node_id}`}
                        className="rounded-xl border border-border p-3"
                      >
                        <div className="flex justify-between gap-2">
                          <b className="pf-body">{n.name}</b>
                          <span className="pf-caption text-muted-foreground">
                            {s.name}
                          </span>
                        </div>
                        <div className="mt-3 h-2 overflow-hidden rounded-full bg-muted">
                          <div
                            className="h-full rounded-full bg-emerald-500"
                            style={{
                              width: `${Math.min(100, (n.coefficient ?? 1) * 100)}%`,
                            }}
                          />
                        </div>
                        <div className="mt-2 flex justify-between pf-caption">
                          <span>
                            پروکسی {gbText(n.proxy_bytes)} GB · خام کاربر{" "}
                            {gbText(n.raw_user_bytes_estimate)} GB
                          </span>
                          <span>
                            ضریب {fa(n.coefficient ?? 1)} · برآورد وزن‌دار{" "}
                            {gbText(n.weighted_bytes)} GB
                          </span>
                        </div>
                      </div>
                    )),
                  )}
                </div>
              )}
            </SectionCard>
            <SectionCard
              title="پیکربندی نقش و مسیر"
              subtitle="چند نقش و مسیر برای هر سرور؛ جهت صورتحساب با ضرایب RX و TX قابل تنظیم است"
            >
              <div className="space-y-3">
                {(data?.servers ?? []).map((s) => {
                  const c = byId.get(s.server_id) ?? emptyConfig(s.server_id);
                  return (
                    <ConfigRow
                      key={s.server_id}
                      server={s}
                      config={c}
                      availableNodes={config?.nodes ?? []}
                      onSave={saveConfig}
                    />
                  );
                })}
                {!data?.servers.length && (
                  <div className="py-5 text-center pf-body text-muted-foreground">
                    سروری برای تنظیم مسیر در دسترس نیست.
                  </div>
                )}
              </div>
            </SectionCard>
            <div className="grid gap-4 xl:grid-cols-2">
              <SectionCard
                title="کالیبراسیون سهمیه"
                subtitle="مقادیر پنل فروش را دستی وارد کنید تا مقایسه و برآورد هزینه دقیق‌تر شود"
              >
                <form
                  onSubmit={(e) => void saveSnapshot(e)}
                  className="grid gap-3 sm:grid-cols-2"
                >
                  <label className="pf-caption">
                    منبع
                    <select
                      className="mt-1 h-10 w-full rounded-lg border border-input bg-card px-3 pf-body"
                      value={snapshot.source}
                      onChange={(e) =>
                        setSnapshot({
                          ...snapshot,
                          source: e.target.value as "parsabr" | "backpack",
                        })
                      }
                    >
                      <option value="parsabr">پارسابر</option>
                      <option value="backpack">بک‌پک</option>
                    </select>
                  </label>
                  <label className="pf-caption">
                    سرور
                    <select
                      className="mt-1 h-10 w-full rounded-lg border border-input bg-card px-3 pf-body"
                      value={snapshot.server_id}
                      onChange={(e) =>
                        setSnapshot({ ...snapshot, server_id: e.target.value })
                      }
                    >
                      <option value="">همه / کلی</option>
                      {(data?.servers ?? []).map((s) => (
                        <option key={s.server_id} value={s.server_id}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  {snapshot.source === "parsabr" ? (
                    <>
                      <Field
                        label="سهمیه فعلی (GB)"
                        value={snapshot.quota_gb}
                        onChange={(v) =>
                          setSnapshot({ ...snapshot, quota_gb: v })
                        }
                      />
                      <Field
                        label="حجم بسته (GB)"
                        value={snapshot.package_gb}
                        onChange={(v) =>
                          setSnapshot({ ...snapshot, package_gb: v })
                        }
                      />
                    </>
                  ) : (
                    <Field
                      label="عدد مصرف پنل (GB)"
                      value={snapshot.counter_gb}
                      onChange={(v) =>
                        setSnapshot({ ...snapshot, counter_gb: v })
                      }
                    />
                  )}
                  <Button className="gap-2 sm:col-span-2">
                    <Save className="h-4 w-4" />
                    ثبت snapshot دستی
                  </Button>
                </form>
                <QuotaDelta
                  snapshots={[
                    ...(data?.snapshots.parsabr ?? []),
                    ...(data?.snapshots.backpack ?? []),
                  ]}
                />
              </SectionCard>
              <SectionCard
                title="پیشنهادها"
                subtitle="پیشنهادها همراه با سطح اطمینان خودشان نمایش داده می‌شوند"
              >
                <div className="space-y-3">
                  {(data?.recommendations ?? []).map((r, i) => (
                    <div
                      key={`${r.kind}:${i}`}
                      className="flex gap-3 rounded-xl border border-border p-3"
                    >
                      <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
                      <div className="pf-body">
                        {r.text}
                        <div className="mt-1 pf-caption text-muted-foreground">
                          {r.kind} · اطمینان {qualityText(r.confidence)}
                          {r.server_id
                            ? ` · سرور ${data?.servers.find((s) => s.server_id === r.server_id)?.name ?? r.server_id}`
                            : ""}
                        </div>
                      </div>
                    </div>
                  ))}
                  {!data?.recommendations.length && (
                    <p className="py-5 text-center pf-body text-muted-foreground">
                      پیشنهاد تازه‌ای ثبت نشده است.
                    </p>
                  )}
                </div>
              </SectionCard>
            </div>
            <p className="text-center pf-caption text-muted-foreground">
              تازه‌سازی داده:{" "}
              {data?.generated_at
                ? new Date(data.generated_at).toLocaleString("fa-IR")
                : "—"}{" "}
              · داده‌ی تاریخی فقط برای بازه‌ی انتخاب‌شده نگهداری می‌شود.
            </p>
          </>
        )}
        {!totals && !error && (
          <Card className="p-12 text-center pf-body text-muted-foreground">
            {busy
              ? "در حال دریافت داده‌های تحلیل سربار…"
              : "داده‌ای برای نمایش موجود نیست."}
          </Card>
        )}
      </main>
    </PageLayout>
  );
}

function Field({
  label,
  value,
  onChange,
  type = "number",
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  type?: string;
}) {
  return (
    <label className="pf-caption">
      {label}
      <input
        type={type}
        min={type === "number" ? 0 : undefined}
        step="any"
        className="mt-1 h-10 w-full rounded-lg border border-input bg-card px-3 pf-body"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

function QuotaDelta({ snapshots }: { snapshots: NetworkOverheadSnapshot[] }) {
  const latest = [...snapshots].sort((a, b) => b.at.localeCompare(a.at))[0];
  if (!latest)
    return (
      <p className="mt-4 pf-caption text-muted-foreground">
        هنوز snapshot سهمیه‌ای ثبت نشده است.
      </p>
    );
  const vendorGb =
    latest.source === "parsabr"
      ? latest.estimated_usage_gb
      : latest.counter_delta_gb;
  const billedGb =
    latest.matched_billed_bytes === null ||
    latest.matched_billed_bytes === undefined
      ? null
      : gb(latest.matched_billed_bytes);
  const delta =
    billedGb === null || vendorGb === null || vendorGb === undefined
      ? null
      : vendorGb - billedGb;
  return (
    <div className="mt-4 rounded-xl border border-border bg-muted/20 p-3 pf-caption">
      <div className="font-bold">
        آخرین ثبت: {latest.source === "parsabr" ? "پارسابر" : "بک‌پک"}
        {latest.server_id === null
          ? " · کل سرورها"
          : ` · سرور ${latest.server_id}`}
      </div>
      <div className="mt-1 text-muted-foreground">
        مصرف محاسبه‌شده‌ی پنل در بازه‌ی ثبت‌شده:{" "}
        {vendorGb === null || vendorGb === undefined
          ? "—"
          : `${fa(vendorGb)} GB`}{" "}
        · حجم صورتحسابی همان بازه:{" "}
        {billedGb === null ? "—" : `${fa(billedGb)} GB`}
      </div>
      <div className="mt-1 font-bold">
        اختلاف مصرف پنل با صورتحساب همان بازه:{" "}
        {delta === null
          ? "قابل محاسبه نیست"
          : `${delta > 0 ? "+" : ""}${fa(delta)} GB`}
      </div>
    </div>
  );
}

function ConfigRow({
  server,
  config,
  availableNodes,
  onSave,
}: {
  server: NetworkOverheadData["servers"][number];
  config: NetworkOverheadServerConfig;
  availableNodes: NetworkOverheadNode[];
  onSave: (c: NetworkOverheadServerConfig) => void;
}) {
  const [value, setValue] = useState(config);
  const [manualNodeKey, setManualNodeKey] = useState("");
  const update = (patch: Partial<NetworkOverheadServerConfig>) =>
    setValue((old) => ({ ...old, ...patch }));
  const toggleRole = (role: NetworkOverheadRole) =>
    update({
      roles: value.roles.includes(role)
        ? value.roles.filter((r) => r !== role)
        : [...value.roles, role],
    });
  const toggleNode = (key: string, coefficient: number) => {
    const nodes = { ...value.node_coefficients };
    if (key in nodes) delete nodes[key];
    else nodes[key] = coefficient || 1;
    update({ node_coefficients: nodes });
  };
  const primaryRole = value.roles[0] ?? "other";
  return (
    <details className="group rounded-xl border border-border">
      <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-3 p-3">
        <div className="flex items-center gap-3">
          <span
            className={`h-2.5 w-2.5 rounded-full ${roleColors[primaryRole]}`}
          />
          <b className="pf-body">{server.name}</b>
          <span className="pf-caption text-muted-foreground">
            {value.roles.map((r) => roleNames[r]).join("، ") || "بدون نقش"} ·{" "}
            {value.route_mode === "shared" ? "مسیر مشترک" : "چندنودی"}
          </span>
        </div>
        <span className="pf-caption text-primary">بازکردن تنظیمات</span>
      </summary>
      <div className="space-y-4 border-t border-border p-3">
        <div>
          <p className="mb-2 pf-caption font-bold">نقش‌های این سرور</p>
          <div className="flex flex-wrap gap-2">
            {fallbackRoles.map((r) => (
              <label
                key={r}
                className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 pf-caption"
              >
                <input
                  type="checkbox"
                  checked={value.roles.includes(r)}
                  onChange={() => toggleRole(r)}
                />
                {roleNames[r]}
              </label>
            ))}
          </div>
        </div>
        <Field
          label="شناسه مسیرها (با ویرگول جدا کنید)"
          type="text"
          value={value.route_ids.join(", ")}
          onChange={(v) =>
            update({
              route_ids: v
                .split(",")
                .map((x) => x.trim())
                .filter(Boolean),
            })
          }
        />
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <label className="pf-caption">
            مدل مسیر
            <select
              className="mt-1 h-10 w-full rounded-lg border border-input bg-card px-3 pf-body"
              value={value.route_mode}
              onChange={(e) =>
                update({
                  route_mode: e.target.value as "shared" | "multi_node",
                })
              }
            >
              <option value="shared">مشترک</option>
              <option value="multi_node">چندنودی</option>
            </select>
          </label>
          <Field
            label="ضریب جهت ورودی RX"
            value={String(value.rx_weight)}
            onChange={(v) => update({ rx_weight: Number(v) || 0 })}
          />
          <Field
            label="ضریب جهت خروجی TX"
            value={String(value.tx_weight)}
            onChange={(v) => update({ tx_weight: Number(v) || 0 })}
          />
          <Field
            label="هزینه به‌ازای GB"
            value={value.cost_per_gb === null ? "" : String(value.cost_per_gb)}
            onChange={(v) => update({ cost_per_gb: Number(v) || 0 })}
          />
          <label className="pf-caption">
            واحد هزینه
            <select
              className="mt-1 h-10 w-full rounded-lg border border-input bg-card px-3 pf-body"
              value={value.cost_currency}
              onChange={(e) =>
                update({
                  cost_currency: e.target
                    .value as NetworkOverheadServerConfig["cost_currency"],
                })
              }
            >
              <option value="toman">تومان</option>
              <option value="usd">دلار</option>
              <option value="eur">یورو</option>
            </select>
          </label>
        </div>
        {
          <div>
            <p className="mb-2 pf-caption font-bold">
              انتخاب نودهای مسیر و ضریب
            </p>
            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
              {availableNodes.map((n) => {
                const key = `${n.panel_id}:${n.node_id}`;
                const selected = key in value.node_coefficients;
                return (
                  <div
                    key={key}
                    className="flex items-center gap-3 rounded-lg border border-border p-2"
                  >
                    <input
                      aria-label={`انتخاب نود ${n.name}`}
                      type="checkbox"
                      checked={selected}
                      onChange={() => toggleNode(key, n.coefficient ?? 1)}
                    />
                    <span className="min-w-0 flex-1 pf-caption">
                      {n.name} · شناسه {key}
                      <small className="block text-muted-foreground">
                        {n.status ?? "نود شناخته‌شده"}
                      </small>
                    </span>
                    {selected && (
                      <input
                        aria-label={`ضریب ${n.name}`}
                        type="number"
                        min="0"
                        step="any"
                        className="h-9 w-20 rounded-lg border border-input bg-card px-2 pf-caption"
                        value={value.node_coefficients[key]}
                        onChange={(e) =>
                          update({
                            node_coefficients: {
                              ...value.node_coefficients,
                              [key]: Number(e.target.value) || 0,
                            },
                          })
                        }
                      />
                    )}
                  </div>
                );
              })}
              {Object.entries(value.node_coefficients)
                .filter(
                  ([key]) =>
                    !availableNodes.some(
                      (n) => `${n.panel_id}:${n.node_id}` === key,
                    ),
                )
                .map(([key, coefficient]) => (
                  <div
                    key={key}
                    className="flex items-center gap-3 rounded-lg border border-border p-2"
                  >
                    <input
                      aria-label={`انتخاب نود ${key}`}
                      type="checkbox"
                      checked
                      onChange={() => toggleNode(key, coefficient)}
                    />
                    <span className="min-w-0 flex-1 pf-caption">
                      نود ثبت‌شده · {key}
                    </span>
                    <input
                      aria-label={`ضریب نود ${key}`}
                      type="number"
                      min="0"
                      step="any"
                      className="h-9 w-20 rounded-lg border border-input bg-card px-2 pf-caption"
                      value={coefficient}
                      onChange={(e) =>
                        update({
                          node_coefficients: {
                            ...value.node_coefficients,
                            [key]: Number(e.target.value) || 0,
                          },
                        })
                      }
                    />
                  </div>
                ))}
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <input
                aria-label="شناسه پنل و نود"
                placeholder="شناسه پنل:شناسه نود"
                className="h-10 min-w-56 rounded-lg border border-input bg-card px-3 pf-body"
                value={manualNodeKey}
                onChange={(e) => setManualNodeKey(e.target.value)}
              />
              <Button
                type="button"
                variant="outline"
                disabled={
                  !/^\d+:\d+$/.test(manualNodeKey.trim()) ||
                  manualNodeKey.trim() in value.node_coefficients
                }
                onClick={() => {
                  toggleNode(manualNodeKey.trim(), 1);
                  setManualNodeKey("");
                }}
              >
                افزودن شناسه نود
              </Button>
            </div>
          </div>
        }
        <div className="flex justify-end">
          <Button className="gap-2" onClick={() => onSave(value)}>
            <Save className="h-4 w-4" />
            ذخیره تنظیمات
          </Button>
        </div>
      </div>
    </details>
  );
}
