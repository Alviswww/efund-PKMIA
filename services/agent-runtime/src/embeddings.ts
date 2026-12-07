import type { ModelConfig } from "./config.js";
import { SafeError, statusError } from "./errors.js";

export interface EmbeddingResult {
  vectors: number[][];
  dimensions: number;
  responseModel: string | null;
  totalTokens: number | null;
}

// Capability probe only. Production ingestion belongs to the Python business service.
export async function embed(config: ModelConfig, inputs: string[], signal?: AbortSignal): Promise<EmbeddingResult> {
  if (!config.embeddingModel || inputs.length === 0 || inputs.length > 16 ||
      inputs.some((text) => !text.trim() || text.length > 8000)) throw new SafeError("INVALID_ARGUMENT");
  const timeout = AbortSignal.timeout(config.requestTimeoutMs);
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
  try {
    const response = await fetch(`${config.baseUrl}/embeddings`, {
      method: "POST", redirect: "error", signal: combined,
      headers: { ...config.headers, authorization: `Bearer ${config.apiKey}`, "content-type": "application/json" },
      body: JSON.stringify({ model: config.embeddingModel, input: inputs, encoding_format: "float" }),
    });
    if (!response.ok) { await response.body?.cancel(); throw new SafeError(statusError(response.status)); }
    const reader = response.body?.getReader();
    if (!reader) throw new SafeError("INVALID_RESPONSE");
    const chunks: Uint8Array[] = [];
    let size = 0;
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 2 * 1024 * 1024) { await reader.cancel(); throw new SafeError("INVALID_RESPONSE"); }
      chunks.push(value);
    }
    let payload: any;
    try { payload = JSON.parse(Buffer.concat(chunks).toString("utf8")); }
    catch { throw new SafeError("INVALID_RESPONSE"); }
    if (!payload || !Array.isArray(payload.data) || payload.data.length !== inputs.length) throw new SafeError("INVALID_RESPONSE");
    const vectors: number[][] = new Array(inputs.length);
    let dimensions = 0;
    for (const row of payload.data) {
      if (!row || !Number.isInteger(row.index) || row.index < 0 || row.index >= inputs.length || vectors[row.index] ||
          !Array.isArray(row.embedding) || row.embedding.length === 0 ||
          row.embedding.some((x: unknown) => typeof x !== "number" || !Number.isFinite(x)) ||
          row.embedding.every((x: number) => x === 0)) throw new SafeError("INVALID_RESPONSE");
      dimensions ||= row.embedding.length;
      if (row.embedding.length !== dimensions) throw new SafeError("INVALID_RESPONSE");
      vectors[row.index] = row.embedding;
    }
    return { vectors, dimensions,
      responseModel: typeof payload.model === "string" ? payload.model : null,
      totalTokens: Number.isSafeInteger(payload.usage?.total_tokens) && payload.usage.total_tokens >= 0 ? payload.usage.total_tokens : null };
  } catch (error) {
    if (signal?.aborted) throw new SafeError("CANCELLED");
    if (timeout.aborted) throw new SafeError("TIMEOUT");
    if (error instanceof SafeError) throw error;
    throw new SafeError("PROVIDER_ERROR");
  }
}
