import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ThinkingToggle, SessionTitle } from "./ChatControls";

describe("chat options", () => {
  it("announces thinking on/off without submitting the question", () => {
    const render = (enabled: boolean) => renderToStaticMarkup(<ThinkingToggle enabled={enabled} supported busy={false} onChange={() => {}} />);
    expect(render(false)).toContain('aria-pressed="false"');
    expect(render(true)).toContain('aria-pressed="true"');
    expect(render(true)).toContain('type="button"');
    expect(render(true)).toContain("可能增加耗时和用量");
  });
  it("prevents changes during a run and when the model cannot toggle thinking", () => {
    expect(renderToStaticMarkup(<ThinkingToggle enabled supported busy onChange={() => {}} />)).toContain('disabled=""');
    const unsupported = renderToStaticMarkup(<ThinkingToggle enabled={false} supported={false} busy={false} onChange={() => {}} />);
    expect(unsupported).toContain('disabled=""');
    expect(unsupported).toContain("当前模型不支持");
  });
  it("keeps the full session title available on hover while using the ellipsis container", () => {
    const title = "对比化工ETF联接A与C的费率与申赎规则，并核对不同销售渠道和持有期";
    const html = renderToStaticMarkup(<SessionTitle title={title} />);
    expect(html).toContain('class="session-title"');
    expect(html).toContain(`title="${title}"`);
    expect(html).toContain(`>${title}</span>`);
  });
});
