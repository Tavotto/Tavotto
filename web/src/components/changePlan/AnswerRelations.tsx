/**
 * 对应关系核对（ADR 0245，Desk c-d3514b44f1）：图例 / 误差棒 / 同名系列 / 双轴颜色与它们代表的数据对不上的地方，一行一处，
 * 左右画出两端的实际样式；点一行 = 替用户说一句修正，由助手照常出方案卡。数据来自后端 `answerfacts.relations`，这里不判断。
 */
import type {
  ChangePlanAnswerRelations,
  ChangePlanRelationRow,
  ChangePlanRelationSample,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { listJoin } from "@/i18n/format";
import { ICON_SIZE } from "@/components/ui/Icon";
import {
  Check as CheckIcon,
  ChevronRight,
  TriangleAlert,
} from "@/components/ui/icons";
import { listRowClass } from "@/components/ui/listRow";
import { cp } from "./changePlanModel";

const DASH = { "--": "5 3", ":": "1.5 3", "-.": "6 3 1.5 3" } as const;
const POLY: Record<string, string> = {
  "^": "20,6.6 24.4,14.4 15.6,14.4",
  v: "20,15.4 24.4,7.6 15.6,7.6",
  "<": "15.6,11 23.4,6.6 23.4,15.4",
  ">": "24.4,11 16.6,6.6 16.6,15.4",
  D: "20,6.4 24.6,11 20,15.6 15.4,11",
  d: "20,6.4 23.2,11 20,15.6 16.8,11",
};

/** 各形状在画布上占的横向范围 [起点, 宽]：窄的（误差棒、轴）不留空边，左缘与标题对齐 */
const SPAN: Record<ChangePlanRelationSample["shape"], [number, number]> = {
  line: [3, 34],
  mark: [14, 12],
  bar: [12, 16],
  err: [14.5, 11],
  axis: [18, 8],
};

/** 与卡片底色几乎同色的（近黑在深色里、近白在浅色里）描一圈淡边才看得见；中间的颜色不描 */
function extreme(hex: string): boolean {
  const n = parseInt(hex.slice(1), 16);
  const l =
    (0.2126 * ((n >> 16) & 255) +
      0.7152 * ((n >> 8) & 255) +
      0.0722 * (n & 255)) /
    255;
  return l < 0.2 || l > 0.86;
}

// 直接画在卡片上，不加外框（维护者 2026-12-22）
function Sample({ s }: { s: ChangePlanRelationSample }) {
  const c = s.color ?? "currentColor";
  const halo = !!s.color && extreme(s.color);
  const draw = (stroke: string, extra: number) => (
    <g stroke={stroke} fill="none" strokeWidth={2 + extra}>
      {s.shape === "line" && (
        <line
          x1="4"
          x2="36"
          y1="11"
          y2="11"
          strokeDasharray={s.ls && !extra ? DASH[s.ls] : undefined}
        />
      )}
      {s.shape === "err" && <path d="M20 4V18M15.5 4h9M15.5 18h9" />}
      {s.shape === "axis" && <path d="M24 3V19M24 5h-5M24 11h-5M24 17h-5" />}
      {s.shape === "bar" && (
        <rect
          x="13"
          y="5"
          width="14"
          height="13"
          fill={stroke}
          strokeWidth={extra}
        />
      )}
      {(s.shape === "mark" || (s.shape === "line" && s.marker)) && (
        <g fill={stroke} strokeWidth={extra}>
          {s.marker && POLY[s.marker] ? (
            <polygon points={POLY[s.marker]} />
          ) : s.marker === "s" ? (
            <rect x="16.4" y="7.4" width="7.2" height="7.2" />
          ) : (
            <circle cx="20" cy="11" r="3.8" />
          )}
        </g>
      )}
    </g>
  );
  const [x, w] = SPAN[s.shape];
  return (
    <svg
      width={w}
      height="22"
      viewBox={`${x} 0 ${w} 22`}
      className="shrink-0 text-ink-3"
      aria-hidden
      data-answer-relation-sample={s.color ?? ""}
    >
      {halo && draw("currentColor", 1.5)}
      {draw(c, 0)}
    </svg>
  );
}

function wording(r: ChangePlanRelationRow) {
  const k = (s: string) => `answer.relations.${s}`;
  const props = listJoin(r.props.map((p) => cp(k(`props.${p}`))));
  const v = {
    name: r.name,
    with: r.with,
    props,
    side: cp(k(`side.${r.side ?? "right"}`)),
    from: r.panels?.[1],
    to: r.panels?.[0],
  };
  // 同名系列：以靠前的子图为准，画在左边
  const panel = (n?: number) => cp(k("panel"), { n });
  const names = {
    legend: [cp(k("legendSide")), cp(k("dataSide"))],
    errorbar: [cp(k("errorbarSide")), r.name],
    condition: [panel(r.panels?.[1]), panel(r.panels?.[0])],
    axis: [v.side, r.name],
  }[r.type];
  return {
    title: cp(k(`${r.type}.title`), v),
    fix: cp(k(`${r.type}.fix`), v),
    say: cp(k(`${r.type}.say`), v),
    names,
    ends: r.type === "condition" ? [r.b, r.a] : [r.a, r.b],
  };
}

export function AnswerRelations({
  data,
  onSay,
  point,
}: {
  data: ChangePlanAnswerRelations;
  onSay?: (text: string) => void;
  point: (gid: string) => object | undefined;
}) {
  // 改图后重算、原来那几处都修好了，又没有可说「已核对」的：不留空框线
  if (!data.rows.length && !data.ok.length) return null;
  return (
    <div
      className="divide-y divide-border border-y border-border"
      data-answer-relations
    >
      {data.rows.map((r) => {
        const w = wording(r);
        const body = (
          <>
            <TriangleAlert
              size={ICON_SIZE.sm}
              className="mt-[2px] shrink-0 text-warn"
            />
            <span className="flex min-w-0 flex-1 flex-col gap-1 pr-1">
              <span className="type-body text-ink">{w.title}</span>
              <span className="flex flex-wrap items-center gap-x-2">
                <Sample s={w.ends[0]} />
                <span className="type-meta">{w.names[0]}</span>
                <span className="type-body px-1 text-ink-2" aria-hidden>
                  ≠
                </span>
                <Sample s={w.ends[1]} />
                <span className="type-meta">{w.names[1]}</span>
              </span>
              {onSay && (
                <span className="type-meta text-ink">
                  {cp("answer.relations.seePlan", { fix: w.fix })}
                </span>
              )}
            </span>
          </>
        );
        const key = `${r.type}:${r.gid}`;
        const cls = "flex w-full items-start gap-2 py-2 text-left";
        return onSay ? (
          <button
            key={key}
            type="button"
            className={cn(listRowClass({ size: "md" }), cls, "mx-0 h-auto rounded-none px-0")}
            onClick={() => onSay(w.say)}
            data-answer-relation={r.type}
            {...point(r.gid)}
          >
            {body}
            <ChevronRight
              size={ICON_SIZE.xs}
              className="shrink-0 self-center text-ink-2"
            />
          </button>
        ) : (
          <div
            key={key}
            className={cls}
            data-answer-relation={r.type}
            {...point(r.gid)}
          >
            {body}
          </div>
        );
      })}
      {!!data.more && (
        <p className="type-meta py-1.5">
          {cp("answer.relations.more", { n: data.more })}
        </p>
      )}
      {data.ok.map((o) => (
        <div
          key={o.type}
          className="flex items-center gap-2 py-1.5"
          data-answer-relation-ok={o.type}
        >
          <CheckIcon size={ICON_SIZE.sm} className="shrink-0 text-ink-3" />
          <span className="type-body text-ink-2">
            {cp(`answer.relations.ok.${o.type}`)}
          </span>
        </div>
      ))}
    </div>
  );
}
