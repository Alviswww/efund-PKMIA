import { useState } from "react";
import { Download } from "lucide-react";
import { errorText, type RunEvent } from "./core";
import { buildTraceModel, formatDuration, type TraceSpan } from "./trace";

export function TraceWaterfall({
  events,
  active,
}: {
  events: RunEvent[];
  active: boolean;
}) {
  const model = buildTraceModel(events, active);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const allSpans = model.lanes.flatMap((l) => l.spans);
  const selected: TraceSpan | undefined = allSpans.find((s) => s.id === selectedId);

  const exportTrace = () => {
    const payload = {
      exportedAt: new Date().toISOString(),
      summary: {
        hasTiming: model.hasTiming,
        totalMs: model.totalMs,
        route: model.route,
        turns: model.turns,
        toolCalls: model.toolCalls,
        subagents: model.subagents,
        evidenceCount: model.evidenceCount,
        totalTokens: model.totalTokens,
      },
      lanes: model.lanes,
      events,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `pkmia-trace-${events[0]?.runId?.slice(0, 8) || "run"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="trace-panel" aria-label="Agent Trace 瀑布图">
      <div className="trace-kpis">
        {model.route && (
          <span className={`trace-route-pill tier-${model.route.tier}`}>
            {model.route.tierLabel}（{model.route.score}分）
          </span>
        )}
        <span className="trace-kpi">
          耗时 <strong>{model.hasTiming ? formatDuration(model.totalMs) : "按序号"}</strong>
        </span>
        <span className="trace-kpi">
          工具 <strong>{model.toolCalls}</strong>
        </span>
        {model.subagents > 0 && (
          <span className="trace-kpi">
            并行核查 <strong>{model.subagents}</strong>
          </span>
        )}
        <span className="trace-kpi">
          去重证据 <strong>{model.evidenceCount}</strong>
        </span>
        {model.totalTokens !== null && (
          <span className="trace-kpi">
            Tokens <strong>{model.totalTokens.toLocaleString()}</strong>
          </span>
        )}
        <button
          type="button"
          className="trace-export"
          onClick={exportTrace}
          title="导出本次执行 Trace JSON"
        >
          <Download size={12} /> 导出 JSON
        </button>
      </div>

      {model.route && model.route.reasons.length > 0 && (
        <div className="trace-reasons">
          路由依据：{model.route.reasons.map((r, i) => (
            <span className="trace-reason-chip" key={i}>{r}</span>
          ))}
        </div>
      )}

      <div className="trace-lanes">
        {model.lanes.map((lane) => (
          <div className={`trace-lane role-${lane.role}`} key={lane.id}>
            <div className="trace-lane-head">
              <strong>{lane.label}</strong>
              <span className={`badge ${lane.status === "failed" ? "failed" : lane.status === "running" ? "processing" : "ready"}`}>
                {lane.status === "running" ? "进行中" : lane.status === "failed" ? "失败" : "完成"}
              </span>
            </div>
            <div className="trace-rows">
              {lane.spans.map((span) => {
                const isSelected = selectedId === span.id;
                return (
                  <button
                    type="button"
                    key={span.id}
                    className={`trace-row ${isSelected ? "selected" : ""}`}
                    onClick={() => setSelectedId(isSelected ? null : span.id)}
                  >
                    <span className="trace-row-label" title={span.label}>
                      {span.label}
                    </span>
                    <span className="trace-track">
                      <span
                        className={`trace-bar kind-${span.kind} status-${span.status}`}
                        style={{ left: `${span.leftPct}%`, width: `${span.widthPct}%` }}
                      />
                    </span>
                    <span className="trace-row-dur">
                      {model.hasTiming ? formatDuration(span.duration) : `#${span.start}→${span.end}`}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>

      {selected && (
        <div className="trace-detail">
          <div className="trace-detail-head">
            <strong>{selected.label}</strong>
            <span>
              {model.hasTiming
                ? `${formatDuration(selected.start)} → ${formatDuration(selected.end)}（耗时 ${formatDuration(selected.duration)}）`
                : `事件序号 #${selected.start} → #${selected.end}`}
            </span>
          </div>
          {selected.detail && <p>{selected.detail}</p>}
          {selected.citationsCount > 0 && <p>返回证据：{selected.citationsCount} 条</p>}
          {selected.errorCode && (
            <p className="error">{errorText(new Error(selected.errorCode))}</p>
          )}
        </div>
      )}
    </div>
  );
}
