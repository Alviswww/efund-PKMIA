import { useEffect, useState } from "react";
import { ChevronRight } from "lucide-react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  references,
  citationMarkdown,
  errorText,
  type RunEvent,
  type Citation,
} from "./core";
export interface Message {
  id: string;
  role: string;
  content: string;
  status: string;
  events: RunEvent[];
  error?: string;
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
function Trace({ events, active }: { events: RunEvent[]; active: boolean }) {
  const tools = events.filter((e) => e.type === "tool_finished");
  const [expanded, setExpanded] = useState(active);
  useEffect(() => setExpanded(active), [active]);
  if (!events.length) return null;
  return (
    <div className="trace">
      <button className="trace-toggle" onClick={() => setExpanded(!expanded)}>
        <ChevronRight size={14} className={expanded ? "rotated" : ""} />
        工具调用轨迹 · {tools.length} 步 {active ? "· 进行中" : ""}
      </button>
      {expanded && (
        <ol>
          {events
            .filter(
              (e) => e.type === "turn_started" || e.type === "tool_finished",
            )
            .map((e) => (
              <li key={e.sequence}>
                {e.type === "turn_started" ? (
                  <span className="muted">第 {e.turn} 轮推理</span>
                ) : (
                  <>
                    <strong>{toolName[e.tool!] || e.tool}</strong>
                    <span
                      className={
                        "badge " +
                        (e.status === "completed" ? "ready" : "failed")
                      }
                    >
                      {e.status === "completed" ? "成功" : "失败"}
                    </span>
                    <p>
                      {e.querySummary || "读取授权范围内资料"} ·{" "}
                      {e.citations?.length || 0} 条证据
                    </p>
                    {e.error && (
                      <p className="error">
                        {errorText(new Error(e.error.code))}
                      </p>
                    )}
                  </>
                )}
              </li>
            ))}
        </ol>
      )}
    </div>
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
      <div className="message-label">
        {message.role === "user" ? "你" : "PKMIA · 资料核对"}
      </div>
      {message.role === "assistant" && (
        <Trace events={message.events} active={message.status === "running"} />
      )}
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
