export type ErrorCode =
  | "AUTH_FAILED" | "RATE_LIMITED" | "PROVIDER_ERROR" | "INVALID_RESPONSE"
  | "TIMEOUT" | "CANCELLED" | "TURN_LIMIT" | "TOOL_LIMIT" | "OUTPUT_LIMIT"
  | "INPUT_LIMIT" | "FORBIDDEN" | "NOT_FOUND" | "INVALID_ARGUMENT" | "TOOL_FAILED";

export class SafeError extends Error {
  constructor(readonly code: ErrorCode) {
    super(code);
    this.name = "SafeError";
  }
}

export function statusError(status: number): ErrorCode {
  if (status === 401 || status === 403) return "AUTH_FAILED";
  if (status === 429) return "RATE_LIMITED";
  if (status === 408 || status === 504) return "TIMEOUT";
  return "PROVIDER_ERROR";
}

// Settles the caller even if an injected read-only handler ignores cancellation.
export function abortable<T>(operation: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return operation;
  return new Promise((resolve, reject) => {
    const abort = () => reject(new SafeError("CANCELLED"));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
    operation.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
  });
}
