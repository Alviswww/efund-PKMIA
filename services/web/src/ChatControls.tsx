import { Brain, ChevronRight, MessageSquare, Trash2 } from "lucide-react";
import type { ReactNode } from "react";

export function SidebarSection({ title, count, expanded, onToggle, actions, className, children }: {
  title: string;
  count: string | number;
  expanded: boolean;
  onToggle: () => void;
  actions?: ReactNode;
  className: string;
  children: ReactNode;
}) {
  return (
    <section className={`${className} sidebar-section${expanded ? " expanded" : ""}`}>
      <div className="side-heading">
        <button type="button" className="section-toggle" aria-expanded={expanded} onClick={onToggle}>
          <ChevronRight size={12} className={expanded ? "rotated" : ""} />
          {title} <small>{count}</small>
        </button>
        {actions}
      </div>
      {expanded && children}
    </section>
  );
}

export function SessionItem({ title, selected, busy, onSelect, onDelete }: {
  title: string;
  selected: boolean;
  busy: boolean;
  onSelect: () => void;
  onDelete: () => void;
}) {
  return (
    <div className={"session-item" + (selected ? " selected" : "")}>
      <button type="button" className="session-select" disabled={busy} onClick={onSelect}>
        <MessageSquare size={16} />
        <SessionTitle title={title} />
      </button>
      <button type="button" className="session-delete" aria-label={`删除会话 ${title}`} disabled={busy} onClick={onDelete}>
        <Trash2 size={14} />
      </button>
    </div>
  );
}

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
