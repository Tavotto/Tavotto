"""按出版规范修图：规范问题 → 最小修改计划 → 对真实渲染的裁决（桌面「问题」面板的修复）。

一句话：**哪里违规由预检说，改成多少由这里算，改完对不对由真实渲染说。**

桌面端原来的修复是前端逐条算、盲写 override（`web/src/lib/issueFix.ts`）：
每条规则只算「对我这条最省事的那个数」，于是 7 pt 的刻度被提到 8.5 pt、比
8.25 pt 的轴标题还大（层级倒过来）；刻度字变大把轴标题挤得更出界也没人管；
字体一条都不修。这里把**面板内部**的修复收成一条事务（ADR 0051 的桌面入口）：

* **哪些元素违规**：只认 `preflight.run()` 报出来的 gid——与问题面板同一个
  求值器（两侧靠 golden vectors 对齐），这里不写第二份判据。
* **改成多少**：`plan()`。字号按角色层级抬升（标题 ≥ 轴标题 ≥ 刻度 / 图例 /
  其余文字），抬了下层就把上层补齐到同一档，绝不让层级倒过来；字体族改成规范的
  拉丁字体；线宽吸到最近档位；刻度朝向、图例边框、封闭坐标轴、字重按规范写。
  所有数值按**页面上读者量到的 pt** 算，再按面板缩放换回脚本坐标系。
* **改完对不对**：`verdict()`。拿修改后真实渲染的 manifest 对着 B0：
  `normalize.compare()` 管受保护属性、结构、字体真的落成了那张脸、几何新增 /
  加重；这里再加一条——**计划要修的每一条都真的不见了**。少一条就不提交。

纯标准库、不 import matplotlib：Flask 父进程在 import 链上（进程边界）。
渲染由调用方（`app.py` 的 `/api/engine/specfix`）拿现有 worker 做。
"""

from __future__ import annotations

import math

from . import normalize, preflight

#: 这里修得了的规则（都是**面板内部**的；画布标注与页面宽度在前端，那边没有渲染）。
FIXABLE_RULES = (
    "font-below-absolute-floor",
    "font-too-small",
    "font-too-large",
    "legend-font-size",
    "font-family-substituted",
    "line-width-off-preset",
    "tick-direction",
    "legend-frame",
    "spines-not-enclosed",
    "text-weight-policy",
    "element-outside-figure",
)

#: 不在 `plan()` 里算、由外边距重排（ADR 0051 的 `adapt_margins`，有预算、有真实渲染
#: 裁决）来修的规则。挪的是子图的位置，不是那条文字——文字本身一个属性都不动
LAYOUT_RULES = ("element-outside-figure",)

#: 「全部处理」不碰的等级：建议档是口味（轴标题加不加粗），只在用户逐条点它时才改。
BATCH_SKIP_SEVERITIES = ("suggestion",)

FONT_RULES = (
    "font-below-absolute-floor",
    "font-too-small",
    "font-too-large",
    "legend-font-size",
)

#: 字号层级：数大的角色字号不许比数小的角色小。没登记的角色（刻度、图例、
#: 图内文字、色条……）都在最底层。只用于「抬了下层要不要顺带补上层」。
ROLE_RANK = {"title": 3, "axis_label": 2}

#: 改一个 prop 时**按引擎语义会跟着变**的别的 prop（真实渲染里实测到的连带）。
#: 不登记的话裁决会把它们判成「受保护属性被改了」而挡掉一次正确的修复：
#: `spine_linewidth` 是四条边的总开关，四边各自的线宽跟着变；曲线的 `linewidth`
#: 变了，跟随源的图例示意线（ADR 0034 的 `follow_source`）跟着变。
COUPLED_PROPS = {
    "spine_linewidth": tuple(f"spine_{s}_linewidth" for s in ("top", "right", "bottom", "left")),
    "linewidth": ("handle_linewidth",),
}

#: 字号的人用档格：每 pt 几档（2 = 0.5 pt 一档）。严格同源对：`web/src/lib/issueFix.ts` 的
#: `FONT_GRID_STEPS_PER_PT`（看护 `tests/test_specfix.py::test_font_grid_is_one_number_on_both_sides`）；
#: 写成整数是为了让看护按结构读 TS 侧，不用正则猜小数
FONT_GRID_STEPS_PER_PT = 2
GRID = 1 / FONT_GRID_STEPS_PER_PT

