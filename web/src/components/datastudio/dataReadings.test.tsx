/**
 * 横轴 / 纵轴是规则猜的时，备选里多一张按另一种理解画的（后端 `reading`）：① 小图下写明是哪一种理解；② 点它 = 换成那种理解重新出图
 * （请求带它的回答），不是只换预览；③「恢复初始选列」把换过的回答去掉，别的回答留着；④ 普通备选仍只换预览、不发请求。
 */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/Tooltip";
import { aiDataFigurePropose, type AiDataProposeResponse } from "@/lib/api";
import { candidatesFromResponse } from "@/lib/dataFigureAdapter";
import { setCurrentProjectId } from "@/lib/session";
import { useDataFigureStore } from "@/store/dataFigureStore";
import { DataDraft } from "./DataDraft";

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean;
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
Element.prototype.scrollIntoView ??= function scrollIntoView() {};
Element.prototype.hasPointerCapture ??= () => false;
Element.prototype.releasePointerCapture ??= () => {};

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  aiDataFigurePropose: vi.fn(),
  aiDataFigureDiscard: vi.fn(async () => ({ ok: true })),
}));
vi.mock("@/store/liveSync", () => ({
  refreshProjectNow: vi.fn(async () => {}),
}));
const propose = vi.mocked(aiDataFigurePropose);

let root: Root;
let host: HTMLDivElement;
const qa = <T extends Element = HTMLElement>(s: string) => [
  ...document.querySelectorAll<T>(s),
];
const one = <T extends Element = HTMLElement>(s: string): T => {
  const all = qa<T>(s);
  expect(all, `${s} 应当恰好一个`).toHaveLength(1);
  return all[0]!;
};
const flush = () =>
  act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
const mount = async (ui: React.ReactNode) => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => root.render(<TooltipProvider>{ui}</TooltipProvider>));
};
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  document.body.innerHTML = "";
  useDataFigureStore.getState().clear();
});
beforeEach(() => {
  propose.mockReset();
  setCurrentProjectId("pa");
  useDataFigureStore.getState().clear();
});

const item = (
  id: string,
  code: string,
  extra: Record<string, unknown> = {},
) => ({
  id,
  title_code: code,
  why_code: code,
  recommended: false,
  unplotted: { count: 0, code: null },
  thumbnail_url: `/t/${id}`,
  thumbnail_status: "pending" as const,
  ...extra,
});
const it0 = item("c0", "line_points");
const seed = (
  reading: unknown,
  answers: Record<string, unknown> = {},
  values?: Record<string, unknown>,
) =>
  useDataFigureStore.setState({
    selected: { path: "a.csv", sheet: null },
    draftOpen: true,
    draftActive: true,
    phase: "ready",
    session: "S1",
    roles: {
      x: "WT",
      y: "Mut",
      yAll: ["Mut"],
      group: null,
      stack: false,
      yExtra: 0,
      wideOptions: ["groups"],
      wide: null,
      options: { x: ["WT", "Mut"], y: ["WT", "Mut"], group: [] },
    } as never,
    candidates: candidatesFromResponse(
      [
        it0,
        item("c1", "points_mean", { reading, values }),
        item("c2", "scatter_fit"),
      ] as never,
      "pa",
    ),
    thumbs: { c0: "ready", c1: "ready", c2: "ready" },
    answers,
    bindingCaptured: true,
  });
const click = async (id: string) => {
  await act(async () =>
    one<HTMLButtonElement>(
      `[data-candidate-switch] [data-value="${id}"]`,
    ).click(),
  );
  await flush();
};
const lastAnswers = () =>
  (propose.mock.calls.at(-1)![0] as { answers?: Record<string, unknown> })
    .answers;
beforeEach(() =>
  propose.mockResolvedValue({
    kind: "candidates",
    session: "S2",
    dropped: [],
    render: "lazy",
    header_row: 1,
    defaults: [],
    mixed_cells: [],
    items: [item("n0", "points_mean")],
    roles: {
      x: null,
      y: ["WT"],
      group: null,
      facet: null,
      unit: null,
      options: { x: ["WT", "Mut"], y: ["WT", "Mut"], group: [] },
    },
  } as unknown as AiDataProposeResponse),
);

describe("备选里按另一种理解画的那一张", () => {
  it("「每列是一组」：小图下写明，点它带 `wide` 重新出图", async () => {
    seed({ code: "groups", answers: { wide: "groups" } });
    await mount(<DataDraft />);
    expect(one("[data-candidate-reading]").textContent).toBe("每列是一组");
    await click("c1");
    expect(propose).toHaveBeenCalledTimes(1);
    expect(lastAnswers()).toMatchObject({ wide: "groups" });
  });

  it("「第一列是结果」：写出列名，点它带纵轴重新出图", async () => {
    seed({ code: "first_result", answers: { y: "mpg" } });
    await mount(<DataDraft />);
    expect(one("[data-candidate-reading]").textContent).toBe("以「mpg」为纵轴");
    await click("c1");
    expect(lastAnswers()).toMatchObject({ y: "mpg" });
  });

  it("「恢复初始选列」：去掉换过的回答，别的回答留着", async () => {
    seed({ code: "columns", answers: {} }, { wide: "groups", y_scale: "log" });
    await mount(<DataDraft />);
    expect(one("[data-candidate-reading]").textContent).toBe("恢复初始选列");
    await click("c1");
    expect(lastAnswers()).toMatchObject({ y_scale: "log" });
    expect(lastAnswers()).not.toHaveProperty("wide");
  });

  it("SEM 列是标准误：点它带 `sem` 重新出图，亲手选的横轴留着；「恢复初始选列」再去掉", async () => {
    seed({ code: "sem_error", answers: { sem: "error" } }, { x: "Time", y: ["depth", "SEM depth"], axes: "user" });
    await mount(<DataDraft />);
    expect(one("[data-candidate-reading]").textContent).toBe("SEM 为标准误");
    await click("c1");
    expect(lastAnswers()).toMatchObject({ sem: "error", x: "Time" });
    expect(lastAnswers()).not.toHaveProperty("y");
  });

  it("「恢复初始选列」同时去掉 SEM 的回答", async () => {
    seed({ code: "columns", answers: {} }, { sem: "error" });
    await mount(<DataDraft />);
    await click("c1");
    expect(lastAnswers() ?? {}).not.toHaveProperty("sem");
  });

  it("话里认成误差的换回去：带上 `sem: measure`，不然那句话又认回去", async () => {
    seed({ code: "columns", answers: { sem: "measure" } }, {}, { y: ["depth"] });
    await mount(<DataDraft />);
    expect(one("[data-candidate-reading]").textContent).toBe("恢复初始选列");
    await click("c1");
    expect(lastAnswers()).toMatchObject({ sem: "measure" });
  });

  it("换回去的那张纵轴只有一列：直接写出那一列", async () => {
    seed({ code: "columns", answers: {} }, { wide: "groups" }, { y: ["Mut"] });
    await mount(<DataDraft />);
    expect(one("[data-candidate-reading]").textContent).toBe("以「Mut」为纵轴");
  });

  it("普通备选只换预览，不发请求", async () => {
    seed({ code: "groups", answers: { wide: "groups" } });
    await mount(<DataDraft />);
    await click("c2");
    expect(propose).not.toHaveBeenCalled();
  });
});
