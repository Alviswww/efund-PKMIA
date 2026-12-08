import { describe, it, expect, vi, afterEach } from "vitest";
import {
  folderTree,
  descendants,
  references,
  citationMarkdown,
  SSEParser,
  consumeSSE,
  validateFile,
} from "./core";
import { Api } from "./api";
afterEach(() => vi.unstubAllGlobals());
describe("workspace core", () => {
  it("builds arbitrary depth and excludes self and descendants from move targets", () => {
    const folders = Array.from({ length: 30 }, (_, i) => ({
      id: String(i),
      parent_id: i ? String(i - 1) : null,
      name: String(i),
    }));
    let node = folderTree(folders)[0];
    for (let i = 1; i < 30; i++) node = node.children[0];
    expect(node.id).toBe("29");
    expect(descendants(folders, "10").size).toBe(20);
  });
  it("numbers repeated citations by first occurrence, preserving different blocks", () => {
    expect(references("[cite:b] [cite:a] [cite:b]")).toEqual(["b", "a"]);
    expect(citationMarkdown("[cite:b] [cite:a] [cite:b]")).toBe(
      "[【1】](#citation-b) [【2】](#citation-a) [【1】](#citation-b)",
    );
  });
  it("parses every split boundary and multiple frames including CRLF and comments", () => {
    const wire =
      ': heartbeat\r\n\r\ndata: {"sequence":1,"text":"基金"}\r\n\r\ndata: {"sequence":2}\n\n';
    for (let i = 0; i < wire.length; i++) {
      const p = new SSEParser();
      expect(
        [...p.push(wire.slice(0, i)), ...p.push(wire.slice(i))].map(
          (e) => e.sequence,
        ),
      ).toEqual([1, 2]);
    }
  });
  it("decodes UTF8 split by byte and requires a terminal event", async () => {
    const bytes = new TextEncoder().encode(
      'data: {"sequence":1,"type":"text_delta","text":"基金"}\n\ndata: {"sequence":2,"type":"run_finished","status":"failed"}\n\n',
    );
    const stream = new ReadableStream({
      start(c) {
        for (const b of bytes) c.enqueue(new Uint8Array([b]));
        c.close();
      },
    });
    const seen: string[] = [];
    await consumeSSE(new Response(stream), (e) =>
      seen.push(e.text || e.status || ""),
    );
    expect(seen).toEqual(["基金", "failed"]);
    await expect(
      consumeSSE(
        new Response('data: {"sequence":1,"type":"text_delta"}\n\n'),
        () => {},
      ),
    ).rejects.toThrow("CONNECTION_LOST");
    await expect(
      consumeSSE(new Response('data: {"sequence":2}\n\n'), () => {}),
    ).rejects.toThrow("STREAM_SEQUENCE");
  });
  it("checks formats and size", () => {
    expect(() => validateFile({ name: "a.exe", size: 1 })).toThrow(
      "UNSUPPORTED_FORMAT",
    );
    expect(() =>
      validateFile({ name: "a.txt", size: 21 * 1024 * 1024 }),
    ).toThrow("FILE_SIZE");
    expect(() => validateFile({ name: "a.PDF", size: 2 })).not.toThrow();
  });
  it("adds authorization and clears expired identity without leaking response text", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValue(
        new Response('{"error":{"code":"UNAUTHORIZED"}}', { status: 401 }),
      );
    vi.stubGlobal("fetch", fetcher);
    const expired = vi.fn();
    await expect(
      new Api("test-token", expired).get("/auth/me"),
    ).rejects.toThrow("UNAUTHORIZED");
    expect(expired).toHaveBeenCalledOnce();
    expect(fetcher.mock.calls[0][1].headers.get("Authorization")).toBe(
      "Bearer test-token",
    );
  });
});