#: 修复**引入**的规范问题到这个等级就挡事务（见 `verdict`）
STRICT_SEVERITIES = ("error", "warn")

EXIT_DONE = "done"
EXIT_NOTHING_TO_DO = "nothing_to_do"
EXIT_NOT_RESOLVED = "not_resolved"


def _field(el: dict, prop: str):
    return normalize._field(el, prop)


def _has(el: dict, prop: str) -> bool:
    return normalize._has_field(el, prop)


def _num(v) -> float | None:
    return normalize._num(v)


def _up(v: float) -> float:
    return math.ceil(v / GRID - 1e-9) * GRID


def _down(v: float) -> float:
    return math.floor(v / GRID + 1e-9) * GRID


def _rank(role: str) -> int:
    return ROLE_RANK.get(role, 1)


def profile_issues(manifest: dict, profile: dict, scale: float) -> list[dict]:
    """这张图的规范问题，**逐 gid 展开**。

    预检按规则聚合（一条规则一个条目、gid 累积）；事务要按 `(规则, gid)` 配对前后
    两份清单——聚合形态下只修了其中一个 gid，剩下那几个会以「新 gid 组合」的身份
    出现，被当成新增问题挡掉事务。`element-outside-figure` 不进来：它在
    `normalize.geometry_issues()` 里逐元素、带毫米数地算过一遍，这里再算是同一件事
    说两遍（而且展开后每个 gid 都带着最糟那一个的毫米数，量不准）。
    """
    spec = preflight.spec_from_manifest(manifest, scale=scale)
    out: list[dict] = []
    # 干涉（V-011）不进来：事务的几何清单 `normalize.geometry_issues()` 已经逐对算过一遍
    for issue in preflight.run(spec, profile, with_interference=False):
        if issue.get("id") == "element-outside-figure":
            continue
        gids = issue.get("gids") or []
        if not gids:
            out.append(issue)
            continue
        for gid in gids:
            out.append({**issue, "gids": [gid]})
    return out


def all_issues(manifest: dict, profile: dict, scale: float) -> list[dict]:
    """选修复对象用的完整清单：规范问题（逐 gid）+ 逐元素的裁切（带毫米数与边）。"""
    return profile_issues(manifest, profile, scale) + normalize.per_element_clipping(manifest)


def select(issues: list[dict], only: list[dict] | None) -> list[tuple[str, str]]:
    """要修哪些 `(规则, gid)`。`only` 为空 = 「全部处理」：可修规则里去掉建议档。"""
    fixable = [i for i in issues if i.get("id") in FIXABLE_RULES and i.get("gids")]
    # `only` 缺席（None）= 全部处理；给了列表就只修列表里的——**空列表 = 一条都不修**，
    # 不能因为它是假值就落回全部处理（Codex #549）
    if only is not None:
        want = {(str(o.get("rule")), str(o.get("gid") or "")) for o in only}
        rules_any_gid = {r for r, g in want if not g}
        return [
            (i["id"], i["gids"][0])
            for i in fixable
            if (i["id"], i["gids"][0]) in want or i["id"] in rules_any_gid
        ]
    return [
        (i["id"], i["gids"][0]) for i in fixable if i.get("severity") not in BATCH_SKIP_SEVERITIES
    ]


