import { describe, expect, it } from "vitest";
import { exportProblemText, exportWarningLines, exportWarningText } from "./exportWarnings";

const RAW_CODES = ["glyph_missing", "cjk_face", "math_unrenderable", "source_font_unavailable"];

describe("exportWarningText", () => {
  it("把「透明底色去不掉」那条换成界面语言并带上图名", () => {
    const text = exportWarningText("figs/F.pdf: transparent figure background unavailable");
    expect(text).toContain("figs/F.pdf");
    expect(text).not.toContain("transparent figure background unavailable");
  });
  it("认不出的警告原样显示", () => {
    expect(exportWarningText("F.pdf: SVG unavailable: boom")).toBe("F.pdf: SVG unavailable: boom");
  });
  it("老后端只有「对象: 码 字符」一句：认得的码也换成正式文案", () => {
    for (const code of RAW_CODES) {
      const text = exportWarningText(`label_1: ${code} αβ`);
      expect(text, code).not.toContain(code);
      expect(text, code).toContain("label_1");
    }
  });
});

describe("exportProblemText", () => {
  it("字形缺失：点名对象与字符，不带码名", () => {
    const text = exportProblemText({ code: "glyph_missing", object_id: "label_1", chars: ["α", "β"], message: "label_1: glyph_missing αβ" });
    expect(text).toContain("label_1");
    expect(text).toContain("αβ");
    expect(text).not.toContain("glyph_missing");
  });
  it("原图字体不可用：有字体名点名，没有则用不带名的一句", () => {
    const named = exportProblemText({ code: "source_font_unavailable", object_id: "t1", font: "Foo Sans", chars: ["Foo Sans (not_found)"], message: "m" });
    expect(named).toContain("Foo Sans");
    expect(named).not.toContain("not_found");
    const bare = exportProblemText({ code: "source_font_unavailable", object_id: "t1", font: "", chars: ["not_found"], message: "m" });
    expect(bare).not.toContain("not_found");
    expect(bare).not.toContain("{{");
  });
  it("字符太多只列开头一段", () => {
    const text = exportProblemText({ code: "cjk_face", object_id: "t1", chars: Array.from("一二三四五六七八九十甲乙丙丁戊己"), message: "m" });
    expect(text).toContain("…");
    expect(text).not.toContain("丁戊己");
  });
  it("未知码走通用句：不显示码名也不显示后端原文", () => {
    const text = exportProblemText({ code: "brand_new_problem", object_id: "t1", chars: ["x"], message: "t1: brand_new_problem x" });
    expect(text).toContain("t1");
    expect(text).not.toContain("brand_new_problem");
    expect(text.trim()).not.toBe("");
  });
});

describe("exportWarningLines", () => {
  it("有结构化条目的按码取文案，其余原句走 exportWarningText，次序不变", () => {
    const lines = exportWarningLines({
      warnings: ["a: glyph_missing x", "F.pdf: SVG unavailable: boom"],
      warning_items: [{ code: "glyph_missing", object_id: "a", chars: ["x"], message: "a: glyph_missing x" }],
    });
    expect(lines).toHaveLength(2);
    expect(lines[0]).not.toContain("glyph_missing");
    expect(lines[1]).toBe("F.pdf: SVG unavailable: boom");
  });
  it("老后端没有 warning_items 也不报错", () => {
    expect(exportWarningLines({ warnings: ["x: hidden"] })).toEqual(["x: hidden"]);
  });
});
