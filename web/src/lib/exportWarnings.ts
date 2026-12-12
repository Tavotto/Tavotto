import { t as translate } from "@/i18n";
import type { ExportJob, ExportWarningItem } from "@/lib/api";

/** 后端 `job.warnings` 里的稳定英文句式（`app.py` `_serialize_figure_with_worker` / 透明那一遍）。 */
const TRANSPARENT_UNAVAILABLE = ": transparent figure background unavailable";

/**
 * 渲染计划 problems 的码 → `errors:backend.<code>` 的正式文案（占位符 `object` / `chars` / `font`）。
 * 键写成完整字面量，死键扫描认得出发射点。
 */
const PROBLEM_KEYS: Record<string, string> = {
  glyph_missing: "backend.glyph_missing",
  cjk_face: "backend.cjk_face",
  math_unrenderable: "backend.math_unrenderable",
  source_font_unavailable: "backend.source_font_unavailable",
};

/** 老后端只有 `<对象>: <码> <字符>` 一句：认得这四个码就按码取文案，其余照旧。 */
const LEGACY_PROBLEM = /^(.+?): (glyph_missing|cjk_face|math_unrenderable|source_font_unavailable)(?: (.*))?$/s;

/** 字符 / 公式很多时只列开头一段，免得一句话撑成一堵墙。 */
const CHARS_SHOWN = 12;

function shownChars(chars: readonly string[]): string {
  const joined = chars.join("");
  const glyphs = Array.from(joined);
  return glyphs.length > CHARS_SHOWN ? `${glyphs.slice(0, CHARS_SHOWN).join("")}…` : joined;
}

/** 一条结构化问题 → 当前语言的一句话。未知码走通用句（不显示码名、不显示后端原文）。 */
export function exportProblemText(item: ExportWarningItem): string {
  const object = item.object_id ?? "";
  const key = PROBLEM_KEYS[item.code];
  if (!key) return translate("backend.export_problem_generic", { ns: "errors", object });
  if (item.code === "source_font_unavailable" && !item.font) {
    return translate("backend.source_font_unavailable_noname", { ns: "errors", object });
  }
  return translate(key, {
    ns: "errors",
    object,
    chars: shownChars(item.chars ?? []),
    font: item.font ?? "",
  });
}

/** 认得的警告换成界面语言；其余原样显示（它们本来就带图 id 与原因，不吞）。 */
export function exportWarningText(w: string): string {
  if (w.endsWith(TRANSPARENT_UNAVAILABLE)) {
    return translate("export.transparentFigureUnavailable", {
      ns: "dialogs",
      figure: w.slice(0, -TRANSPARENT_UNAVAILABLE.length),
    });
  }
  const legacy = LEGACY_PROBLEM.exec(w);
  if (legacy) {
    return exportProblemText({ code: legacy[2], object_id: legacy[1], chars: legacy[3] ? [legacy[3]] : [], message: w });
  }
  return w;
}

/**
 * 导出对话框要列出的警告句子：有结构化条目的按码取文案，其余走 `exportWarningText`。
 * `warnings` 的次序保持不变；`warning_items` 靠 `message` 与对应的原句配对。
 */
export function exportWarningLines(job: Pick<ExportJob, "warnings" | "warning_items">): string[] {
  const byMessage = new Map((job.warning_items ?? []).map((i) => [i.message, i]));
  return (job.warnings ?? []).map((w) => {
    const item = byMessage.get(w);
    return item ? exportProblemText(item) : exportWarningText(w);
  });
}
