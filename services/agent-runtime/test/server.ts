import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import type { TestContext } from "node:test";
import { loadConfig } from "../src/config.js";

export interface RequestRecord { path: string; body: any; headers: Record<string, string | string[] | undefined> }
export async function mockService(t: TestContext, handler: (request: RequestRecord, response: ServerResponse) => void | Promise<void>) {
  const requests: RequestRecord[] = [];
  const server = createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    const record = { path: req.url!, body: JSON.parse(body), headers: req.headers };
    requests.push(record);
    await handler(record, res);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise<void>((resolve, reject) => {
    server.closeAllConnections();
    server.close((error) => error ? reject(error) : resolve());
  }));
  const config = loadConfig({
    PKMIA_MODEL_BASE_URL: `http://127.0.0.1:${(server.address() as AddressInfo).port}/v1`,
    PKMIA_MODEL_API_KEY: "test-only-key",
    PKMIA_CHAT_MODEL: "test-chat", PKMIA_EMBEDDING_MODEL: "test-embedding",
    PKMIA_MODEL_HEADERS_JSON: '{"X-Test-Identity":"synthetic-user"}',
    PKMIA_REQUEST_TIMEOUT_MS: "1000",
  });
  return { config, requests };
}

export function completion(res: ServerResponse, options: {
  text?: string; tools?: { name: string; args: Record<string, unknown> }[];
  finish?: string; usage?: boolean;
} = {}) {
  res.writeHead(200, { "content-type": "text/event-stream" });
  const send = (delta: unknown, finish_reason: string | null = null) => {
    res.write(`data: ${JSON.stringify({ id: "test-completion", object: "chat.completion.chunk", model: "test-chat",
      choices: [{ index: 0, delta, finish_reason }] })}\n\n`);
  };
  send({ role: "assistant" });
  for (const [index, call] of (options.tools ?? []).entries()) {
    const args = JSON.stringify(call.args);
    send({ tool_calls: [{ index, id: `tool-${index}`, type: "function", function: { name: call.name, arguments: args.slice(0, 4) } }] });
    send({ tool_calls: [{ index, function: { arguments: args.slice(4) } }] });
  }
  if (options.text) {
    send({ content: options.text.slice(0, 2) });
    send({ content: options.text.slice(2) });
  }
  send({}, options.finish ?? (options.tools?.length ? "tool_calls" : "stop"));
  if (options.usage !== false) res.write(`data: ${JSON.stringify({ choices: [], usage: { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 } })}\n\n`);
  res.end("data: [DONE]\n\n");
}