# ----------------------------- 计划 -----------------------------------------
def plan(manifest: dict, profile: dict, *, scale: float, targets: list[tuple[str, str]]) -> dict:
    """`(规则, gid)` → patch 列表。

    返回 `{patches, changes, skipped}`：
    * `patches`：要追加进全量列表的 `{gid, prop, value}`（脚本坐标系）；
    * `changes`：给界面与留档的逐条说明 `{rule, gid, prop, before, after}`，
      `after` / `before` 是**页面上的**值（字号、线宽乘过缩放）；为保层级顺带
      抬的那几条 `rule` 是 `"keep-hierarchy"`；
    * `skipped`：算不出安全目标值的 `(规则, gid)` 与理由（不假装修了）。
    """
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError(f"scale 必须为正: {scale!r}")
    by_gid = {str(el.get("gid", "")): el for el in manifest.get("elements") or []}
    patches: dict[tuple[str, str], object] = {}
    changes: list[dict] = []
    skipped: list[dict] = []

    def put(rule: str, gid: str, prop: str, value, before, after) -> None:
        patches[(gid, prop)] = value
        changes.append({"rule": rule, "gid": gid, "prop": prop, "before": before, "after": after})

    font_targets: dict[str, list[str]] = {}
    for rule, gid in targets:
        el = by_gid.get(gid)
        if el is None:
            skipped.append({"rule": rule, "gid": gid, "reason": "element_missing"})
            continue
        if rule in FONT_RULES:
            font_targets.setdefault(gid, []).append(rule)
            continue
        if rule in LAYOUT_RULES:
            continue  # 由调用方的外边距重排修（见 LAYOUT_RULES）
        step = _plan_one(rule, el, profile, scale)
        if step is None:
            skipped.append({"rule": rule, "gid": gid, "reason": "no_safe_value"})
            continue
        for prop, value, before, after in step:
            put(rule, gid, prop, value, before, after)

    if font_targets:
        for item in _plan_fonts(manifest, profile, scale, font_targets):
            if "reason" in item:
                skipped.append(item)
            else:
                put(
                    item["rule"],
                    item["gid"],
                    item["prop"],
                    item["value"],
                    item["before"],
                    item["after"],
                )

    return {
        "patches": [{"gid": g, "prop": p, "value": v} for (g, p), v in patches.items()],
        "changes": changes,
        "skipped": skipped,
    }


def _plan_one(rule: str, el: dict, profile: dict, scale: float) -> list[tuple] | None:
    """非字号的那几条：一条规则 → 这个元素上的 `(prop, 脚本值, 页面前值, 页面后值)`。"""
    axis = profile.get("axis_policy") or {}
    if rule == "font-family-substituted":
        want = (profile.get("font_family") or {}).get("latin")
        if not isinstance(want, str) or not want or not _has(el, "fontfamily"):
            return None
        return [("fontfamily", want, _field(el, "fontfamily"), want)]
    if rule == "tick-direction":
        want = axis.get("tick_direction")
        if want not in ("in", "out", "inout") or not _has(el, "direction"):
            return None
        return [("direction", want, _field(el, "direction"), want)]
    if rule == "legend-frame":
        if not _has(el, "frameon"):
            return None
        return [("frameon", False, _field(el, "frameon"), False)]
    if rule == "spines-not-enclosed":
        sides = [s for s in ("top", "right", "bottom", "left") if _field(el, f"spine_{s}") is False]
        if not sides:
            return None
        return [(f"spine_{s}", True, False, True) for s in sides]
    if rule == "text-weight-policy":
        want = (profile.get("text_weight_policy") or {}).get(str(el.get("role", "")))
        if want not in ("bold", "normal") or not _has(el, "weight"):
            return None
        return [("weight", want, _field(el, "weight"), want)]
    if rule == "line-width-off-preset":
        return _plan_line_width(el, profile, scale)
    return None


def _plan_line_width(el: dict, profile: dict, scale: float) -> list[tuple] | None:
    """吸到最近的档位；等距时取更细的一档（保守：不无声加粗数据线）。

    哪个 prop 由角色决定，与 `preflight._check_panel_axes` 报的三种形状一一对应。
    """
    role = str(el.get("role", ""))
    if role == "axes":
        prop = "spine_linewidth"
        presets = (profile.get("axis_policy") or {}).get("frame_linewidth_pt") or []
    elif role == "legend_text":
        prop = "handle_linewidth"
        presets = profile.get("line_widths_pt") or []
    else:
        prop = "linewidth"
        presets = profile.get("line_widths_pt") or []
    presets = [float(p) for p in presets if _num(p) is not None and float(p) > 0]
    cur = _num(_field(el, prop))
    if not presets or cur is None or cur <= 0:
        return None
    eff = cur * scale
    best = min(presets, key=lambda p: (abs(p - eff), p))
    value = round(best / scale, 3)
    if value <= 0:
        return None
    return [(prop, value, round(eff, 3), best)]


