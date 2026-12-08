export class Api {
  constructor(
    private token: string,
    private unauthorized: () => void,
  ) {}
  async response(path: string, init: RequestInit = {}) {
    const headers = new Headers(init.headers);
    if (this.token) headers.set("Authorization", `Bearer ${this.token}`);
    if (init.body && !(init.body instanceof FormData))
      headers.set("Content-Type", "application/json");
    let response: Response;
    try {
      response = await fetch("/api" + path, { ...init, headers });
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") throw e;
      throw new Error("CONNECTION_LOST");
    }
    if (!response.ok) {
      if (response.status === 401) this.unauthorized();
      const body = await response.json().catch(() => ({}));
      throw new Error(
        body.error?.code ||
          (response.status === 422
            ? "VALIDATION_ERROR"
            : `HTTP_${response.status}`),
      );
    }
    return response;
  }
  async get<T>(path: string): Promise<T> {
    return (await this.response(path)).json();
  }
  async send<T>(path: string, body?: unknown, method = "POST"): Promise<T> {
    return (
      await this.response(path, {
        method,
        body:
          body instanceof FormData
            ? body
            : body === undefined
              ? undefined
              : JSON.stringify(body),
      })
    ).json();
  }
}
