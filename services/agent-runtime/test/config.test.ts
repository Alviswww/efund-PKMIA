import assert from "node:assert/strict";
import test from "node:test";
import { ConfigurationError, loadConfig } from "../src/config.js";

const valid = { PKMIA_MODEL_BASE_URL: "https://models.test/v1/", PKMIA_MODEL_API_KEY: "test-key", PKMIA_CHAT_MODEL: "test-model" };
test("configuration never falls back to global credentials", () => {
  assert.throws(() => loadConfig({ ...valid, PKMIA_MODEL_API_KEY: "", OPENAI_API_KEY: "unrelated-secret" }), /PKMIA_MODEL_API_KEY/);
});
test("configuration preserves explicit private provider settings without outputting values", () => {
  const c = loadConfig({ ...valid, PKMIA_MODEL_HEADERS_JSON: '{"X-Identity":"test-user"}' });
  assert.equal(c.baseUrl, "https://models.test/v1");
  assert.equal(c.headers["x-identity"], "test-user");
});
test("unsafe endpoints, conflicting headers and invalid numeric budgets are rejected", () => {
  for (const patch of [
    { PKMIA_MODEL_BASE_URL: "http://remote.test/v1" },
    { PKMIA_MODEL_BASE_URL: "https://user:secret@remote.test/v1" },
    { PKMIA_MODEL_BASE_URL: "https://remote.test/v1?key=secret" },
    { PKMIA_MODEL_HEADERS_JSON: '{"Authorization":"secret"}' },
    { PKMIA_MODEL_HEADERS_JSON: '{"X-Identity":"secret\\nheader"}' },
    { PKMIA_MODEL_HEADERS_JSON: '{"X-Test":"a","x-test":"b"}' },
    { PKMIA_MODEL_HEADERS_JSON: 'secret-invalid-json' },
    { PKMIA_MAX_OUTPUT_TOKENS: "0" }, { PKMIA_REQUEST_TIMEOUT_MS: "Infinity" },
    { PKMIA_MODEL_CONTEXT_WINDOW: "1024", PKMIA_MAX_OUTPUT_TOKENS: "1024" },
  ]) {
    assert.throws(() => loadConfig({ ...valid, ...patch }), (error: unknown) =>
      error instanceof ConfigurationError && !error.message.includes("secret"));
  }
});
