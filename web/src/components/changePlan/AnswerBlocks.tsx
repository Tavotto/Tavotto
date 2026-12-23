/**
 * 改图助手「提问」回答的结构块（ADR 0245）：后端 `answerblocks.clean` 规整过的 `answer` → 一句结论 + 至多一块主体 + 下一步 + 出处。
 *
 * 只画、不判断：条目、默认值、配色的名称与色值都由后端定（前端不查第二份配色目录）。可点的东西（方案行、配色、下一步、表单「确定」）
 * 一律只把一句话交给 `onSay`——等于用户自己说了那句话，之后照常出修改方案卡、应用、一步撤销；结构块本身不改图。
 * 不是最新一轮的回答（`interactive` 为假）照样显示，但不可点。
 *
 * 版式守设计宪法第十八节：回答是阅读面不装卡；正文 `type-reading`；整段至多一颗实心主按钮；状态只用图标颜色，不用底色块与左侧竖线。
 */
import { colormapGradient } from "@/components/inspector/controls/colormapStops";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Markdown } from "@/components/ai/Markdown";
import { Badge } from "@/components/ui/Badge";
import { Button, IconButton } from "@/components/ui/Button";
import { NumberField } from "@/components/ui/Input";
import { ICON_SIZE } from "@/components/ui/Icon";
import { Segmented } from "@/components/ui/Segmented";
import { Select } from "@/components/ui/Select";
import {
  Check as CheckIcon,
  ChevronRight,
  Minus,
  Plus,
  TriangleAlert,
  X,
} from "@/components/ui/icons";
import { listRowClass } from "@/components/ui/listRow";
import type {
  AnswerPreview,
  ChangePlanAnswer,
  ChangePlanAnswerField,
  ChangePlanAnswerFit,
  ChangePlanAnswerJournals,
  ChangePlanAnswerLook,
  ChangePlanOptionRef,
  ChangePlanAnswerTune,
  ChangePlanAnswerVision,
} from "@/lib/api";
import { FigureThumb } from "./FigureThumb";
import { useInteractionStore } from "@/store/interactionStore";
import { useUiStore } from "@/store/uiStore";
import { cn } from "@/lib/utils";
import { AnswerLook, AnswerSketch } from "./answerSketches";
import { renderKeyOf } from "@/store/renderStore";
import { useDocumentStore } from "@/store/documentStore";
import { canTunePreview, useTunePreviewStore } from "@/store/tunePreviewStore";
import { AnswerRelations } from "./AnswerRelations";
import type { AnswerChanged, LiveCheck } from "./useLiveAnswer";
import { cp } from "./changePlanModel";

const STATUS = {
  // 通过的退到 ink-3，视觉重心留给不通过的行与数值
  ok: { Icon: CheckIcon, cls: "text-ink-3" },
  warn: { Icon: TriangleAlert, cls: "text-warn" },
  fail: { Icon: X, cls: "text-danger" },
} as const;

