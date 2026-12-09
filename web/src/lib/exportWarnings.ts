import { t as translate } from "@/i18n";

/** 后端 `job.warnings` 里的稳定英文句式（`app.py` `_serialize_figure_with_worker` / 透明那一遍）。 */
const TRANSPARENT_UNAVAILABLE = ": transparent figure background unavailable";

/** 认得的警告换成界面语言；其余原样显示（它们本来就带图 id 与原因，不吞）。 */
export function exportWarningText(w: string): string {
  if (w.endsWith(TRANSPARENT_UNAVAILABLE)) {
    return translate("export.transparentFigureUnavailable", {
      ns: "dialogs",
      figure: w.slice(0, -TRANSPARENT_UNAVAILABLE.length),
    });
  }
  return w;
}
