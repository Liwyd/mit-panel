/*
 * Adapted from the network graph in Liwyd's bull-Tunnel control panel.
 * Copyright (c) 2026 Liwyd. Licensed under the MIT License.
 * See NetworkTopologyGraph.LICENSE for the notice and permission terms.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
type Camera = { x: number; y: number; z: number };
type PointerPoint = { x: number; y: number };
type WireGeometry = EdgeGroup & {
  sx: number;
  sy: number;
  tx: number;
  ty: number;
  path: string;
  badgeX: number;
  badgeY: number;
};

const NODE_WIDTH = 200;
const NODE_HEIGHT = 68;
const MIN_ZOOM = 0.2;
const MAX_ZOOM = 2.5;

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
  const [savedPositions, setSavedPositions] = useState<
    Record<string, PointerPoint>
  >(() => {
    try {
      const parsed = JSON.parse(
        localStorage.getItem("mit-panel.network-topology.positions.v1") || "{}",
      ) as Record<string, unknown>;
      return Object.fromEntries(
        Object.entries(parsed)
          .slice(0, 300)
          .flatMap(([key, value]) => {
            if (!value || typeof value !== "object") return [];
            const { x, y } = value as { x?: unknown; y?: unknown };
            return typeof x === "number" &&
              typeof y === "number" &&
              Number.isFinite(x) &&
              Number.isFinite(y) &&
              Math.abs(x) < 100_000 &&
              Math.abs(y) < 100_000
              ? [[key, { x, y }]]
              : [];
          }),
      );
    } catch {
      return {};
    }
  });
  const dragRef = useRef<{
    key: string;
    pointerId: number;
    clientX: number;
    clientY: number;
    x: number;
    y: number;
  } | null>(null);
  const suppressNodeClick = useRef(false);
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
      activeLaneIds.map((lane, index) => [lane, 150 + index * 300]),
    );
    const placed = activeLaneIds.flatMap((lane) =>
      active
        .filter((node) => node.lane === lane)
        .sort((a, b) => a.name.localeCompare(b.name, "fa"))
        .map((node, row) => ({
          ...node,
          x: laneX.get(lane)!,
          y: 120 + row * 96,
        })),
    );
    return {
      graphNodes: placed.map((node) => ({
        ...node,
        ...(savedPositions[node.key] || {}),
      })),
      disconnected: detached,
    };
  }, [hosts, nodes, routes, savedPositions]);

  useEffect(() => {
    try {
      localStorage.setItem(
        "mit-panel.network-topology.positions.v1",
        JSON.stringify(savedPositions),
      );
    } catch {
      // Private browsing and storage limits should not block graph interaction.
    }
  }, [savedPositions]);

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
  const height = Math.max(
    460,
    ...graphNodes.map((node) => node.y + NODE_HEIGHT / 2 + 120),
  );
  const stageHeight = Math.min(1200, Math.max(560, height + 40));
  const worldWidth = Math.max(
    580,
    lanes.length * 300 + 40,
    ...graphNodes.map((node) => node.x + NODE_WIDTH / 2 + 120),
  );
  const topologyKey = graphNodes.map((node) => node.key).join("|");
  const focusedGroup = edgeGroups.find((group) =>
    group.routes.some((route) => route.id === selectedRoute),
  );
  const disconnectedHosts = disconnected.filter((node) => node.lane < 3);
  const disconnectedNodes = disconnected.filter((node) => node.lane === 3);
  const stageRef = useRef<HTMLDivElement>(null);
  const [camera, setCamera] = useState<Camera>({ x: 0, y: 0, z: 1 });
  const cameraRef = useRef(camera);
  const [graphActive, setGraphActive] = useState(false);
  const [hoveredGroup, setHoveredGroup] = useState<string | null>(null);
  const [hoveredNode, setHoveredNode] = useState<string | null>(null);
  const pointerPoints = useRef(new Map<number, PointerPoint>());
  const panStart = useRef<{
    pointer: PointerPoint;
    camera: Camera;
  } | null>(null);
  const pinchStart = useRef<{
    distance: number;
    zoom: number;
    worldX: number;
    worldY: number;
  } | null>(null);

  const updateCamera = useCallback((next: Camera) => {
    cameraRef.current = next;
    setCamera(next);
  }, []);
  const fitCamera = useCallback(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const bounds = stage.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const zoom = Math.min(
      (bounds.width - 44) / worldWidth,
      (bounds.height - 44) / height,
      1.25,
    );
    updateCamera({
      x: (bounds.width - worldWidth * zoom) / 2,
      y: (bounds.height - height * zoom) / 2,
      z: Math.max(MIN_ZOOM, zoom),
    });
  }, [height, updateCamera, worldWidth]);
  const fitCameraRef = useRef(fitCamera);
  useEffect(() => {
    fitCameraRef.current = fitCamera;
  }, [fitCamera]);
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const fit = () => fitCameraRef.current();
    const frame = requestAnimationFrame(fit);
    const observer = new ResizeObserver(fit);
    observer.observe(stage);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [topologyKey]);
  useEffect(() => {
    const deactivate = (event: PointerEvent) => {
      if (!stageRef.current?.contains(event.target as Node)) {
        setGraphActive(false);
      }
    };
    document.addEventListener("pointerdown", deactivate);
    return () => document.removeEventListener("pointerdown", deactivate);
  }, []);

  const zoomAt = useCallback(
    (clientX: number, clientY: number, factor: number) => {
      const stage = stageRef.current;
      if (!stage) return;
      const bounds = stage.getBoundingClientRect();
      const localX = clientX - bounds.left;
      const localY = clientY - bounds.top;
      const current = cameraRef.current;
      const zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, current.z * factor));
      const worldX = (localX - current.x) / current.z;
      const worldY = (localY - current.y) / current.z;
      updateCamera({
        x: localX - worldX * zoom,
        y: localY - worldY * zoom,
        z: zoom,
      });
    },
    [updateCamera],
  );
  const zoomBy = useCallback(
    (factor: number) => {
      const stage = stageRef.current;
      if (!stage) return;
      const bounds = stage.getBoundingClientRect();
      zoomAt(
        bounds.left + bounds.width / 2,
        bounds.top + bounds.height / 2,
        factor,
      );
    },
    [zoomAt],
  );
  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    setGraphActive(true);
    const target = event.target as HTMLElement;
    if (target.closest(".graph-tools, .graph-node, .graph-wire-hit, button"))
      return;
    const stage = stageRef.current;
    if (!stage) return;
    stage.setPointerCapture(event.pointerId);
    pointerPoints.current.set(event.pointerId, {
      x: event.clientX,
      y: event.clientY,
    });
    if (pointerPoints.current.size === 1) {
      panStart.current = {
        pointer: { x: event.clientX, y: event.clientY },
        camera: cameraRef.current,
      };
      pinchStart.current = null;
    } else if (pointerPoints.current.size === 2) {
      const [a, b] = [...pointerPoints.current.values()];
      const stageBounds = stage.getBoundingClientRect();
      const midpoint = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const current = cameraRef.current;
      pinchStart.current = {
        distance: Math.hypot(a.x - b.x, a.y - b.y),
        zoom: current.z,
        worldX: (midpoint.x - stageBounds.left - current.x) / current.z,
        worldY: (midpoint.y - stageBounds.top - current.y) / current.z,
      };
      panStart.current = null;
    }
  };
  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!pointerPoints.current.has(event.pointerId)) return;
    pointerPoints.current.set(event.pointerId, {
      x: event.clientX,
      y: event.clientY,
    });
    const points = [...pointerPoints.current.values()];
    const stage = stageRef.current;
    if (!stage) return;
    if (points.length === 2 && pinchStart.current) {
      const [a, b] = points;
      const midpoint = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const bounds = stage.getBoundingClientRect();
      const pinch = pinchStart.current;
      const zoom = Math.min(
        MAX_ZOOM,
        Math.max(
          MIN_ZOOM,
          pinch.zoom * (Math.hypot(a.x - b.x, a.y - b.y) / pinch.distance),
        ),
      );
      updateCamera({
        x: midpoint.x - bounds.left - pinch.worldX * zoom,
        y: midpoint.y - bounds.top - pinch.worldY * zoom,
        z: zoom,
      });
    } else if (panStart.current) {
      const start = panStart.current;
      updateCamera({
        ...start.camera,
        x: start.camera.x + event.clientX - start.pointer.x,
        y: start.camera.y + event.clientY - start.pointer.y,
      });
    }
  };
  const handlePointerEnd = (event: React.PointerEvent<HTMLDivElement>) => {
    pointerPoints.current.delete(event.pointerId);
    if (pointerPoints.current.size < 2) pinchStart.current = null;
    if (!pointerPoints.current.size) panStart.current = null;
  };
  const handleWheel = (event: React.WheelEvent<HTMLDivElement>) => {
    if (!graphActive && !event.ctrlKey) return;
    event.preventDefault();
    zoomAt(
      event.clientX,
      event.clientY,
      Math.exp(-event.deltaY * (event.ctrlKey ? 0.01 : 0.0015)),
    );
  };

  const handleNodePointerDown = (
    event: React.PointerEvent<HTMLButtonElement>,
    node: GraphNode,
  ) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    suppressNodeClick.current = false;
    suppressNodeClick.current = false;
    setGraphActive(true);
    dragRef.current = {
      key: node.key,
      pointerId: event.pointerId,
      clientX: event.clientX,
      clientY: event.clientY,
      x: node.x,
      y: node.y,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const handleNodePointerMove = (
    event: React.PointerEvent<HTMLButtonElement>,
  ) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const zoom = cameraRef.current.z || 1;
    const x = Math.max(
      NODE_WIDTH / 2 + 20,
      drag.x + (event.clientX - drag.clientX) / zoom,
    );
    const y = Math.max(
      NODE_HEIGHT / 2 + 30,
      drag.y + (event.clientY - drag.clientY) / zoom,
    );
    if (
      Math.hypot(event.clientX - drag.clientX, event.clientY - drag.clientY) > 4
    )
      suppressNodeClick.current = true;
    setSavedPositions((previous) => ({ ...previous, [drag.key]: { x, y } }));
  };
  const handleNodePointerEnd = (
    event: React.PointerEvent<HTMLButtonElement>,
  ) => {
    if (dragRef.current?.pointerId === event.pointerId) dragRef.current = null;
  };

  const wireGeometry = useMemo<WireGeometry[]>(() => {
    type Side = "left" | "right" | "top" | "bottom";
    type Point = { x: number; y: number };
    type Segment = { a: Point; b: Point };
    type Anchor = Point & { side: Side };
    const endpointSides = new Map<
      string,
      Array<{
        group: EdgeGroup;
        end: "source" | "target";
        other: Point;
        side: Side;
      }>
    >();
    const sideFor = (group: EdgeGroup, end: "source" | "target"): Side => {
      const own = group[end];
      const other = group[end === "source" ? "target" : "source"];
      if (group.source.key === group.target.key) {
        return end === "source" ? "left" : "right";
      }
      if (Math.abs(other.x - own.x) >= Math.abs(other.y - own.y)) {
        return other.x > own.x ? "right" : "left";
      }
      return other.y > own.y ? "bottom" : "top";
    };
    for (const group of edgeGroups) {
      for (const end of ["source", "target"] as const) {
        const node = group[end];
        const side = sideFor(group, end);
        const key = `${node.key}:${side}`;
        const list = endpointSides.get(key) ?? [];
        list.push({
          group,
          end,
          side,
          other: group[end === "source" ? "target" : "source"],
        });
        endpointSides.set(key, list);
      }
    }
    const anchors = new Map<string, Anchor>();
    for (const list of endpointSides.values()) {
      const verticalEdge = list[0].side === "left" || list[0].side === "right";
      list.sort((a, b) =>
        verticalEdge ? a.other.y - b.other.y : a.other.x - b.other.x,
      );
      const node = list[0].group[list[0].end];
      list.forEach((item, index) => {
        const offset =
          ((index + 1) / (list.length + 1) - 0.5) *
          (verticalEdge ? NODE_HEIGHT - 24 : NODE_WIDTH - 24);
        const point: Anchor = verticalEdge
          ? {
              x:
                node.x +
                (item.side === "right" ? NODE_WIDTH / 2 : -NODE_WIDTH / 2),
              y: node.y + offset,
              side: item.side,
            }
          : {
              x: node.x + offset,
              y:
                node.y +
                (item.side === "bottom" ? NODE_HEIGHT / 2 : -NODE_HEIGHT / 2),
              side: item.side,
            };
        anchors.set(`${item.group.key}:${item.end}`, point);
      });
    }
    const nodesForRouting = graphNodes;
    const usedSegments: Segment[] = [];
    const obstacles = (_group: EdgeGroup) =>
      nodesForRouting.map((node) => ({
        left: node.x - NODE_WIDTH / 2 - 10,
        right: node.x + NODE_WIDTH / 2 + 10,
        top: node.y - NODE_HEIGHT / 2 - 10,
        bottom: node.y + NODE_HEIGHT / 2 + 10,
      }));
    const blocked = (
      a: Point,
      b: Point,
      groupObstacles: ReturnType<typeof obstacles>,
    ) => {
      for (const box of groupObstacles) {
        if (a.x === b.x) {
          if (
            a.x > box.left &&
            a.x < box.right &&
            Math.max(Math.min(a.y, b.y), box.top) <
              Math.min(Math.max(a.y, b.y), box.bottom)
          )
            return true;
        } else if (
          a.y > box.top &&
          a.y < box.bottom &&
          Math.max(Math.min(a.x, b.x), box.left) <
            Math.min(Math.max(a.x, b.x), box.right)
        )
          return true;
      }
      return false;
    };
    const segmentCrosses = (first: Segment, second: Segment) => {
      const firstVertical = first.a.x === first.b.x;
      const secondVertical = second.a.x === second.b.x;
      if (firstVertical === secondVertical) {
        if (firstVertical && first.a.x !== second.a.x) return false;
        if (!firstVertical && first.a.y !== second.a.y) return false;
        const firstStart = firstVertical
          ? Math.min(first.a.y, first.b.y)
          : Math.min(first.a.x, first.b.x);
        const firstEnd = firstVertical
          ? Math.max(first.a.y, first.b.y)
          : Math.max(first.a.x, first.b.x);
        const secondStart = firstVertical
          ? Math.min(second.a.y, second.b.y)
          : Math.min(second.a.x, second.b.x);
        const secondEnd = firstVertical
          ? Math.max(second.a.y, second.b.y)
          : Math.max(second.a.x, second.b.x);
        return (
          Math.max(firstStart, secondStart) < Math.min(firstEnd, secondEnd)
        );
      }
      const vertical = firstVertical ? first : second;
      const horizontal = firstVertical ? second : first;
      return (
        vertical.a.x > Math.min(horizontal.a.x, horizontal.b.x) &&
        vertical.a.x < Math.max(horizontal.a.x, horizontal.b.x) &&
        horizontal.a.y > Math.min(vertical.a.y, vertical.b.y) &&
        horizontal.a.y < Math.max(vertical.a.y, vertical.b.y)
      );
    };
    const pathFor = (group: EdgeGroup) => {
      const start = anchors.get(`${group.key}:source`)!;
      const end = anchors.get(`${group.key}:target`)!;
      const normal = (point: Anchor, distance: number): Point => ({
        x:
          point.x +
          (point.side === "right"
            ? distance
            : point.side === "left"
              ? -distance
              : 0),
        y:
          point.y +
          (point.side === "bottom"
            ? distance
            : point.side === "top"
              ? -distance
              : 0),
      });
      const from = normal(start, 24);
      const to = normal(end, 24);
      const snap = (value: number) => Math.round(value / 24) * 24;
      const boxes = obstacles(group);
      const xChannels = new Set<number>([
        from.x,
        to.x,
        snap((from.x + to.x) / 2),
      ]);
      const yChannels = new Set<number>([
        from.y,
        to.y,
        snap((from.y + to.y) / 2),
      ]);
      for (const node of nodesForRouting) {
        xChannels.add(snap(node.x - NODE_WIDTH / 2 - 24));
        xChannels.add(snap(node.x + NODE_WIDTH / 2 + 24));
        yChannels.add(snap(node.y - NODE_HEIGHT / 2 - 24));
        yChannels.add(snap(node.y + NODE_HEIGHT / 2 + 24));
      }
      yChannels.add(
        snap(
          Math.min(...nodesForRouting.map((node) => node.y - NODE_HEIGHT / 2)) -
            40,
        ),
      );
      yChannels.add(
        snap(
          Math.max(...nodesForRouting.map((node) => node.y + NODE_HEIGHT / 2)) +
            40,
        ),
      );
      const candidates: Point[][] = [];
      if (from.x === to.x || from.y === to.y) candidates.push([from, to]);
      for (const x of xChannels)
        candidates.push([from, { x, y: from.y }, { x, y: to.y }, to]);
      for (const y of yChannels)
        candidates.push([from, { x: from.x, y }, { x: to.x, y }, to]);
      const cleanPoints = (points: Point[]) =>
        points.filter(
          (point, index) =>
            index === 0 ||
            point.x !== points[index - 1].x ||
            point.y !== points[index - 1].y,
        );
      const segmentsOf = (points: Point[]): Segment[] =>
        points.slice(1).map((point, index) => ({ a: points[index], b: point }));
      const scored = candidates
        .map((candidate) => {
          const points = cleanPoints(candidate);
          const segments = segmentsOf(points);
          if (segments.some((segment) => blocked(segment.a, segment.b, boxes)))
            return null;
          let score =
            segments.reduce(
              (sum, segment) =>
                sum +
                Math.abs(segment.a.x - segment.b.x) +
                Math.abs(segment.a.y - segment.b.y),
              0,
            ) +
            segments.length * 22;
          for (const segment of segments) {
            for (const prior of usedSegments)
              if (segmentCrosses(segment, prior)) score += 240;
          }
          return { points, segments, score };
        })
        .filter(
          (
            candidate,
          ): candidate is {
            points: Point[];
            segments: Segment[];
            score: number;
          } => candidate !== null,
        );
      scored.sort((a, b) => a.score - b.score);
      const middle = scored[0]?.points || [
        from,
        {
          x: from.x,
          y: Math.min(...nodesForRouting.map((node) => node.y)) - 40,
        },
        { x: to.x, y: Math.min(...nodesForRouting.map((node) => node.y)) - 40 },
        to,
      ];
      const points = cleanPoints([
        start,
        from,
        ...middle.slice(1, -1),
        to,
        end,
      ]);
      usedSegments.push(...segmentsOf(points));
      const d = points
        .map((point, index) => `${index ? "L" : "M"} ${point.x} ${point.y}`)
        .join(" ");
      const segments = segmentsOf(points);
      const totalLength = segments.reduce(
        (sum, segment) =>
          sum +
          Math.abs(segment.a.x - segment.b.x) +
          Math.abs(segment.a.y - segment.b.y),
        0,
      );
      let remaining = totalLength / 2;
      let badge = points[0];
      for (const segment of segments) {
        const length =
          Math.abs(segment.a.x - segment.b.x) +
          Math.abs(segment.a.y - segment.b.y);
        if (remaining <= length) {
          const ratio = length ? remaining / length : 0;
          badge = {
            x: segment.a.x + (segment.b.x - segment.a.x) * ratio,
            y: segment.a.y + (segment.b.y - segment.a.y) * ratio,
          };
          break;
        }
        remaining -= length;
      }
      return { d, points, badge };
    };
    const result: WireGeometry[] = [];
    const order = [...edgeGroups].sort(
      (a, b) =>
        Math.abs(b.source.x - b.target.x) - Math.abs(a.source.x - a.target.x),
    );
    for (const group of order) {
      const { d, badge } = pathFor(group);
      const start = anchors.get(`${group.key}:source`)!;
      const end = anchors.get(`${group.key}:target`)!;
      result.push({
        ...group,
        sx: start.x,
        sy: start.y,
        tx: end.x,
        ty: end.y,
        path: d,
        badgeX: badge.x,
        badgeY: badge.y,
      });
    }
    const orderIndex = new Map(order.map((group, index) => [group.key, index]));
    return result.sort(
      (a, b) =>
        (orderIndex.get(
          edgeGroups.find((group) => group.key === a.key)?.key || "",
        ) ?? 0) -
        (orderIndex.get(
          edgeGroups.find((group) => group.key === b.key)?.key || "",
        ) ?? 0),
    );
  }, [edgeGroups, graphNodes]);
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
        <div className="flex items-center gap-2">
          <span className="text-muted-foreground">
            {fa(disconnected.length)} گره بدون مسیر
          </span>
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-[11px]"
            onClick={() => {
              setSavedPositions({});
              requestAnimationFrame(() => requestAnimationFrame(fitCamera));
            }}
          >
            بازنشانی چیدمان
          </Button>
        </div>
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
          ref={stageRef}
          dir="ltr"
          className={`relative hidden min-h-[480px] overflow-hidden rounded-2xl border border-border bg-background sm:block ${graphActive ? "ring-1 ring-primary/40" : ""}`}
          style={{ height: `${stageHeight}px`, touchAction: "none" }}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerEnd}
          onPointerCancel={handlePointerEnd}
          onWheel={handleWheel}
        >
          <div className="graph-tools absolute left-3 top-3 z-30 flex items-center gap-1 rounded-xl border border-border bg-background/95 p-1 shadow-lg backdrop-blur">
            <Button
              size="sm"
              variant="ghost"
              className="h-8 w-8 px-0"
              aria-label="بزرگ‌نمایی"
              title="بزرگ‌نمایی"
              onClick={() => zoomBy(1.2)}
            >
              +
            </Button>
            <span className="min-w-12 text-center text-[11px] tabular-nums text-muted-foreground">
              {fa(Math.round(camera.z * 100))}٪
            </span>
            <Button
              size="sm"
              variant="ghost"
              className="h-8 w-8 px-0"
              aria-label="کوچک‌نمایی"
              title="کوچک‌نمایی"
              onClick={() => zoomBy(1 / 1.2)}
            >
              −
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-8 px-2 text-[11px]"
              onClick={fitCamera}
            >
              جای‌گیری
            </Button>
          </div>
          <div className="pointer-events-none absolute bottom-3 left-3 z-20 rounded-lg border border-border/70 bg-background/90 px-2 py-1 text-[10px] text-muted-foreground">
            فضای خالی را بکشید تا جابه‌جا شود · چرخ ماوس برای بزرگ‌نمایی
          </div>
          <div
            className="absolute left-0 top-0 will-change-transform"
            style={{
              width: worldWidth,
              height,
              transform: `translate(${camera.x}px, ${camera.y}px) scale(${camera.z})`,
              transformOrigin: "0 0",
              backgroundImage:
                "radial-gradient(hsl(var(--border)) 1px, transparent 1px)",
              backgroundSize: "24px 24px",
            }}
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
              className="absolute inset-0 h-full w-full overflow-visible"
              viewBox={`0 0 ${worldWidth} ${height}`}
              preserveAspectRatio="none"
              aria-label="نمودار جهت‌دار توپولوژی"
            >
              <defs>
                <marker
                  id="topology-route-arrow"
                  markerUnits="userSpaceOnUse"
                  markerWidth="7"
                  markerHeight="7"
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
                  markerUnits="userSpaceOnUse"
                  markerWidth="7"
                  markerHeight="7"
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
              {wireGeometry.map((geometry) => {
                const {
                  source,
                  target,
                  routes: members,
                  path,
                  badgeX,
                  badgeY,
                } = geometry;
                const route =
                  members.find((item) => item.id === selectedRoute) ||
                  members[0];
                const selected = members.some(
                  (item) => item.id === selectedRoute,
                );
                const stale = members.some((item) => item.stale);
                const highlighted =
                  hoveredGroup === geometry.key ||
                  (hoveredNode !== null &&
                    (source.key === hoveredNode ||
                      target.key === hoveredNode)) ||
                  (!hoveredGroup &&
                    !hoveredNode &&
                    focusedGroup?.key === geometry.key);
                const dimmed =
                  (hoveredGroup !== null ||
                    hoveredNode !== null ||
                    focusedGroup !== undefined) &&
                  !highlighted;
                return (
                  <g
                    key={geometry.key}
                    className={dimmed ? "opacity-20" : "opacity-100"}
                  >
                    <path
                      d={path}
                      fill="none"
                      stroke="currentColor"
                      className={
                        selected || hoveredGroup === geometry.key
                          ? "text-amber-500"
                          : stale
                            ? "text-amber-500/50"
                            : "text-primary/45"
                      }
                      strokeWidth={
                        selected || hoveredGroup === geometry.key
                          ? 4
                          : Math.min(
                              3.2,
                              1.7 + Math.log2(members.length + 1) * 0.45,
                            )
                      }
                      strokeDasharray={
                        members.every((item) => item.mode === "manual")
                          ? "7 4"
                          : "4 4"
                      }
                      markerEnd={`url(#topology-route-arrow${selected || hoveredGroup === geometry.key ? "-active" : ""})`}
                      vectorEffect="non-scaling-stroke"
                    />
                    <path
                      d={path}
                      fill="none"
                      stroke="transparent"
                      strokeWidth="18"
                      className="graph-wire-hit pointer-events-auto cursor-pointer focus:outline-none"
                      role="button"
                      tabIndex={0}
                      aria-label={`${members.length} مسیر از ${source.name} به ${target.name}`}
                      onMouseEnter={() => setHoveredGroup(geometry.key)}
                      onMouseLeave={() => setHoveredGroup(null)}
                      onFocus={() => setHoveredGroup(geometry.key)}
                      onBlur={() => setHoveredGroup(null)}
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
                    {(selected || hoveredGroup === geometry.key) && (
                      <g
                        transform={`translate(${badgeX} ${badgeY})`}
                        aria-hidden="true"
                      >
                        <circle
                          r="13"
                          className="fill-background stroke-primary/50"
                          strokeWidth="1.5"
                        />
                        <text
                          textAnchor="middle"
                          dominantBaseline="central"
                          className="fill-foreground font-bold"
                          fontSize="11"
                        >
                          {members.length > 1 ? fa(members.length) : "•"}
                        </text>
                      </g>
                    )}
                  </g>
                );
              })}
            </svg>
            {graphNodes.map((node) => {
              const involved =
                hoveredNode === node.key ||
                focusedGroup?.source.key === node.key ||
                focusedGroup?.target.key === node.key ||
                (hoveredGroup !== null &&
                  edgeGroups.some(
                    (group) =>
                      group.key === hoveredGroup &&
                      (group.source.key === node.key ||
                        group.target.key === node.key),
                  ));
              const dimmed =
                (hoveredNode !== null ||
                  hoveredGroup !== null ||
                  focusedGroup !== undefined) &&
                !involved;
              const tone = {
                sky: "border-sky-500/50 bg-card",
                violet: "border-violet-500/50 bg-card",
                slate: "border-border bg-card",
                green: "border-emerald-500/50 bg-card",
                amber: "border-amber-500/50 bg-card",
              }[node.tone];
              return (
                <button
                  key={node.key}
                  type="button"
                  className={`graph-node absolute z-10 flex h-[68px] w-[200px] cursor-grab touch-none flex-col justify-center rounded-xl border px-3 text-left shadow-md transition hover:shadow-lg active:cursor-grabbing ${tone} ${involved ? "ring-2 ring-amber-500/50" : ""} ${dimmed ? "opacity-35" : "opacity-100"}`}
                  style={{
                    left: node.x - NODE_WIDTH / 2,
                    top: node.y - NODE_HEIGHT / 2,
                  }}
                  aria-label={`${node.name}، ${node.detail}`}
                  onMouseEnter={() => setHoveredNode(node.key)}
                  onMouseLeave={() => setHoveredNode(null)}
                  onFocus={() => setHoveredNode(node.key)}
                  onBlur={() => setHoveredNode(null)}
                  onPointerDown={(event) => handleNodePointerDown(event, node)}
                  onPointerMove={handleNodePointerMove}
                  onPointerUp={handleNodePointerEnd}
                  onPointerCancel={handleNodePointerEnd}
                  onClick={() => {
                    if (suppressNodeClick.current) {
                      suppressNodeClick.current = false;
                      return;
                    }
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