// 不是最新一轮（`onPick` 为空）：画成普通的行、不是按钮——旧回答只供回看，点它没有意义，也不画成置灰控件
function OptionRow({
  title,
  detail,
  recommended,
  colors,
  gradient,
  onPick,
  point,
  look,
  thumb,
}: {
  title: string;
  detail: string;
  recommended?: boolean;
  colors?: string[];
  gradient?: string | null;
  onPick?: () => void;
  point?: PointProps;
  look?: ChangePlanAnswerLook;
  thumb?: {
    src: string;
    box?: [number, number, number, number];
    aspect?: number;
  };
}) {
  const text = (
    <>
      <span className="flex items-center gap-2">
        <span className="type-reading font-medium text-ink">{title}</span>
        {recommended && (
          <Badge tone="accent" data-answer-recommended>
            {cp("answer.recommended")}
          </Badge>
        )}
        <span className="ml-auto flex shrink-0 items-center gap-1.5">
          {gradient && (
            <span
              className="h-3 w-16 rounded-xs inset-ring inset-ring-border"
              style={{ background: gradient }}
              aria-hidden
            />
          )}
          {colors && colors.length > 0 && (
            <span className="flex gap-0.5" aria-hidden>
              {colors.map((c, i) => (
                <span
                  key={i}
                  className="size-3 rounded-xs inset-ring inset-ring-border"
                  style={{ background: c }}
                />
              ))}
            </span>
          )}
          {onPick && (
            <ChevronRight size={ICON_SIZE.xs} className="text-ink-faint" />
          )}
        </span>
      </span>
      {detail && <span className="type-caption">{detail}</span>}
    </>
  );
  // 带示意（第三期）/ 这张图改完的缩略图（方案缩略图，优先）：图在左、文字在右；都没有照旧一列
  const body = thumb ? (
    <span className="flex items-center gap-3">
      {/* 与助手里别的图缩略图同一个画框（纸在两套主题里同值、图不反相）；改到的元素圈一圈，小图里也看得出几个方案差在哪 */}
      <span className="w-[76px] shrink-0" data-answer-thumb>
        <FigureThumb
          src={thumb.src}
          alt=""
          aspect={thumb.aspect ?? 4 / 3}
          className="rounded-md p-1"
        >
          {thumb.box && (
            <span
              className="absolute rounded-[2px] ring-1 ring-accent"
              style={{
                left: `${thumb.box[0] * 100}%`,
                top: `${thumb.box[1] * 100}%`,
                width: `${thumb.box[2] * 100}%`,
                height: `${thumb.box[3] * 100}%`,
              }}
              aria-hidden
              data-answer-thumb-box
            />
          )}
        </FigureThumb>
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-1">{text}</span>
    </span>
  ) : look ? (
    <span className="flex items-center gap-3">
      <AnswerLook id={look} />
      <span className="flex min-w-0 flex-1 flex-col gap-1">{text}</span>
    </span>
  ) : (
    text
  );
  const cls =
    "-mx-1 flex w-[calc(100%+8px)] flex-col items-stretch gap-1 px-1 text-left";
  if (!onPick)
    return (
      <div className={cn(cls, "py-1.5")} data-answer-option {...point}>
        {body}
      </div>
    );
  return (
    <button
      type="button"
      onClick={onPick}
      className={cn(listRowClass({ size: "md" }), cls)}
      data-answer-option
      {...point}
    >
      {body}
    </button>
  );
}

// `onChange` 为空 = 不是最新一轮：只写出默认值，不画控件
function Field({
  f,
  value,
  onChange,
}: {
  f: ChangePlanAnswerField;
  value: string;
  onChange?: (v: string) => void;
}) {
  const short = f.options.length <= 3 && f.options.every((o) => o.length <= 8);
  return (
    <div className="flex min-h-7 items-center gap-2" data-answer-field>
      {/* 参数名不截断（ADR 0245 纠正不丢字）：长了就换行 */}
      <span className="type-body w-16 shrink-0 break-words text-ink-2">
        {f.label}
      </span>
      <div className="min-w-0 flex-1">
        {f.options.length === 1 || !onChange ? (
          // 只有一个选项：不是问题，只是告诉用户「用的是它」
          <span className="type-control text-ink">
            {onChange ? f.options[0] : value}
          </span>
        ) : short ? (
          <Segmented
            value={value}
            onChange={onChange}
            items={f.options.map((o) => ({ value: o, label: o }))}
            ariaLabel={f.label}
          />
        ) : (
          <Select
            value={value}
            onChange={onChange}
            options={f.options.map((o) => ({ value: o, label: o }))}
            ariaLabel={f.label}
            className="w-full"
          />
        )}
      </div>
    </div>
  );
}

