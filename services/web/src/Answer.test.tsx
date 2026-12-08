import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { RunEvent } from "./core";
import { Answer, AgentActivityPanel, type Message } from "./Answer";
const message: Message = {
  id: "m",
  role: "assistant",
  content: "",
  status: "completed",
  events: [],
};
describe("answer rendering", () => {
  it("renders GFM tables and repeated citation buttons without raw HTML or remote images", () => {
    const html = renderToStaticMarkup(
      <Answer
        message={{
          ...message,
          content:
            "|份额|费率|\n|---|---|\n|A|0.15%|\n\n[cite:abc] [cite:abc]\n\n<script>alert(1)</script>\n\n![spy](https://example.invalid/track)",
        }}
        onCitation={() => {}}
      />,
    );
    expect(html).toContain("<table>");
    expect(html).toContain("【1】");
    expect(html).toContain("参考来源 · 1");
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img");
  });
  it("keeps partial text and explicit failure visible; missing usage is not zero", () => {
    const html = renderToStaticMarkup(
      <Answer
        message={{
          ...message,
          content: "部分答案",
          status: "failed",
          error: "CANCELLED",
        }}
        onCitation={() => {}}
      />,
    );
    expect(html).toContain("部分答案");
    expect(html).toContain("已取消（部分内容）");
    expect(html).not.toContain("0 tokens");
  });
});

describe("Agent activity", () => {
  const event = (type: string, sequence: number, data = {}) => ({ type, runId: "r", sequence, ...data });
  const panel = (overrides: Partial<Message>) => renderToStaticMarkup(<AgentActivityPanel message={{ ...message, ...overrides }} />);
  it("removes role labels and keeps the user bubble separate from activity", () => {
    const html = renderToStaticMarkup(<Answer message={{ ...message, role: "user", content: "核对费率" }} onCitation={() => {}} />);
    expect(html).toContain('class="message user"');
    expect(html).not.toContain("message-label");
    expect(html).not.toContain("PKMIA · 资料核对");
    expect(html).not.toContain("Agent 执行进度");
  });
  it("expands live reasoning and shows a waiting node before tool or text arrives", () => {
    const html = panel({ status: "running", events: [event("run_started", 1), event("turn_started", 2, { turn: 2 })] });
    expect(html).toContain('aria-expanded="true"');
    expect(html).toContain("正在第 2 轮推理");
    expect(html).toContain("等待工具或正文");
    expect(html).not.toContain("思考过程");
    expect(html).not.toContain("子任务");
  });
  it("distinguishes connecting, tool results, and text generation without inventing tool starts", () => {
    expect(panel({ status: "running" })).toContain("正在连接，等待执行事件");
    const events = [event("turn_started", 1, { turn: 1 }), event("tool_finished", 2, { tool: "search_chunks", status: "completed", querySummary: "管理费" })];
    const html = panel({ status: "running", events });
    expect(html).toContain("正在核对工具结果");
    expect(html).toContain("检索片段");
    expect(html).toContain("管理费");
    expect(html).toContain("1 次工具调用");
    expect(panel({ status: "running", events: [...events, event("text_delta", 3, { text: "结论" })] })).toContain("正在生成核对结论");
  });
  it("collapses completed history and uses recorded duration instead of a fabricated timer", () => {
    const html = panel({ startedAt: 1000, finishedAt: 4500, events: [event("turn_started", 1, { turn: 1 }), event("run_finished", 2, { status: "completed" })] });
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("核对完成");
    expect(html).toContain("3.5 秒");
    expect(html).not.toContain("activity-timeline");
    expect(panel({})).toContain("耗时未记录");
  });
  it("keeps failure and cancellation semantics distinct, including terminal event errors", () => {
    expect(panel({ status: "failed" })).toContain("核对失败");
    const html = panel({ status: "failed", events: [event("run_finished", 1, { status: "failed", errorCode: "CANCELLED" })] });
    expect(html).toContain("activity cancelled");
    expect(html).toContain("已取消");
    expect(html).not.toContain("核对完成");
  });
  it("renders optional extension slots only for supplied events and escapes their contents", () => {
    const html = panel({ status: "running", events: [
      event("plan_updated", 1, { steps: ["核查报告期"] }),
      event("thinking_delta", 2, { text: "<script>unsafe</script>" }),
      event("subagent_started", 3, { agentId: "a", agentName: "资料核查" }),
      event("subagent_finished", 4, { agentId: "a" }),
    ] });
    expect(html).toContain("核查报告期");
    expect(html).toContain("思考过程");
    expect(html).toContain("资料核查");
    expect(html).toContain("已完成");
    expect(html).not.toContain("<script>");
  });
});


it("shows live tool starts and converges researcher success and failure", () => {
  const events: RunEvent[] = [
    { type: "subagent_started", runId: "r", sequence: 1, agentId: "a", agentName: "A核查员" },
    { type: "subagent_started", runId: "r", sequence: 2, agentId: "c", agentName: "C核查员" },
    { type: "subagent_finished", runId: "r", sequence: 3, agentId: "c", status: "failed", error: { code: "TIMEOUT" } },
    { type: "tool_started", runId: "r", sequence: 4, agentId: "a", tool: "search_chunks" },
  ];
  const render = (items: typeof events) => renderToStaticMarkup(<AgentActivityPanel message={{ ...message, status: "running", events: items }} />);
  expect(render(events)).toContain("正在调用检索片段");
  expect(render(events)).toContain("模型请求超时");
  const html = render([...events,
    { type: "tool_finished", runId: "r", sequence: 5, agentId: "a", tool: "search_chunks", status: "completed" },
    { type: "subagent_finished", runId: "r", sequence: 6, agentId: "a", status: "completed" },
  ]);
  expect(html).toContain("已完成");
  expect(html).not.toContain("正在调用检索片段");
  expect(html).toContain("1 次工具调用");
});
