import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { Answer, type Message } from "./Answer";
const message: Message = {
  id: "m",
  role: "assistant",
  content: "",
  status: "completed",
  events: [],
};
describe("answer rendering", () => {
  it("renders GFM tables and repeated citation buttons without raw HTML or remote images", () => {
    const html = renderToStaticMarkup(
      <Answer
        message={{
          ...message,
          content:
            "|份额|费率|\n|---|---|\n|A|0.15%|\n\n[cite:abc] [cite:abc]\n\n<script>alert(1)</script>\n\n![spy](https://example.invalid/track)",
        }}
        onCitation={() => {}}
      />,
    );
    expect(html).toContain("<table>");
    expect(html).toContain("【1】");
    expect(html).toContain("参考来源 · 1");
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img");
  });
  it("keeps partial text and explicit failure visible; missing usage is not zero", () => {
    const html = renderToStaticMarkup(
      <Answer
        message={{
          ...message,
          content: "部分答案",
          status: "failed",
          error: "CANCELLED",
        }}
        onCitation={() => {}}
      />,
    );
    expect(html).toContain("部分答案");
    expect(html).toContain("已取消（部分内容）");
    expect(html).not.toContain("0 tokens");
  });
});
