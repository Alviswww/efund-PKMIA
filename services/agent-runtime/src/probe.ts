import { mkdir, writeFile } from "node:fs/promises";
import { ConfigurationError, loadConfig } from "./config.js";
import { embed } from "./embeddings.js";
import { SafeError } from "./errors.js";
import { runAgent, type RunEvent } from "./runtime.js";

async function main() {
  if (!process.argv.includes("--live")) {
    console.error("Live calls require: npm run probe:model -- --live");
    process.exitCode = 2;
    return;
  }
  const config = loadConfig();
  if (!config.embeddingModel) throw new ConfigurationError("PKMIA_EMBEDDING_MODEL");
  const events: RunEvent[] = [];
  const started = Date.now();
  // Synthetic material with an exact answer, no personal or internal business data.
  const report: Record<string, unknown> = {
    date: new Date().toISOString(), kind: "live-capability-probe", piVersion: "1.8.0",
    chatModel: config.chatModel, embeddingModel: config.embeddingModel,
    cost: null, pricingVerified: false,
  };
  try {
    const run = await runAgent({ config, scope: { userId: "probe-user", sessionId: "probe-session", knowledgeBaseIds: ["probe-kb"] },
      prompt: "请调用 list_files，参数 knowledgeBaseId=probe-kb。只回答工具返回的文件名，不要猜测。",
      limits: { maxTurns: 3, maxToolCalls: 2, maxDurationMs: config.requestTimeoutMs * 3 },
      executeTool: async (name) => {
        if (name !== "list_files") throw new SafeError("INVALID_ARGUMENT");
        return { files: [{ id: "probe-doc", name: "自编基金核对样本.txt" }] };
      },
      onEvent: (event) => events.push(event),
    });
    const passed = run.status === "completed" && run.text.includes("自编基金核对样本.txt") &&
      events.some((event) => event.type === "tool_finished" && event.tool === "list_files" && event.success) &&
      events.some((event) => event.type === "text_delta");
    report.chat = { passed, status: run.status, code: run.code, turns: run.turns, toolCalls: run.toolCalls,
      usage: run.usage, streamedText: events.some((event) => event.type === "text_delta") };
    const batch = await embed(config, ["自编样本：示例基金 A 类，报告期为第一季度。", "自编样本：示例基金 C 类，报告期为第二季度。"]);
    const query = await embed(config, ["示例基金 A 类的报告期是什么？"]);
    const matched = batch.dimensions === query.dimensions && batch.responseModel === query.responseModel;
    report.embedding = { passed: matched, dimensions: batch.dimensions, responseModel: batch.responseModel,
      batchSize: batch.vectors.length, batchTokens: batch.totalTokens, queryTokens: query.totalTokens };
    report.passed = passed && matched;
  } catch (error) {
    report.passed = false;
    report.error = error instanceof SafeError ? error.code : "PROVIDER_ERROR";
  }
  report.elapsedMs = Date.now() - started;
  await mkdir("artifacts", { recursive: true });
  await writeFile("artifacts/model-probe.json", JSON.stringify(report, null, 2) + "\n", { mode: 0o600 });
  console.log(JSON.stringify({ passed: report.passed, report: "artifacts/model-probe.json" }));
  if (!report.passed) process.exitCode = 1;
}

main().catch((error: unknown) => {
  console.error(error instanceof ConfigurationError ? error.message : "Probe failed without exposing provider details.");
  process.exitCode = 1;
});
