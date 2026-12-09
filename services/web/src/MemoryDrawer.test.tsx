import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryDrawer, type UserMemory } from "./MemoryDrawer";

describe("MemoryDrawer", () => {
  it("renders active preferences, verified facts, and stale invalidation reasons", () => {
    const items: UserMemory[] = [
      {
        id: "m1",
        kind: "preference",
        content: "默认区分 A/C 份额与个人/机构赎回档",
        status: "active",
        stale_reason: null,
        source_document_id: null,
        source_document_name: null,
        updated_at: "2026-12-09T07:00:00Z",
      },
      {
        id: "m2",
        kind: "verified_fact",
        content: "易方达中证500ETF 2024年报本期利润 2.86 亿元",
        status: "stale",
        stale_reason: "VERSION_UPDATED",
        source_document_id: "d1",
        source_document_name: "中证500_2024年报.pdf",
        updated_at: "2026-12-09T07:05:00Z",
      },
    ];
    const html = renderToStaticMarkup(
      <MemoryDrawer
        open={true}
        memories={items}
        busy={false}
        error=""
        onClose={() => {}}
        onAdd={async () => {}}
        onDelete={async () => {}}
      />,
    );
    expect(html).toContain("长期记忆（版本感知）");
    expect(html).toContain("生效中（1）");
    expect(html).toContain("已自动失效（1）");
    expect(html).toContain("来源文档已更新版本，旧记忆已自动失效");
  });
});