def _font_entries(manifest: dict, profile: dict, scale: float) -> list[dict]:
    """manifest 里一切可见的带字号的 `(gid, prop, role, 当前脚本值)`。

    图例本体的 `fontsize` 是设置器，预检判的是图例里**画出来的条目文字**
    （`preflight.legend_entry_sizes`）：改的也要是同一个量——取离图例区间最远的那条条目
    当「当前值」，整组改（`fontsize` 覆盖会写到全部条目）。没有画出来的条目就不登记。
    「离区间最远」按**页面上的字号**（脚本值 × `scale`）比，与预检和 `_plan_fonts` 同一把尺：按脚本值比的话，
    缩放 0.5 时 17 / 10 pt 的两条（页面上 8.5 / 5 pt）会挑中 17、判它已合规而不修，5 pt 那条一直留着（Codex #1366 P2）。
    """
    legend = profile.get("legend_policy") or {}
    llo, lhi = _num(legend.get("min_font_size_pt")), _num(legend.get("max_font_size_pt"))
    legend_sizes = preflight.legend_entry_sizes(manifest)
    out = []
    for el in manifest.get("elements") or []:
        if _field(el, "visible") is False:
            continue
        role = str(el.get("role", ""))
        gid = str(el.get("gid", ""))
        # 预检只量画出来的文字元素的 `fontsize`；图例的 `title_fontsize`、色条的
        # `tick_fontsize` 是容器设置器，不是被判的量，这里也不改
        if role == "legend":
            sizes = legend_sizes.get(gid, [])
            if not sizes or not _has(el, "fontsize"):
                continue
            if llo is not None and lhi is not None:
                v = max(sizes, key=lambda x: max(llo - x * scale, x * scale - lhi))
            else:
                v = sizes[0]
        else:
            v = _num(_field(el, "fontsize")) if _has(el, "fontsize") else None
        if v is not None and v > 0:
            out.append({"gid": gid, "prop": "fontsize", "role": role, "size": v})
    return out


def _font_bounds(entry: dict, profile: dict) -> tuple[float, float | None]:
    """这个字号**能通过**的页面 pt 区间 `[lo, hi]`（`hi` 为 None = 无上限）。

    两条下限都含等号（`eff < floor` 才算违规，ADR 0029 修订 2026-10-26），所以
    下界就是两条下限里较高的那条往上取到 0.5 档；图例（`legend` 角色的
    `fontsize`）另外夹进图例区间（两端闭）。
    """
    fb = preflight.profiles_mod.FALLBACK_MIN_FONT_SIZE_PT
    strict = _num(profile.get("min_effective_font_size_pt"))
    floor = _num(profile.get("absolute_min_font_size_pt"))
    strict = fb if strict is None else strict
    floor = fb if floor is None else floor
    lo = _up(max(strict, floor))
    hi = _num(profile.get("max_font_size_pt"))
    if entry["role"] == "legend" and entry["prop"] == "fontsize":
        legend = profile.get("legend_policy") or {}
        llo, lhi = _num(legend.get("min_font_size_pt")), _num(legend.get("max_font_size_pt"))
        if llo is not None:
            lo = max(lo, llo)
        if lhi is not None:
            hi = lhi if hi is None else min(hi, lhi)
    return lo, hi


def font_bounds(role: str, profile: dict) -> tuple[float, float | None]:
    """按与规范修正相同的规则给出页面字号区间。"""
    return _font_bounds({"role": role, "prop": "fontsize"}, profile)


def axis_font_bounds(profile: dict) -> tuple[float, float | None]:
    """页面上的刻度、轴标题共用正文上下限。图例的独立限制不用于坐标轴。"""
    return font_bounds("ticks", profile)


