import type { RunEvent } from "./core";

export type TraceSpanKind = "route" | "plan" | "turn" | "tool" | "subagent" | "answer";

export interface TraceSpan {
  id: string;
  laneId: string;
  kind: TraceSpanKind;
  label: string;
  status: "running" | "completed" | "failed";
  start: number;
  end: number;
  duration: number;
  leftPct: number;
  widthPct: number;
  citationsCount: number;
  detail?: string;
  errorCode?: string;
}

export interface TraceLane {
  id: string;
  label: string;
  role: "coordinator" | "subagent";
  status: "running" | "completed" | "failed";
  spans: TraceSpan[];
}

export interface RouteSummary {
  tier: "fast" | "single_plan" | "multi_agent";
  tierLabel: string;
  score: number;
  reasons: string[];
}

export interface TraceModel {
  hasTiming: boolean;
  totalScale: number;
  totalMs: number | null;
  route: RouteSummary | null;
  turns: number;
  toolCalls: number;
  subagents: number;
  evidenceCount: number;
  totalTokens: number | null;
  lanes: TraceLane[];
}

const TOOL_LABELS: Record<string, string> = {
  search_chunks: "检索片段",
  list_files: "列出文件",
  read_document: "读取原文",
};

const TIER_LABELS: Record<string, string> = {
  fast: "快路径",
  single_plan: "轻量规划",
  multi_agent: "多 Agent 协同",
};

const REASON_LABELS: Record<string, string> = {
  multi_kb: "跨库范围",
  multi_entity: "多目标实体",
  dual_share: "A/C 双份额",
  comparison_intent: "对比意图",
  compliance_temporal: "合规/法规核查",
  single_doc_discount: "单文档限定折扣",
};

export function formatReason(code: string): string {
  if (code.startsWith("multi_dim:")) {
    return `${code.slice("multi_dim:".length)} 项核对维度`;
  }
  return REASON_LABELS[code] || code;
}

