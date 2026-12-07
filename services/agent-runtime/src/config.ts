export class ConfigurationError extends Error {
  constructor(field: string) {
    super(`Invalid or missing configuration: ${field}`);
    this.name = "ConfigurationError";
  }
}

export interface ModelConfig {
  baseUrl: string;
  apiKey: string;
  chatModel: string;
  embeddingModel: string;
  headers: Record<string, string>;
  contextWindow: number;
  maxOutputTokens: number;
  requestTimeoutMs: number;
}

export function loadConfig(env: NodeJS.ProcessEnv = process.env): ModelConfig {
  const required = (name: string): string => {
    const value = env[name]?.trim();
    if (!value) throw new ConfigurationError(name);
    return value;
  };
  const integer = (name: string, fallback: number, min: number, max: number): number => {
    const raw = env[name] ?? String(fallback);
    const value = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isSafeInteger(value) || value < min || value > max) {
      throw new ConfigurationError(name);
    }
    return value;
  };
  let url: URL;
  try {
    url = new URL(required("PKMIA_MODEL_BASE_URL"));
    const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
    if ((url.protocol !== "https:" && !(local && url.protocol === "http:")) ||
        url.username || url.password || url.search || url.hash ||
        url.hostname.endsWith(".example")) throw new Error();
  } catch {
    throw new ConfigurationError("PKMIA_MODEL_BASE_URL");
  }
  let headers: Record<string, string>;
  try {
    const parsed: unknown = JSON.parse(env.PKMIA_MODEL_HEADERS_JSON ?? "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error();
    headers = {};
    for (const [name, value] of Object.entries(parsed)) {
      if (!/^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/.test(name) ||
          /^(authorization|host|content-type|content-length|connection|transfer-encoding|cookie|proxy-authorization)$/i.test(name) ||
          typeof value !== "string" || /[^\x20-\x7e]/.test(value)) throw new Error();
      const key = name.toLowerCase();
      if (key in headers) throw new Error();
      headers[key] = value;
    }
  } catch {
    throw new ConfigurationError("PKMIA_MODEL_HEADERS_JSON");
  }
  const maxOutputTokens = integer("PKMIA_MAX_OUTPUT_TOKENS", 512, 16, 8192);
  const contextWindow = integer("PKMIA_MODEL_CONTEXT_WINDOW", 32768, 1024, 2000000);
  if (maxOutputTokens >= contextWindow) throw new ConfigurationError("PKMIA_MAX_OUTPUT_TOKENS");
  return {
    baseUrl: url.toString().replace(/\/$/, ""),
    apiKey: required("PKMIA_MODEL_API_KEY"),
    chatModel: required("PKMIA_CHAT_MODEL"),
    embeddingModel: env.PKMIA_EMBEDDING_MODEL?.trim() ?? "",
    headers,
    maxOutputTokens,
    contextWindow,
    requestTimeoutMs: integer("PKMIA_REQUEST_TIMEOUT_MS", 30000, 100, 120000),
  };
}