function Ask({
  fields,
  say,
  onSay,
}: {
  fields: ChangePlanAnswerField[];
  say: string;
  onSay?: (t: string) => void;
}) {
  const [values, setValues] = useState<string[]>(() =>
    fields.map((f) => f.initial),
  );
  const submit = () => {
    const picked = fields.map((f, i) => `${f.label}：${values[i]}`).join("；");
    onSay?.(say ? `${say}（${picked}）` : picked);
  };
  return (
    <div className="flex flex-col gap-1.5 py-1" role="group" data-answer-ask>
      {fields.map((f, i) => (
        <Field
          key={f.label}
          f={f}
          value={values[i]}
          onChange={
            onSay
              ? (v) => setValues((old) => old.map((x, j) => (j === i ? v : x)))
              : undefined
          }
        />
      ))}
      {onSay && (
        <div className="pt-1">
          <Button variant="primary" onClick={submit} data-answer-submit>
            {cp("answer.confirm")}
          </Button>
        </div>
      )}
    </div>
  );
}

type PointProps = {
  onMouseEnter: () => void;
  onMouseLeave: () => void;
  onFocus: () => void;
  onBlur: () => void;
  "data-answer-point"?: string;
};

/**
 * 指向图中元素（第二期）：行上带 gid（后端只放当前元素表里的）时，鼠标停上 / 键盘聚焦 = 画布上那个元素的悬停框（同画布自己的 hover）。
 * 只在回答所属的那张图正处于图内编辑时才指；离开、卸载时收回自己设的那一个，不动别人的。
 */
function usePoint(panelId: string | undefined) {
  const mine = useRef<string | null>(null);
  useEffect(
    () => () => {
      if (
        mine.current &&
        useInteractionStore.getState().hoverGid === mine.current
      )
        useInteractionStore.getState().setHoverGid(null);
    },
    [],
  );
  return (gid: string | undefined): PointProps | undefined => {
    if (!gid || !panelId) return undefined;
    const on = () => {
      if (useUiStore.getState().elementPanelId !== panelId) return;
      mine.current = gid;
      useInteractionStore.getState().setHoverGid(gid);
    };
    const off = () => {
      if (
        mine.current &&
        useInteractionStore.getState().hoverGid === mine.current
      )
        useInteractionStore.getState().setHoverGid(null);
      mine.current = null;
    };
    return {
      onMouseEnter: on,
      onMouseLeave: off,
      onFocus: on,
      onBlur: off,
      "data-answer-point": gid,
    };
  };
}

const fmt = (v: number) => String(Math.round(v * 100) / 100);
const stepOf = (t: ChangePlanAnswerTune) => (t.unit === "mm" ? 1 : 0.5);

