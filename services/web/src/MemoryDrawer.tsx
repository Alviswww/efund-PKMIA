import { useState, type FormEvent } from "react";
import { Brain, Plus, Trash2, X } from "lucide-react";

export interface UserMemory {
  id: string;
  kind: "preference" | "verified_fact";
  content: string;
  status: "active" | "stale";
  stale_reason: string | null;
  source_document_id: string | null;
  source_document_name: string | null;
  updated_at: string;
}

const STALE_LABELS: Record<string, string> = {
  DOCUMENT_DELETED: "来源文档已删除，不再注入上下文",
  VERSION_UPDATED: "来源文档已更新版本，旧记忆已自动失效",
};

export function MemoryDrawer({
  open,
  memories,
  busy,
  error,
  onClose,
  onAdd,
  onDelete,
}: {
  open: boolean;
  memories: UserMemory[];
  busy: boolean;
  error: string;
  onClose: () => void;
  onAdd: (content: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}) {
  const [draft, setDraft] = useState("");
  if (!open) return null;

  const activeList = memories.filter((m) => m.status === "active");
  const staleList = memories.filter((m) => m.status === "stale");

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const clean = draft.trim();
    if (!clean || busy) return;
    await onAdd(clean);
    setDraft("");
  };

  return (
    <aside className="memory-drawer" aria-label="长期记忆管理">
      <div className="memory-drawer-head">
        <div className="memory-drawer-title">
          <Brain size={16} />
          <strong>长期记忆（版本感知）</strong>
        </div>
        <button type="button" className="icon-btn" aria-label="关闭长期记忆" onClick={onClose}>
          <X size={16} />
        </button>
      </div>
      <p className="memory-drawer-hint">
        用户偏好与已核验事实按账号严格隔离；关联文档删除或更新版本时，旧事实自动标为失效且不再注入后续对话。
      </p>

      <form className="memory-form" onSubmit={submit}>
        <input
          type="text"
          value={draft}
          maxLength={400}
          placeholder="新增偏好，例如：默认区分 A/C 份额与个人/机构赎回档"
          onChange={(e) => setDraft(e.target.value)}
          disabled={busy}
        />
        <button type="submit" className="primary" disabled={busy || !draft.trim()}>
          <Plus size={14} /> 保存
        </button>
      </form>
      {error && <p className="error memory-error">{error}</p>}

      <div className="memory-section">
        <h3>生效中（{activeList.length}）</h3>
        {!activeList.length ? (
          <p className="muted">暂无生效记忆，可在上方添加偏好或在问答后自动沉淀。</p>
        ) : (
          <ul className="memory-list">
            {activeList.map((m) => (
              <li key={m.id} className="memory-item">
                <div className="memory-item-meta">
                  <span className={`memory-kind kind-${m.kind}`}>
                    {m.kind === "preference" ? "用户偏好" : "已核验事实"}
                  </span>
                  {m.source_document_name && (
                    <span className="memory-source" title={m.source_document_name}>
                      来源：{m.source_document_name}
                    </span>
                  )}
                  <button
                    type="button"
                    className="memory-del"
                    aria-label="删除记忆"
                    disabled={busy}
                    onClick={() => onDelete(m.id)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
                <p className="memory-content">{m.content}</p>
              </li>
            ))}
          </ul>
        )}
      </div>

      {staleList.length > 0 && (
        <div className="memory-section stale">
          <h3>已自动失效（{staleList.length}）</h3>
          <ul className="memory-list">
            {staleList.map((m) => (
              <li key={m.id} className="memory-item stale">
                <div className="memory-item-meta">
                  <span className="memory-kind kind-stale">已失效</span>
                  <span className="memory-source">
                    {STALE_LABELS[m.stale_reason || ""] || "来源已变更，不再注入"}
                  </span>
                  <button
                    type="button"
                    className="memory-del"
                    aria-label="删除记忆"
                    disabled={busy}
                    onClick={() => onDelete(m.id)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
                <p className="memory-content">{m.content}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </aside>
  );
}