def _plan_fonts(
    manifest: dict, profile: dict, scale: float, targets: dict[str, list[str]]
) -> list[dict]:
    """字号：被点名的夹进能通过的区间，再按层级把上层补齐。

    「最小字号」只补齐低于阈值的——不把所有文字压成一个数（那会抹平层级，
    ADR 0051 同一条纪律）。补齐之后，若某个下层角色（刻度 / 图例）被抬得比上层
    （轴标题 / 标题）还大，上层跟着抬到同一档：用户要的是「字号合规」，不是
    「刻度比轴标题还醒目」。上层被自己的上限挡住时就停在上限，不越界。
    """
    entries = _font_entries(manifest, profile, scale)
    eff = {(e["gid"], e["prop"]): e["size"] * scale for e in entries}
    new: dict[tuple[str, str], tuple[float, str]] = {}
    out: list[dict] = []
    for e in entries:
        rules = targets.get(e["gid"])
        if not rules:
            continue
        key = (e["gid"], e["prop"])
        lo, hi = _font_bounds(e, profile)
        if hi is not None and lo > hi:
            out.extend({"rule": r, "gid": e["gid"], "reason": "constraint_conflict"} for r in rules)
            continue
        cur = eff[key]
        if cur < lo - 1e-9:
            target = lo
        elif hi is not None and cur > hi + 1e-9:
            target = _down(hi)
            if target < lo:
                target = lo
        else:
            continue  # 这个 prop 本来就在区间里（同一元素上的另一个字号 prop 违规）
        new[key] = (target, rules[0])

    # 层级：只因**这一轮抬高**而倒过来的才管；图里原本就有的倒挂不是我们造成的。
    # 自下而上一层一层补：轴标题补齐之后，标题再对着「刻度 + 轴标题」补。
    rank_of = {(e["gid"], e["prop"]): _rank(e["role"]) for e in entries}
    for level in sorted({r for r in rank_of.values() if r > 1}):
        lifted = [t for k, (t, _) in new.items() if rank_of[k] < level and t > eff[k] + 1e-9]
        if not lifted:
            continue
        need = max(lifted)
        for e in entries:
            key = (e["gid"], e["prop"])
            if rank_of[key] != level:
                continue
            cur = new[key][0] if key in new else eff[key]
            _, hi = _font_bounds(e, profile)
            target = need if hi is None else min(need, hi)
            if target > cur + 1e-9:
                new[key] = (target, new[key][1] if key in new else "keep-hierarchy")

    # 反方向同理（Codex #549 第四轮）：上层被**降**下来之后，比它还大的下层跟着降到同一档，
    # 否则「标题 20 → 12、轴标题 14 不动」修出来就是倒挂。自上而下一层一层压；下层受自己
    # 的下限约束，压不到就停在下限（那时它本来就不会比上限更小）
    top = max(rank_of.values(), default=1)
    for level in sorted({r for r in rank_of.values() if r < top}, reverse=True):
        lowered = [t for k, (t, _) in new.items() if rank_of[k] > level and t < eff[k] - 1e-9]
        if not lowered:
            continue
        cap = min(lowered)
        for e in entries:
            key = (e["gid"], e["prop"])
            if rank_of[key] != level:
                continue
            cur = new[key][0] if key in new else eff[key]
            lo, _ = _font_bounds(e, profile)
            target = max(cap, lo)
            if target < cur - 1e-9:
                new[key] = (target, new[key][1] if key in new else "keep-hierarchy")

    by_key = {(e["gid"], e["prop"]): e for e in entries}
    for key, (target, rule) in new.items():
        e = by_key[key]
        # 取整方向跟着目标走：往上抬就往上取，否则两位小数的舍入会把结果推回违规那侧
        raw = target / scale * 100
        value = (math.ceil(raw - 1e-9) if target >= eff[key] else math.floor(raw + 1e-9)) / 100
        if value <= 0:
            out.append({"rule": rule, "gid": e["gid"], "reason": "no_safe_value"})
            continue
        out.append(
            {
                "rule": rule,
                "gid": e["gid"],
                "prop": e["prop"],
                "value": value,
                "before": round(eff[key], 2),
                "after": round(target, 2),
            }
        )
    return out


# ----------------------------- 裁决 -----------------------------------------
def build_contract(
    manifest: dict,
    profile: dict,
    *,
    scale: float,
    base_patches: list[dict],
    planned: list[dict],
) -> dict:
    """B0 + 修改约定。允许集合 = 计划里出现过的 **prop**（在全图范围内）。

    为什么按 prop 而不是按 `(gid, prop)`：刻度组 / 图例的字号与字体会落到它们的
    子元素上（`axes_0.xticks` 的字号改了，`axes_0.xticklabels_3` 的字号跟着变），
    只放行点名的 gid 会把这种合法的连带变化判成越权。与 `normalize` 对 `min_font_pt`
    放行全图字号 prop 是同一个取舍；非预期的连带变化由「规范问题新增 / 加重」那条
    尺子兜着（改错的字号会以新问题的身份出现）。
    """
    fam = next((p["value"] for p in planned if p["prop"] == "fontfamily"), None)
    targets = {"font_family": fam} if isinstance(fam, str) and fam else {}
    contract = normalize.build_contract(
        manifest,
        targets,
        profile=profile,
        base_patches=base_patches,
        profile_issues=profile_issues(manifest, profile, scale),
        meta={"source": "desktop-specfix", "scale": scale},
    )
    props = {p["prop"] for p in planned}
    for prop in list(props):
        props.update(COUPLED_PROPS.get(prop, ()))
    contract["allowed"] = [
        [gid, prop]
        for gid, snap in contract["baseline"]["snapshot"].items()
        for prop in snap["props"]
        if prop in props
    ]
    return contract