export function formatDuration(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return "—";
  if (ms < 1000) return `${Math.max(0, Math.round(ms))} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}

export function buildTraceModel(events: RunEvent[], active: boolean): TraceModel {
  const hasTiming = events.some((e) => typeof e.elapsedMs === "number");
  const pos = (e: RunEvent) => (hasTiming ? (e.elapsedMs ?? 0) : e.sequence);
  const maxPos = events.length ? Math.max(...events.map(pos), 1) : 1;
  const minPos = hasTiming ? 0 : (events.length ? Math.min(...events.map(pos)) : 0);
  const totalScale = Math.max(1, maxPos - minPos);

  const routeEvent = events.find((e) => e.type === "route_decided" && e.tier);
  const route: RouteSummary | null = routeEvent?.tier
    ? {
        tier: routeEvent.tier,
        tierLabel: TIER_LABELS[routeEvent.tier] || routeEvent.tier,
        score: routeEvent.score ?? 0,
        reasons: (routeEvent.reasons || []).map(formatReason),
      }
    : null;

  const terminal = events.find((e) => e.type === "run_finished");
  const totalTokens =
    typeof terminal?.usage?.total_tokens === "number"
      ? terminal.usage.total_tokens
      : null;

  const evidenceIds = new Set<string>();
  for (const e of events) {
    for (const c of e.citations || []) {
      evidenceIds.add(c.citationId);
    }
  }

  const lanesMap = new Map<string, TraceLane>();
  const ensureLane = (
    id: string,
    label: string,
    role: "coordinator" | "subagent",
  ): TraceLane => {
    let lane = lanesMap.get(id);
    if (!lane) {
      lane = { id, label, role, status: active ? "running" : "completed", spans: [] };
      lanesMap.set(id, lane);
    }
    return lane;
  };

  const coordLane = ensureLane("coordinator", "主循环", "coordinator");
  if (terminal?.status === "failed") coordLane.status = "failed";
  else if (terminal) coordLane.status = "completed";

  const makeSpan = (
    id: string,
    laneId: string,
    kind: TraceSpanKind,
    label: string,
    status: "running" | "completed" | "failed",
    start: number,
    end: number,
    citationsCount = 0,
    detail?: string,
    errorCode?: string,
  ): TraceSpan => {
    const clampedEnd = Math.max(start, end);
    const leftPct = Math.min(98, Math.max(0, ((start - minPos) / totalScale) * 100));
    const rawWidth = ((clampedEnd - start) / totalScale) * 100;
    const widthPct = Math.min(100 - leftPct, Math.max(2.5, rawWidth));
    return {
      id,
      laneId,
      kind,
      label,
      status,
      start,
      end: clampedEnd,
      duration: clampedEnd - start,
      leftPct: Math.round(leftPct * 10) / 10,
      widthPct: Math.round(widthPct * 10) / 10,
      citationsCount,
      detail,
      errorCode,
    };
  };

  // 1. Route & plan spans
  if (routeEvent && route) {
    const p = pos(routeEvent);
    coordLane.spans.push(
      makeSpan(
        `route-${routeEvent.sequence}`,
        "coordinator",
        "route",
        `路由判定 · ${route.tierLabel}`,
        "completed",
        minPos,
        p,
        0,
        route.reasons.length ? `评分 ${route.score}：${route.reasons.join("、")}` : `评分 ${route.score}`,
      ),
    );
  }
  const planEvent = events.find((e) => e.type === "plan_updated");
  if (planEvent) {
    const startP = routeEvent ? pos(routeEvent) : minPos;
    const endP = pos(planEvent);
    coordLane.spans.push(
      makeSpan(
        `plan-${planEvent.sequence}`,
        "coordinator",
        "plan",
        `结构化规划（${planEvent.steps?.length || 0} 步）`,
        "completed",
        startP,
        endP,
        0,
        planEvent.steps?.join(" → "),
      ),
    );
  }

  // 2. Subagent lanes
  const subStarts = events.filter((e) => e.type === "subagent_started");
  for (const s of subStarts) {
    const aid = s.agentId || `sub-${s.sequence}`;
    const endEv = events.find(
      (e) => e.type === "subagent_finished" && e.agentId === s.agentId && e.sequence > s.sequence,
    );
    const lane = ensureLane(aid, s.agentName || aid, "subagent");
    const status: "running" | "completed" | "failed" = endEv
      ? endEv.status === "failed"
        ? "failed"
        : "completed"
      : active
        ? "running"
        : "failed";
    lane.status = status;
    lane.spans.push(
      makeSpan(
        `sub-${s.sequence}`,
        aid,
        "subagent",
        s.agentName || "子任务核查",
        status,
        pos(s),
        endEv ? pos(endEv) : maxPos,
        endEv?.citations?.length || 0,
        s.text,
        endEv?.error?.code,
      ),
    );
  }

  // 3. Coordinator turns
  const turnEvents = events.filter((e) => e.type === "turn_started" && !e.agentId);
  for (let i = 0; i < turnEvents.length; i++) {
    const cur = turnEvents[i];
    const nextTurn = turnEvents[i + 1];
    const endP = nextTurn ? pos(nextTurn) : maxPos;
    const isLast = i === turnEvents.length - 1;
    const status: "running" | "completed" | "failed" =
      isLast && active ? "running" : terminal?.status === "failed" && isLast ? "failed" : "completed";
    coordLane.spans.push(
      makeSpan(
        `turn-${cur.sequence}`,
        "coordinator",
        "turn",
        `第 ${cur.turn || i + 1} 轮推理`,
        status,
        pos(cur),
        endP,
      ),
    );
  }

  // 4. Tool spans (matched FIFO per (agentId, tool))
  const openTools = new Map<string, RunEvent[]>();
  const finishedToolCount = events.filter((e) => e.type === "tool_finished").length;
  for (const e of events) {
    if (e.type === "tool_started") {
      const key = `${e.agentId || "coordinator"}::${e.tool || ""}`;
      const q = openTools.get(key) || [];
      q.push(e);
      openTools.set(key, q);
    } else if (e.type === "tool_finished") {
      const laneId = e.agentId || "coordinator";
      const key = `${laneId}::${e.tool || ""}`;
      const startEv = openTools.get(key)?.shift();
      const lane = ensureLane(
        laneId,
        laneId === "coordinator" ? "主循环" : laneId,
        laneId === "coordinator" ? "coordinator" : "subagent",
      );
      const status: "completed" | "failed" = e.status === "failed" ? "failed" : "completed";
      lane.spans.push(
        makeSpan(
          `tool-${e.sequence}`,
          laneId,
          "tool",
          TOOL_LABELS[e.tool || ""] || e.tool || "工具调用",
          status,
          startEv ? pos(startEv) : pos(e),
          pos(e),
          e.citations?.length || 0,
          e.querySummary || undefined,
          e.error?.code,
        ),
      );
    }
  }
  // Any still-open tool calls
  for (const [key, list] of openTools.entries()) {
    const laneId = key.split("::")[0];
    const lane = ensureLane(
      laneId,
      laneId === "coordinator" ? "主循环" : laneId,
      laneId === "coordinator" ? "coordinator" : "subagent",
    );
    for (const s of list) {
      lane.spans.push(
        makeSpan(
          `tool-open-${s.sequence}`,
          laneId,
          "tool",
          TOOL_LABELS[s.tool || ""] || s.tool || "工具调用",
          active ? "running" : "failed",
          pos(s),
          maxPos,
          0,
          s.querySummary || undefined,
        ),
      );
    }
  }

  // 5. Text generation span
  const deltas = events.filter((e) => e.type === "text_delta");
  if (deltas.length) {
    const first = deltas[0];
    const lastDelta = deltas[deltas.length - 1];
    coordLane.spans.push(
      makeSpan(
        `answer-${first.sequence}`,
        "coordinator",
        "answer",
        "流式生成结论",
        active ? "running" : terminal?.status === "failed" ? "failed" : "completed",
        pos(first),
        pos(lastDelta),
        0,
        `${deltas.length} 个文本分片`,
      ),
    );
  }

  return {
    hasTiming,
    totalScale,
    totalMs: hasTiming ? maxPos : null,
    route,
    turns: turnEvents.length,
    toolCalls: finishedToolCount,
    subagents: subStarts.length,
    evidenceCount: evidenceIds.size,
    totalTokens,
    lanes: [...lanesMap.values()],
  };
}
