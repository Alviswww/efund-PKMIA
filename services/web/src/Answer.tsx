import { useEffect, useState } from "react";
import {
  ChevronRight, Search, FolderOpen, FileText, Check,
  LoaderCircle, CircleAlert, CircleStop,
} from "lucide-react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  references,
  citationMarkdown,
  errorText,
  type RunEvent,
  type Citation,
} from "./core";
import { TraceWaterfall } from "./TraceWaterfall";
export interface Message {
  id: string;
  role: string;
  content: string;
  status: string;
  events: RunEvent[];
  error?: string;
  startedAt?: number;
  finishedAt?: number;
}
export function locator(value: Record<string, unknown> = {}) {
  return Object.entries(value)
    .map(
      ([k, v]) =>
        `${({ page: "页码", lineStart: "起始行", lineEnd: "结束行", paragraph: "段落", row: "表格行" } as Record<string, string>)[k] || k}: ${v}`,
    )
    .join(" · ");
}
const toolName: Record<string, string> = {
  search_chunks: "检索片段",
  list_files: "列出文件",
  read_document: "读取原文",
};
export function AgentActivityPanel({ message }: { message: Message }) {
  const { events } = message;
  const terminal = events.find((e) => e.type === "run_finished");
  const active = message.status === "running" && !terminal;
  const cancelled = (message.error || terminal?.errorCode) === "CANCELLED";
  const failed = message.status === "failed" || terminal?.status === "failed";
  const outcome = active ? "running"
    : cancelled ? "cancelled" : failed ? "failed" : "completed";
  const tools = events.filter((e) => e.type === "tool_finished");
  const turns = events.filter((e) => e.type === "turn_started");
  const last = events
    .filter((e) => ["turn_started", "tool_started", "tool_finished", "text_delta"].includes(e.type))
    .at(-1);
  const turn = turns.at(-1)?.turn || 1;
  const stage = !events.length ? "正在连接执行服务…"
    : last?.type === "text_delta" ? "正在生成核对结论…"
    : last?.type === "tool_started" ? `正在调用${toolName[last.tool!] || last.tool}…`
    : last?.type === "tool_finished" ? "正在核对工具结果…"
    : `正在第 ${turn} 轮推理…`;
  const [expanded, setExpanded] = useState(active);
  const [viewMode, setViewMode] = useState<"timeline" | "trace">("timeline");
  const [now, setNow] = useState(Date.now);
  useEffect(() => setExpanded(active), [active]);
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(Date.now()), 250);
    return () => window.clearInterval(timer);
  }, [active]);
  // Live duration is measured by the browser; history uses persisted run timestamps.
  const duration = message.startedAt !== undefined && (active || message.finishedAt !== undefined)
    ? `${(Math.max(0, (active ? now : message.finishedAt!) - message.startedAt) / 1000).toFixed(1)} 秒`
    : "耗时未记录";
  const StatusIcon = active ? LoaderCircle
    : cancelled ? CircleStop : failed ? CircleAlert : Check;
  const steps = events.filter(
    (e) => e.type === "turn_started" || e.type === "tool_finished" ||
      (e.type === "tool_started" && !events.some((end) => end.type === "tool_finished" && end.tool === e.tool && end.agentId === e.agentId && end.sequence > e.sequence)),
  );
  // Reserved extension slots: rendered only when the backend actually emits them.
  const plan = events.filter((e) => e.type === "plan_updated").at(-1);
  const routeEv = events.find((e) => e.type === "route_decided" && e.tier);
  const routeBadge = routeEv?.tier === "multi_agent" ? "多Agent"
    : routeEv?.tier === "single_plan" ? "轻量规划"
    : routeEv?.tier === "fast" ? "快路径" : "";
  const thinking = events
    .filter((e) => e.type === "thinking_delta")
    .map((e) => e.text || "")
    .join("");
  const agents = events.filter((e) => e.type === "subagent_started");
  return (
    <section className={`activity ${outcome}`} aria-label="Agent 执行进度">
      <button
        className="activity-toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        <StatusIcon size={16} className={active ? "spin" : ""} />
        <span className="activity-title" role="status">
          {active ? stage : cancelled ? "已取消" : failed ? "核对失败" : "核对完成"}
        </span>
        <span className="activity-summary">
          {routeBadge ? `${routeBadge} · ` : ""}{turns.length} 轮 · {tools.length} 次工具调用 · {duration}
        </span>
        <ChevronRight size={14} className={expanded ? "rotated" : ""} />
      </button>
      {expanded && (
        <div className="activity-body">
          <div className="activity-tabs" role="tablist" aria-label="调用轨迹视图切换">
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "timeline"}
              className={viewMode === "timeline" ? "active" : ""}
              onClick={() => setViewMode("timeline")}
            >
              时间线
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "trace"}
              className={viewMode === "trace" ? "active" : ""}
              onClick={() => setViewMode("trace")}
            >
              Trace 瀑布图
            </button>
          </div>
          {viewMode === "trace" ? (
            <TraceWaterfall events={events} active={active} />
          ) : (
            <>
          {plan?.steps && (
            <ul className="activity-plan">
              {plan.steps.map((step, i) => <li key={i}>{step}</li>)}
            </ul>
          )}
          {thinking && (
            <details>
              <summary>思考过程</summary>
              <p>{thinking}</p>
            </details>
          )}
          <ol className="activity-timeline">
            {steps.map((e) => {
              const Icon = e.type === "turn_started" ? LoaderCircle
                : e.tool === "search_chunks" ? Search
                : e.tool === "list_files" ? FolderOpen : FileText;
              const pending = active && (e.type === "tool_started" || (e === last && e.type === "turn_started"));
              return (
                <li key={e.sequence}>
                  <span className="activity-node">
                    <Icon size={14} className={pending ? "spin" : ""} />
                  </span>
                  {e.type === "turn_started" ? (
                    <>
                      <strong>第 {e.turn} 轮推理</strong>
                      {pending && <p className="pulse">正在分析问题，等待工具或正文…</p>}
                    </>
                  ) : (
                    <>
                      <strong>{toolName[e.tool!] || e.tool}</strong>
                      <span className={"badge " + (pending ? "processing" : e.status === "completed" ? "ready" : "failed")}>
                        {pending ? "进行中" : e.status === "completed" ? "成功" : "失败"}
                      </span>
                      <p>
                        {e.querySummary || "读取授权范围内资料"} · {e.citations?.length || 0} 条证据
                      </p>
                      {e.error && <p className="error">{errorText(new Error(e.error.code))}</p>}
                    </>
                  )}
                </li>
              );
            })}
            {active && !steps.length && (
              <li>
                <span className="activity-node"><LoaderCircle size={14} className="spin" /></span>
                <p>正在连接，等待执行事件…</p>
              </li>
            )}
            {last?.type === "text_delta" && (
              <li>
                <span className="activity-node"><FileText size={14} /></span>
                <strong>{active ? "正在生成核对结论…" : failed ? "已保留部分内容" : "核对结论已生成"}</strong>
              </li>
            )}
          </ol>
          {agents.map((e) => {
            const end = events.find((item) => item.type === "subagent_finished" && item.agentId === e.agentId);
            const agentTools = tools.filter((item) => item.agentId === e.agentId);
            return <details className="activity-subagent" key={e.sequence}>
              <summary>{e.agentName || "子任务"} · {end ? end.status === "failed" ? "失败" : "已完成" : active ? "进行中" : "已中断"} · {end?.citations?.length || 0} 条证据</summary>
              <p>{agentTools.length} 次工具调用</p>
              {agentTools.map((item) => <p key={item.sequence}>{toolName[item.tool!] || item.tool} · {item.status === "completed" ? "成功" : "失败"}</p>)}
              {end?.error && <p className="error">{errorText(new Error(end.error.code))}</p>}
            </details>;
          })}
            </>
          )}
        </div>
      )}
    </section>
  );
}
export function Answer({
  message,
  onCitation,
}: {
  message: Message;
  onCitation: (id: string, ref?: Citation) => void;
}) {
  const ids = references(message.content),
    refs = new Map(
      message.events
        .flatMap((e) => e.citations || [])
        .map((c) => [c.citationId, c]),
    );
  const terminal = message.events.find((e) => e.type === "run_finished");
  return (
    <article className={"message " + message.role}>
      {message.role === "assistant" && <AgentActivityPanel message={message} />}
      <div className="markdown">
        <Markdown
          remarkPlugins={[remarkGfm]}
          components={{
            img: ({ alt }) => <span>[图片：{alt || "未加载"}]</span>,
            a: ({ href, children }) =>
              href?.startsWith("#citation-") ? (
                <button
                  className="citation"
                  title={
                    refs.get(decodeURIComponent(href.slice(10)))?.name ||
                    "核查原文"
                  }
                  onClick={() => {
                    const id = decodeURIComponent(href.slice(10));
                    onCitation(id, refs.get(id));
                  }}
                >
                  {children}
                </button>
              ) : (
                <a href={href} target="_blank" rel="noopener noreferrer">
                  {children}
                </a>
              ),
          }}
        >
          {citationMarkdown(message.content)}
        </Markdown>
      </div>
      {message.status === "running" && (
        <div className="muted pulse">正在核对资料…</div>
      )}
      {(message.error || message.status === "failed") && (
        <p className="error banner">
          {errorText(new Error(message.error || "RUN_FAILED"))}
        </p>
      )}
      {!!ids.length && (
        <div className="sources">
          <strong>参考来源 · {ids.length}</strong>
          {ids.map((id, i) => (
            <button key={id} onClick={() => onCitation(id, refs.get(id))}>
              <span className="citation">[{i + 1}]</span>
              {refs.get(id)?.name || "查看历史来源"}
              <small>{locator(refs.get(id)?.locator)}</small>
            </button>
          ))}
        </div>
      )}
      {terminal?.usage && (
        <small className="muted">
          用量：{terminal.usage.total_tokens ?? "未统计"} tokens
        </small>
      )}
    </article>
  );
}