def verdict(
    contract: dict,
    manifest: dict,
    profile: dict,
    *,
    scale: float,
    targets: list[tuple[str, str]],
    patches: list[dict],
) -> dict:
    """修改后的真实渲染对着 B0：`normalize.compare()` 的全部判据 + 点名的问题真的不见了。"""
    after = profile_issues(manifest, profile, scale)
    v = normalize.compare(
        contract, manifest, profile_issues=after, profile=profile, patches=patches
    )
    _scope_font_verification(v, contract, manifest, patches)
    # 比 normalize 更严的一条：修复**引入**的规范问题，warn 级也挡。
    # 规范化事务里用户点名的目标可能与规范天然冲突，所以那边只挡 error；而这里
    # 的每一个改动都是我们替用户挑的，「修一条、冒一条」就是用户说的「越修越乱」
    seen = {(b.get("id"), tuple(b.get("gids") or [])) for b in v["blocking"]}
    for bucket in ("new", "worsened"):
        for issue in v["profile_issues"][bucket]:
            key = (issue.get("id"), tuple(issue.get("gids") or []))
            if issue.get("id") in preflight.NON_BLOCKING_RULES:
                continue
            if issue.get("severity") in STRICT_SEVERITIES and key not in seen:
                v["blocking"].append({**issue, "bucket": bucket, "repair": ""})
                seen.add(key)
    if v["ok"] and v["blocking"]:
        v["ok"] = False
        v["exit"] = normalize.EXIT_CONSTRAINT_CONFLICT
    after = after + normalize.per_element_clipping(manifest)
    still = {(i["id"], i["gids"][0]) for i in after if i.get("gids")}
    unresolved = [{"rule": r, "gid": g} for r, g in targets if (r, g) in still]
    v["unresolved"] = unresolved
    if v["ok"] and unresolved:
        v["ok"] = False
        v["exit"] = EXIT_NOT_RESOLVED
    return v


def _scope_font_verification(v: dict, contract: dict, manifest: dict, patches: list[dict]) -> None:
    """「字体真的落成了那张脸」只对**这次改了字体的元素**成立（Codex #549 P1）。

    允许集合按 prop 放行全图（刻度组 / 图例的字体会落到子元素上，见 `build_contract`），
    `normalize.compare()` 于是把每个带 fontfamily 的元素都按目标字体核验——图里本来就是
    另一种**合规**字体、这次一个属性都没动的元素，也会被报成「没落成」，事务退掉字体那
    几条并告诉用户「字体没装」，而点名的那个其实已经换好了。

    核验范围 = 这次相对 B0 新写 / 改写了 fontfamily 的 gid ∪ fontfamily 取值相对 B0 变了的
    gid（连带落到子元素上的那些）。范围外的不算；因此清空后若只剩字体这一条理由，按其余判据重新定档。
    """
    # 「这次写的」= 相对 B0 的列表新增 / 改了值的那几条（Codex #549 第二轮）：`patches` 是
    # 合并后的全量列表，B0 里用户原本就有的 fontfamily override（例如另一种合规字体）原样
    # 带着，它不是这次事务的改动，不该拿去和目标字体比脸
    base = {
        str(p["gid"]): p.get("value")
        for p in contract["baseline"]["patches"]
        if p.get("prop") == "fontfamily"
    }
    written = {
        str(p["gid"])
        for p in patches
        if p.get("prop") == "fontfamily"
        and (str(p["gid"]) not in base or base[str(p["gid"])] != p.get("value"))
    }
    snap0 = contract["baseline"]["snapshot"]
    changed = set()
    for gid, s1 in normalize.protected_snapshot(manifest).items():
        s0 = snap0.get(gid)
        if s0 is not None and s0["props"].get("fontfamily") != s1["props"].get("fontfamily"):
            changed.add(gid)
    scope = written | changed
    kept = [f for f in v["font_unresolved"] if f.get("gid") in scope]
    if len(kept) == len(v["font_unresolved"]):
        return
    v["font_unresolved"] = kept
    if kept or v["exit"] != normalize.EXIT_FONT_UNAVAILABLE:
        return
    # compare() 的退出码顺序：受保护 / 结构 → 字体 → 目标 → 预算 → 阻断。前两档在字体之前，
    # 能走到字体这一档说明它们都过了；specfix 不点名尺寸 / 字号目标，剩下预算与阻断
    if v["budget"]["over"]:
        v["exit"] = normalize.EXIT_BUDGET_EXCEEDED
    elif v["blocking"]:
        v["exit"] = normalize.EXIT_CONSTRAINT_CONFLICT
    else:
        v["exit"] = normalize.EXIT_DONE
    v["ok"] = v["exit"] == normalize.EXIT_DONE


