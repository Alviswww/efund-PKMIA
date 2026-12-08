import { Brain } from "lucide-react";

export function ThinkingToggle({ enabled, supported, busy, onChange }: {
  enabled: boolean;
  supported: boolean;
  busy: boolean;
  onChange: (enabled: boolean) => void;
}) {
  return (
    <button
      type="button"
      className={"thinking-toggle" + (enabled ? " active" : "")}
      aria-label="深度思考"
      aria-pressed={enabled}
      disabled={busy || !supported}
      title={supported
        ? "开启后允许模型进行内部思考，可能增加耗时和用量"
        : "当前模型不支持切换内部思考"}
      onClick={() => onChange(!enabled)}
    >
      <Brain size={15} />
      深度思考 <span>{enabled ? "开" : "关"}</span>
    </button>
  );
}

export function SessionTitle({ title }: { title: string }) {
  return <span className="session-title" title={title}>{title}</span>;
}
