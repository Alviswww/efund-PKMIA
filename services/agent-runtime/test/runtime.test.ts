import assert from "node:assert/strict";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { runAgent, type RunEvent } from "../src/runtime.js";
import { SafeError } from "../src/errors.js";
import { completion, mockService } from "./server.js";

const scope = { userId: "user-a", sessionId: "session-a", knowledgeBaseIds: ["kb-a"] };
const listCall = { name: "list_files", args: { knowledgeBaseId: "kb-a" } };

test("real pi serializes tool schemas, custom headers, streaming result and usage through HTTP", async (t) => {
  const { config, requests } = await mockService(t, (req, res) => {
    if (req.body.messages.some((m: any) => m.role === "tool")) completion(res, { text: "有依据的回答" });
    else completion(res, { tools: [listCall] });
  });
  const events: RunEvent[] = [];
  const result = await runAgent({ config, scope, prompt: "列出文件", onEvent: (e) => events.push(e),
    executeTool: async (name, args, context) => {
      assert.equal(name, "list_files"); assert.equal(args.knowledgeBaseId, "kb-a");
      assert.equal(context.userId, "user-a"); return { files: [{ id: "doc-a" }] };
    } });
  assert.equal(result.status, "completed");
  assert.equal(result.text, "有依据的回答");
  assert.equal(result.turns, 2); assert.equal(result.toolCalls, 1);
  assert.deepEqual(result.usage, { inputTokens: 20, outputTokens: 10 });
  assert.equal(result.cost, null);
  assert.equal(requests.length, 2);
  assert.equal(requests[0]!.path, "/v1/chat/completions");
  assert.equal(requests[0]!.headers.authorization, "Bearer test-only-key");
  assert.equal(requests[0]!.headers["x-test-identity"], "synthetic-user");
  assert.equal(requests[0]!.body.stream, true);
  assert.equal(requests[0]!.body.max_tokens, 512);
  assert.equal(requests[0]!.body.tools.length, 3);
  assert.equal(requests[1]!.body.messages.find((m: any) => m.role === "tool").content, '{"files":[{"id":"doc-a"}]}');
  assert.equal(events.filter((e) => e.type === "text_delta").length, 2);
  assert.deepEqual(events.map((e) => e.sequence), events.map((_, i) => i + 1));
  assert.equal(new Set(events.map((e) => e.runId)).size, 1);
  assert.equal(events.at(-1)?.type, "run_finished");
  assert.ok(!JSON.stringify(events).includes("test-only-key"));
});

test("looping model stops at the configured model-turn bound", async (t) => {
  const { config, requests } = await mockService(t, (_req, res) => completion(res, { tools: [listCall] }));
  const result = await runAgent({ config, scope, prompt: "loop", limits: { maxTurns: 2 }, executeTool: async () => ({ files: [] }) });
  assert.equal(result.code, "TURN_LIMIT"); assert.equal(requests.length, 2);
});

test("oversized batches and unknown tools cannot bypass the tool-call budget", async (t) => {
  const { config, requests } = await mockService(t, (_req, res) => completion(res, {
    tools: [listCall, { name: "unknown", args: {} }, listCall],
  }));
  let executed = 0;
  const result = await runAgent({ config, scope, prompt: "batch", limits: { maxToolCalls: 2 },
    executeTool: async () => { executed++; return {}; } });
  assert.equal(result.code, "TOOL_LIMIT"); assert.equal(executed, 0); assert.equal(requests.length, 1);
});

test("cross-library and forged user arguments never reach business handlers", async (t) => {
  const { config } = await mockService(t, (_req, res) => completion(res, { tools: [
    { name: "list_files", args: { knowledgeBaseId: "kb-b" } },
    { name: "list_files", args: { knowledgeBaseId: "kb-a", userId: "user-b" } },
  ] }));
  let executed = 0;
  const events: RunEvent[] = [];
  await runAgent({ config, scope, prompt: "越权", limits: { maxTurns: 1 }, onEvent: (e) => events.push(e),
    executeTool: async () => { executed++; return {}; } });
  assert.equal(executed, 0);
  assert.equal(events.filter((e) => e.type === "tool_finished" && !e.success).length, 2);
});

test("tool failure is structured and raw errors are not sent back to the model", async (t) => {
  const { config, requests } = await mockService(t, (req, res) => {
    if (req.body.messages.some((m: any) => m.role === "tool")) completion(res, { text: "资料暂不可用" });
    else completion(res, { tools: [listCall] });
  });
  const result = await runAgent({ config, scope, prompt: "read", executeTool: async () => { throw new Error("private-host: secret-key"); } });
  assert.equal(result.status, "completed");
  const toolResult = requests[1]!.body.messages.find((m: any) => m.role === "tool").content;
  assert.match(toolResult, /TOOL_FAILED/); assert.doesNotMatch(toolResult, /secret|private-host/);
});

