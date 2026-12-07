import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { completion, mockService } from "./server.js";

const script = fileURLToPath(new URL("../src/probe.js", import.meta.url));
async function invoke(cwd: string, env: NodeJS.ProcessEnv, live = true) {
  return new Promise<{ code: number | null; output: string }>((resolve, reject) => {
    const child = spawn(process.execPath, [script, ...(live ? ["--live"] : [])], { cwd, env });
    let output = "";
    child.stdout.on("data", (data) => { output += data; });
    child.stderr.on("data", (data) => { output += data; });
    child.on("error", reject);
    child.on("close", (code) => resolve({ code, output }));
  });
}

test("probe CLI requires explicit live intent and validates configuration before requests", async (t) => {
  const cwd = await mkdtemp(join(tmpdir(), "pkmia-probe-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  assert.equal((await invoke(cwd, {}, false)).code, 2);
  const invalid = await invoke(cwd, { PKMIA_MODEL_BASE_URL: "https://secret:private@host.test" });
  assert.equal(invalid.code, 1);
  assert.doesNotMatch(invalid.output, /secret|private/);
});

test("probe CLI completes bounded chat and two embedding requests, saving only a private summary", async (t) => {
  const cwd = await mkdtemp(join(tmpdir(), "pkmia-probe-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const { config, requests } = await mockService(t, (req, res) => {
    if (req.path.endsWith("/embeddings")) {
      res.end(JSON.stringify({ model: "test-embedding", data: req.body.input.map((_: string, index: number) => ({ index, embedding: [1, 0, 0] })) }));
    } else if (req.body.messages.some((m: any) => m.role === "tool")) {
      completion(res, { text: "自编基金核对样本.txt" });
    } else completion(res, { tools: [{ name: "list_files", args: { knowledgeBaseId: "probe-kb" } }] });
  });
  const result = await invoke(cwd, {
    PKMIA_MODEL_BASE_URL: config.baseUrl, PKMIA_MODEL_API_KEY: config.apiKey,
    PKMIA_CHAT_MODEL: config.chatModel, PKMIA_EMBEDDING_MODEL: config.embeddingModel,
  });
  assert.equal(result.code, 0, result.output);
  assert.equal(requests.length, 4);
  const report = await readFile(join(cwd, "artifacts/model-probe.json"), "utf8");
  assert.equal(JSON.parse(report).passed, true);
  assert.doesNotMatch(report + result.output, /test-only-key|127\.0\.0\.1|Bearer/);
  assert.equal(JSON.parse(report).cost, null);
});
