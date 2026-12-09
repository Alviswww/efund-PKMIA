import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { RunEvent } from "./core";
import { buildTraceModel } from "./trace";
import { TraceWaterfall } from "./TraceWaterfall";

const multiAgentEvents: RunEvent[] = [
  { type: "route_decided", runId: "r1", sequence: 1, elapsedMs: 2, tier: "multi_agent", score: 6.0, reasons: ["multi_kb", "compliance_temporal", "multi_dim:4"] },
  { type: "plan_updated", runId: "r1", sequence: 2, elapsedMs: 320, steps: ["核对季报送出日", "核对准则施行日"] },
  { type: "subagent_started", runId: "r1", sequence: 3, elapsedMs: 330, agentId: "researcher-0", agentName: "季报核查员", text: "查送出日" },
  { type: "subagent_started", runId: "r1", sequence: 4, elapsedMs: 332, agentId: "researcher-1", agentName: "准则核查员", text: "查施行日" },
  { type: "tool_started", runId: "r1", sequence: 5, elapsedMs: 400, agentId: "researcher-0", tool: "search_chunks", querySummary: "华夏优势增长 送出日" },
  { type: "tool_finished", runId: "r1", sequence: 6, elapsedMs: 490, agentId: "researcher-0", tool: "search_chunks", status: "completed", querySummary: "华夏优势增长 送出日", citations: [{ citationId: "c1", documentId: "d1", name: "季报.pdf", locator: { page: 1 } }] },
  { type: "tool_started", runId: "r1", sequence: 7, elapsedMs: 410, agentId: "researcher-1", tool: "search_chunks", querySummary: "准则 施行日" },
  { type: "tool_finished", runId: "r1", sequence: 8, elapsedMs: 520, agentId: "researcher-1", tool: "search_chunks", status: "failed", error: { code: "NOT_READY" }, citations: [] },
  { type: "subagent_finished", runId: "r1", sequence: 9, elapsedMs: 900, agentId: "researcher-0", agentName: "季报核查员", status: "completed", citations: [{ citationId: "c1", documentId: "d1", name: "季报.pdf", locator: { page: 1 } }] },
  { type: "subagent_finished", runId: "r1", sequence: 10, elapsedMs: 950, agentId: "researcher-1", agentName: "准则核查员", status: "failed", error: { code: "SUBAGENT_FAILED" }, citations: [] },
  { type: "turn_started", runId: "r1", sequence: 11, elapsedMs: 960, turn: 1 },
  { type: "text_delta", runId: "r1", sequence: 12, elapsedMs: 1100, text: "已核对" },
  { type: "run_finished", runId: "r1", sequence: 13, elapsedMs: 1500, status: "completed", usage: { total_tokens: 4280 } },
];

describe("buildTraceModel & TraceWaterfall", () => {
  it("builds parallel swimlanes with exact millisecond spans and deduplicated citations", () => {
    const model = buildTraceModel(multiAgentEvents, false);
    expect(model.hasTiming).toBe(true);
    expect(model.totalMs).toBe(1500);
    expect(model.route?.tier).toBe("multi_agent");
    expect(model.route?.reasons).toEqual(["跨库范围", "合规/法规核查", "4 项核对维度"]);
    expect(model.subagents).toBe(2);
    expect(model.toolCalls).toBe(2);
    expect(model.evidenceCount).toBe(1);
    expect(model.totalTokens).toBe(4280);
    expect(model.lanes.map((l) => l.id)).toEqual(["coordinator", "researcher-0", "researcher-1"]);
    expect(model.lanes[2].status).toBe("failed");

    const html = renderToStaticMarkup(<TraceWaterfall events={multiAgentEvents} active={false} />);
    expect(html).toContain("多 Agent 协同（6分）");
    expect(html).toContain("季报核查员");
    expect(html).toContain("准则核查员");
    expect(html).toContain("4,280");
    expect(html).toContain("1.50 s");
  });

  it("falls back gracefully to sequence-based spans for legacy history without elapsedMs", () => {
    const legacy: RunEvent[] = [
      { type: "turn_started", runId: "r0", sequence: 1, turn: 1 },
      { type: "tool_started", runId: "r0", sequence: 2, tool: "list_files" },
      { type: "tool_finished", runId: "r0", sequence: 3, tool: "list_files", status: "completed", citations: [] },
      { type: "run_finished", runId: "r0", sequence: 4, status: "completed" },
    ];
    const model = buildTraceModel(legacy, false);
    expect(model.hasTiming).toBe(false);
    expect(model.totalMs).toBeNull();
    expect(model.lanes).toHaveLength(1);
    expect(model.lanes[0].spans.some((s) => s.kind === "tool")).toBe(true);
  });
});
