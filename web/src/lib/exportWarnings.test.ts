import { describe, expect, it } from "vitest";
import { exportWarningText } from "./exportWarnings";

describe("exportWarningText", () => {
  it("把「透明底色去不掉」那条换成界面语言并带上图名", () => {
    const text = exportWarningText("figs/F.pdf: transparent figure background unavailable");
    expect(text).toContain("figs/F.pdf");
    expect(text).not.toContain("transparent figure background unavailable");
  });
  it("认不出的警告原样显示", () => {
    expect(exportWarningText("F.pdf: SVG unavailable: boom")).toBe("F.pdf: SVG unavailable: boom");
  });
});
