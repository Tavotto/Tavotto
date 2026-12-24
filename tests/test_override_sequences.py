"""引擎 override 的**操作序列**不变式（审计任务书 §4.2 后端那一半，2026-09-18）。

`test_invariants_engine.py` 的不变式 3 钉的是几条**手写**的含删除序列（别名 / 广播 ↔ 窄
那几组重叠），`test_equivalence_matrix.py` 钉的是**累加**的 patch 组。两者都是人挑出来的
形状；这里把它们推广成**带种子的随机序列**：在一张图宣称的可编辑字段里随机加 / 改 / 删，
每一步都是一份全量 override 列表（与前端发来的形状相同），每一步之后量：

    HOT(P_k)  ==  CLEAR + REPLAY(P_k)          （热态 vs 另一条常驻 worker 上的清空重放）

序列结束再起一条**全新** worker 只见最终那份 P_n，量：

    HOT(P_n)  ==  FRESH(P_n)                   （manifest 逐字相等 + 像素逐字节相等）

失败时**最小化**：按步骤做 delta-debugging（丢掉一段仍红就丢），报最短的复现序列；
`FIXED` 里钉的是最小化之后的固定回归——随机只负责发现，回归靠固定用例。

**已知分岔不用 xfail 接。** 每族登记一份**形状**（`FAMILIES`：manifest 差在哪些路径、像素
是否不同），已知用例 / 已知种子命中时把实测形状与登记的逐项比对：形状不符是普通红（新问题，
不许被旧 issue 认领）；不再分岔也是红（修好了，提醒挪进 `FIXED` / 摘掉种子）。第一版用
`xfail(strict=True)` 套整条用例：strict 只防「意外通过」，不防「失败原因不一样」——worker
异常、warnings 断言、别的字段漂移全会被算成「已知分岔」（v0.15.0 验收 V015-TEST-01）。

与前端 `documentStore.sequences.test.ts` 同一套路数（200 × 60 是纯内存；这里每一步要过
worker 子进程，所以 8 条 × 10 步 × 两张图，本机约 2 分钟）。判据复用不变式 3 那把最严的尺
（整份 manifest + 像素），采样器与不变式 1 / 2 共用一份（`tests/support/overridesample.py`）。

本进程不 import matplotlib：worker 经 `pool.one_shot()` 起在科学栈解释器里。
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
from dataclasses import dataclass

import pytest

from support.invariant_figures import ENTRY, LIBRARY, SCRIPT_NAME
from support.overridesample import _editable_targets, _patch_for, _sample_value
from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)


def _seed_slice(total: str | None = None, spec: str | None = None) -> tuple[int, ...]:
    """这个进程要跑的种子：`range(TAVOTTO_SEQ_SEEDS)` 按 `TAVOTTO_SEQ_SHARD=K/N` 取模切一片。

    * 不带 `TAVOTTO_SEQ_SHARD`：全部种子（PR / merge_group / 本地都是这一档）。
    * 带：第 K 片 = `seed % N == K-1` 的那些——N 片两两不交、并集就是全集，靠取模的定义
      成立，不靠谁记得写循环；lab nightly 把 32 条种子切成 4 片同机并行（每片各自起
      worker，`docs/ci/release-qualification.md`）。种子本身不变——第 5 条种子在哪一片
      都是同一条序列，红了报出来的复现命令不带片号也能复现。
    * 写错（`3/2`、`0/4`、`x`）或切出空片（种子比片还少）**当场抛**，pytest 收集报错
      rc 非零——不能静默跑全集（四片各跑一遍全量，慢四倍没人知道），也不能静默跑空集
      （一片绿着什么都没验）。
    """
    n_total = int(os.environ.get("TAVOTTO_SEQ_SEEDS", "8") if total is None else total)
    spec = os.environ.get("TAVOTTO_SEQ_SHARD", "") if spec is None else spec
    seeds = range(n_total)
    if not spec:
        return tuple(seeds)
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", spec)
    if not m:
        raise ValueError(f"TAVOTTO_SEQ_SHARD 要写成 K/N（例如 1/4），收到 {spec!r}")
    k, n = int(m.group(1)), int(m.group(2))
    if not 1 <= k <= n:
        raise ValueError(f"TAVOTTO_SEQ_SHARD={spec!r}：要 1 ≤ K ≤ N")
    picked = tuple(s for s in seeds if s % n == k - 1)
    if not picked:
        raise ValueError(f"TAVOTTO_SEQ_SHARD={spec!r} 在 TAVOTTO_SEQ_SEEDS={n_total} 下是空片")
    return picked


#: 随机序列的规模：种子固定，`TAVOTTO_SEQ_SEEDS` 可以临时放大（本地找 bug 用，CI 不动）；
#: `TAVOTTO_SEQ_SHARD=K/N` 把它切成一片（见 `_seed_slice`）。
SEEDS = _seed_slice()
STEPS = 10
STEMS = ("InvMix", "InvCont")


def _p(gid: str, prop: str, value) -> dict:
    return {"gid": gid, "prop": prop, "value": value}


_T0, _T1 = "axes_0.legend.texts_0", "axes_0.legend.texts_1"


@dataclass(frozen=True)
class Divergence:
    """一次实测到的热态 ≠ 重放：第几步、manifest 差在哪些路径（已排序）、像素是否不同。"""

    step: int
    manifest: tuple[str, ...]
    pixel: bool


@dataclass(frozen=True)
class Shape:
    """一族已知分岔的形状：manifest 差异**只**落在这些路径模式上（每条模式至少命中一次；
    空元组 = manifest 逐字相等），像素是否不同。模式里的 `*` 匹配 gid / prop 里的一段
    （不跨 `.` 与方括号），同一族在不同序列里落在不同的图例项上。"""

    manifest: tuple[str, ...]
    pixel: bool


#: 已知分岔各族的形状——命中已知用例 / 已知种子时按这张表比对。2026-09-19 首批三族都修好了、
#: 从这里摘掉（#412 曾是「只差那一条 `bbox_visible` 取值且像素不同」，#413「只差图例文字的
#: `bbox` 几何且像素相同」，#414「manifest 逐字相等只有像素不同」），复现挪进 `FIXED`。
#: 下一族登记时形状要**实测**（先把差异路径 dump 出来），不按 issue 标题猜。
#: 已知用例 / 已知种子命中时按这张表比对，形状不符就是新问题（普通红），不许被旧 issue 认领。
FAMILIES: dict[str, Shape] = {}

#: **已知分岔**：随机发现、最小化到两步之后钉在这里，每条挂一个 issue。用例断言它**今天仍按
#: 登记的形状在最后一步分岔**：不再分岔 = 修好了，红着提醒挪进 `FIXED`；形状变了 = 另一个
#: 问题。2026-09-18 首跑 8 × 10 × 2 抓到三族（#412 / #413 / #414），2026-09-19 全部修好，
#: 见 `FIXED`。
KNOWN: list[tuple[str, str, str, list[list[dict]]]] = []

#: 随机序列里落在上面三族上的 (stem, seed) → (issue, 首次分岔的步)。序列由种子决定，步数也
#: 就是定的；用例断言那一步按该族的形状分岔——早一步 / 晚一步 / 别的形状都是普通红。修好一族
#: 就会有 seed 因「不再分岔」变红，提醒摘掉。已知分岔之后的步与 HOT == FRESH **不量**（热态
#: 带着已知漂移，量到的分不清是新问题还是它的后果），如实记进 junit 的 `unmeasured` 属性。
KNOWN_SEEDS: dict[tuple[str, int], tuple[str, int]] = {}

#: **固定回归**：`KNOWN` 里修好之后挪过来的序列——随机负责发现、这里负责不再回来。
FIXED: list[tuple[str, str, list[list[dict]]]] = [
    (
        # #413：第 0 步是空列表——分岔来自逐步比对时那一次 preview_png 本身：预览在 380 px
        # 的 dpi 上画过一回，随后藏起来的图例不再 draw，manifest 读到的六个文字 bbox 是预览
        # dpi 的像素。修法在 manifest：draw 跳过的图例按文档 dpi 补排一次版再量。
        "413-preview-png-then-hide-legend",
        "InvMix",
        [[], [_p("axes_0.legend", "visible", False)]],
    ),
    (
        # #412：撤掉 / 关掉 `bbox_visible` 而其它 bbox_* 仍在——第一版现建的框可见，重放时样式
        # 的 setter 把框重新露出来。修法：现建的框不可见，显隐只归开关管。
        "412-bbox-visible-removed",
        "InvMix",
        [
            [_p(_T1, "bbox_visible", True), _p(_T1, "bbox_edgecolor", "#ff00ff")],
            [_p(_T1, "bbox_edgecolor", "#ff00ff")],
        ],
    ),
    (
        # #412：撤掉 / 关掉 `bbox_visible` 而其它 bbox_* 仍在——第一版现建的框可见，重放时样式
        # 的 setter 把框重新露出来。修法：现建的框不可见，显隐只归开关管。
        "412-bbox-visible-toggled-off",
        "InvCont",
        [
            [_p(_T1, "bbox_visible", True), _p(_T1, "bbox_linewidth", 2.0)],
            [_p(_T1, "bbox_visible", False), _p(_T1, "bbox_linewidth", 2.0)],
        ],
    ),
    (
        # #414：显式 `binding=custom` 冻结的样子只活在会话里，源随后变了重放对不上。修法：
        # 脱开 = 脚本原样 + 文档里的 handle_*，「定格此刻」由前端把五条样式写成 override。
        "414-custom-binding-then-source-changes",
        "InvCont",
        [
            [_p("axes_0.lines_1", "marker", "None"), _p(_T0, "binding", "custom")],
            [_p("axes_0.lines_1", "marker", "o"), _p(_T0, "binding", "custom")],
        ],
    ),
    (
        # #423：Patch 边色的原样是「没设」这个模式；按值写回透明黑把 3.10 及以前的 `_hatch_color`
        # 一起改掉，之后加花纹斜线透明。每一步 HOT == REPLAY 都过，只有末尾 HOT == FRESH 抓得到
        # （24 条种子才碰上）。修法：getter 回 `_PatchEdge`，setter 连花纹颜色一起还。
        "423-edgecolor-undo-then-hatch",
        "InvMix",
        [
            [_p("axes_0.patches_0", "edgecolor", "#ff00ff")],
            [_p("axes_0.patches_0", "hatch", "/")],
        ],
    ),
    (
        # lab 放宽种子 InvCont-s18：图例句柄颜色跟着柱子 facecolor 走。热态里句柄第一次被采样
        # 是在第二轮，那时第一轮的 facecolor 已经把它的读数改成 #123456，`value_original` 记成了
        # 联动后的值；重放从脚本原样起步，记的是 #1f77b4。修法：Figure 还是原样的那一轮整图读一份
        # 字段（`FigState.pristine_fields`），之后各轮第一次采样都从那里取。
        "seq18-bar-facecolor-then-legend-handle-color",
        "InvCont",
        [
            [_p("axes_0.barseries_1.bar_0", "facecolor", "#123456")],
            [
                _p("axes_0.barseries_1.bar_0", "facecolor", "#123456"),
                _p(_T1, "handle_color", "#ff0000"),
            ],
        ],
    ),
    (
        # lab 放宽种子 InvCont-s29：同一族，花纹颜色跟着 edgecolor 走。
        "seq29-bar-edgecolor-then-hatchcolor",
        "InvCont",
        [
            [_p("axes_0.barseries_1", "edgecolor", "#123456")],
            [
                _p("axes_0.barseries_1", "edgecolor", "#123456"),
                _p("axes_0.barseries_1", "hatchcolor", "#ff0000"),
            ],
        ],
    ),
    (
        # #1672（ADR 0163）：隐藏图例项后，它的 Text 已不在图例盒里，text_block 量出的是上一次布局的残影，
        # 热态留旧位置、清空重放是初始位置。修法：隐藏中的图例项不出 text_block。InvMix 随机种子 2。
        "1672-hide-legend-entry-text-block",
        "InvMix",
        [
            [_p("axes_0.patches_0", "fill", True), _p("axes_0.patches_0", "facecolor", "#123456")],
            [
                _p("axes_0.patches_0", "fill", True),
                _p("axes_0.patches_0", "facecolor", "#123456"),
                _p(_T1, "visible", False),
            ],
        ],
    ),
    (
        # 同一族，InvCont 随机种子 4：先给 texts_0 加底框、改柱子，再藏 texts_1。
        "1672-hide-legend-entry-text-block-cont",
        "InvCont",
        [
            [
                _p("axes_0.barseries_1.bar_0", "hatch", "/"),
                _p("axes_0.barseries_1.bar_0", "hatch_linewidth", 1.8),
                _p(_T0, "bbox_visible", True),
                _p(_T0, "bbox_facecolor", "#ff00ff"),
                _p(_T0, "bbox_rounded", True),
                _p("axes_0.barseries_1.bar_1", "facecolor", "#123456"),
            ],
            [
                _p("axes_0.barseries_1.bar_0", "hatch", "/"),
                _p("axes_0.barseries_1.bar_0", "hatch_linewidth", 1.8),
                _p(_T0, "bbox_visible", True),
                _p(_T0, "bbox_facecolor", "#ff00ff"),
                _p(_T0, "bbox_rounded", True),
                _p("axes_0.barseries_1.bar_1", "facecolor", "#123456"),
                _p(_T1, "visible", False),
            ],
        ],
    ),
    (
        # 脊线：先开右脊并设线宽，再隐藏整个 axes——热态 scatter 的 geometry.paths 与清空重放不同。
        # InvMix 随机种子 28（lab 放宽种子）。
        "seq28-spine-right-then-axes-hidden",
        "InvMix",
        [
            [_p("axes_0", "spine_right", True), _p("axes_0", "spine_right_linewidth", 2.78)],
            [
                _p("axes_0", "spine_right", True),
                _p("axes_0", "spine_right_linewidth", 2.78),
                _p("axes_0", "visible", False),
            ],
        ],
    ),
    (
        # 隐藏着的图例项改示意线：写进了脚本原样快照，清空之后再做一遍时 `marker_original` 报的是改过的
        # 圆点。InvCont 随机种子 24（2026-12-23 夜跑）。修法：隐藏的项写它自己那份副本。
        "seq24-edit-hidden-legend-handle",
        "InvCont",
        [
            [_p(_T0, "visible", False), _p(_T0, "handle_marker", "o")],
            [
                _p(_T0, "visible", False),
                _p(_T0, "handle_marker", "o"),
                _p(_T0, "handle_markersize", 8.0),
            ],
        ],
    ),
]


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    figs = tmp_path_factory.mktemp("sequence-figures")
    (figs / SCRIPT_NAME).write_text(LIBRARY, encoding="utf-8")
    return figs


def _worker(library):
    w = pool.one_shot(SCRIPT_NAME, str(library), ENTRY)
    w.ensure_built()
    return w


@pytest.fixture
def hot(library):
    """热路：整条序列**连续**走在它上面，中途不清——清了就不是热态了。

    **每条序列一条新 worker**（function scope）。共用一条时前一条序列留下的漂移会成为
    下一条的起点：第一版这么写，16 条里 7 条红，其中两条（InvCont seed 4 / 7）把序列单独
    重跑一遍却全绿——量到的是「上一条序列的残留」，不是这条序列自己。跨序列的残留是
    另一个问题（长会话累积漂移），要量它得专门设计，不该混进这里。
    """
    w = _worker(library)
    yield w
    pool.discard(w)


@pytest.fixture
def replay(library):
    """清空重放那条腿：每一步先清空再一次性应用同一份全量列表。同样每条序列一条新的。"""
    w = _worker(library)
    yield w
    pool.discard(w)


def _png(worker, stem, patches, tag) -> str:
    path = worker.preview_png(stem, list(patches), 380, tag)
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _apply(worker, stem, patches=()) -> dict:
    resp = worker.override(stem, list(patches))
    assert not (resp.get("warnings") or []), resp["warnings"]
    return resp["manifest"]


# ---------------------------------------------------------------------------
# 序列生成：在宣称的可编辑字段里随机加 / 改 / 删
# ---------------------------------------------------------------------------
def _candidates(base: dict) -> tuple[list[list[dict]], dict[tuple[str, str], dict]]:
    """每个候选 = 一组 patch（使能项 + 目标 prop），与不变式 1 / 2 发的是同一批；
    另回一张 (gid, prop) → 字段元数据的表，「改值」那步按字段类型重新采样时用。"""
    advertised = {el["gid"]: {f["prop"] for f in el["editable"]} for el in base["elements"]}
    fields = {(el["gid"], f["prop"]): f for el in base["elements"] for f in el["editable"]}
    out = []
    for gid, field in _editable_targets(base):
        _enablers, full = _patch_for(gid, field, advertised)
        if full:
            out.append(full)
    return out, fields


def _key(p: dict) -> tuple[str, str]:
    return (p["gid"], p["prop"])


def _sequence(
    rng: random.Random,
    candidates: list[list[dict]],
    fields: dict[tuple[str, str], dict],
    steps: int,
) -> list[list[dict]]:
    """一串全量 override 列表。三种动作按权重抽：加一组（含使能项）/ 删掉正在生效的一条 /
    改掉正在生效的一条的值——**按字段类型重新采样**（枚举换另一个合法选项、数值挪一档、
    颜色换一个、布尔取反），不是拿字符串瞎改：`'best' + 'y'` 那种值会被 setter 当场拒掉，
    量到的就成了「非法值被拒」而不是热态 / 重放。采不出不同值的（结构化类型）改成删。"""
    current: dict[tuple[str, str], dict] = {}
    out: list[list[dict]] = []
    for _ in range(steps):
        action = rng.choices(("add", "remove", "change"), weights=(5, 3, 2))[0]
        if action == "add" or not current:
            group = rng.choice(candidates)
            for p in group:
                current[_key(p)] = dict(p)
        elif action == "remove":
            current.pop(rng.choice(list(current)), None)
        else:
            k = rng.choice(list(current))
            p = current[k]
            nv = _sample_value({**fields[k], "value": p["value"]})
            if nv is None or nv == p["value"]:
                current.pop(k, None)
            else:
                p["value"] = nv
        out.append([dict(p) for p in current.values()])
    return out


# ---------------------------------------------------------------------------
# 判据与最小化
# ---------------------------------------------------------------------------
def _list_key(a: list, b: list) -> str | None:
    """两个列表都是带 `gid`（元素表）/ `prop`（editable 表）的字典时按那个键对齐，不按下标。"""
    xs = [*a, *b]
    if xs and all(isinstance(x, dict) for x in xs):
        for key in ("gid", "prop"):
            if all(key in x for x in xs):
                return key
    return None


def _diff_paths(a, b, path: str = "") -> set[str]:
    """两份 manifest 差在哪些路径：`elements[<gid>].editable[<prop>].value` 这种形状。
    标量列表（`bbox` 四个数、`size_mm`）当一个叶子——差异形状登记的是「哪个字段」，
    不是「第几个数」。"""
    if isinstance(a, dict) and isinstance(b, dict):
        out: set[str] = set()
        for k in a.keys() | b.keys():
            p = f"{path}.{k}" if path else str(k)
            out |= _diff_paths(a[k], b[k], p) if k in a and k in b else {p}
        return out
    if isinstance(a, list) and isinstance(b, list) and (key := _list_key(a, b)):
        da, db = {x[key]: x for x in a}, {x[key]: x for x in b}
        out = set()
        for k in da.keys() | db.keys():
            p = f"{path}[{k}]"
            out |= _diff_paths(da[k], db[k], p) if k in da and k in db else {p}
        return out
    return set() if a == b else {path}


def _path_matches(pattern: str, path: str) -> bool:
    """`Shape.manifest` 里的模式：字面匹配，`*` 匹配一段不含 `.` / 方括号的字符。
    不用 fnmatch——路径里的方括号会被它当成字符类。"""
    rx = re.escape(pattern).replace(r"\*", r"[^.\[\]]+")
    return re.fullmatch(rx, path) is not None


def _diverges_hot_vs_replay(
    hot, replay, stem, steps: list[list[dict]], tag: str
) -> Divergence | None:
    """热路连续走一遍：第 k 步之后热态 ≠ 清空重放（manifest **或**像素）就返回那一步的
    `Divergence`（步数 + 差异形状），否则 None。

    **不清热路**——热态的定义就是「带着前面每一步的历史」；清空重放在另一条 worker 上做。
    像素也逐步比：第一版只比 manifest，InvCont seed 0 十步走完 manifest 一路相等、最后像素
    却不同——几何尺量不到的漂移（颜色 / dash / 图例示意线）只有像素量得到，而且要在它
    出现的那一步抓住，不是走完再猜。manifest 已经不同时像素照样比：形状要两个维度都在
    （#412 与 #413 都差 manifest，分开它们的是像素同不同）。返回时两条会话都留在分岔那一步。
    """
    for k, step in enumerate(steps):
        hot_man = _apply(hot, stem, step)
        _apply(replay, stem, [])
        replay_man = _apply(replay, stem, step)
        paths = _diff_paths(hot_man, replay_man)
        pixel = _png(hot, stem, step, f"{tag}-hot-{k}") != _png(
            replay, stem, step, f"{tag}-replay-{k}"
        )
        if paths or pixel:
            return Divergence(k, tuple(sorted(paths)), pixel)
    return None


def _assert_known_shape(seen: Divergence, issue: str, step: int, tag: str) -> None:
    """实测的分岔必须与登记的 issue **逐项**对得上：步数、manifest 差异路径（只落在该族的
    模式里且每条模式都命中）、像素同不同。差一项就是另一个问题，不许挂在旧 issue 名下。"""
    shape = FAMILIES[issue]
    problems = []
    if seen.step != step:
        problems.append(f"分岔在第 {seen.step} 步，登记的是第 {step} 步")
    stray = [p for p in seen.manifest if not any(_path_matches(m, p) for m in shape.manifest)]
    if stray:
        problems.append(f"manifest 差异落在 {issue} 之外：{stray}")
    unhit = [m for m in shape.manifest if not any(_path_matches(m, p) for p in seen.manifest)]
    if unhit:
        problems.append(f"{issue} 该差的路径这次没差：{unhit}")
    if seen.pixel != shape.pixel:
        problems.append(
            f"像素{'不同' if seen.pixel else '相同'}，{issue} 登记的是{'不同' if shape.pixel else '相同'}"
        )
    assert not problems, (
        f"{tag}：分岔与登记的 {issue} 形状不符——这不是同一个问题，别让旧 issue 接住它\n  "
        + "\n  ".join(problems)
    )


def _minimize(library, stem, steps: list[list[dict]], tag: str) -> list[list[dict]]:
    """delta-debugging：能丢掉一段仍然分岔就丢，直到丢任何一段都不再分岔。

    每次试跑都起**两条新 worker**——不能靠 `override([])` 把热会话清回原样再试：被量的
    正是「清不干净」这类漂移，拿它当复位手段等于用被测物校准尺子。
    """

    def diverges(trial: list[list[dict]]) -> bool:
        h, r = _worker(library), _worker(library)
        try:
            return _diverges_hot_vs_replay(h, r, stem, trial, f"{tag}-min") is not None
        finally:
            pool.discard(h)
            pool.discard(r)

    cur = list(steps)
    chunk = max(1, len(cur) // 2)
    while chunk >= 1 and len(cur) > 1:
        shrunk = False
        i = 0
        while i < len(cur):
            trial = cur[:i] + cur[i + chunk :]
            if trial and diverges(trial):
                cur = trial
                shrunk = True
            else:
                i += chunk
        if not shrunk:
            chunk //= 2
    return cur


def _describe(steps: list[list[dict]]) -> str:
    return "\n".join(
        f"  step {k}: {json.dumps(s, ensure_ascii=False)}" for k, s in enumerate(steps)
    )


def _check_final_against_fresh(hot, library, stem, final: list[dict], tag: str) -> None:
    """热路此刻停在 `final`（序列的最后一步，带着全部历史）；起一条只见过 `final` 的全新 worker 比。"""
    hot_man = _apply(hot, stem, final)  # 同一份列表再发一次：全量语义下是 no-op，只为取 manifest
    hot_png = _png(hot, stem, final, f"seq-hot-{tag}")
    fresh = _worker(library)
    try:
        fresh_man = _apply(fresh, stem, final)
        fresh_png = _png(fresh, stem, final, f"seq-fresh-{tag}")
    finally:
        pool.discard(fresh)
    _apply(hot, stem, [])
    assert hot_man == fresh_man, (
        f"{tag}：序列走完之后，热态与全新 worker 的 manifest 不一致——"
        f"用户「写回时的样子」与「重开后的样子」会不同\n{_describe([final])}"
    )
    assert hot_png == fresh_png, f"{tag}：manifest 一样但**画出来**不一样\n{_describe([final])}"


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------
def test_seed_slice_semantics():
    """`TAVOTTO_SEQ_SHARD` 的合同：N 片两两不交且并集 == 全集；不带就是全集；写错或空片当场抛。"""
    total = "32"
    assert _seed_slice(total, "") == tuple(range(32))
    slices = [_seed_slice(total, f"{k}/4") for k in (1, 2, 3, 4)]
    assert sorted(s for sl in slices for s in sl) == list(range(32)), "四片的并集不是全集"
    assert sum(len(sl) for sl in slices) == 32, "四片有重叠"
    assert slices[0] == tuple(range(0, 32, 4)), "第 1 片不是 seed % 4 == 0 的那些"
    assert _seed_slice(total, "1/1") == tuple(range(32))
    for bad in ("3/2", "0/4", "x", "1/0", "/4"):
        with pytest.raises(ValueError):
            _seed_slice(total, bad)
    with pytest.raises(ValueError, match="空片"):
        _seed_slice("2", "3/4")


def test_shape_matcher_semantics():
    """形状比对的两把尺子自己先钉住（纯函数，不起 worker）：
    `*` 只匹配一段——`texts_*` 认 `texts_1`，`axes_0.*` 不认 `axes_0.legend.texts_1`；
    差异路径按 gid / prop 对齐而不按下标，标量列表（bbox）是一个叶子，单侧缺的元素报整条。
    夹具按真实 manifest 的形状造：editable 条目只有 prop / value，没有 gid。"""

    def _f(prop, value):
        return {"prop": prop, "type": "number", "value": value}

    assert _path_matches(
        "elements[axes_0.legend.texts_*].bbox", "elements[axes_0.legend.texts_1].bbox"
    )
    assert not _path_matches("elements[axes_0.*].bbox", "elements[axes_0.legend.texts_1].bbox")
    assert not _path_matches(
        "elements[axes_0.legend.texts_*].bbox",
        "elements[axes_0.legend.texts_1].editable[bbox_visible].value",
    )
    a = {
        "elements": [
            {"gid": "g", "bbox": [0, 0, 1, 1], "editable": [_f("a", 1), _f("b", 2)]},
            {"gid": "g2", "bbox": [0, 0, 1, 1], "editable": []},
        ]
    }
    b = {
        "elements": [
            {"gid": "g", "bbox": [0, 0, 1, 2], "editable": [_f("b", 3), _f("a", 1)]},
        ]
    }
    assert _diff_paths(a, b) == {
        "elements[g].bbox",
        "elements[g].editable[b].value",
        "elements[g2]",
    }
    assert _diff_paths(a, a) == set()


@pytest.mark.parametrize("stem", STEMS)
def test_the_candidate_pool_is_wide(hot, stem):
    """前提：随机序列真的有东西可抽——候选组不少于 20，且跨越不止一种角色。"""
    base = _apply(hot, stem)
    cands, _fields = _candidates(base)
    roles = {
        next(el["role"] for el in base["elements"] if el["gid"] == g[-1]["gid"]) for g in cands
    }
    assert len(cands) >= 20, f"{stem} 只有 {len(cands)} 组候选——序列量在太窄的集合上"
    assert len(roles) >= 3, f"{stem} 的候选只覆盖 {roles}"


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("stem", STEMS)
def test_random_sequences_keep_hot_equal_to_replay(
    hot, replay, library, stem, seed, record_testsuite_property
):
    """随机加 / 改 / 删之后每一步 HOT == CLEAR+REPLAY；序列结束 HOT == FRESH（manifest + 像素）。

    分岔时先最小化再报：报出来的是最短的复现序列，直接可以抄进 `KNOWN`（开 issue）或 `FIXED`。
    `KNOWN_SEEDS` 里的种子：断言它**仍在登记的那一步按登记的形状**分岔，之后不再往下量。
    """
    known = KNOWN_SEEDS.get((stem, seed))
    base = _apply(hot, stem)
    cands, fields = _candidates(base)
    steps = _sequence(random.Random(f"{stem}:{seed}"), cands, fields, STEPS)
    tag = f"{stem}-s{seed}"
    seen = _diverges_hot_vs_replay(hot, replay, stem, steps, tag)
    if known:
        issue, step = known
        assert seen is not None, (
            f"{tag}：登记为 {issue} 的分岔不见了——修好了就把 ({stem!r}, {seed}) 从 KNOWN_SEEDS 摘掉"
        )
        _assert_known_shape(seen, issue, step, tag)
        # 已知种子的最小复现钉在 KNOWN 里（那才是该修的样本），这里不再最小化（每次试跑起
        # 一条新 worker，13–54 s）。分岔之后的步与 HOT == FRESH 没量，写进 junit 别装量过
        # （testsuite 级属性：testcase 级的 record_property 在 xunit2 下要吵一条 warning）。
        later = f"steps {seen.step + 1}..{len(steps) - 1} + " if seen.step < len(steps) - 1 else ""
        record_testsuite_property("unmeasured", f"{tag}: {later}final-vs-fresh ({issue})")
        return
    if seen is not None:
        minimal = _minimize(library, stem, steps[: seen.step + 1], tag)
        pytest.fail(
            f"{tag}：第 {seen.step} 步之后热态 ≠ 清空重放（manifest 差 {list(seen.manifest)}，"
            f"像素{'不同' if seen.pixel else '相同'}）。最小化后的复现序列"
            f"（{len(minimal)} 步，抄进 FIXED）：\n{_describe(minimal)}"
        )
    _check_final_against_fresh(hot, library, stem, steps[-1], tag)


@pytest.mark.parametrize("case_id,issue,stem,steps", KNOWN, ids=[c[0] for c in KNOWN])
def test_known_divergences_still_diverge(hot, replay, case_id, issue, stem, steps):
    """最小化后的复现（每条挂一个 issue）：今天必须**在最后一步按登记的形状**分岔——最小化
    的定义就是丢掉任何一步都不再分岔，所以分岔只能在末步。修好那天它不再分岔 → 红 → 挪进
    FIXED；形状变了 → 红 → 那是另一个问题，另开 issue。"""
    seen = _diverges_hot_vs_replay(hot, replay, stem, steps, case_id)
    assert seen is not None, (
        f"{case_id}（{issue}）不再分岔——修好了就把它挪进 FIXED\n{_describe(steps)}"
    )
    _assert_known_shape(seen, issue, len(steps) - 1, case_id)


@pytest.mark.parametrize("case_id,stem,steps", FIXED, ids=[c[0] for c in FIXED])
def test_fixed_regressions(hot, replay, library, case_id, stem, steps):
    seen = _diverges_hot_vs_replay(hot, replay, stem, steps, case_id)
    assert seen is None, (
        f"{case_id}：第 {seen.step} 步之后热态 ≠ 清空重放（manifest 差 {list(seen.manifest)}，"
        f"像素{'不同' if seen.pixel else '相同'}）\n{_describe(steps)}"
    )
    _check_final_against_fresh(hot, library, stem, steps[-1], case_id)


# ---------------------------------------------------------------------------
# #874：花纹色在 rc_context 里建的图——alpha / fill 往返必须回到脚本原样
# ---------------------------------------------------------------------------
# 3.11 起 `set_alpha` / `set_fill` 把「未设」模式的花纹色按**此刻**的 rcParams 重解析：脚本在
# `rc_context` 里设过 `hatch.color`，创建时的 red / `'edge'` / 半透明 RGBA 被环境值盖掉，撤销回不
# 去（≤3.10 是 `set_fill(True)` 回不去 `_hatch_color`）。热态编辑那一刻与重放一致，分叉只在撤销
# 之后——所以判据三件：每一步 HOT == REPLAY（manifest + 像素），撤空后像素 == 全新 worker 只见 `[]`，
# 且 == 编辑前的脚本原样。随机序列的图不含 rc_context，撞不到它，所以固定序列另列。
from support import rc_hatch_figure as rc  # noqa: E402


@pytest.fixture(scope="module")
def rc_library(tmp_path_factory):
    figs = tmp_path_factory.mktemp("rc-hatch-figures")
    (figs / rc.SCRIPT_NAME).write_text(rc.LIBRARY, encoding="utf-8")
    return figs


def _rc_worker(figs):
    w = pool.one_shot(rc.SCRIPT_NAME, str(figs), rc.ENTRY)
    w.ensure_built()
    return w


def _rc_steps(gid: str, props: tuple[str, ...]) -> list[list[dict]]:
    a = lambda v: _p(gid, "alpha", v)  # noqa: E731
    f = lambda v: _p(gid, "fill", v)  # noqa: E731
    steps = [[a(0.4)], [a(0.7)], []] if "alpha" in props else []
    if "fill" in props:
        steps += [[f(False)], [f(False), a(0.5)], [a(0.5)], [f(False)], []]
    return steps


@pytest.mark.parametrize("name", list(rc.TARGETS))
def test_rc_context_hatch_alpha_and_fill_round_trips_restore_the_script_look(rc_library, name):
    gid, props = rc.TARGETS[name]
    steps = _rc_steps(gid, props)
    hot, replay, fresh = _rc_worker(rc_library), _rc_worker(rc_library), _rc_worker(rc_library)
    try:
        base_png = _png(hot, rc.STEM, [], f"rc-{name}-base")
        seen = _diverges_hot_vs_replay(hot, replay, rc.STEM, steps, f"rc-{name}")
        assert seen is None, (
            f"{name}：第 {seen.step} 步热态 ≠ 重放（manifest {seen.manifest} 像素 {seen.pixel}）"
        )
        # 序列最后一步是 []：热态已撤空
        hot_png = _png(hot, rc.STEM, [], f"rc-{name}-hot-end")
        fresh_png = _png(fresh, rc.STEM, [], f"rc-{name}-fresh")
        assert hot_png == fresh_png, f"{name}：撤空后热态 ≠ 只见 [] 的全新 worker"
        assert hot_png == base_png, f"{name}：撤空后没有回到脚本原样（花纹色被环境值重解析）"
    finally:
        for w in (hot, replay, fresh):
            pool.discard(w)


# ---------------------------------------------------------------------------
# #956：同一缺陷的另三个消费方——文本背景框 / 图例框 / 线集合的 alpha 往返
# ---------------------------------------------------------------------------
# 与上面同一把尺，夹具是 `rc_hatch_text_legend_figure`（一张图里五类各在不同的 `hatch.color` 下创建）。
from support import rc_hatch_text_legend_figure as rctl  # noqa: E402


@pytest.fixture(scope="module")
def rctl_library(tmp_path_factory):
    figs = tmp_path_factory.mktemp("rc-hatch-tl-figures")
    (figs / rctl.SCRIPT_NAME).write_text(rctl.LIBRARY, encoding="utf-8")
    return figs


@pytest.mark.parametrize("name", list(rctl.TARGETS))
def test_rc_context_hatch_text_legend_alpha_round_trip_restores_the_script_look(rctl_library, name):
    gid, prop = rctl.TARGETS[name]
    steps = [[_p(gid, prop, 0.4)], [_p(gid, prop, 0.7)], []]
    hot, replay, fresh = (
        pool.one_shot(rctl.SCRIPT_NAME, str(rctl_library), rctl.ENTRY) for _ in range(3)
    )
    for w in (hot, replay, fresh):
        w.ensure_built()
    try:
        base_png = _png(hot, rctl.STEM, [], f"rctl-{name}-base")
        seen = _diverges_hot_vs_replay(hot, replay, rctl.STEM, steps, f"rctl-{name}")
        assert seen is None, (
            f"{name}：第 {seen.step} 步热态 ≠ 重放（manifest {seen.manifest} 像素 {seen.pixel}）"
        )
        hot_png = _png(hot, rctl.STEM, [], f"rctl-{name}-hot-end")
        fresh_png = _png(fresh, rctl.STEM, [], f"rctl-{name}-fresh")
        assert hot_png == fresh_png, f"{name}：撤空后热态 ≠ 只见 [] 的全新 worker"
        assert hot_png == base_png, f"{name}：撤空后没有回到脚本原样（花纹色被环境值重解析）"
    finally:
        for w in (hot, replay, fresh):
            pool.discard(w)