// 可调数值（第二期）：建议值进步进框，可再调；右边是真实大小的样字 / 线；「确定」把调好的值接在那句话后面发回助手
function Tune({
  items,
  say,
  onSay,
  panelId,
  planId,
}: {
  items: ChangePlanAnswerTune[];
  say: string;
  onSay?: (t: string, fromOption?: ChangePlanOptionRef) => void;
  panelId?: string;
  planId?: string;
}) {
  const [values, setValues] = useState<number[]>(() => items.map((t) => t.to));
  // 每一项都对得上图里的元素：调数时画布照着重画，点「确定」按这些数直接出方案、不问模型。有一项对不上就都照旧（只画一半会骗人）
  const direct = !!planId && items.every((t) => t.targets?.length);
  const owner = useId();
  const previewing = useTunePreviewStore((s) => s.active?.owner === owner);
  const canPreview = direct && !!panelId && !!onSay;
  const tune = (i: number, next: (x: number) => number) => {
    const clamp = (v: number) =>
      Math.min(items[i].max ?? Infinity, Math.max(items[i].min ?? 0, v));
    const now = values.map((x, j) => (j === i ? clamp(next(x)) : x));
    setValues(now);
    if (!canPreview) return;
    const panel = useDocumentStore
      .getState()
      .doc.objects.find((o) => o.id === panelId);
    if (panel?.type !== "panel" || !canTunePreview(panel)) return;
    useTunePreviewStore.getState().show({
      owner,
      panelId,
      docKey: renderKeyOf(panel),
      changes: items.flatMap((t, j) =>
        (t.targets ?? []).map((x) => ({ ...x, value: now[j] })),
      ),
    });
  };
  // 离开这条回答（发了下一句、换图、收起助手）：画布恢复原样
  useEffect(
    () => () => useTunePreviewStore.getState().stop(owner),
    [owner, canPreview, panelId],
  );
  const submit = () => {
    const picked = items
      .map(
        (t, i) => `${t.label}：${fmt(values[i])}${t.unit ? ` ${t.unit}` : ""}`,
      )
      .join("；");
    onSay?.(
      say ? `${say}（${picked}）` : picked,
      direct ? { plan_id: planId, values } : undefined,
    );
  };
  return (
    <div className="flex flex-col gap-1.5 py-1" role="group" data-answer-tune>
      {items.map((t, i) => (
        <div
          key={i}
          className="flex min-h-7 items-center gap-2"
          data-answer-tune-row
        >
          <span className="type-body w-16 shrink-0 break-words text-ink-2">
            {t.label}
          </span>
          <span className="type-meta w-14 shrink-0 text-right">
            {t.from !== undefined
              ? `${fmt(t.from)}${t.unit ? ` ${t.unit}` : ""} →`
              : ""}
          </span>
          {onSay ? (
            <span className="flex items-center gap-0.5">
              <IconButton
                label={cp("answer.tuneDown")}
                iconSize="sm"
                variant="ghost"
                onClick={() => tune(i, (x) => x - stepOf(t))}
                data-answer-tune-down
              >
                <Minus size={ICON_SIZE.sm} />
              </IconButton>
              <NumberField
                value={values[i]}
                onChange={(v) => tune(i, () => v)}
                step={stepOf(t)}
                min={t.min ?? 0}
                max={t.max ?? (t.unit === "mm" ? 500 : 100)}
                precision={2}
                unit={t.unit || undefined}
                ariaLabel={t.label}
                className="w-20"
              />
              <IconButton
                label={cp("answer.tuneUp")}
                iconSize="sm"
                variant="ghost"
                onClick={() => tune(i, (x) => x + stepOf(t))}
                data-answer-tune-up
              >
                <Plus size={ICON_SIZE.sm} />
              </IconButton>
            </span>
          ) : (
            <span className="type-number text-ink">
              {fmt(t.to)}
              {t.unit ? ` ${t.unit}` : ""}
            </span>
          )}
          {/* 样字 / 样线紧挨着步进框：调数 → 旁边跟着变（agy 审后）；画布能照着重画时不再画 */}
          <span
            className="ml-3 flex h-7 min-w-10 shrink-0 items-center"
            aria-hidden
          >
            {!canPreview && t.sample === "text" && t.unit === "pt" && (
              <span
                className="leading-none text-ink"
                style={{ fontSize: `${values[i]}pt` }}
              >
                {cp("answer.tuneSample")}
              </span>
            )}
            {!canPreview && t.sample === "line" && t.unit === "pt" && (
              <span
                className="w-10 rounded-full bg-ink"
                style={{ height: `${values[i]}pt` }}
              />
            )}
          </span>
        </div>
      ))}
      {onSay && (
        <div className="flex items-center gap-1 pt-1">
          <Button variant="primary" onClick={submit} data-answer-submit>
            {cp("answer.confirm")}
          </Button>
          {previewing && (
            <Button
              variant="ghost"
              onClick={() => {
                setValues(items.map((t) => t.to));
                useTunePreviewStore.getState().stop(owner);
              }}
              data-answer-tune-stop
            >
              {cp("answer.tuneStop")}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- 第三期（ADR 0245 第七节）：数据都由后端 `answerfacts` 算好，这里只画
const fmtNum = (v: number) => String(Math.round(v * 10) / 10);
// 单位符号不翻译
const JOURNAL_UNIT: Record<string, string> = {
  single_mm: "mm",
  double_mm: "mm",
  min_font_pt: "pt",
  min_dpi: "dpi",
  fonts: "",
};

// 色觉对照：表头是系列名，每行一种色觉下的色块；黑白打印那行的色块衬纸白，深色主题下也按纸面比深浅
function Vision({ data }: { data: ChangePlanAnswerVision }) {
  const names = data.series.map((s) => s.name);
  const cell = names.length > 4 ? "w-7" : "w-10";
  return (
    <div
      className="divide-y divide-border border-y border-border"
      data-answer-vision
    >
      <div className="flex items-center py-1">
        <span className="ml-auto flex gap-0.5">
          {names.map((n, i) => (
            <span
              key={i}
              className={cn("type-meta truncate text-center", cell)}
              title={n}
            >
              {n}
            </span>
          ))}
        </span>
      </div>
      {data.rows.map((r) => {
        const st = STATUS[r.pairs.length ? "warn" : "ok"];
        const hint = r.pairs
          .map(([i, j]) =>
            cp("answer.vision.pair", { a: names[i], b: names[j] }),
          )
          .join(cp("answer.vision.sep"));
        return (
          <div
            key={r.mode}
            className="flex items-start gap-2 py-1.5"
            data-answer-vision-row={r.mode}
          >
            <st.Icon
              size={ICON_SIZE.sm}
              className={cn("mt-[2px] shrink-0", st.cls)}
            />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <span className="type-body text-ink">
                  {cp(`answer.vision.${r.mode}`)}
                </span>
                <span className="ml-auto flex shrink-0 gap-0.5">
                  {r.colors.map((c, i) => (
                    <span
                      key={i}
                      className={cn("flex justify-center", cell)}
                      title={names[i]}
                    >
                      <span
                        className={cn(
                          "flex rounded-xs",
                          r.mode === "gray" && "bg-white p-px",
                        )}
                      >
                        <span
                          className="h-3 w-6 max-w-full rounded-xs inset-ring inset-ring-border"
                          style={{ background: c }}
                        />
                      </span>
                    </span>
                  ))}
                </span>
              </div>
              {hint && (
                <div className="type-meta mt-0.5">
                  {cp("answer.vision.hint", { pairs: hint })}
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

// 印刷尺寸：图宽与各栏同比例的横条；下面是图里最小的字现在的样子与放进目标栏后的样子（按屏幕近似大小）
function Fit({
  data,
  target,
}: {
  data: ChangePlanAnswerFit;
  target: "single" | "double";
}) {
  const max = Math.max(data.width_mm, ...data.columns.map((c) => c.mm));
  const pct = (mm: number) => `${(mm / max) * 100}%`;
  const col = data.columns.find((c) => c.id === target) ?? data.columns[0];
  const bars = [
    { key: "now", label: cp("answer.fit.now"), mm: data.width_mm, now: true },
    ...data.columns.map((c) => ({
      key: c.id,
      label: cp(`answer.fit.${c.id}`),
      mm: c.mm,
      now: false,
    })),
  ];
  const small =
    col.font_pt !== undefined &&
    data.limit_pt !== undefined &&
    col.font_pt < data.limit_pt;
  return (
    <div className="flex flex-col gap-2 py-1" data-answer-fit>
      <div
        className="flex flex-col gap-1"
        role="img"
        aria-label={bars
          .map((b) => `${b.label} ${fmtNum(b.mm)} ${JOURNAL_UNIT.single_mm}`)
          .join(cp("answer.vision.sep"))}
      >
        {bars.map((b) => (
          <div key={b.key} className="flex items-center gap-2">
            <span className="type-meta w-10 shrink-0">{b.label}</span>
            <span className="min-w-0 flex-1">
              <span
                className={cn(
                  "block h-2 rounded-xs",
                  b.now
                    ? "bg-accent"
                    : b.key === target
                      ? "bg-ink-3"
                      : "bg-ink-faint",
                )}
                style={{ width: pct(b.mm) }}
              />
            </span>
            <span className="type-number w-16 shrink-0 text-right text-ink-2">{`${fmtNum(b.mm)} ${JOURNAL_UNIT.single_mm}`}</span>
          </div>
        ))}
      </div>
      {data.font_pt !== undefined && col.font_pt !== undefined && (
        <div className="flex items-end gap-6 pt-1" data-answer-fit-sample>
          <div className="flex flex-col gap-1">
            <span
              className="leading-none text-ink"
              style={{ fontSize: `${data.font_pt}pt` }}
            >
              {cp("answer.fit.sample")}
            </span>
            <span className="type-meta">
              {cp("answer.fit.nowPt", { pt: fmtNum(data.font_pt) })}
            </span>
          </div>
          <ChevronRight size={ICON_SIZE.xs} className="mb-5 text-ink-faint" />
          <div className="flex flex-col gap-1">
            <span
              className="leading-none text-ink"
              style={{ fontSize: `${col.font_pt}pt` }}
            >
              {cp("answer.fit.sample")}
            </span>
            <span className={cn("type-meta", small && "text-warn")}>
              {cp(col.scale < 1 ? "answer.fit.shrunk" : "answer.fit.grown", {
                col: cp(`answer.fit.${col.id}`),
                pt: fmtNum(col.font_pt),
              })}
            </span>
          </div>
          {data.limit_pt !== undefined && (
            <span className="type-meta ml-auto">
              {cp("answer.fit.limit", { pt: fmtNum(data.limit_pt) })}
            </span>
          )}
        </div>
      )}
      <p className="type-caption">
        {data.journal
          ? cp("answer.fit.sourceJournal", { name: data.journal })
          : cp("answer.fit.source")}
      </p>
    </div>
  );
}

// 期刊对照：规范库里的值；有差别的行加深
function Journals({ data }: { data: ChangePlanAnswerJournals }) {
  const cellText = (id: string, v: number | string | null) =>
    v === null
      ? cp("answer.journals.unset")
      : typeof v === "number"
        ? `${fmtNum(v)} ${JOURNAL_UNIT[id]}`.trim()
        : v;
  return (
    <div className="flex flex-col gap-1.5" data-answer-journals>
      <table className="w-full border-y border-border">
        <thead>
          <tr>
            <th className="type-meta py-1.5 text-left font-normal" />
            {data.journals.map((j) => (
              <th
                key={j.id}
                className="type-meta py-1.5 pr-2 text-left font-normal"
              >
                {j.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border border-t border-border">
          {data.rows.map((r) => (
            <tr
              key={r.id}
              data-answer-journals-row={r.id}
              data-differs={r.differs || undefined}
            >
              <td className="type-body py-1.5 pr-2 text-ink-2">
                {cp(`answer.journals.rows.${r.id}`)}
              </td>
              {r.values.map((v, i) => (
                <td
                  key={i}
                  className={cn(
                    "type-number py-1.5 pr-2",
                    r.differs ? "font-medium text-ink" : "text-ink-2",
                  )}
                >
                  {cellText(r.id, v)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="type-caption">{cp("answer.journals.source")}</p>
    </div>
  );
}

// 操作步骤：已满足的打勾变淡；能代做的由 `next` 按钮承担，步骤本身不可点
function Steps({ items }: { items: { text: string; done?: boolean }[] }) {
  return (
    <ol className="flex flex-col" data-answer-steps>
      {items.map((st, i) => (
        <li
          key={i}
          className="flex items-start gap-2.5 py-1.5"
          data-answer-step={st.done ? "done" : "todo"}
        >
          <span
            className={cn(
              "type-meta mt-[1px] flex size-5 shrink-0 items-center justify-center rounded-full inset-ring",
              st.done
                ? "text-ink-3 inset-ring-border"
                : "text-ink-2 inset-ring-border-strong",
            )}
          >
            {st.done ? <CheckIcon size={ICON_SIZE.xs} /> : i + 1}
          </span>
          <span
            className={cn(
              "type-reading min-w-0 flex-1",
              st.done ? "text-ink-3" : "text-ink",
            )}
          >
            {st.text}
          </span>
        </li>
      ))}
    </ol>
  );
}

/**
 * 配色 / 色带：鼠标停在（或键盘走到）哪一项，画布上那张图就先换成哪一项给人看，移开还原。只改显示，与可调数值的预览同一条路
 * （`tunePreviewStore`，真渲染，图例与色条都准）。停一小会儿才画，鼠标扫过去不闪。
 */
function useTryOn(panelId: string | undefined, enabled: boolean) {
  const owner = useId();
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const off = useCallback(() => {
    clearTimeout(timer.current);
    useTunePreviewStore.getState().stop(owner);
  }, [owner]);
  // 不能再点了（发了下一句）、换图、收起助手：画布恢复原样
  useEffect(() => off, [off, enabled, panelId]);
  return (changes: AnswerPreview["changes"]) => {
    if (!enabled || !panelId || !changes?.length) return undefined;
    const on = () => {
      clearTimeout(timer.current);
      timer.current = setTimeout(() => {
        const panel = useDocumentStore
          .getState()
          .doc.objects.find((o) => o.id === panelId);
        if (panel?.type !== "panel" || !canTunePreview(panel)) return;
        useTunePreviewStore
          .getState()
          .show({ owner, panelId, docKey: renderKeyOf(panel), changes });
      }, 120);
    };
    // 移到下一行时不先闪回原图：等一小会儿再还原，期间停到另一行就接着换
    const leave = () => {
      clearTimeout(timer.current);
      timer.current = setTimeout(off, 160);
    };
    return { onMouseEnter: on, onMouseLeave: leave, onFocus: on, onBlur: leave };
  };
}

export function AnswerBlocks({
  answer,
  onSay,
  interactive,
  panelId,
  planId,
  imageSrc,
  changed,
  onAgain,
}: {
  answer: ChangePlanAnswer;
  /** 回答之后图（或出版规范）改过：结论下面一行灰字注明（`useLiveAnswer`） */
  changed?: AnswerChanged;
  /** 把原来那句问题再问一次；不给 = 现在不能发送，只留那行说明 */
  onAgain?: () => void;
  onSay?: (text: string, fromOption?: ChangePlanOptionRef) => void;
  interactive: boolean;
  panelId?: string;
  planId?: string;
  imageSrc?: (path: string) => string;
}) {
  const point = usePoint(panelId);
  const say = (t: string) => onSay?.(t);
  // 带改动的一项（方案 / 配色 / 色带）：点了照存档的改动出方案卡，不再问模型；没带就把那句话交给模型
  const pick = (text: string, i: number, changes?: unknown[]) =>
    changes?.length && planId
      ? onSay?.(text, { plan_id: planId, index: i })
      : say(text);
  const thumbOf = (it: AnswerPreview) =>
    it.preview && imageSrc
      ? { src: imageSrc(it.preview), box: it.box, aspect: it.aspect }
      : undefined;
  const off = !interactive || !onSay;
  const main = answer.main;
  const tryOn = useTryOn(panelId, !off && !!planId);
  const hasPrimary = main?.kind === "ask" || main?.kind === "tune";
  return (
    <div
      className="flex w-full flex-col gap-2"
      data-answer-blocks={main?.kind ?? "lead"}
    >
      {answer.lead && (
        // 图改过：旧结论变淡，不压过下面重算的数据（agy 审 2026-12-22）
        <p
          className={cn(
            "type-reading",
            changed ? "text-ink-3" : "font-medium text-ink",
          )}
        >
          {answer.lead}
        </p>
      )}
      {changed && (
        <p className="type-meta pb-1" role="status" data-answer-changed={changed}>
          {cp(`answer.changed.${changed}`)}
          {onAgain && (
            <button
              type="button"
              className="ml-1.5 rounded-xs text-ink underline decoration-border-strong underline-offset-2 outline-none hover:decoration-current focus-visible:focus-ring"
              onClick={onAgain}
              data-answer-again
            >
              {cp("answer.changed.again")}
            </button>
          )}
        </p>
      )}
      {main?.kind === "checks" && (
        <div className="divide-y divide-border border-y border-border">
          {main.items.map((c: LiveCheck, i) => {
            const st = c.status ? STATUS[c.status] : undefined;
            const pt = point(c.gid);
            return (
              <div
                key={i}
                className={cn(
                  "flex items-start gap-2 py-1.5",
                  pt && "rounded-sm outline-none focus-visible:focus-ring",
                )}
                data-answer-check={c.status ?? "none"}
                data-answer-check-stale={c.stale || undefined}
                tabIndex={pt ? 0 : undefined}
                {...pt}
              >
                {st ? (
                  <st.Icon
                    size={ICON_SIZE.sm}
                    className={cn(
                      "mt-[2px] shrink-0",
                      c.stale ? "text-ink-faint" : st.cls,
                    )}
                  />
                ) : (
                  <span className="size-4 shrink-0" />
                )}
                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline gap-2">
                    <span className="type-body text-ink">{c.label}</span>
                    <span className="type-number ml-auto shrink-0 text-ink-2">
                      {c.value}
                    </span>
                  </div>
                  {c.hint && <div className="type-meta mt-0.5">{c.hint}</div>}
                </div>
              </div>
            );
          })}
        </div>
      )}
      {main?.kind === "options" && (
        <div className="flex flex-col">
          {main.items.map((o, i) => (
            <OptionRow
              key={i}
              title={o.title}
              detail={o.detail}
              recommended={o.recommended}
              onPick={off ? undefined : () => pick(o.say, i, o.changes)}
              point={point(o.gid)}
              look={o.look}
              thumb={thumbOf(o)}
            />
          ))}
        </div>
      )}
      {main?.kind === "palettes" && (
        <div className="flex flex-col">
          {main.items.map((p, i) => (
            // 点一套 = 用户说「换成这套」，色值写进话里：没带改动时助手按这几个颜色出方案卡
            <OptionRow
              key={p.id}
              title={p.name}
              detail={p.why}
              recommended={p.recommended}
              colors={p.colors}
              onPick={
                off
                  ? undefined
                  : () =>
                      pick(
                        cp("answer.usePalette", {
                          name: p.name,
                          colors: p.colors.join("、"),
                        }),
                        i,
                        p.changes,
                      )
              }
              thumb={thumbOf(p)}
              point={tryOn(p.changes)}
            />
          ))}
        </div>
      )}
      {main?.kind === "colormaps" && (
        <div className="flex flex-col">
          {main.items.map((c, i) => (
            // 点一条 = 用户说「把色条的色带换成 X」：助手按名字改色图（色图名就是 matplotlib 的名字，原样写进话里）
            <OptionRow
              key={c.id}
              title={c.id}
              detail={c.why}
              recommended={c.recommended}
              gradient={colormapGradient(c.id)}
              onPick={
                off
                  ? undefined
                  : () =>
                      pick(cp("answer.useColormap", { name: c.id }), i, c.changes)
              }
              thumb={thumbOf(c)}
              point={tryOn(c.changes)}
            />
          ))}
        </div>
      )}
      {main?.kind === "ask" && (
        <Ask
          fields={main.fields}
          say={main.say}
          onSay={off ? undefined : say}
        />
      )}
      {main?.kind === "tune" && (
        <Tune
          items={main.items}
          say={main.say}
          onSay={off ? undefined : onSay}
          panelId={panelId}
          planId={planId}
        />
      )}
      {main?.kind === "vision" && <Vision data={main} />}
      {main?.kind === "fit" && <Fit data={main} target={main.target} />}
      {main?.kind === "journals" && <Journals data={main} />}
      {main?.kind === "relations" && (
        <AnswerRelations
          data={main}
          onSay={off ? undefined : say}
          point={point}
        />
      )}
      {main?.kind === "steps" && <Steps items={main.items} />}
      {main?.kind === "text" && (
        <div className="flex flex-col gap-2">
          <Markdown text={main.text} />
        </div>
      )}
      {answer.sketch && (!main || main.kind === "text") && (
        <AnswerSketch id={answer.sketch} />
      )}
      {/* 下一步按钮只在最新一轮出现：旧回答里的下一步已经过时，不留置灰按钮 */}
      {!off && answer.next && answer.next.length > 0 && (
        <div className="flex flex-wrap gap-1.5 pt-2" data-answer-next>
          {answer.next.map((n, i) => (
            <Button
              key={i}
              variant={!hasPrimary && i === 0 ? "primary" : "secondary"}
              onClick={() => say(n.say)}
            >
              {n.label}
            </Button>
          ))}
        </div>
      )}
      {answer.note && <p className="type-caption">{answer.note}</p>}
    </div>
  );
}
