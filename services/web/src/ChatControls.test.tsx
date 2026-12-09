import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ThinkingToggle, SessionTitle, SidebarSection, SessionItem } from "./ChatControls";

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

describe("chat sidebar", () => {
  it.each(["历史会话", "问答知识库范围"])("toggles %s and hides only its content", (title) => {
    let expanded = true;
    const section = () => SidebarSection({ title, count: "3/20", expanded,
      onToggle: () => { expanded = !expanded; }, className: "test-section",
      children: <p>列表内容</p>, actions: <button>新建</button> });
    const render = () => renderToStaticMarkup(section());
    expect(render()).toContain('aria-expanded="true"');
    const toggle = () => section().props.children[0].props.children[0].props.onClick();
    toggle();
    expect(render()).toContain('aria-expanded="false"');
    expect(render()).not.toContain("列表内容");
    expect(render()).toContain("新建");
    toggle();
    expect(render()).toContain('aria-expanded="true"');
    expect(render()).toContain("列表内容");
  });
  it("routes selection and delete confirmation to separate buttons", () => {
    const onSelect = vi.fn(), onDelete = vi.fn();
    const row = SessionItem({ title: "完整标题", selected: true, busy: false, onSelect, onDelete });
    row.props.children[1].props.onClick();
    expect(onDelete).toHaveBeenCalledOnce();
    expect(onSelect).not.toHaveBeenCalled();
    row.props.children[0].props.onClick();
    expect(onSelect).toHaveBeenCalledOnce();
    const html = renderToStaticMarkup(row);
    expect(html).toContain('aria-label="删除会话 完整标题"');
    expect(html).toContain('title="完整标题"');
    expect(html).not.toContain('disabled=""');
  });
  it("disables selection and deletion during a run", () => {
    const row = SessionItem({ title: "运行中", selected: false, busy: true, onSelect: vi.fn(), onDelete: vi.fn() });
    expect(row.props.children[0].props.disabled).toBe(true);
    expect(row.props.children[1].props.disabled).toBe(true);
    expect(renderToStaticMarkup(row).match(/disabled=""/g)).toHaveLength(2);
  });
});
