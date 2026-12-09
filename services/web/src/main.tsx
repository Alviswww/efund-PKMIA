import React, {
  useState,
  useEffect,
  useMemo,
  useRef,
  type FormEvent,
  type ReactNode,
} from "react";
import { createRoot } from "react-dom/client";
import {
  BookOpen,
  MessageSquare,
  Plus,
  Upload,
  LogOut,
  X,
  Folder as FolderIcon,
  ChevronRight,
  FileText,
  ArrowUp,
  Square,
} from "lucide-react";
import { Answer, locator, type Message } from "./Answer";
import { Api } from "./api";
import { ThinkingToggle, SessionTitle, SidebarSection, SessionItem } from "./ChatControls";
import { MemoryDrawer, type UserMemory } from "./MemoryDrawer";
import {
  folderTree,
  folderPath,
  descendants,
  consumeSSE,
  errorText,
  validateFile,
  type Folder,
  type FolderNode,
  type RunEvent,
  type Citation,
} from "./core";
import "./style.css";
interface KB {
  id: string;
  name: string;
}
interface Doc {
  id: string;
  name: string;
  status: string;
  folder_id: string | null;
  error_code?: string;
  metadata: Record<string, string>;
}
interface Session {
  id: string;
  title: string;
  knowledge_base_ids: string[];
}
interface Run {
  id: string;
  message_id: string | null;
  state: string;
  error_code: string | null;
  started_at: string;
  finished_at: string | null;
}
interface Block {
  ordinal?: number;
  id?: string;
  text: string;
  locator: Record<string, unknown>;
}
interface Reading {
  title: string;
  original?: string;
  blocks: Block[];
  nextBlock?: number | null;
  documentId?: string;
  deleted?: boolean;
  locator?: Record<string, unknown>;
}
const statusName: Record<string, string> = {
  queued: "排队中",
  processing: "解析中",
  ready: "已就绪",
  failed: "失败",
};
function Modal({
  title,
  children,
  close,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  return (
    <dialog
      ref={ref}
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <div className="modal-head">
        <h2>{title}</h2>
        <button aria-label="关闭" onClick={close}>
          <X size={18} />
        </button>
      </div>
      {children}
    </dialog>
  );
}
function Tree({
  nodes,
  depth = 0,
  folder,
  setFolder,
  openModal,
}: {
  nodes: FolderNode[];
  depth?: number;
  folder: string;
  setFolder: (id: string) => void;
  openModal: (state: {
    kind: "folder";
    parent?: string;
    node?: Folder;
  }) => void;
}) {
  return (
    <>
      {nodes.map((n) => (
        <FolderBranch
          key={n.id}
          node={n}
          depth={depth}
          folder={folder}
          setFolder={setFolder}
          openModal={openModal}
        />
      ))}
    </>
  );
}
function FolderBranch({
  node: n,
  depth,
  folder,
  setFolder,
  openModal,
}: {
  node: FolderNode;
  depth: number;
  folder: string;
  setFolder: (id: string) => void;
  openModal: (state: {
    kind: "folder";
    parent?: string;
    node?: Folder;
  }) => void;
}) {
  const [expanded, setExpanded] = useState(true);
  return (
    <div className="tree-node">
      <div
        className="tree-row"
        style={{ paddingLeft: Math.min(depth, 8) * 12 }}
      >
        <button
          className="tree-toggle"
          aria-label={`${expanded ? "折叠" : "展开"}目录${n.name}`}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          <ChevronRight size={12} className={expanded ? "rotated" : ""} />
        </button>
        <button
          className={folder === n.id ? "selected" : ""}
          onClick={() => setFolder(n.id)}
        >
          <FolderIcon size={14} />
          {n.name}
        </button>
        <span className="tree-actions">
          <button
            aria-label={`在${n.name}下新建目录`}
            onClick={() => openModal({ kind: "folder", parent: n.id })}
          >
            +
          </button>
          <button
            aria-label={`编辑目录${n.name}`}
            onClick={() => openModal({ kind: "folder", node: n })}
          >
            ···
          </button>
        </span>
      </div>
      {expanded && (
        <Tree
          nodes={n.children}
          depth={depth + 1}
          folder={folder}
          setFolder={setFolder}
          openModal={openModal}
        />
      )}
    </div>
  );
}

function App() {
  const [token, setToken] = useState(
      sessionStorage.getItem("pkmia-token") || "",
    ),
    [user, setUser] = useState<{ id: string; username: string } | null>(null);
  const [highlight, setHighlight] = useState("");
  const [notice, setNotice] = useState(""),
    [view, setView] = useState<"files" | "chat">("files");
  const stream = useRef<AbortController | null>(null),
    epoch = useRef(0);
  const logout = () => {
    epoch.current++;
    readingRequest.current++;
    stream.current?.abort();
    sessionStorage.removeItem("pkmia-token");
    setToken("");
    setUser(null);
    setKbs([]);
    setKb("");
    setSessions([]);
    setMessages([]);
    setReading(null);
    setModal(null);
    setBusy(false);
    setScope([]);
    setDocs([]);
    setFolders([]);
    setSession("");
    setQuestion("");
    setThinkingEnabled(false);
    setThinkingSupported(false);
    setNotice("");
    setFilter("");
    setFolder("*");
  };
  const api = useMemo(
    () =>
      new Api(token, () => {
        if ((sessionStorage.getItem("pkmia-token") || "") !== token) return;
        logout();
        setNotice(errorText(new Error("UNAUTHORIZED")));
      }),
    [token],
  );
  const [kbs, setKbs] = useState<KB[]>([]),
    [kb, setKb] = useState(""),
    [folders, setFolders] = useState<Folder[]>([]),
    [docs, setDocs] = useState<Doc[]>([]),
    [folder, setFolder] = useState("*"),
    [filter, setFilter] = useState("");
  const [sessions, setSessions] = useState<Session[]>([]),
    [session, setSession] = useState(""),
    [historyExpanded, setHistoryExpanded] = useState(true),
    [scopeExpanded, setScopeExpanded] = useState(true),
    [scope, setScope] = useState<string[]>([]),
    [messages, setMessages] = useState<Message[]>([]),
    [question, setQuestion] = useState(""),
    [thinkingEnabled, setThinkingEnabled] = useState(false),
    [thinkingSupported, setThinkingSupported] = useState(false),
    [busy, setBusy] = useState(false),
    [cooldown, setCooldown] = useState(false),
    [loading, setLoading] = useState(false);
  const [reading, setReading] = useState<Reading | null>(null),
    [readingBusy, setReadingBusy] = useState(false),
    readingRequest = useRef(0);
  const [memories, setMemories] = useState<UserMemory[]>([]),
    [memoryOpen, setMemoryOpen] = useState(false),
    [memoryBusy, setMemoryBusy] = useState(false),
    [memoryError, setMemoryError] = useState("");
  type ModalState =
    | { kind: "kb" }
    | { kind: "folder"; node?: Folder; parent?: string }
    | { kind: "doc"; doc: Doc }
    | { kind: "upload" }
    | { kind: "delete"; doc: Doc }
    | { kind: "delete-session"; session: Session };
  const [modal, setModal] = useState<ModalState | null>(null),
    [formError, setFormError] = useState(""),
    [saving, setSaving] = useState(false),
    [uploadFile, setUploadFile] = useState<File | null>(null),
    [targetKb, setTargetKb] = useState("");
  const bottom = useRef<HTMLDivElement>(null);
  const act = async (fn: () => Promise<void>) => {
    try {
      await fn();
    } catch (e) {
      setNotice(errorText(e));
    }
  };
  const loadKbs = async () => {
    const generation = epoch.current;
    const rows = await api.get<KB[]>("/knowledge-bases");
    if (generation !== epoch.current) return;
    setKbs(rows);
    setKb((old) => (rows.some((r) => r.id === old) ? old : rows[0]?.id || ""));
  };
  const loadMemories = async () => {
    try {
      const rows = await api.get<UserMemory[]>("/memories");
      setMemories(rows);
      setMemoryError("");
    } catch (e) {
      setMemoryError(errorText(e));
    }
  };
  const addMemory = async (content: string) => {
    setMemoryBusy(true);
    setMemoryError("");
    try {
      await api.send<UserMemory>("/memories", { content });
      await loadMemories();
    } catch (e) {
      setMemoryError(errorText(e));
    } finally {
      setMemoryBusy(false);
    }
  };
  const removeMemory = async (id: string) => {
    setMemoryBusy(true);
    setMemoryError("");
    try {
      await api.send(`/memories/${id}`, undefined, "DELETE");
      setMemories((old) => old.filter((m) => m.id !== id));
    } catch (e) {
      setMemoryError(errorText(e));
    } finally {
      setMemoryBusy(false);
    }
  };
  const loadSessions = async () => {
    const generation = epoch.current;
    const rows = await api.get<Session[]>("/sessions");
    if (generation === epoch.current) setSessions(rows);
  };
  const loadFiles = async () => {
    if (!kb) return;
    const generation = epoch.current;
    const [f, d] = await Promise.all([
      api.get<Folder[]>(`/knowledge-bases/${kb}/folders`),
      api.get<{ files: Doc[] }>(`/knowledge-bases/${kb}/documents`),
    ]);
    if (generation !== epoch.current) return;
    setFolders(f);
    setDocs(d.files);
  };
  useEffect(() => {
    if (!token) return;
    let live = true;
    const generation = epoch.current;
    setLoading(true);
    Promise.all([
      api.get<{ id: string; username: string }>("/auth/me"),
      api.get<KB[]>("/knowledge-bases"),
      api.get<Session[]>("/sessions"),
      api.get<{ thinkingToggle: boolean }>("/model-capabilities"),
    ])
      .then(([u, ks, ss, capabilities]) => {
        if (!live || generation !== epoch.current) return;
        setUser(u);
        setThinkingSupported(capabilities.thinkingToggle);
        setKbs(ks);
        setKb(ks[0]?.id || "");
        setSessions(ss);
      })
      .catch((e) => {
        if (live) setNotice(errorText(e));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [api, token]);
  useEffect(() => {
    setFolder("*");
    setFolders([]);
    setDocs([]);
    if (!kb || !user) return;
    let live = true;
    setLoading(true);
    Promise.all([
      api.get<Folder[]>(`/knowledge-bases/${kb}/folders`),
      api.get<{ files: Doc[] }>(`/knowledge-bases/${kb}/documents`),
    ])
      .then(([f, d]) => {
        if (live) {
          setFolders(f);
          setDocs(d.files);
        }
      })
      .catch((e) => {
        if (live) {
          setNotice(errorText(e));
          if (e instanceof Error && e.message === "NOT_FOUND") setKb("");
        }
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [kb, user, api]);
  useEffect(() => {
    if (
      view !== "files" ||
      !kb ||
      !docs.some((d) => ["queued", "processing"].includes(d.status))
    )
      return;
    let live = true;
    const timer = setInterval(() => {
      api
        .get<{ files: Doc[] }>(`/knowledge-bases/${kb}/documents`)
        .then((d) => {
          if (live) setDocs(d.files);
        })
        .catch((e) => {
          if (live) setNotice(errorText(e));
        });
    }, 2500);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [view, kb, docs, api]);
  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);
  const openModal = (state: ModalState) => {
    setFormError("");
    setUploadFile(null);
    setTargetKb(kb);
    setModal(state);
  };
  const openDocument = async (id: string, name: string) => {
    const request = ++readingRequest.current;
    setReading({ title: name, blocks: [] });
    setReadingBusy(true);
    try {
      const data = await api.get<{ blocks: Block[]; nextBlock: number | null }>(
        `/documents/${id}/blocks?startBlock=0&maxBlocks=20`,
      );
      if (request === readingRequest.current)
        setReading({ title: name, documentId: id, ...data });
    } catch (e) {
      if (request === readingRequest.current) setNotice(errorText(e));
    } finally {
      if (request === readingRequest.current) setReadingBusy(false);
    }
  };
  const openCitation = async (id: string, ref?: Citation) => {
    const request = ++readingRequest.current;
    setReading({ title: "正在加载引用…", blocks: [] });
    setReadingBusy(true);
    try {
      const data = await api.get<{
        available: boolean;
        snapshot: Citation & { blockId?: string };
        currentName?: string;
        block?: Block;
      }>(`/citations/${id}`);
      if (request === readingRequest.current)
        setReading({
          title: data.currentName || data.snapshot.name,
          original:
            data.currentName && data.currentName !== data.snapshot.name
              ? data.snapshot.name
              : undefined,
          deleted: !data.available,
          blocks: data.block ? [data.block] : [],
          locator: data.snapshot.locator,
          documentId: ref?.documentId || data.snapshot.documentId,
          nextBlock:
            data.available && data.block?.ordinal != null
              ? data.block.ordinal + 1
              : null,
        });
    } catch (e) {
      if (request === readingRequest.current) setNotice(errorText(e));
    } finally {
      if (request === readingRequest.current) setReadingBusy(false);
    }
  };
  const selectSession = async (id: string) => {
    if (busy) return;
    const generation = ++epoch.current;
    setSession(id);
    setMessages([]);
    setLoading(true);
    const selected = sessions.find((s) => s.id === id);
    setScope(
      selected?.knowledge_base_ids.filter((k) => kbs.some((b) => b.id === k)) ||
        [],
    );
    try {
      const [msgs, runs] = await Promise.all([
        api.get<Omit<Message, "events">[]>(`/sessions/${id}/messages`),
        api.get<Run[]>(`/sessions/${id}/runs`),
      ]);
      const events = await Promise.all(
        runs.map((r) => api.get<RunEvent[]>(`/runs/${r.id}/events`)),
      );
      if (generation !== epoch.current) return;
      setMessages(
        msgs.map((m) => {
          const index = runs.findIndex((r) => r.message_id === m.id);
          return {
            ...m,
            events: index < 0 ? [] : events[index],
            startedAt: index < 0 ? undefined : Date.parse(runs[index].started_at),
            finishedAt:
              index < 0 || !runs[index].finished_at
                ? undefined
                : Date.parse(runs[index].finished_at!),
            error: index < 0 ? undefined : runs[index].error_code || undefined,
          };
        }),
      );
    } catch (e) {
      if (generation === epoch.current) {
        setNotice(errorText(e));
        if (e instanceof Error && e.message === "NOT_FOUND") setSession("");
      }
    } finally {
      if (generation === epoch.current) setLoading(false);
    }
  };
  const ask = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || cooldown || !scope.length || !question.trim()) return;
    setBusy(true);
    const generation = epoch.current;
    const controller = new AbortController();
    stream.current = controller;
    const text = question.trim();
    setQuestion("");
    const mid = crypto.randomUUID();
    let sid = session;
    const update = (fn: (m: Message) => Message) => {
      if (generation === epoch.current)
        setMessages((old) => old.map((m) => (m.id === mid ? fn(m) : m)));
    };
    try {
      if (!sid) {
        sid = (await api.send<{ id: string }>("/sessions")).id;
        if (generation !== epoch.current) return;
        setSession(sid);
      }
      setMessages((old) => [
        ...old,
        {
          id: crypto.randomUUID(),
          role: "user",
          content: text,
          status: "completed",
          events: [],
        },
        {
          id: mid,
          role: "assistant",
          content: "",
          status: "running",
          startedAt: Date.now(),
          events: [],
        },
      ]);
      const response = await api.response(`/sessions/${sid}/runs`, {
        method: "POST",
        body: JSON.stringify({ question: text, knowledgeBaseIds: scope, thinkingEnabled }),
        signal: controller.signal,
      });
      const runId = response.headers.get("X-Run-ID");
      await consumeSSE(response, (event) => {
        if (runId && event.runId !== runId) throw new Error("STREAM_SEQUENCE");
        update((m) => ({
          ...m,
          events: [...m.events, event],
          content:
            m.content + (event.type === "text_delta" ? event.text || "" : ""),
          status:
            event.type === "run_finished" ? event.status || "failed" : m.status,
          error: event.errorCode || m.error,
          finishedAt: event.type === "run_finished" ? Date.now() : m.finishedAt,
        }));
      });
    } catch (e) {
      const cancelled = controller.signal.aborted;
      update((m) => ({
        ...m,
        status: "failed",
        finishedAt: Date.now(),
        error: cancelled
          ? "CANCELLED"
          : e instanceof Error
            ? e.message
            : "CONNECTION_LOST",
      }));
      if (!cancelled && generation === epoch.current) setNotice(errorText(e));
    } finally {
      if (generation === epoch.current) {
        stream.current = null;
        setBusy(false);
        setCooldown(true);
        setTimeout(() => setCooldown(false), 800);
        await act(loadSessions);
      }
    }
  };
  const save = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!modal) return;
    const data = new FormData(e.currentTarget);
    setSaving(true);
    setFormError("");
    try {
      if (modal.kind === "kb") {
        const row = await api.send<KB>("/knowledge-bases", {
          name: data.get("name"),
        });
        await loadKbs();
        setKb(row.id);
      }
      if (modal.kind === "folder") {
        const body = {
          name: data.get("name"),
          parentId: data.get("parent") || null,
        };
        if (modal.node)
          await api.send(`/folders/${modal.node.id}`, body, "PATCH");
        else await api.send(`/knowledge-bases/${kb}/folders`, body);
        await loadFiles();
      }
      if (modal.kind === "doc") {
        await api.send(
          `/documents/${modal.doc.id}`,
          {
            name: data.get("name"),
            knowledgeBaseId: targetKb,
            folderId: data.get("parent") || null,
          },
          "PATCH",
        );
        await loadFiles();
      }
      if (modal.kind === "delete") {
        await api.send(`/documents/${modal.doc.id}`, undefined, "DELETE");
        await loadFiles();
      }
      if (modal.kind === "delete-session") {
        const generation = epoch.current;
        await api.send(`/sessions/${modal.session.id}`, undefined, "DELETE");
        if (generation !== epoch.current) return;
        setSessions((old) => old.filter((s) => s.id !== modal.session.id));
        if (session === modal.session.id) {
          epoch.current++;
          readingRequest.current++;
          setSession("");
          setMessages([]);
          setReading(null);
          setReadingBusy(false);
          setLoading(false);
        }
      }
      if (modal.kind === "upload") {
        if (!uploadFile) throw new Error("FILE_SIZE");
        validateFile(uploadFile);
        const body = new FormData();
        body.set("file", uploadFile);
        if (folder !== "*" && folder !== "root") body.set("folderId", folder);
        const metadata = Object.fromEntries(
          [
            "fund_code",
            "share_class",
            "report_period",
            "source_url",
            "published_at",
          ]
            .map((k) => [k, String(data.get(k) || "").trim()])
            .filter(([, v]) => v),
        );
        body.set("metadata", JSON.stringify(metadata));
        const result = await api.send<{ id: string; deduplicated: boolean }>(
          `/knowledge-bases/${kb}/documents`,
          body,
        );
        if (result.deduplicated) {
          setHighlight(result.id);
          setNotice("该库已存在相同内容文档，已直接复用已有记录（未重复入库）");
          setFolder("*");
          setFilter("");
          setTimeout(
            () =>
              document
                .getElementById("doc-" + result.id)
                ?.scrollIntoView({ block: "center" }),
            100,
          );
        }
        await loadFiles();
      }
      setModal(null);
    } catch (e) {
      setFormError(errorText(e));
      if (modal.kind === "delete-session") setNotice(errorText(e));
    } finally {
      setSaving(false);
    }
  };
  if (!token || !user)
    return (
      <div className="login-page">
        <div className="login-intro">
          <div className="login-brand">
            <img src="/brand/efund-logo.png" alt="易方达基金" />
            <span>PKMIA · 个人知识管理助手</span>
          </div>
          <h1>
            让每一个结论，
            <br />
            都有据可查。
          </h1>
          <p className="muted">基金产品资料 · 定期报告 · 多文档核对</p>
        </div>
        <form
          className="login-card"
          onSubmit={async (e) => {
            e.preventDefault();
            const data = new FormData(e.currentTarget);
            await act(async () => {
              const result = await api.send<{ access_token: string }>(
                "/auth/login",
                {
                  username: data.get("username"),
                  password: data.get("password"),
                },
              );
              sessionStorage.setItem("pkmia-token", result.access_token);
              setToken(result.access_token);
              setNotice("");
            });
          }}
        >
          <span className="eyebrow">WELCOME TO PKMIA</span>
          <h2>登录知识工作台</h2>
          <p className="muted">使用预置账号访问你的独立知识空间。</p>
          <label>
            用户名
            <input
              name="username"
              autoComplete="username"
              required
              maxLength={80}
            />
          </label>
          <label>
            密码
            <input
              name="password"
              type="password"
              autoComplete="current-password"
              required
              maxLength={200}
            />
          </label>
          <button className="primary" disabled={loading}>
            {loading ? "正在验证身份…" : "进入工作台"}
            <ArrowUp size={16} />
          </button>
          {notice && (
            <p role="alert" className="error">
              {notice}
            </p>
          )}
        </form>
      </div>
    );
  const visible = docs.filter(
    (d) =>
      (folder === "*" || d.folder_id === (folder === "root" ? null : folder)) &&
      (!filter || d.status === filter),
  );
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-icon">
            <BookOpen size={20} />
          </span>
          <strong>PKMIA</strong>
          <span className="muted">知识工作台</span>
        </div>
        <nav>
          <button
            className={view === "files" ? "active" : ""}
            onClick={() => setView("files")}
          >
            <BookOpen size={16} />
            知识库管理
          </button>
          <button
            className={view === "chat" ? "active" : ""}
            onClick={() => {
              setView("chat");
              void act(loadSessions);
            }}
          >
            <MessageSquare size={16} />
            智能问答
          </button>
        </nav>
        <div className="identity">
          <span className="avatar">
            {user.username.slice(0, 1).toUpperCase()}
          </span>
          {user.username}
          <button onClick={logout} aria-label="退出登录">
            <LogOut size={16} />
          </button>
        </div>
      </header>
      {notice && (
        <div className="toast" role="alert">
          {notice}
          <button aria-label="关闭提示" onClick={() => setNotice("")}>
            <X size={16} />
          </button>
        </div>
      )}
      <div className="workspace">
        <aside className={view === "chat" ? "chat-sidebar" : undefined}>
          {view === "files" ? (
            <>
              <div className="side-heading">
                <span>我的知识库</span>
                <button aria-label="新建知识库" disabled={busy} onClick={() => openModal({ kind: "kb" })}>
                  <Plus size={18} />
                </button>
              </div>
              <div className="side-list">
                {kbs.map((k) => (
                  <button
                    key={k.id}
                    className={kb === k.id ? "selected" : ""}
                    onClick={() => setKb(k.id)}
                  >
                    <BookOpen size={16} />
                    {k.name}
                  </button>
                ))}
                {!kbs.length && <p className="muted">创建知识库开始整理资料</p>}
              </div>
              <div className="side-heading">
                <span>目录</span>
                <button
                  disabled={!kb}
                  aria-label="新建根目录"
                  onClick={() => openModal({ kind: "folder" })}
                >
                  <Plus size={16} />
                </button>
              </div>
              <button
                className={"tree-root " + (folder === "*" ? "selected" : "")}
                onClick={() => setFolder("*")}
              >
                全部文件
              </button>
              <button
                className={"tree-root " + (folder === "root" ? "selected" : "")}
                onClick={() => setFolder("root")}
              >
                根目录文件
              </button>
              <Tree
                nodes={folderTree(folders)}
                folder={folder}
                setFolder={setFolder}
                openModal={openModal}
              />
            </>
          ) : (
            <>
              <SidebarSection
                className="history-section"
                title="历史会话"
                count={sessions.length}
                expanded={historyExpanded}
                onToggle={() => setHistoryExpanded(!historyExpanded)}
                actions={<button aria-label="新建会话" disabled={busy || saving} onClick={() => {
                  epoch.current++;
                  readingRequest.current++;
                  setSession("");
                  setMessages([]);
                  setReading(null);
                  setReadingBusy(false);
                  setLoading(false);
                }}><Plus size={18} /></button>}
              >
                <div className="side-list session-list">
                  {sessions.map((s) => (
                    <SessionItem key={s.id} title={s.title} selected={session === s.id}
                      busy={busy || saving} onSelect={() => void selectSession(s.id)}
                      onDelete={() => openModal({ kind: "delete-session", session: s })} />
                  ))}
                  {!sessions.length && <p className="muted">首条提问后自动保存会话</p>}
                </div>
              </SidebarSection>
              <SidebarSection
                className={"scope-section" + (!historyExpanded ? " fill" : "")}
                title="问答知识库范围"
                count={`${scope.length}/20`}
                expanded={scopeExpanded}
                onToggle={() => setScopeExpanded(!scopeExpanded)}
              >
                <div className="scope-list">
                  {kbs.map((k) => (
                    <label className="scope" key={k.id}>
                      <input type="checkbox" checked={scope.includes(k.id)}
                        disabled={busy || (!scope.includes(k.id) && scope.length >= 20)}
                        onChange={(e) => setScope((old) => e.target.checked
                          ? [...old, k.id] : old.filter((i) => i !== k.id))} />
                      {k.name}
                    </label>
                  ))}
                </div>
              </SidebarSection>
            </>
          )}
          <div className="side-footer">
            <span className="status-dot" />
            私有知识空间<small>仅展示当前账号授权的资料</small>
          </div>
        </aside>
        {view === "files" ? (
          <main className="files-main">
            <div className="page-heading">
              <div>
                <span className="eyebrow">KNOWLEDGE LIBRARY</span>
                <h1>{kbs.find((k) => k.id === kb)?.name || "你的知识库"}</h1>
                <p className="muted">
                  {folder === "*"
                    ? "全部文件"
                    : folder === "root"
                      ? "根目录"
                      : folderPath(folders, folder)}{" "}
                  · {visible.length} 份资料
                </p>
              </div>
              <div className="actions">
                <button
                  disabled={!kb}
                  onClick={() =>
                    openModal({
                      kind: "folder",
                      parent:
                        folder === "*" || folder === "root"
                          ? undefined
                          : folder,
                    })
                  }
                >
                  <Plus size={16} />
                  新建目录
                </button>
                <button
                  className="primary"
                  disabled={!kb}
                  onClick={() => openModal({ kind: "upload" })}
                >
                  <Upload size={16} />
                  上传资料
                </button>
              </div>
            </div>
            <section className="file-panel">
              <div className="filterbar">
                <div className="tabs">
                  {["", "queued", "processing", "ready", "failed"].map((s) => (
                    <button
                      className={filter === s ? "selected" : ""}
                      key={s}
                      onClick={() => setFilter(s)}
                    >
                      {statusName[s] || "全部"}
                    </button>
                  ))}
                </div>
                <button
                  disabled={!kb || loading}
                  onClick={() => void act(loadFiles)}
                >
                  刷新状态
                </button>
              </div>
              {loading ? (
                <div className="empty">正在加载资料…</div>
              ) : !visible.length ? (
                <div className="empty">
                  <FileText size={36} />
                  <h3>
                    {kbs.length ? "这里还没有资料" : "建立你的第一个知识库"}
                  </h3>
                  <p>上传基金 PDF、DOCX 或 TXT，让每次核对都有原文依据。</p>
                  <button
                    className="primary"
                    onClick={() =>
                      openModal(kb ? { kind: "upload" } : { kind: "kb" })
                    }
                  >
                    {kb ? "上传资料" : "新建知识库"}
                  </button>
                </div>
              ) : (
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>文件 / 元信息</th>
                        <th>解析状态</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {visible.map((d) => (
                        <tr
                          key={d.id}
                          id={"doc-" + d.id}
                          className={highlight === d.id ? "highlight" : ""}
                        >
                          <td>
                            <button
                              className="file-name"
                              disabled={d.status !== "ready"}
                              onClick={() => void openDocument(d.id, d.name)}
                            >
                              <FileText size={18} />
                              {d.name}
                            </button>
                            <div className="metadata">
                              {Object.entries(d.metadata || {})
                                .filter(([k]) =>
                                  [
                                    "fund_code",
                                    "share_class",
                                    "report_period",
                                  ].includes(k),
                                )
                                .map(([k, v]) => (
                                  <span key={k}>{v}</span>
                                ))}
                            </div>
                            {d.error_code && (
                              <p className="error">
                                {errorText(new Error(d.error_code))}
                              </p>
                            )}
                          </td>
                          <td>
                            <span className={"badge " + d.status}>
                              {statusName[d.status]}
                            </span>
                          </td>
                          <td>
                            <div className="row-actions">
                              {d.status === "ready" && (
                                <button
                                  onClick={() =>
                                    void openDocument(d.id, d.name)
                                  }
                                >
                                  原文
                                </button>
                              )}
                              {d.status === "failed" && (
                                <button
                                  onClick={() =>
                                    void act(async () => {
                                      await api.send(
                                        `/documents/${d.id}/retry`,
                                      );
                                      await loadFiles();
                                    })
                                  }
                                >
                                  重试
                                </button>
                              )}
                              <button
                                onClick={() =>
                                  openModal({ kind: "doc", doc: d })
                                }
                              >
                                重命名 / 移动
                              </button>
                              <button
                                className="danger"
                                onClick={() =>
                                  openModal({ kind: "delete", doc: d })
                                }
                              >
                                删除
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
            <p className="footnote">
              支持文本型 PDF、DOCX、UTF-8 TXT · 单文件最大 20 MiB ·
              同库相同内容自动去重
            </p>
          </main>
        ) : (
          <main className="chat-main">
            <div className="chat-heading">
              <div>
                <span className="eyebrow">RESEARCH ASSISTANT</span>
                <h2>
                  <SessionTitle title={sessions.find((s) => s.id === session)?.title || "新的资料核对"} />
                </h2>
              </div>
              <div className="chat-heading-actions">
                <span className="muted">已选 {scope.length} 个知识库</span>
                <button
                  type="button"
                  className="ghost-btn memory-trigger"
                  onClick={() => {
                    const next = !memoryOpen;
                    setMemoryOpen(next);
                    if (next) void loadMemories();
                  }}
                >
                  长期记忆{memories.filter((m) => m.status === "active").length > 0
                    ? ` (${memories.filter((m) => m.status === "active").length})`
                    : ""}
                </button>
              </div>
            </div>
            <MemoryDrawer
              open={memoryOpen}
              memories={memories}
              busy={memoryBusy}
              error={memoryError}
              onClose={() => setMemoryOpen(false)}
              onAdd={addMemory}
              onDelete={removeMemory}
            />
            <div className="conversation">
              {loading ? (
                <p className="empty">正在还原历史消息与工具轨迹…</p>
              ) : !messages.length ? (
                <div className="chat-empty">
                  <span className="large-icon">
                    <MessageSquare size={30} />
                  </span>
                  <h1>从资料中，找到可靠答案。</h1>
                  <p>
                    选择左侧知识库，开始检索、对比或追问。
                    <br />
                    每次工具调用与引用原文，都可以展开核查。
                  </p>
                  <button
                    onClick={() =>
                      setQuestion(
                        "请对比资料中 A 类与 C 类份额的费率，并注明来源。",
                      )
                    }
                  >
                    对比 A / C 类份额费率 <ChevronRight size={16} />
                  </button>
                </div>
              ) : (
                messages.map((m) => (
                  <Answer
                    key={m.id}
                    message={m}
                    onCitation={(id, ref) => void openCitation(id, ref)}
                  />
                ))
              )}
              <div ref={bottom} />
            </div>
            <form className="composer" onSubmit={ask}>
              <textarea
                aria-label="问题"
                placeholder={
                  scope.length
                    ? "输入问题，Enter 发送 · Shift + Enter 换行"
                    : "请先勾选至少一个知识库"
                }
                value={question}
                maxLength={8000}
                disabled={busy}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (
                    e.key === "Enter" &&
                    !e.shiftKey &&
                    !e.nativeEvent.isComposing
                  ) {
                    e.preventDefault();
                    e.currentTarget.form?.requestSubmit();
                  }
                }}
              />
              <div className="composer-bottom">
                <div className="composer-options">
                  <ThinkingToggle enabled={thinkingEnabled} supported={thinkingSupported} busy={busy} onChange={setThinkingEnabled} />
                  <small>{thinkingEnabled ? "已开启深度思考，可能增加耗时和用量。" : "回答以资料证据为依据，请核查金融数值与报告期。"}</small>
                </div>
                {busy ? (
                  <button
                    type="button"
                    className="stop"
                    onClick={() => stream.current?.abort()}
                  >
                    <Square size={14} />
                    停止生成
                  </button>
                ) : (
                  <button
                    className="primary"
                    disabled={
                      !scope.length || !question.trim() || cooldown || loading
                    }
                  >
                    <ArrowUp size={16} />
                    发送
                  </button>
                )}
              </div>
            </form>
          </main>
        )}
      </div>
      {reading && (
        <div
          className="drawer-shade"
          onClick={() => {
            readingRequest.current++;
            setReading(null);
          }}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-label="原文核查"
            className="drawer"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-head">
              <h2>原文核查</h2>
              <button
                aria-label="关闭原文"
                onClick={() => {
                  readingRequest.current++;
                  setReading(null);
                }}
              >
                <X size={20} />
              </button>
            </div>
            <h3>{reading.title}</h3>
            {reading.original && (
              <p className="muted">
                原名：{reading.original} · 现名：{reading.title}
              </p>
            )}
            {reading.locator && (
              <p className="muted">{locator(reading.locator)}</p>
            )}
            {reading.deleted ? (
              <div className="tombstone">
                来源文档已删除，正文不可用。<p>保留历史名称与位置快照。</p>
              </div>
            ) : (
              <>
                {reading.blocks.map((b, i) => (
                  <div className="source-block" key={b.id || i}>
                    <small>{locator(b.locator)}</small>
                    <p>{b.text}</p>
                  </div>
                ))}
                {readingBusy && <p>正在加载原文…</p>}
                {reading.nextBlock != null && (
                  <button
                    disabled={readingBusy}
                    onClick={() =>
                      void act(async () => {
                        const request = readingRequest.current;
                        setReadingBusy(true);
                        try {
                          const data = await api.get<{
                            blocks: Block[];
                            nextBlock: number | null;
                          }>(
                            `/documents/${reading.documentId}/blocks?startBlock=${reading.nextBlock}&maxBlocks=20`,
                          );
                          if (request === readingRequest.current)
                            setReading((old) =>
                              old
                                ? {
                                    ...old,
                                    blocks: [...old.blocks, ...data.blocks],
                                    nextBlock: data.nextBlock,
                                  }
                                : old,
                            );
                        } finally {
                          if (request === readingRequest.current)
                            setReadingBusy(false);
                        }
                      })
                    }
                  >
                    加载后续原文块
                  </button>
                )}
              </>
            )}
          </section>
        </div>
      )}
      {modal && (
        <Modal
          title={
            {
              kb: "新建知识库",
              folder:
                modal.kind === "folder" && modal.node ? "编辑目录" : "新建目录",
              doc: "重命名 / 移动文件",
              upload: "上传资料",
              delete: "删除文件",
              "delete-session": "删除会话",
            }[modal.kind]
          }
          close={() => {
            if (!saving) setModal(null);
          }}
        >
          <form onSubmit={save}>
            {modal.kind === "delete-session" ? (
              <p>确认删除“{modal.session.title}”？将永久删除该会话的对话记录与引用快照，不影响知识库原文档。</p>
            ) : modal.kind === "delete" ? (
              <p>
                确认删除“{modal.doc.name}
                ”？删除后不再参与检索，历史引用保留墓碑。
              </p>
            ) : modal.kind === "upload" ? (
              <>
                <label
                  className="upload-zone"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    setUploadFile(e.dataTransfer.files[0] || null);
                  }}
                >
                  <Upload size={28} />
                  {uploadFile?.name || "选择或拖入 PDF / DOCX / TXT"}
                  <input
                    aria-label="选择上传文件"
                    type="file"
                    accept=".pdf,.docx,.txt"
                    onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                  />
                </label>
                <details className="financial">
                  <summary>可选：金融资料元信息</summary>
                  {[
                    ["fund_code", "基金代码"],
                    ["share_class", "份额类别"],
                    ["report_period", "报告期"],
                    ["source_url", "公开来源 URL"],
                    ["published_at", "发布日期"],
                  ].map(([key, label]) => (
                    <label key={key}>
                      {label}
                      <input name={key} maxLength={2000} />
                    </label>
                  ))}
                </details>
              </>
            ) : (
              <>
                <label>
                  名称
                  <input
                    name="name"
                    required
                    maxLength={255}
                    defaultValue={
                      modal.kind === "doc"
                        ? modal.doc.name
                        : modal.kind === "folder"
                          ? modal.node?.name
                          : ""
                    }
                  />
                </label>
                {modal.kind === "doc" && (
                  <label>
                    目标知识库
                    <select
                      value={targetKb}
                      onChange={(e) => setTargetKb(e.target.value)}
                    >
                      {kbs.map((k) => (
                        <option key={k.id} value={k.id}>
                          {k.name}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {(modal.kind === "doc" || modal.kind === "folder") && (
                  <FolderSelect
                    key={targetKb}
                    api={api}
                    kb={modal.kind === "doc" ? targetKb : kb}
                    folders={folders}
                    local={targetKb === kb}
                    excluded={
                      modal.kind === "folder" && modal.node
                        ? descendants(folders, modal.node.id)
                        : new Set()
                    }
                    value={
                      modal.kind === "doc"
                        ? targetKb === kb
                          ? modal.doc.folder_id
                          : null
                        : modal.node?.parent_id || modal.parent || null
                    }
                  />
                )}
              </>
            )}
            {formError && (
              <p role="alert" className="error">
                {formError}
              </p>
            )}
            <div className="modal-footer">
              <button
                type="button"
                disabled={saving}
                onClick={() => setModal(null)}
              >
                取消
              </button>
              <button
                disabled={saving}
                className={
                  ["delete", "delete-session"].includes(modal.kind) ? "danger primary" : "primary"
                }
              >
                {saving
                  ? "处理中…"
                  : ["delete", "delete-session"].includes(modal.kind)
                    ? "确认删除"
                    : "保存"}
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
function FolderSelect({
  api,
  kb,
  folders,
  local,
  excluded,
  value,
}: {
  api: Api;
  kb: string;
  folders: Folder[];
  local: boolean;
  excluded: Set<string>;
  value: string | null;
}) {
  const [rows, setRows] = useState<Folder[]>(local ? folders : []),
    [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    if (local) setRows(folders);
    else
      api
        .get<Folder[]>(`/knowledge-bases/${kb}/folders`)
        .then((f) => {
          if (live) setRows(f);
        })
        .catch((e) => {
          if (live) setError(errorText(e));
        });
    return () => {
      live = false;
    };
  }, [kb, local, folders, api]);
  return (
    <label>
      所在目录
      <select name="parent" defaultValue={value || ""}>
        <option value="">根目录</option>
        {rows
          .filter((f) => !excluded.has(f.id))
          .map((f) => (
            <option value={f.id} key={f.id}>
              {f.name}
            </option>
          ))}
      </select>
      {error && <span className="error">{error}</span>}
    </label>
  );
}
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