def progressed(new: dict, old: dict) -> bool:
    """一轮外边距重排收不收：阻断项严格更少（`normalize.better_candidate`），或者
    阻断项不增、干净（不越权、不超预算、结构没变），而点名没修好的**严格更少**。

    第二条是给「修复前就已经出界」的那种情况：它不是新增 / 加重，进不了阻断清单，
    只能按「点名的问题少了几条」来量。
    """
    if normalize.better_candidate(new, old):
        return True
    if new["protected_changes"] or new["budget"]["over"]:
        return False
    st = new["structure"]
    if st["missing"] or st["extra"] or st["role_changed"] or st["legend_entries_changed"]:
        return False
    return len(new["blocking"]) <= len(old["blocking"]) and len(new["unresolved"]) < len(
        old["unresolved"]
    )


def transaction(render, base: list, scale: float, profile: dict, only) -> dict:
    """按规范修图的事务本体：`render(patches) -> 响应` 由调用方给（ADR 0080 / 0180）。

    桌面端点 `/api/engine/specfix` 与 MCP 的 `tavotto_fix_to_journal` 共用这一份；
    拆成回调也让测试能注入直连 worker 的渲染。
    """
    b0_resp = render(base)
    if b0_resp.get("warnings"):
        # 基准自己就没能完整重放（热 worker 里上一份 override 恢复不回来，Codex #549 第三轮 P1）：
        # 候选是对着一份被污染的 B0 验的。基准不干净就不开始，文档一个字不改
        return {
            "ok": False,
            "exit": normalize.EXIT_UNSUPPORTED,
            "warnings": list(b0_resp["warnings"]),
            "patches": list(base),
            "changes": [],
            "skipped": [],
            "adjustments": [],
            "unresolved": [],
            "blocking": [],
        }
    b0 = b0_resp["manifest"]
    issues = all_issues(b0, profile, scale)
    targets = select(issues, only)
    layout = [t for t in targets if t[0] in LAYOUT_RULES]
    # 点了名、这里却不会去修的（规则不在可修清单里，或 B0 上根本没这条）：逐条说出口。
    # 不报的话前端会把它当成「修好了」——那是最坏的一种回答
    missed = [
        {"rule": str(o.get("rule")), "gid": str(o.get("gid") or ""), "reason": "not_found"}
        for o in (only or [])
        if not any(
            r == o.get("rule") and (g == o.get("gid") or not o.get("gid")) for r, g in targets
        )
    ]
    out: dict = {
        "ok": False,
        "patches": list(base),
        "changes": [],
        "skipped": list(missed),
        "adjustments": [],
        "unresolved": [],
        "blocking": [],
    }
    if not targets:
        out.update({"ok": not missed, "exit": EXIT_NOTHING_TO_DO})
        return out

    font_off: list[tuple[str, str]] = []
    for _attempt in range(2):
        live = [t for t in targets if t not in font_off]
        fix_plan = plan(b0, profile, scale=scale, targets=live)
        skipped = (
            missed
            + fix_plan["skipped"]
            + [{"rule": r, "gid": g, "reason": "font_unavailable"} for r, g in font_off]
        )
        if not fix_plan["patches"] and not layout:
            render(base)
            out.update({"exit": EXIT_NOTHING_TO_DO, "skipped": skipped})
            out["ok"] = not skipped
            return out
        contract = build_contract(
            b0, profile, scale=scale, base_patches=base, planned=fix_plan["patches"]
        )
        # 真正要修的是计划落了 patch 的那些；算不出目标值的已经进了 skipped
        planned_targets = [
            t
            for t in live
            if not any(s["rule"] == t[0] and s["gid"] == t[1] for s in fix_plan["skipped"])
        ]
        candidate = normalize.merge_patches(base, fix_plan["patches"])
        resp = render(candidate)
        if resp.get("warnings"):
            # 有一条 override 没写进去 = 修复没有真的落地。不带着 warning 往下验
            render(base)
            out.update(
                {
                    "exit": normalize.EXIT_UNSUPPORTED,
                    "warnings": list(resp["warnings"]),
                    "skipped": skipped,
                }
            )
            return out

        def judge(manifest: dict, patches: list) -> dict:
            return verdict(
                contract, manifest, profile, scale=scale, targets=planned_targets, patches=patches
            )

        manifest = resp["manifest"]
        v = judge(manifest, candidate)
        if v["exit"] == normalize.EXIT_FONT_UNAVAILABLE and not font_off:
            # 规范要的字体这台机器上没有：字体那几条单独退出，其余再来一遍
            font_off = [t for t in targets if t[0] == "font-family-substituted"]
            continue
        break

    def margin_needs(v: dict, manifest: dict) -> list[dict]:
        """这一版还需要外边距重排来解决的：新增 / 加重的裁切与压图，加上点名要修、
        还探在图幅外的那几条（修复前就已经出界的，不在阻断清单里）。"""
        need = [b for b in v["repairable"] if b["repair"] == "margins"]
        left = {(u["rule"], u["gid"]) for u in v["unresolved"]}
        need += [
            c for c in normalize.per_element_clipping(manifest) if (c["id"], c["gids"][0]) in left
        ]
        return need

    adjustments: list[dict] = []
    rounds = 0
    while (
        not v["ok"]
        and v["exit"] in (normalize.EXIT_CONSTRAINT_CONFLICT, EXIT_NOT_RESOLVED)
        and rounds < normalize.MAX_REPAIR_ROUNDS
    ):
        need = margin_needs(v, manifest)
        if not need:
            break
        rounds += 1
        dirs = normalize.repair_directions(need)
        cand = normalize.adapt_margins(contract, manifest, directions=dirs or None)
        if "conflict" in cand or not cand["patches"]:
            break
        trial = normalize.merge_patches(candidate, cand["patches"])
        if normalize.authorize(contract, trial):
            break  # 局部修复越出了约定：不收（按 normalize 的纪律这不该发生）
        resp2 = render(trial)
        if resp2.get("warnings"):
            # 这一轮有 override 没写进去（重放不完整）：与首轮候选同一条纪律，不收。
            # 退回到上一版已验过、没有 warning 的候选，而不是带着它往下验
            render(candidate)
            break
        m2 = resp2["manifest"]
        v2 = judge(m2, trial)
        if not progressed(v2, v):
            render(candidate)
            break
        candidate, manifest, v = trial, m2, v2
        adjustments.extend(cand["changed"])

    # 装不下的出界（外边距重排已经到预算 / 冲突）：如实记成「放不下」，**不连累同一批
    # 里别的修复**——前提是除了它们之外裁决全过（没有变差、没有越权）
    stuck = [u for u in v["unresolved"] if u["rule"] in LAYOUT_RULES]
    if stuck and v["exit"] == EXIT_NOT_RESOLVED and len(stuck) == len(v["unresolved"]):
        skipped = skipped + [{**u, "reason": "no_fit"} for u in stuck]
        v["unresolved"] = []
        v["ok"] = True
        v["exit"] = normalize.EXIT_DONE
        if candidate == list(base):
            # 什么都没改成：这一轮只有放不下的出界
            render(base)
            out.update({"exit": EXIT_NOTHING_TO_DO, "skipped": skipped})
            return out

    out.update(
        {
            "exit": v["exit"],
            "changes": fix_plan["changes"],
            "skipped": skipped,
            "adjustments": adjustments,
            "unresolved": v["unresolved"],
            "blocking": [
                {"id": b.get("id"), "gids": b.get("gids") or [], "bucket": b.get("bucket")}
                for b in v["blocking"]
            ],
            "protected_changes": v["protected_changes"],
            "font_unresolved": v["font_unresolved"],
        }
    )
    if not v["ok"]:
        render(base)
        return out
    out.update({"ok": True, "patches": candidate})
    return out
