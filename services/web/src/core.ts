export interface Folder {
  id: string;
  parent_id: string | null;
  name: string;
}
export interface FolderNode extends Folder {
  children: FolderNode[];
}
export function folderTree(folders: Folder[]): FolderNode[] {
  const nodes = new Map(
    folders.map((f) => [f.id, { ...f, children: [] as FolderNode[] }]),
  );
  const roots: FolderNode[] = [];
  for (const node of nodes.values()) {
    const parent = node.parent_id && nodes.get(node.parent_id);
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  return roots;
}
export function descendants(folders: Folder[], id: string): Set<string> {
  const result = new Set([id]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const f of folders)
      if (f.parent_id && result.has(f.parent_id) && !result.has(f.id)) {
        result.add(f.id);
        changed = true;
      }
  }
  return result;
}
export function references(text: string): string[] {
  return [
    ...new Set([...text.matchAll(/\[cite:([^\]\s]+)\]/g)].map((m) => m[1])),
  ];
}
// Render citations through safe local Markdown links; raw HTML remains disabled.
export function citationMarkdown(text: string): string {
  const ids = references(text);
  return text.replace(
    /\[cite:([^\]\s]+)\]/g,
    (_, id: string) =>
      `[【${ids.indexOf(id) + 1}】](#citation-${encodeURIComponent(id)})`,
  );
}
export interface Citation {
  citationId: string;
  documentId: string;
  name: string;
  locator: Record<string, unknown>;
}
export interface RunEvent {
  type: string;
  runId: string;
  sequence: number;
  elapsedMs?: number;
  // Optional payloads emitted by the adaptive runtime.
  tier?: "fast" | "single_plan" | "multi_agent";
  score?: number;
  reasons?: string[];
  steps?: string[];
  thinkingEnabled?: boolean;
  agentId?: string;
  agentName?: string;
  text?: string;
  turn?: number;
  tool?: string;
  status?: string;
  errorCode?: string;
  error?: { code: string };
  querySummary?: string;
  citations?: Citation[];
  usage?: { total_tokens?: number } | null;
}
export class SSEParser {
  private buffer = "";
  push(text: string): RunEvent[] {
    this.buffer += text;
    const events: RunEvent[] = [];
    // Accept LF and CRLF, including CRLF split across network chunks.
    for (;;) {
      const match = /\r?\n\r?\n/.exec(this.buffer);
      if (!match) break;
      const frame = this.buffer.slice(0, match.index);
      this.buffer = this.buffer.slice(match.index + match[0].length);
      const data = frame
        .split(/\r?\n/)
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).replace(/^ /, ""))
        .join("\n");
      if (data) events.push(JSON.parse(data) as RunEvent);
    }
    return events;
  }
}
export async function consumeSSE(
  response: Response,
  onEvent: (e: RunEvent) => void,
) {
  if (!response.body) throw new Error("CONNECTION_LOST");
  const reader = response.body.getReader(),
    decoder = new TextDecoder(),
    parser = new SSEParser();
  let last = 0,
    finished = false;
  const consume = (text: string) => {
    for (const e of parser.push(text)) {
      if (e.sequence !== last + 1 || finished)
        throw new Error("STREAM_SEQUENCE");
      last = e.sequence;
      onEvent(e);
      if (e.type === "run_finished") finished = true;
    }
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      consume(decoder.decode(value, { stream: true }));
    }
    consume(decoder.decode());
    if (!finished) throw new Error("CONNECTION_LOST");
  } finally {
    if (!finished) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
export const errors: Record<string, string> = {
  UNAUTHORIZED: "登录已过期，请重新登录",
  NOT_FOUND: "资源不存在或无权访问",
  SESSION_BUSY: "会话仍在运行或收敛中，请稍候重试",
  FOLDER_CYCLE: "不能将目录移入自身或子目录",
  DUPLICATE_IN_TARGET: "目标知识库已存在相同内容文档",
  INVALID_STATE: "仅失败状态的文档可重试",
  NOT_READY: "文档尚未就绪",
  FILE_TOO_LARGE: "文件不能超过 20 MiB",
  FILE_SIZE: "文件须非空且不超过 20 MiB",
  UNSUPPORTED_FORMAT: "仅支持 PDF、DOCX、TXT",
  INVALID_METADATA: "元信息须为不超过 2000 字符的文本",
  OCR_REQUIRED: "此 PDF 需要 OCR，当前仅支持文本型 PDF",
  ATTEMPTS_EXHAUSTED: "任务尝试次数已耗尽，可手动重试",
  PARSE_FAILED: "文件解析失败，请检查文件内容",
  EMPTY_TEXT: "文件中没有可读取的文字",
  TIMEOUT: "模型请求超时",
  THINKING_UNSUPPORTED: "当前模型不支持切换内部思考",
  MODEL_INCOMPLETE: "模型输出不完整",
  EMPTY_ANSWER: "模型未返回有效回答",
  STEP_LIMIT: "达到推理轮数上限",
  TOOL_BUDGET: "达到工具调用上限",
  OUTPUT_LIMIT: "超过输出或文件数量限制（最多 100 个文件）",
  CONTEXT_LIMIT: "上下文超限，请缩小问题范围",
  INVALID_CITATION: "回答包含未经核验的引用",
  INTERRUPTED: "运行已中断",
  RUN_FAILED: "模型运行失败",
  CANCELLED: "已取消（部分内容）",
  CONNECTION_LOST: "与后端服务连接中断，回答未完成",
  STREAM_SEQUENCE: "流式事件顺序异常，回答未完成",
  VALIDATION_ERROR: "输入格式不正确，请检查字段",
};
export function errorText(error: unknown) {
  const code = error instanceof Error ? error.message : String(error);
  return `${errors[code] || "操作失败，请检查后端服务或输入"}（${code}）`;
}
export function validateFile(file: { name: string; size: number }) {
  if (!/\.(pdf|docx|txt)$/i.test(file.name))
    throw new Error("UNSUPPORTED_FORMAT");
  if (!file.size || file.size > 20 * 1024 * 1024) throw new Error("FILE_SIZE");
}

export function folderPath(folders: Folder[], id: string): string {
  const names: string[] = [],
    seen = new Set<string>();
  while (id && !seen.has(id)) {
    seen.add(id);
    const node = folders.find((f) => f.id === id);
    if (!node) break;
    names.unshift(node.name);
    id = node.parent_id || "";
  }
  return names.join(" / ");
}