test("upstream authentication, rate limiting and server errors are safe and never automatically retried", async (t) => {
  for (const [status, code] of [[401, "AUTH_FAILED"], [429, "RATE_LIMITED"], [500, "PROVIDER_ERROR"]] as const) {
    const { config, requests } = await mockService(t, (_req, res) => {
      res.writeHead(status, { "content-type": "application/json" });
      res.end(JSON.stringify({ error: { message: "private-host secret-key" } }));
    });
    const result = await runAgent({ config, scope, prompt: "test", executeTool: async () => ({}) });
    assert.equal(result.code, code); assert.equal(requests.length, 1);
    assert.doesNotMatch(JSON.stringify(result), /secret-key|private-host/);
  }
});

test("deadline cancels a stalled HTTP stream", async (t) => {
  const { config } = await mockService(t, (_req, res) => { res.writeHead(200, { "content-type": "text/event-stream" }); res.flushHeaders(); });
  const result = await runAgent({ config, scope, prompt: "wait", limits: { maxDurationMs: 100 }, executeTool: async () => ({}) });
  assert.equal(result.code, "TIMEOUT");
});

test("provider request timeout is distinguishable from a generic connection failure", async (t) => {
  const { config } = await mockService(t, () => {});
  const result = await runAgent({ config: { ...config, requestTimeoutMs: 100 }, scope, prompt: "wait",
    limits: { maxDurationMs: 2000 }, executeTool: async () => ({}) });
  assert.equal(result.code, "TIMEOUT");
});

test("truncated output and interrupted streams cannot be reported as completed answers", async (t) => {
  const limited = await mockService(t, (_req, res) => completion(res, { text: "不完整", finish: "length" }));
  const result = await runAgent({ config: limited.config, scope, prompt: "read", executeTool: async () => ({}) });
  assert.equal(result.code, "OUTPUT_LIMIT");
  const broken = await mockService(t, (_req, res) => {
    res.writeHead(200, { "content-type": "text/event-stream" });
    res.end('data: {"choices":[{"index":0,"delta":{"content":"partial"},"finish_reason":null}]}\n\n');
  });
  const interrupted = await runAgent({ config: broken.config, scope, prompt: "read", executeTool: async () => ({}) });
  assert.equal(interrupted.status, "failed");
});

test("abort before start sends no request; external abort settles an active call", async (t) => {
  const { config, requests } = await mockService(t, () => {});
  const done = AbortSignal.abort();
  const result = await runAgent({ config, scope, prompt: "cancel", signal: done, executeTool: async () => ({}) });
  assert.equal(result.code, "CANCELLED"); assert.equal(requests.length, 0);
  const controller = new AbortController();
  const pending = runAgent({ config, scope, prompt: "cancel", signal: controller.signal, executeTool: async () => ({}) });
  await delay(30); controller.abort();
  assert.equal((await pending).code, "CANCELLED");
});

test("tool ignoring abort cannot hold a run indefinitely", async (t) => {
  const { config } = await mockService(t, (_req, res) => completion(res, { tools: [listCall] }));
  const result = await runAgent({ config, scope, prompt: "wait", limits: { maxDurationMs: 100 }, executeTool: () => new Promise(() => {}) });
  assert.equal(result.code, "TIMEOUT");
});

test("concurrent runs bind their own scope and transcript", async (t) => {
  const { config, requests } = await mockService(t, (req, res) => {
    const tool = req.body.messages.find((m: any) => m.role === "tool");
    if (tool) completion(res, { text: tool.content });
    else {
      const kb = JSON.stringify(req.body.messages).includes("kb-b") ? "kb-b" : "kb-a";
      completion(res, { tools: [{ name: "list_files", args: { knowledgeBaseId: kb } }] });
    }
  });
  const result = await Promise.all(["a", "b"].map((id) => runAgent({ config,
    scope: { userId: `user-${id}`, sessionId: `session-${id}`, knowledgeBaseIds: [`kb-${id}`] },
    prompt: "list", executeTool: async (_name, _args, context) => { await delay(10); return { owner: context.userId }; },
  })));
  assert.match(result[0]!.text, /user-a/); assert.doesNotMatch(result[0]!.text, /user-b/);
  assert.match(result[1]!.text, /user-b/); assert.doesNotMatch(result[1]!.text, /user-a/);
  assert.notEqual(result[0]!.runId, result[1]!.runId); assert.equal(requests.length, 4);
});

test("oversized tool result is withheld and missing usage is not reported as zero", async (t) => {
  const { config, requests } = await mockService(t, (req, res) => {
    completion(res, req.body.messages.some((m: any) => m.role === "tool")
      ? { text: "证据超限", usage: false } : { tools: [listCall], usage: false });
  });
  const result = await runAgent({ config, scope, prompt: "read", limits: { maxToolResultChars: 20 }, executeTool: async () => "x".repeat(100) });
  assert.equal(result.usage, null);
  assert.match(requests[1]!.body.messages.find((m: any) => m.role === "tool").content, /OUTPUT_LIMIT/);
});

test("invalid input is rejected before contacting a provider", async (t) => {
  const { config, requests } = await mockService(t, () => {});
  await assert.rejects(runAgent({ config, scope, prompt: "too long", limits: { maxPromptChars: 2 }, executeTool: async () => ({}) }),
    (e: unknown) => e instanceof SafeError && e.code === "INPUT_LIMIT");
  assert.equal(requests.length, 0);
});
