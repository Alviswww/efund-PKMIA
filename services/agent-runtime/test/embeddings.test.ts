import assert from "node:assert/strict";
import test from "node:test";
import { embed } from "../src/embeddings.js";
import { SafeError } from "../src/errors.js";
import { mockService } from "./server.js";

test("embeddings restore input order and preserve actual dimensions and usage", async (t) => {
  const { config, requests } = await mockService(t, (_req, res) => {
    res.setHeader("content-type", "application/json");
    res.end(JSON.stringify({ model: "canonical-embedding", data: [
      { index: 1, embedding: [0, 1, 0] }, { index: 0, embedding: [1, 0, 0] },
    ], usage: { total_tokens: 9 } }));
  });
  const result = await embed(config, ["文档 A", "文档 B"]);
  assert.deepEqual(result.vectors, [[1, 0, 0], [0, 1, 0]]);
  assert.equal(result.dimensions, 3); assert.equal(result.totalTokens, 9);
  assert.equal(result.responseModel, "canonical-embedding");
  assert.equal(requests[0]!.path, "/v1/embeddings");
  assert.equal(requests[0]!.headers.authorization, "Bearer test-only-key");
  assert.equal(requests[0]!.headers["x-test-identity"], "synthetic-user");
  assert.deepEqual(requests[0]!.body.input, ["文档 A", "文档 B"]);
});

test("missing entries, duplicate indexes, inconsistent dimensions and invalid vectors fail closed", async (t) => {
  const bad = [
    [], [{ index: 0, embedding: [1] }],
    [{ index: 0, embedding: [1] }, { index: 0, embedding: [2] }],
    [{ index: 0, embedding: [1] }, { index: 1, embedding: [1, 2] }],
    [{ index: 0, embedding: [0] }, { index: 1, embedding: [1] }],
    [{ index: 0, embedding: [null] }, { index: 1, embedding: [1] }],
    [{ index: -1, embedding: [1] }, { index: 1, embedding: [1] }],
  ];
  for (const data of bad) {
    const { config } = await mockService(t, (_req, res) => { res.end(JSON.stringify({ data })); });
    await assert.rejects(embed(config, ["a", "b"]), (e: unknown) => e instanceof SafeError && e.code === "INVALID_RESPONSE");
  }
});

test("embedding errors hide provider bodies and perform no automatic retries", async (t) => {
  const { config, requests } = await mockService(t, (_req, res) => {
    res.writeHead(429); res.end("private-endpoint secret-key");
  });
  await assert.rejects(embed(config, ["a"]), (e: unknown) => e instanceof SafeError && e.code === "RATE_LIMITED" && !e.message.includes("secret"));
  assert.equal(requests.length, 1);
});

test("embedding timeout, caller cancellation and missing model are distinct", async (t) => {
  const { config, requests } = await mockService(t, () => {});
  await assert.rejects(embed({ ...config, requestTimeoutMs: 50 }, ["a"]), (e: unknown) => e instanceof SafeError && e.code === "TIMEOUT");
  await assert.rejects(embed(config, ["a"], AbortSignal.abort()), (e: unknown) => e instanceof SafeError && e.code === "CANCELLED");
  await assert.rejects(embed({ ...config, embeddingModel: "" }, ["a"]), (e: unknown) => e instanceof SafeError && e.code === "INVALID_ARGUMENT");
  assert.equal(requests.length, 1);
});

test("redirects are not followed with credentials", async (t) => {
  const target = await mockService(t, (_req, res) => { res.end("{}"); });
  const source = await mockService(t, (_req, res) => {
    res.writeHead(307, { location: `${target.config.baseUrl}/embeddings` }); res.end();
  });
  await assert.rejects(embed(source.config, ["a"]), (e: unknown) => e instanceof SafeError && e.code === "PROVIDER_ERROR");
  assert.equal(target.requests.length, 0);
});

test("invalid JSON and excessive response size are rejected", async (t) => {
  for (const body of ["not-json", "x".repeat(2 * 1024 * 1024 + 1)]) {
    const { config } = await mockService(t, (_req, res) => { res.end(body); });
    await assert.rejects(embed(config, ["a"]), (e: unknown) => e instanceof SafeError && e.code === "INVALID_RESPONSE");
  }
});
