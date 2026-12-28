"""TAF 数据出图 v2 的「出备选」流水（ADR 0178）：数据文件夹 → 确定性备选配方 → 每个备选真渲染一张缩略图 → 候选会话。纯标准库，
Flask 父进程 import；**不调模型**（模型工具集是下一个 PR，复用这条流水）。

流水（`propose`）：选表 / 列角色（`ai_data_recipe.default_candidates`，有歧义就返回一道选择题）→ 对选中的那张表读一次带行数据的摘要 →
每个备选 `render_recipe_script` 出脚本 + 公共模块 → 写进**候选目录**（`CANDIDATE_ROOT/<session>/`，在 `data_dir()/cache/` 下）→ 用 safe worker
真渲染 PNG 缩略图与 manifest → 候选脚本算出的数据指纹与 `expected_fingerprints` 对拍，对不上的备选剔除并记原因。

**候选怎么读到数据（与 `ai_convert.run_validation` 的先例对照）**：先例是「影子脚本」——候选字节留在候选目录、worker 以项目里的显示路径
为 `__file__`、cwd 仍是原脚本所在目录、写入根绊线只开候选目录。这里**不能**照搬影子脚本：模板脚本 `import tavotto_plot_xxxxxxxx`（同目录的公共
模块），而影子脚本的显示目录（`<数据文件夹>/tavotto_figures/`）此刻在用户的磁盘上并不存在，公共模块没有地方可被 import。所以本流水取先例的
另外两半——**候选目录是一个独立的小项目**（脚本、公共模块、被选中那一张数据文件的**字节副本**，都在 `CANDIDATE_ROOT/<session>/` 里，布局与将来
落盘后相同：`tavotto_figures/<stem>.py` 读 `../<数据相对路径>`），safe worker 以这个小项目为 `figures_dir` 跑，**写入根绊线只开候选目录**
（`write_roots`）——脚本往任何别处写（含用户文件夹）在写发生的那一刻失败。用户文件夹里**一个字节都不写、不建目录、不改 mtime**；数据文件
只被读（`profile_folder` / `inspect_data_source`）与复制进候选目录，用户的文件不被改写、移动。解释器：先用项目渲染本来会用的那个（`pool.peek_worker_python` 纯读、`pool.pinned_interpreter` 钉在候选目录上，safe 档），这样选中的小图与落盘后的图同一环境、同一字体；它起不来 / 缺 matplotlib / 画不出就**静默**回退到默认链条再画一次（不报错、不装依赖，结果里 `interpreter_fallback` 留诊断标记），两条都不行才算这个备选失败。落盘后的核对是对**原件**渲染的（见 `ai_data_task`），不沿用候选的结论。

**候选目录的生命周期**：会话在内存里登记（`_SESSIONS`），目录在 `CANDIDATE_ROOT/<session>/`；存活 `SESSION_TTL_S`（最后一次读 / 提交后重新计时），
同时至多 `MAX_SESSIONS` 个（超了先删最老的）；提交后**不**删（用户可以接着出同一批里的另一个备选），放弃（`discard`）立刻删；同一会话里数据文件只有**一份**副本（所有备选共用，≤ 5 MiB，`data_too_large` 上限），整个会话目录随会话删，磁盘上界 ≈ `MAX_SESSIONS` × （5 MiB + 每张缩略图 ≤ 4 MiB × 4）、常态每会话只有「数据文件 + 几十 KB 的小图」；每次出备选 / 提交前 `sweep()` 把过期会话与上一个进程留下的
孤儿目录（`mtime` 超过 TTL）一并删。删除一律不用 `ignore_errors=True`：删不掉记日志并留给下一次 sweep，不假装删了。

**合画**（`propose(tables=[…])`，`ai_data_merge.py`）：几份列名相同的数据在内存里拼成一张逻辑表再走同一条流水；候选目录里放的是**每一份**的字节副本（布局 = 相对落点目录的路径，落点 = 这几份的最近公共父文件夹），
总大小受 `ai_data_merge.MAX_TOTAL_BYTES` 约束（不是 5 MiB），其余（`MAX_SESSIONS`、TTL、写入根绊线、用户文件夹零写入）不变。

会话只在内存里：进程重启 = 会话过期（`propose_session_expired`），前端据此重新出备选。会话属于项目：别的项目拿同一个 id 也是过期。
"""

from __future__ import annotations

import datetime
import errno
import hashlib
import json
import logging
import ntpath
import os
import posixpath
import re
import secrets
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from . import (
    ai_data_figure as adf,
    ai_data_layout as layout_mod,
    ai_data_look as look_mod,
    ai_data_merge as merge_mod,
    ai_data_progress as progress,
    ai_data_purpose as purpose_mod,
    ai_data_recipe as recipe_mod,
    ai_data_roles as roles_mod,
    ai_data_signif as signif_mod,
    ai_data_template as tpl,
    ai_figure_edit,
    config,
    datafigattach as attach_mod,
    datafigfeedback as feedback_mod,
    datafigsettle as settle_mod,
    datalink,
    figcapture,
    figureverify,
    onlinecontent,
    pool,
    probe,
)

LOG = logging.getLogger(__name__)

#: 稳定码（HTTP 错误，前端 `errors:backend.<码>` 有中英文文案，`tests/test_error_codes.py` 读这张表）
ERROR_CODES = (
    "propose_session_expired",  # 会话不在了（过期 / 进程重启 / 属于别的项目 / 已提交或放弃）
    "propose_candidate_unknown",  # 会话里没有这个备选
    "propose_data_changed",  # 数据文件自出备选后变了（sha256 不同）：前端重新出备选
    "propose_input_invalid",  # 请求体的字段类型不对 / 超长
    "propose_cells_invalid",  # 数值列里夹着的文字格的处理规则不合格（`params.reason` 是拒绝码，`params.key` 点名哪一项）
    "propose_cells_need_rule",  # 用户只用文字说明了怎么处理（`describe`）：要先由助手整理成规则，不猜
    "propose_cancelled",  # 前端取消了这个读表类请求（概览 / 出备选；`/api/ai/data-progress/<rid>/cancel`）：什么都没留下
    "propose_thumbnail_failed",  # 懒渲染（`render="lazy"`）：这一张缩略图画不出来（`params.reason` 是 `DROP_REASONS` 里的码）
    "tables_percent_scale_mismatch",  # 合画：同名列混有普通数与已确认的百分数
    "tables_columns_differ",  # 合画（`tables`）：这几份的列名集合或顺序不一样，拼不成一张表（`params.index` = 第一个与第一份不同的下标）
    "tables_limit_exceeded",  # 合画：份数超过上限（`params.max`）
    "tables_labels_collide",  # 合画：两个文件的标签在分组时会被并成一组（内部保险，正常不会出现；绝不静默并组）
)
#: 一个备选没能出现在结果里的原因（`dropped[].reason_code` / `nothing.reasons`；文案在前端 `dataFigure.reason.<码>`）
DROP_REASONS = (
    "candidate_template_unsupported",  # 模板不认这个配方（内部不一致，不是用户的错）
    "candidate_render_failed",  # 脚本在 safe worker 里跑不出图
    "candidate_timeout",  # 渲染超时
    "candidate_thumbnail_failed",  # 图出来了但缩略图没取到
    "candidate_fingerprint_mismatch",  # 画出来的数据与 CSV / XLSX 对不上（剔除，不展示）
    "candidate_write_blocked",  # 候选脚本想写候选目录以外的地方（被绊线拦下）
)
CANDIDATE_ROOT = config.data_dir() / "cache" / "ai_data_candidates"
SESSION_TTL_S = 30 * 60
MAX_SESSIONS = 6
#: 候选目录里**大表字节副本**的总量上限：每个会话放一份选中那张表的副本（≤ `adf.MAX_BYTES`），最多 6 个会话会占满磁盘；
#: 新会话放不下就先丢最老的（用户已经往前走了的）。小表（≤ `adf.SMALL_BYTES`）不计入。
LARGE_STAGE_BUDGET = 1024 * 1024 * 1024
#: 缩略图宽度（像素）与单张字节上限
#: 候选图的渲染宽度（像素）：主图在 2 倍屏上约 700 CSS 像素宽，640 放大了会糊（2026-11-24 改成一张主图 + 小图切换）
THUMB_WIDTH_PX = 1440
MAX_THUMB_BYTES = 4 * 1024 * 1024
#: 同时渲染几个备选（每个一条 worker；池自己还有上限）。懒渲染下是「全进程同时在画的缩略图」上限（`_RENDER_SLOTS`）
MAX_PARALLEL = 2
#: `propose(render=...)` 认的取值：`None` / `"eager"` = 一次画完再返回（旧行为）；`"lazy"` = 先返回文字，缩略图在取图时画
RENDER_MODES = ("eager", "lazy")
#: 懒模式下替用户做的默认决定最多迭代几轮（每轮消掉一个问题；问题种类有限，防御性上界）
MAX_AUTO_ROUNDS = 8
#: 幂等表：同一 `(项目, client_request_id)` 在 TTL 内回同一份响应
MAX_REQUESTS = 64
#: 有行没画出来时的稳定码（备选卡 `unplotted.code` 与提交结果；文案 `ai:dataFigureV2.reason.rows_not_plotted`）
UNPLOTTED_CODE = "rows_not_plotted"
#: 没画的行的原因之一：分组列（水平很多、只画了几个）里没被选中的水平的行（`FigureRecipe.keep_levels`）
GROUP_NOT_SELECTED = "group_not_selected"
#: 分段读数时就没进图的数字行（旁表、结果汇总）
OUTSIDE_SECTIONS = "outside_sections"
#: 表里重复写的表头行（与表头逐格相同）：不是数据
HEADER_REPEATED = "header_repeated"

_ID = re.compile(r"[0-9a-f]{12}")
_SESSION_ID = re.compile(r"[0-9a-f]{24}")
_HINT_MAX = 400
#: `x_measure`（G-018，读懂数据派生）：模型判「规则选作横轴的那一列是测量值、不是有序自变量」时给出的**列名**；不是用户动过的下拉（不进 `picks` 的 x / y / group）
#: `answers.purpose`：用户点选的看图目的（`ai_data_purpose.PURPOSES` 之一，闭集外的值当没给）。只重排规则已给出的备选、不新增；**不算**接管列角色
#: （不进 `_user_took_over`，与 `error` 同理），进幂等键（`_answers_digest` 带整个 `ans`）
_ANSWER_KEYS = (
    "table",
    "sheet",
    "y",
    "group",
    "x",
    "design",
    "unit",
    "x_measure",
    "error",
    "purpose",
    "group_keep",
    "few_points",
    "color",
    "axes",
    "x_scale",
    "y_scale",
    "replicates",
    "wide",
    "look",
    "sem",
)
#: `answers.sem`（`ai_data_recipe.SEM_ANSWERS`，别的值当没给）：`SEM depth` 与 `depth` 并列时 SEM 是测量值还是标准误。**不算**接管列角色，进幂等键
#: `answers.look`（照着论文图来画，ADR 0178 修订 2026-12-25 六）：`/api/ai/data-figure/look` 读出来的画法原样带回（`ai_data_look.parse` 再校验一遍，不合格当没给）。
#: 只换画法与配色、不定列角色：**不算**接管列角色（不进 `_user_took_over`），进幂等键
#: `answers.axes`（只认 `user`，别的值当没给）：用户在右栏**亲手**选了横轴 / 纵轴。模型的建议（`merge_suggested`、前端自动套用的 `autoPicks`）永远不带这个键。
#: 有它时，`ai_data_recipe.field_pick` 不把「空间坐标对一个量」自动改写成平面分布图——按用户选的画（散点）；没有它才改写。
#: 不算接管列角色（不进 `_user_took_over`），进幂等键。请求里用户的选择与前端带上的建议同在一个 `answers` 里，所以必须由前端显式标这个键，后端分不出
#: `answers.color`（平面分布图用颜色表示的数值列，ADR 0178 修订 2026-12-11）：一个列名；与 `x` / `y` 一起点名 = 场图的三个角色（`ai_data_recipe.field_pick`）。
#: 算接管列角色（进 `_user_took_over`），进幂等键；不合格（不是数值列、与坐标同列、铺不成平面）当没给。
#: `answers.few_points`：用户在「只有 N 个数据点」那句话旁点了「仍然绘图」（闭集，只认 `draw`，别的值当没给）。**不算**接管列角色（不进 `_user_took_over`），进幂等键；
#: 经 `confirmed_from` 进 `picks`，`ai_data_recipe.default_candidates` 据此不再因为「整表少于 `MIN_POINTS` 行」拒绝——其余判据（拟合线 / 箱线 / 趋势的最少点数等）一概不变
FEW_POINTS_ANSWERS = ("draw",)
#: `answers.x_scale`：横轴按倍数取值、默认画成对数刻度时，用户点了「改用线性刻度」（闭集，只认 `linear`，别的值当没给；点回对数 = 去掉这个键）。
#: **不算**接管列角色（不进 `_user_took_over`），进幂等键；判据在 `ai_data_recipe._geometric_x`，它不成立的表带了也没有作用
X_SCALE_ANSWERS = ("linear",)
#: `answers.y_scale`：纵轴刻度（闭集 `log` / `linear`，别的值当没给）。`log` 来自模型 `finish(plot.y_scale)` 的建议（`merge_suggested`），`linear` 是用户在依据行上点了「改用线性刻度」；
#: 只对趋势类生效、且画出来的纵轴值全部 > 0 才真画对数（`ai_data_recipe._ys_positive`，否则线性并报 `roles.y_scale_note`）。**不算**接管列角色，进幂等键
Y_SCALE_ANSWERS = ("log", "linear")
#: `answers.replicates`：几列被认成重复测量（`roles.replicates`）时用户点了「分别绘制各列」（闭集，只认 `off`，别的值当没给；点回来 = 去掉这个键）。
#: **不算**接管列角色（不进 `_user_took_over`），进幂等键
REPLICATES_ANSWERS = ("off",)
#: `answers.wide`：右栏「数据排布」用户点选的「每列是一组」（`groups`）/「每两列是一组 x / y」（`xy_pairs`）（闭集 `ai_data_recipe.WIDE_ANSWERS`，别的值当没给；
#: 点回「自动识别」= 去掉这个键）。算接管列角色（进 `_user_took_over`：用户定了排布就不再起「读懂数据」），进幂等键；形状不成立时当没点
#: `answers.error`：用户点选的「误差线 / 误差带画的是什么」→ 配方里的汇总方式。**只有用户点了才有**（模型的建议不写这个键）；
#: 没点 = 模板的默认（均值 ± 标准差），响应里 `error.confirmed` 为 False
ERROR_SUMMARY = {"sd": "mean_sd", "sem": "mean_sem", "ci95": "mean_ci95"}
_ANSWER_MAX = 400


class ProposeError(ValueError):
    """流水的结构化失败；`code` 在 `ERROR_CODES` 里（构造时校验）。"""

    def __init__(self, code: str, detail: str = "", params: dict | None = None):
        if code not in ERROR_CODES:
            raise ValueError(f"未登记的 ProposeError 码：{code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.params = dict(params or {})


# =========================================================================== 路径纯函数（不碰磁盘，POSIX 上可测 Windows 口径）
_DRIVE = re.compile(r"^[A-Za-z]:")


def normalize_rel(raw: str | None) -> str:
    """请求里的「项目相对路径」→ 规范 POSIX 相对路径（空串 = 项目根）。

    反斜杠当分隔符（Windows 前端 / 用户手输）；去掉空段与 `.`；绝对路径、盘符（`C:`、`c:\\`）、UNC、含 `..` 的一律拒绝
    （`ValueError("path_outside")`，调用方转成 `data_path_outside_project`）。这里只做**字符串**层的挡板，碰文件系统前仍经
    `projectenv.contained_path`。"""
    text = "" if raw is None else str(raw)
    if "\x00" in text:
        raise ValueError("path_outside")
    t = text.replace("\\", "/")
    if t.startswith("/") or _DRIVE.match(t):
        raise ValueError("path_outside")
    parts = [p for p in t.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError("path_outside")
    return "/".join(parts)


def script_data_rel(table_rel: str) -> str:
    """数据文件（相对数据文件夹的 POSIX 路径）→ 脚本里的数据路径：`../<相对路径>`（脚本在 `<数据文件夹>/tavotto_figures/`）。
    数据在子目录时是 `../sub/a.csv`；永远 POSIX 分隔符（脚本里 `Path(__file__).parent / '../…'` 在 Windows 上同样成立）。"""
    rel = normalize_rel(table_rel)
    if not rel:
        raise ValueError("path_outside")
    return "../" + rel


def path_key(p: str, *, windows: bool | None = None) -> str:
    """比较路径用的规范键。Windows（盘符大小写、反斜杠、大小写不敏感）：`ntpath.normcase` 后统一成 `/`；其它：`posixpath.normpath`。
    `windows=None` 取当前平台。纯函数：用例在 POSIX 上传 `windows=True` 钉 Windows 口径。"""
    win = (os.name == "nt") if windows is None else windows
    if win:
        return ntpath.normcase(ntpath.normpath(p)).replace("\\", "/")
    return posixpath.normpath(p)


# =========================================================================== 会话
@dataclass(frozen=True)
class PreparedSource:
    """「让 AI 整理数据」整理好的表（ADR 0215 接线第 2 期）作为出备选的输入：由 app 层按会话取出（`ai_data_prepare_figure.resolve`），
    本模块不认识会话表。`table_path` 是候选目录里的 `out.csv`（只读；调用方不得写）；`roles` 是模型建议的画法（列名）；
    `facts` 是给响应用的来源证明事实（字节数 / sha256 / 行数，不含文件名与列名）。"""

    session: str
    cand_sid: str
    table_path: Path
    roles: dict
    folder_rel: str
    source_rel: str
    facts: dict
    #: 已采用之后再出备选：表是**已经落在项目里**的那一张（项目相对路径与采用时的 sha256；`table_path` 指向它）；还没采用 = None
    adopted_table: str | None = None
    adopted_sha256: str | None = None
    #: 已采用的表：app 层核验时读到的那份字节；出备选只用它（不再按路径读，核验之后被换成链接也读不到别的东西）
    table_bytes: bytes | None = None
    #: 整理会话已用的轮数（`ai_data_prepare_session.SESSIONS.rounds`；只给「最近一次出图尝试」记录，ADR 0231）
    rounds: int = 0


@dataclass(frozen=True)
class PreparedRef:
    """候选会话记下的「这批备选读的是哪份整理好的表」：提交时凭它重新核对并把三样东西一起新建（`ai_data_prepare_figure`）。"""

    session: str
    cand_sid: str
    source_rel: str
    out_sha256: str
    work_dir: (
        Path  # 候选会话目录：提交时的临时读表文件放这里（在 `data_dir()/cache/` 下，随会话删）
    )
    facts: dict
    #: 已采用之后出的备选：提交只新建画图脚本（+ 公共模块），表就是项目里这一张（路径 + 采用时的 sha256）；否则 None
    adopted_table: str | None = None
    adopted_sha256: str | None = None
    #: 出备选时整理会话已用的轮数（匿名统计 `data_figure_result` 的 `rounds`，ADR 0231 三期；只有整数）
    rounds: int = 0


#: 整理好的表在候选目录里的占位路径（预览用；落盘时的真名在提交那一刻才选，配方里的 `table` 随之改写）
PREVIEW_TABLE = "tavotto_figures/prepared_table.csv"


@dataclass
class Item:
    id: str
    code: str  # `recipe_mod.CANDIDATE_CODES` 之一
    recipe: recipe_mod.FigureRecipe
    coverage: dict
    thumb: Path | None = None
    unplotted: int = 0  # 有多少行没画（`unplotted_rows` 的总数；稳定码 `rows_not_plotted` + 计数）
    cells: list | None = None  # 处理规则作用的统计（没有规则 = None）
    #: 大表：画出来的是缩减后的点 `{"rows": 整表行数, "kept": 留下的行数}`；小表 = None（响应里没有这一项）
    reduced: dict | None = None
    #: 缩略图状态：`ready`（已有 PNG；旧模式一律如此）/ `pending`（懒模式，还没画）/ `failed`（`reason` 是 `DROP_REASONS` 里的码）
    state: str = "ready"
    reason: str | None = None
    #: 相对当前看图目的，为什么这张不是推荐（`ai_data_purpose.why_not`：`{code, guidance, tier}`）；推荐的 / 没有适用理由 = None（响应里没有这一项）
    why_not: dict | None = None
    fallback: bool = False  # 画这张时项目解释器没画成、回退过（诊断标记）
    #: 这张图上还有字形画不出的文字（会是方框）：随包中文字体的子集没有的字、或没有任何中文字体时。界面在图下写一句话（`thumbnail_facts`）
    glyphs_missing: bool = False
    #: 合画且文件里原本有可再拆的分组列时，成对出现的两种画法各自的标记：`{"kind": "split", "column": 列名}`（按它再拆开）/
    #: `{"kind": "by_file"}`（不拆、只按文件比较）；没有成对的另一张（两种画法画出来一样）就是 None
    variant: dict | None = None
    #: 这一张是按另一种理解画的（`Candidate.reading`）；其余 None（响应里没有这一项）
    reading: dict | None = None
    #: 几个指标分开画时这一张画的是哪个指标（`Candidate.quantity`）；其余 None（响应里没有这一项）
    quantity: str | None = None
    #: 给界面「依据」那句话用的数（`candidate_facts`；大表 / 把列当分组 = None，响应里没有这一项）
    facts: dict | None = None
    #: 多个 y 的趋势图每条线各自的数（`series_facts`；单个 y / 大表 / 把列当分组 = None，响应里没有这一项）；有它时没有 `facts`
    series_facts: dict | None = None
    #: 这张图上每条拟合线的系数（`tpl.fit_report`；没有拟合线 = 空，响应里没有这一项）
    fits: list = field(default_factory=list)
    #: 误差线 / 误差带是**算出来的**（均值 ± 误差）时，哪些位置因为 n < 2 没有误差线 / 带（标签与图上一致；`error_missing_for`）；没有 = 空，响应里没有这一项
    error_missing: list = field(default_factory=list)
    #: 误差线取自现成的误差列、而且「是哪一种」是**列名自己说的**（不是用户点的、也不是 `unknown`）：界面据此写「取自列名」而不是「需要你确认」
    error_stated: bool = False
    #: 多个 y、各配各的现成误差列时的逐列事实（`error_columns_of`）；单个 y / 没有 = 空
    error_columns: list = field(default_factory=list)
    #: 这张图上可以标显著性的位置（类别, 分组），从左到右；不能标 = 空，响应里没有这一项
    signif_at: list = field(default_factory=list)
    # 懒渲染的素材：候选脚本在会话目录里，这里记下渲染一张要的最少东西
    stem: str | None = None
    n: int = 0
    expected: list = field(default_factory=list)
    #: 同一张并发取图只画一次：渲染在这把锁里做，后来的在锁外等到状态落定
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)


@dataclass
class Session:
    id: str
    project: str
    folder_rel: str
    table: str
    sheet: str | None
    data_sha256: str
    data_size: int
    confirmed: recipe_mod.Confirmed
    items: dict[str, Item]
    dir: Path
    touched: float = 0.0
    #: 出备选时实际用的「每列名字」所在的物理行号（文本表格；XLSX 是 None）。提交时按它重读，不重新嗅探
    header_line: int | None = None
    #: 调用方点名的那一块（ADR 0249 第 3 期，`propose(region=…)`）：提交时按同一块重读；没点名 = None（自己认出的块不记这里，按表头行重读时照样认出）
    region: str | None = None
    root: Path | None = None  # 项目目录（懒渲染取项目解释器用）
    #: 懒渲染：画哪些备选（`items` 的插入顺序就是推荐顺序）
    lazy: bool = False
    #: 大表（`DataSummary.large`）：进度只对大表有条目
    large: bool = False
    #: 合画（几份拼一张）：各份与合成列；单份 = None（`table` / `sheet` / `data_sha256` 在合画时是第一份的 / 拼后的身份，`folder_rel` 是落点目录）
    merge: merge_mod.MergeSpec | None = None
    #: 出备选时用的样式（请求带了出版规范才有；None = 默认规范）。提交按同一份出脚本，预览与落盘的图同宽同字号
    style: dict | None = None
    #: 读的是「让 AI 整理数据」整理好的表（而不是项目里的某个文件）：`table` 是占位路径，提交时三样东西一起新建
    prepared: PreparedRef | None = None
    #: 出备选实际读到的那份表拼出来的字样（`adf.names_of`）：Agent 入口的提交回包照它换名
    names: frozenset = frozenset()
    #: 备选按线上内容的哪一版顺序排的（`ai_data_purpose.Resolved.order_rev`）；提交时记进任务结论
    order_rev: int | None = None

    def item(self, item_id: str) -> Item | None:
        return self.items.get(item_id)


_LOCK = threading.RLock()
_SESSIONS: dict[str, Session] = {}
_REQUESTS: dict[tuple[str, str, str], tuple[float, dict, str | None, frozenset]] = {}


def _rmtree(path: Path) -> bool:
    """删一个一次性目录；删不掉记日志返回 False（下一次 `sweep` 重试），**不**用 `ignore_errors`。"""
    try:
        shutil.rmtree(path)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        LOG.warning("候选目录没删掉，留给下一次清理：%s", path.name, exc_info=True)
        return False


def _inside_root(path: Path) -> bool:
    try:
        return Path(os.path.realpath(path)).parent == Path(os.path.realpath(CANDIDATE_ROOT))
    except OSError:
        return False


def _drop(sess: Session) -> None:
    with _LOCK:
        _SESSIONS.pop(sess.id, None)
        for key in [k for k, v in _REQUESTS.items() if v[2] == sess.id]:
            _REQUESTS.pop(key, None)
    if _inside_root(sess.dir):
        _rmtree(sess.dir)


def _staged_bytes(sess: Session) -> int:
    return sess.data_size if sess.data_size > adf.SMALL_BYTES else 0


def make_room(extra: int) -> None:
    """要放进 `extra` 字节的大表副本之前：丢最老的会话，直到所有会话的大表副本加上它不超过 `LARGE_STAGE_BUDGET`。"""
    if extra <= adf.SMALL_BYTES:
        return
    with _LOCK:
        for sess in sorted(_SESSIONS.values(), key=lambda s: s.touched):
            if sum(_staged_bytes(s) for s in _SESSIONS.values()) + extra <= LARGE_STAGE_BUDGET:
                break
            if _staged_bytes(sess):
                _drop(sess)


def sweep(now: float | None = None) -> None:
    """删过期会话、超出上限的最老会话与孤儿目录（不在 `_SESSIONS` 里、`mtime` 超过 TTL，多半是上一个进程留下的）。"""
    now = time.time() if now is None else now
    with _LOCK:
        for sess in [s for s in _SESSIONS.values() if now - s.touched > SESSION_TTL_S]:
            _drop(sess)
        live = sorted(_SESSIONS.values(), key=lambda s: s.touched)
        for sess in live[: max(0, len(live) - MAX_SESSIONS)]:
            _drop(sess)
        for key in [k for k, v in _REQUESTS.items() if now - v[0] > SESSION_TTL_S]:
            _REQUESTS.pop(key, None)
        while len(_REQUESTS) > MAX_REQUESTS:
            _REQUESTS.pop(min(_REQUESTS, key=lambda k: _REQUESTS[k][0]), None)
        known = {s.dir.name for s in _SESSIONS.values()}
    try:
        children = list(CANDIDATE_ROOT.iterdir())
    except OSError:
        return
    for child in children:
        if child.name in known or child.is_symlink():
            continue
        try:
            if now - child.stat().st_mtime > SESSION_TTL_S and child.is_dir():
                _rmtree(child)
        except OSError:
            continue


def get_session(project: str, session_id: str, *, touch: bool = True) -> Session:
    """会话取用：不存在 / 过期 / 属于别的项目 → `propose_session_expired`。id 是不透明的 24 位十六进制，格式不对一律当过期。"""
    if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
        raise ProposeError("propose_session_expired")
    now = time.time()
    with _LOCK:
        sess = _SESSIONS.get(session_id)
        if sess is None or sess.project != project or now - sess.touched > SESSION_TTL_S:
            raise ProposeError("propose_session_expired")
        if touch:
            sess.touched = now
        return sess


#: `data_digest` 愿意读的最大文件（字节）：超过就不算（回 None = 前端当「核对不了」）
DIGEST_MAX_BYTES = 512 * 1024 * 1024


def data_digest(root: Path, table: str | None) -> str | None:
    """项目里这份数据文件**原始字节**的 sha256（与 `propose` 响应的 `data_sha256` 同一口径：CSV / TSV / 文本表 / XLSX 都是整个文件的字节）。

    给「图的来历」核对数据变没变用：路径只认项目相对路径（`normalize_rel` + `contained_path`，不跟出项目），不是普通文件 / 读不了 / 超过
    `DIGEST_MAX_BYTES` 一律回 None（不是错误：前端当「核对不了」，不出那一行）。只读、不碰缓存、不起任何后台任务。"""
    try:
        rel = normalize_rel(table)
    except ValueError:
        return None
    real = datalink.resolve(root, rel) if rel else None  # `@data/…` 钉在关联文件夹里（只读）
    if real is None:
        return None
    try:
        p = Path(real)
        if not p.is_file() or p.stat().st_size > DIGEST_MAX_BYTES:
            return None
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def get_item(project: str, session_id: str, item_id: str) -> tuple[Session, Item]:
    sess = get_session(project, session_id)
    if not isinstance(item_id, str) or not _ID.fullmatch(item_id) or item_id not in sess.items:
        raise ProposeError("propose_candidate_unknown")
    return sess, sess.items[item_id]


def thumbnail_path(project: str, session_id: str, item_id: str) -> Path:
    """缩略图 PNG 的路径：只回缓存里**我们自己写的**那份（id 与会话都是服务端登记的，不拼用户给的路径）。"""
    sess, item = get_item(project, session_id, item_id)
    thumb = item.thumb
    if thumb is None or thumb.is_symlink() or not thumb.is_file():
        raise ProposeError("propose_candidate_unknown")
    if Path(os.path.realpath(thumb)).parent != Path(os.path.realpath(sess.dir / "thumbs")):
        raise ProposeError("propose_candidate_unknown")
    return thumb


def discard(project: str, session_id: str) -> bool:
    """放弃（或提交后清理）一个会话：删目录。不存在也算成功（幂等）。"""
    try:
        sess = get_session(project, session_id, touch=False)
    except ProposeError:
        return False
    _drop(sess)
    return True


def reset_for_tests() -> None:
    """测试用：删掉全部会话与幂等表。"""
    with _LOCK:
        for sess in list(_SESSIONS.values()):
            _drop(sess)
        _REQUESTS.clear()


# =========================================================================== 请求解析
#: `header_rows` 最多给多少个文件、行号上限（与 `adf.MAX_ROWS` 同量级的物理行号）
_HEADER_ROWS_MAX = 64


def parse_header_rows(raw) -> dict[str, int]:
    """`header_rows`：`{表的路径（相对所选文件夹的 POSIX 路径，与 `table` 同一口径）: 每列名字所在的物理行号（1 起）}`，按文件指定。
    只校验形状（对象、≤ 64 项、键是 ≤ 1024 字符的字符串、值是 1 到 `adf.MAX_ROWS * 2 + 1000` 之间的整数，不收布尔）；键对不对由
    遍历结果逐字比对（对不上的静默忽略，不拿它拼路径），行号对不对由读表判（`data_header_row_invalid`）。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > _HEADER_ROWS_MAX:
        raise ProposeError("propose_input_invalid", "header_rows")
    out = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not 0 < len(k) <= 1024 or "\x00" in k:
            raise ProposeError("propose_input_invalid", "header_rows")
        out[k] = parse_header_row(v)
    return out


def parse_header_row(v) -> int:
    """一个表头物理行号：1 到 `adf.MAX_ROWS * 2 + 1000` 之间的整数，不收布尔；`parse_header_rows` 与数据概览端点共用这一份判据。"""
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 2 * adf.MAX_ROWS + 1000:
        raise ProposeError("propose_input_invalid", "header_rows")
    return v


def parse_tables(raw) -> list[tuple[str, str | None]] | None:
    """`tables`：合画的几份数据 `[{path, sheet?}]`（`path` 与 `table` 同口径：相对所选文件夹的 POSIX 路径）。不给 = None（走单份流程）；
    不是列表 / 不足 2 份 / 项的形状不对 → `propose_input_invalid`；超过 `merge_mod.MAX_TABLES` 份 → `tables_limit_exceeded`（`params.max`）。
    只校验形状：路径对不对由遍历结果逐字比对。"""
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ProposeError("propose_input_invalid", "tables")
    if len(raw) > merge_mod.MAX_TABLES:
        raise ProposeError("tables_limit_exceeded", params={"max": merge_mod.MAX_TABLES})
    if len(raw) < 2:
        raise ProposeError("propose_input_invalid", "tables")
    out: list[tuple[str, str | None]] = []
    for item in raw:
        if not isinstance(item, dict) or not set(item) <= {"path", "sheet", "header_row"}:
            raise ProposeError("propose_input_invalid", "tables")
        path = _text(item.get("path"), "tables", 1024)
        if not path:
            raise ProposeError("propose_input_invalid", "tables")
        out.append((path, _text(item.get("sheet"), "tables")))
    return out


def parse_table_header_rows(raw) -> list[int | None] | None:
    """`tables[i].header_row`：同一个工作簿的几张表路径相同，`header_rows`（按路径）分不开，各自的表头行随表带。
    与 `tables` 逐项对齐（先过 `parse_tables`）；一项都没带 = None。"""
    rows = [t.get("header_row") for t in raw or []]
    if all(v is None for v in rows):
        return None
    return [None if v is None else parse_header_row(v) for v in rows]


def _text(value, what: str, limit: int = _ANSWER_MAX) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ProposeError("propose_input_invalid", what)
    return value


def parse_cells(raw) -> dict[str, recipe_mod.CellRule]:
    """`answers.cells`：`{列名: {"mode": "skip"} | {"mode": "extract"} | {"mode": "map", "map": {原文: 数 | null}, "rest": "skip" | "extract"}}`，
    声明式、不含代码。`describe`（用户只写了文字说明）**不是可执行方式**：没有 `map` 一并给就 `propose_cells_need_rule`（要先由助手整理成规则，
    不猜）；带了 `map` 的 `describe` 当 `map` 用。未知方式 / 形状不对 → `propose_cells_invalid`。键值的真假（键是不是真在该列文字格里、
    值是不是有限数）等读到数据后由 `recipe.cell_rule_problems` 判。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > recipe_mod.MAX_Y:
        raise ProposeError("propose_cells_invalid", params={"reason": "cell_rule_invalid"})
    out: dict[str, recipe_mod.CellRule] = {}
    for col, rule in raw.items():
        if not isinstance(col, str) or not isinstance(rule, dict):
            raise ProposeError("propose_cells_invalid", params={"reason": "cell_rule_invalid"})
        body = {k: v for k, v in rule.items() if k != "text"}
        if body.get("mode") == "describe":
            if "map" not in body:
                raise ProposeError("propose_cells_need_rule")
            body["mode"] = "map"
        try:
            out[col] = recipe_mod.CellRule.from_dict({"column": col, **body})
        except recipe_mod.RecipeError as exc:
            raise ProposeError("propose_cells_invalid", params={"reason": exc.code}) from None
    return out


#: 请求里那份出版规范的体积上限（内置最大的一份约 10 KB；期刊覆盖并入后同量级）
SPEC_MAX_BYTES = 256 * 1024
#: 期刊字号范围里一个数的合理区间（pt）
FONT_PT_MIN, FONT_PT_MAX = 1.0, 72.0


def parse_font_range(raw) -> tuple[float | None, float | None] | None:
    """请求带的期刊字号范围 `{min_pt?, max_pt?}` → `(下限, 上限)`；形状不对 / 数不合理 / 上下限写反 = 当作没给（不报错，按规范出图）。"""
    if not isinstance(raw, dict):
        return None
    out = []
    for key in ("min_pt", "max_pt"):
        v = raw.get(key)
        if v is None:
            out.append(None)
        elif (
            isinstance(v, (int, float))
            and not isinstance(v, bool)
            and FONT_PT_MIN <= v <= FONT_PT_MAX
        ):
            out.append(float(v))
        else:
            return None
    lo, hi = out
    if (lo is None and hi is None) or (lo is not None and hi is not None and lo > hi):
        return None
    return lo, hi


def parse_spec(raw, font_range=None) -> tuple[dict | None, str | None, bool]:
    """请求带的出版规范 → `(模板样式 | None, 幂等摘要 | None, 是否退回了默认)`。不给 = `(None, None, False)`。
    不是对象 / 过大 / 过不了 `profiles.validate_spec` 都算「不合法」：退回默认规范并如实标出，不抛错（出图不该因为规范坏了而失败）。"""
    if raw is None:
        return None, None, False
    from . import profiles

    try:
        if not isinstance(raw, dict):
            raise profiles.ProfileError("spec")
        text = json.dumps(raw, ensure_ascii=False, sort_keys=True)
        if len(text.encode("utf-8")) > SPEC_MAX_BYTES:
            raise profiles.ProfileError("spec")
        fonts = parse_font_range(font_range)
        style = tpl.style_from_profile(
            profiles.validate_spec(json.loads(text)), fonts, journal=True
        )
    except (profiles.ProfileError, TypeError, ValueError, RecursionError):
        return None, "invalid", True
    digest = hashlib.sha256((text + json.dumps(fonts)).encode("utf-8")).hexdigest()
    return style, digest, False


def with_error_summary(recipe: recipe_mod.FigureRecipe, error: str | None):
    """原始重复值可以重算误差；现成误差列只补记未知的含义，不重标已声明的数值。"""
    target = ERROR_SUMMARY.get(error or "")
    if target is not None and recipe.err is not None:
        kinds = tuple(error if kind == "unknown" else kind for kind in recipe.err_kinds)
        return replace(recipe, err_kind=kinds[0] if isinstance(recipe.err, str) else kinds)
    if target is None or not any(
        layer.summary in ERROR_SUMMARY.values() for layer in recipe.layers
    ):
        return recipe
    layers = tuple(
        replace(layer, summary=target) if layer.summary in ERROR_SUMMARY.values() else layer
        for layer in recipe.layers
    )
    return replace(recipe, layers=layers)


def error_of(recipe: recipe_mod.FigureRecipe) -> str | None:
    """这份配方的误差线 / 误差带画的是哪一种（`sd` / `sem` / `ci95`；取自现成误差列、名字没说是哪种的是 `unknown`——绝不当成 SD）；没有这样的层 = None。"""
    if recipe.err is not None:
        kinds = set(
            recipe.err_kinds
        )  # 多个 y 的种类不一致时没有「那一种」：顶层不报，逐列看 `error_columns`
        return next(iter(kinds)) if len(kinds) == 1 else None
    back = {v: k for k, v in ERROR_SUMMARY.items()}
    for layer in recipe.layers:
        if layer.summary in back and layer.mark in ("errorbar", "band"):
            return back[layer.summary]
    return None


def error_source(recipe: recipe_mod.FigureRecipe) -> str | None:
    """误差线 / 误差带从哪来：`column` = 取自表里现成的误差列；`computed` = 用这份数据的重复值算出来的均值 ± 误差；没有误差线 = None。"""
    if recipe.err is not None:
        return "column"
    return "computed" if error_of(recipe) is not None else None


def _stated(summary: adf.DataSummary, column: str, kind: str) -> bool:
    return kind not in (None, "unknown") and recipe_mod.error_kind_of(summary, column) == kind


def error_stated_of(summary: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> bool:
    """单个 y 的现成误差由列名声明；多个 y 走逐列事实。"""
    return isinstance(recipe.err, str) and _stated(summary, recipe.err, recipe.err_kind or "")


def error_columns_of(summary: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> list[dict]:
    """多个 y 各配各的现成误差列：逐列报告来源、种类与声明状态。"""
    if recipe.stack_err:  # 每个系列自己的误差列：报表里真有的列名，不报转成长表后合成的那一列
        return [
            {
                "y": y,
                "column": c,
                "kind": recipe.err_kind,
                "stated": _stated(summary, c, recipe.err_kind),
            }
            for y, c in zip(recipe.stack, recipe.stack_err)
        ]
    if recipe.err is None or isinstance(recipe.err, str):
        return []
    return [
        {"y": y, "column": c, "kind": k, "stated": _stated(summary, c, k)}
        for y, c, k in zip(recipe.y, recipe.err_cols, recipe.err_kinds)
    ]


#: `error_missing_for` 最多列几个标签（超出的不列；图上一个位置也没有误差线的情形不会让响应变得很大）
ERROR_MISSING_MAX = 50


def _x_text(x: float, is_date: bool) -> str:
    if is_date:
        t = datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=round(x * 86400))
        if not (t.hour or t.minute or t.second):
            return t.date().isoformat()
        return t.isoformat(sep=" ", timespec="seconds" if t.second else "minutes")
    return f"{x:.12g}"


def error_missing_for(values: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> list[str]:
    """误差线 / 误差带是算出来的（均值 ± SD / SEM / 95% CI 的 `errorbar` / `band` 层）时，**图上哪些位置没有误差线 / 带**：该位置只有 1 个值（n < 2，没有标准差）。
    用的是脚本画图的同一批函数（`summarize` / `trend_centers`），所以报的就是图上缺的那几处。标签与图上的写法一致：比较类是类别（有分组 / 分面再加上，用 ` / ` 连），
    趋势类是横轴取值（日期用 ISO 日期）；多个 y 列再加列名。没有这样的层、取自现成误差列的、大表 = 空（响应里没有这一项）。"""
    summaries = {
        layer.summary
        for layer in recipe.layers
        if layer.mark in ("errorbar", "band") and layer.summary in ERROR_SUMMARY.values()
    }
    if not summaries or recipe.err is not None or values.large is not None:
        return []
    summary = sorted(summaries)[0]
    values = recipe_mod.with_cells_applied(values, recipe)
    out: list[str] = []

    def label(*parts) -> str:
        return " / ".join(str(p) for p in parts if p)

    if recipe.family == "comparison":
        d = tpl.comparison_data(
            values.columns,
            values.rows,
            recipe.x,
            recipe.y[0],
            recipe.group,
            recipe.facet,
            recipe.order,
            unit=recipe.unit,
        )
        for p in d["panels"]:
            for g in d["groups"]:
                cells = tpl.comparison_unit_cells if recipe.unit else tpl.comparison_cells
                for ci, vals in cells(d, p, g):
                    _c, lo, hi = tpl.summarize(vals, summary)
                    if not (lo == lo and hi == hi):
                        out.append(label(d["cats"][ci], g, p if recipe.facet else ""))
    elif recipe.family == "trend" and recipe.x:
        is_date = values.per_column[recipe.x].kind == "date"
        d = tpl.trend_data(
            values.columns,
            values.rows,
            recipe.x,
            list(recipe.y),
            recipe.group,
            recipe.facet,
            recipe.unit,
            is_date,
        )
        for p in d["panels"]:
            for g in d["groups"]:
                for y in recipe.y:
                    pool = tpl.trend_unit_pool if recipe.unit else tpl.trend_pool
                    cx, cc, lo, hi = tpl.trend_centers(pool(d, p, g, y), summary)
                    for x, c, a, b in zip(cx, cc, lo, hi):
                        if c == c and not (a == a and b == b):
                            out.append(
                                label(
                                    y if len(recipe.y) > 1 else "",
                                    g,
                                    p if recipe.facet else "",
                                    _x_text(x, is_date),
                                )
                            )
    return list(dict.fromkeys(out))[:ERROR_MISSING_MAX]


def candidate_facts(values: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> dict | None:
    """这张图是按什么数出来的——给界面那句「依据」用的**数**（只有数与列名，文案在前端按封闭句式拼）：
    `{rows: 表里的行数, drawn: 画进去的行数, groups: 组数 | None, n_min / n_max: 每组（每个类别 × 分组 × 分面格子）的观测数范围 | None,
    x_values: 不同横轴取值的个数 | None, skipped_missing: 因为缺值（某一格是空的 / NaN）没画的行数, skipped_other: 因为那一格不是数（文字）没画的行数}`。
    两个 skipped 加起来就是 `unplotted_rows` 的总数（只画分组列的几个水平时，没被选中的水平的行另数在 `skipped_unselected`，三个相加才是总数）。大表不逐行数（None）；把列当分组的也先不给。"""
    if recipe.convention == "kaplan_meier":
        curves = adf.km_curves(values.columns, values.rows, recipe.x, list(recipe.y))
        ns = [curve[-1] for curve in curves]
        # 没画的只有重复写的表头行，条数在 `unplotted` 里；不写缺值 / 非数值两项，依据行只说「另有 N 行未计入」
        return {
            "rows": len(values.rows),
            "drawn": sum(ns),
            "groups": len(ns),
            "n_min": min(ns),
            "n_max": max(ns),
            "x_values": None,
        }
    if recipe.stack_labels and values.large is None:  # 重复测量：按转换后的长表数（每个条件几个值）
        flat = replace(recipe, stack=(), stack_labels=(), stack_x=None, stack_xs=())
        out = candidate_facts(recipe_mod.with_cells_applied(values, recipe), flat)
        if recipe.stack_err and out is not None:  # 类别 × 系列：每行一个类别，按原表的行报
            n = len(values.rows)
            return {**out, "rows": n, "drawn": n, "groups": None, "n_min": None, "n_max": None}
        if recipe.stack_xs and out is not None:
            # 长表已经保留「有 X 无 Y」的断点，还要计入「有 Y 无 X」的测量；两格全空的只是补齐到同一列长。
            idx = {c: i for i, c in enumerate(values.columns)}
            pairs = [(idx[x], idx[y]) for x, y in zip(recipe.stack_xs, recipe.stack)]
            out["rows"] += sum(
                adf.parse_cell(row[j])[0] == "numeric" and adf.parse_cell(row[i])[0] != "numeric"
                for i, j in pairs
                for row in values.rows
            )
        by = recipe.stack_x if recipe.stack_factors else None
        if by is not None and out is not None:  # 没写组别的行不进长表：它的测量值算进总数，不算画了
            at = values.columns.index(by)
            cols = [values.columns.index(c) for c in recipe.stack]
            out["rows"] += sum(
                adf.parse_cell(row[i])[0] == "numeric"
                for row in values.rows
                if not row[at].strip()
                for i in cols
            )
        if out is not None and (
            recipe.stack_xs or by is not None
        ):  # 按对 / 按组别列：没画的按原表数（与 `unplotted_rows` 同一份），长表里已经没有那些行
            skipped = unplotted_rows(values, recipe)
            idx = {c: i for i, c in enumerate(values.columns)}
            out["skipped_missing"], out["skipped_other"] = _skipped_split(values, skipped, idx)
        return _without_split(values, out)
    if values.large is not None or recipe.stack or _multi_y_trend(recipe):
        # 多个 y 的趋势图每条线各有各的有效值：不输出一个「第一条线的数」冒充整张图的依据，改走 `series_facts`
        return None
    # 「画进去的行」与出图用同一套判据：先套用户选的处理规则（「取数字部分」取出了数的格子算数），再去掉 `unplotted_rows` 里的行
    # （横轴不是值、分组 / 分面 / 个体空、纵轴空……），剩下的行里纵轴是数的才是一个画出来的值（折线的纵轴空格是断开，不算画进去）
    applied = (
        recipe_mod.with_cells_applied(values, recipe)
        if recipe.cells or recipe.keep_levels
        else values
    )
    idx = {c: i for i, c in enumerate(values.columns)}
    y = recipe.y[0]
    skipped = unplotted_rows(values, recipe)
    # 只画分组列的几个水平时，没被选中的水平的行单独数（`skipped_unselected`）；它们不在 `applied` 里，下面「画进去的行」的核对用 `applied` 自己的行号认行
    unselected = [r for r in skipped if r["reason"] == GROUP_NOT_SELECTED]
    skipped = [r for r in skipped if r["reason"] != GROUP_NOT_SELECTED]
    # 行的身份是（来自哪一份, 该份的行号）：合画时不同文件的同一行号是不同的行
    gone = {(item.get("file"), item["row"]) for item in skipped}
    usable = [
        r
        for n, r in enumerate(applied.rows)
        if (applied.row_source(n), applied.row_number(n)) not in gone
        and adf.parse_cell(r[idx[y]])[0] == "numeric"
    ]
    out: dict = {
        "rows": len(values.rows),
        "drawn": len(usable),
        "groups": None,
        "n_min": None,
        "n_max": None,
        "x_values": None,
        "skipped_missing": 0,
        "skipped_other": 0,
    }
    source = applied if recipe.convention == "analytes" else values
    out["skipped_missing"], out["skipped_other"] = _skipped_split(source, skipped, idx)
    if recipe.keep_levels:
        out["skipped_unselected"] = len(unselected)
    by = [c for c in (recipe.group, recipe.facet) if c]
    if recipe.family == "comparison" and recipe.x:
        by = [recipe.x, *by]
    if by:
        cells: dict[tuple, int] = {}
        for r in usable:
            key = tuple(r[idx[c]].strip() for c in by)
            cells[key] = cells.get(key, 0) + 1
        if cells:
            out["groups"] = len(cells)
            out["n_min"], out["n_max"] = min(cells.values()), max(cells.values())
    out.update(_unit_facts(recipe, (r[idx[recipe.unit]] for r in usable) if recipe.unit else ()))
    if recipe.convention == "analytes" and (axes := adf.analyte_columns(values)):
        subject, factor, panel, _value, position = axes

        def levels(column):
            return len({r[idx[column]].strip() for r in usable})

        # groups 在普通比较图里数的是分面 × 组别的格子。这里还要分别报样本数、组数和被测物数。
        out["analytes"] = {
            "id_column": subject,
            "samples": levels(subject),
            "factor": factor,
            "groups": levels(factor),
            "panel": panel,
            "panels": levels(panel),
            "shared_y": any(layer.mark == "box" for layer in recipe.layers),
            "unused_position": position if recipe.family == "comparison" else None,
        }
    if recipe.family in ("trend", "relationship") and recipe.x:
        out["x_values"] = len(
            {r[idx[recipe.x]].strip() for r in usable if r[idx[recipe.x]].strip()}
        )
    return _without_split(values, out)


def _unit_facts(recipe: recipe_mod.FigureRecipe, cells) -> dict:
    """均值与误差按个体算的图：是哪一列的几个个体（`units` / `unit_column`）。个体数与测量值个数是两回事，分开报（ADR 0178 修订 2026-12-26 二）；别的图没有这两项。"""
    if not recipe.unit or all(layer.summary == "none" for layer in recipe.layers):
        return {}
    return {"units": len({c.strip() for c in cells if c.strip()}), "unit_column": recipe.unit}


def _multi_y_trend(recipe: recipe_mod.FigureRecipe) -> bool:
    """`candidate_facts`（旧、按第一个 y）与 `series_facts`（按每个 y）的分界：只有「多个 y 的趋势图」改走新的；别的族（区间 / 构成 / 矩阵……）照旧。"""
    return (
        recipe.family == "trend"
        and bool(recipe.x)
        and len(recipe.y) > 1
        and recipe.convention != "kaplan_meier"
    )


def _without_split(values: adf.DataSummary, facts: dict) -> dict:
    """有读表时就没进图的行时不分「缺值 / 不是数」两个原因（两样都不是）：界面只说总共几行未计入。"""
    if values.unread_rows or recipe_mod.indexed_unread(values):
        facts.pop("skipped_missing", None)
        facts.pop("skipped_other", None)
    return facts


def _skipped_split(values: adf.DataSummary, skipped: list[dict], idx: dict) -> tuple[int, int]:
    """没画的行拆成 `(缺值, 不是数)` 两个数（`candidate_facts` 与 `series_facts` 共用）：缺值 = 那一格是空的或 NaN；其余（横轴 / 纵轴那一格是文字）算「不是数」。"""
    row_at = {(values.row_source(n), values.row_number(n)): n for n in range(len(values.rows))}
    missing_n = other_n = 0
    for item in skipped:
        cell = ""
        n = row_at.get((item.get("file"), item["row"]))
        if n is not None and item["column"] in idx:
            cell = values.rows[n][idx[item["column"]]]
        missing = item["reason"] != "not_a_number" and adf.parse_cell(cell)[0] != "text"
        if missing:
            missing_n += 1
        else:
            other_n += 1
    return missing_n, other_n


def series_facts(values: adf.DataSummary, recipe: recipe_mod.FigureRecipe) -> dict | None:
    """多个 y 的趋势图（小表、非 stack）：**每条线各自**按什么数画的（ADR 0178 修订 2026-11-27）。统计来自出图用的同一个数据准备函数
    （`tpl.trend_data`：逐行各调一次，行的身份就是它在表里的位置，合画时不同文件的同一行号不会撞），不另写一套解析规则：
    `{rows: 整表行数, eligible_rows: 公共角色（横轴 / 分组 / 分面 / 个体）都有效的行数, rows_any: 至少一个 y 有效的行数, rows_all: 所有 y 都有效的行数,
    skipped_missing / skipped_other: 同 `facts`,
    series: [{y, n: 有效值个数, x_values: 有效值所在的不同横轴取值个数（按解析后的数值 / 日期去重）,
    err_drawn / err_missing: 只有配了现成误差列才有——有中心值且有可画误差（0 也算）/ 有中心值但误差缺失（空、NaN、文字、负数）的个数}]}`，
    与 `recipe.y` 同序。有中心值才有误差线，没中心值的误差格不计。单个 y、大表、stack = None。"""
    if values.large is not None or recipe.stack or not _multi_y_trend(recipe):
        return None
    applied = recipe_mod.with_cells_applied(values, recipe)
    is_date = values.per_column[recipe.x].kind == "date"
    ys = list(recipe.y)
    err = list(recipe.err_cols) or None
    n_valid = dict.fromkeys(ys, 0)
    xs_of: dict[str, set] = {y: set() for y in ys}
    drawn = dict.fromkeys(ys, 0)
    gap = dict.fromkeys(ys, 0)
    eligible = any_ = all_ = 0
    units: set[str] = set()
    for row in applied.rows:
        d = tpl.trend_data(
            applied.columns,
            [row],
            recipe.x,
            ys,
            recipe.group,
            recipe.facet,
            recipe.unit,
            is_date,
            err,
        )
        if not d["series"]:  # 公共角色无效：这一行没有任何点
            continue
        eligible += 1
        ok = 0
        for (_p, _g, y, u), (xs, vals) in d["series"].items():
            if vals[0] == vals[0]:
                units.add(u)
                ok += 1
                n_valid[y] += 1
                xs_of[y].add(xs[0])
        for (_p, _g, y), (_xs, _vs, errs) in d.get(
            "errs", {}
        ).items():  # 只有中心值有数的行才进 `errs`
            if errs[0] == errs[0]:
                drawn[y] += 1
            else:
                gap[y] += 1
        any_ += ok > 0
        all_ += ok == len(ys)
    series = []
    for y in ys:
        item = {"y": y, "n": n_valid[y], "x_values": len(xs_of[y])}
        if err:
            item["err_drawn"], item["err_missing"] = drawn[y], gap[y]
        series.append(item)
    idx = {c: i for i, c in enumerate(values.columns)}
    skipped_all = unplotted_rows(values, recipe)
    skipped = [r for r in skipped_all if r["reason"] != GROUP_NOT_SELECTED]
    missing_n, other_n = _skipped_split(values, skipped, idx)
    facts = {
        "rows": len(values.rows),
        "eligible_rows": eligible,
        "rows_any": any_,
        "rows_all": all_,
        "skipped_missing": missing_n,
        "skipped_other": other_n,
        **({"skipped_unselected": len(skipped_all) - len(skipped)} if recipe.keep_levels else {}),
        "series": series,
        **_unit_facts(recipe, units),
    }
    return _without_split(values, facts)


def figure_style(style: dict) -> dict:
    out = {k: style[k] for k in ("width_single_mm", "width_double_mm", "font_pt")}
    lo, hi = style.get("font_range") or (None, None)
    if lo is not None:
        out["font_min_pt"] = lo
    if hi is not None:
        out["font_max_pt"] = hi
    return out


def dropped_entry(p: recipe_mod.Problem, roles: dict | None = None) -> dict:
    """响应 `dropped[]` 的一项。只有 `x_not_usable`（点名的横轴没被采用）多带 `params`：`column`（点名的列）与 `why`（`id_like` 编号列 / `single_valued` 整列同一个取值）；
    其余逐字是 `{"reason_code": 码}`。`Problem.detail` 的形状是 `<why>:<列名>`（原因里没有冒号，列名可以有）。"""
    if p.code == "x_not_usable":
        why, _, column = p.detail.partition(":")
        return {"reason_code": p.code, "params": {"column": column, "why": why}}
    if (
        p.code == "group_limit_exceeded"
    ):  # 颜色分组超过 8 组：哪一列、几个水平、上限（说明得指出是哪一列）
        return {
            "reason_code": p.code,
            "params": {
                "column": (roles or {}).get("group"),
                "levels": int(p.detail) if p.detail.isdigit() else None,
                "max": recipe_mod.MAX_GROUP_LEVELS,
            },
        }
    return {"reason_code": p.code}


#: `ProposeError("propose_input_invalid", …)` 的细节：回答里点的列对不上读到的表，要重选
NAMES_UNRESOLVED = "names_unresolved"


def _check_neutral(values, ans: dict) -> None:
    """读到的表里有拼出来的列名时，点名的列必须是它的列（原名或占位名）；占位名无论哪张表都一样。对不上不落回默认列。"""
    if not (values.neutral_columns or values.neutral_cells):
        return  # 普通表没有占位名：对不上的列照原来的处理
    local = adf.local_names([values])
    for key in ("x", "y", "group"):
        got = ans.get(key)
        for ref in [got] if isinstance(got, str) else list(got or ()):
            if ref in ("none", "unsure") or ref in values.columns or ref in local:
                continue
            raise ProposeError("propose_input_invalid", NAMES_UNRESOLVED)


def _check_stale(values, said) -> None:
    """换名之后还剩占位列名（别的表的、重启前发的）：同样让它重选，不当没说过。"""
    if isinstance(said, str):
        if said not in values.columns and re.search(r"· row \d|\bcondition \d", said):
            raise ProposeError("propose_input_invalid", NAMES_UNRESOLVED)
    elif isinstance(said, (dict, list, tuple)):
        for part in [*said, *said.values()] if isinstance(said, dict) else said:
            _check_stale(values, part)


def parse_answers(answers) -> dict:
    """对上一轮选择题的回答：只认 `_ANSWER_KEYS`，值是字符串（列名 / 文件名 / `unsure` …）；别的键丢弃（不报错）。"""
    if answers is None:
        return {}
    if not isinstance(answers, dict):
        raise ProposeError("propose_input_invalid", "answers")
    out: dict = {}
    for key in _ANSWER_KEYS:
        if key in answers:
            if key == "group_keep":
                # 水平很多的分组列只画哪几个水平（ADR 0178 修订 2026-12-03）：1–`MAX_KEEP_LEVELS` 个互不相同的水平名；形状不对 = 错误
                # （「这些水平是不是真在那一列里」要读了表才知道，在 `_propose` 里判）。水平名是用户的数据，只在这条请求里用，不进日志
                raw = answers[key]
                if raw is None:
                    continue
                if (
                    not isinstance(raw, list)
                    or not 1
                    <= len(raw)
                    <= adf.MAX_RANK_KEEP  # 横向排序点图最多 30 个；分组子集的 8 个在 `_check_group_keep` 读了表之后判
                    or not all(adf.keep_name_ok(v, adf.MAX_RANK_NAME) for v in raw)
                    or len(set(raw)) != len(raw)
                ):
                    raise ProposeError("propose_input_invalid", key)
                out[key] = list(raw)
                continue
            if key == "y" and isinstance(answers[key], list):
                # 多列纵轴（读懂数据 / 用户点名）：1 到 `STACK_MAX_COLUMNS` 个列名（有有序横轴时每列一条线，至多 `MULTI_Y_MAX` 个；没有横轴时是
                # 「把这几列当分组」，至多 `STACK_MAX_COLUMNS` 个）；形状不对 = 错误，取值合不合格由列角色规则判（不合格当没给）
                raw = answers[key]
                if not 1 <= len(raw) <= max(recipe_mod.MULTI_Y_MAX, recipe_mod.STACK_MAX_COLUMNS):
                    raise ProposeError("propose_input_invalid", key)
                names = [_text(c, key) for c in raw]
                if any(c is None for c in names):
                    raise ProposeError("propose_input_invalid", key)
                out[key] = names[0] if len(names) == 1 else names
                continue
            if key == "look":
                try:
                    out[key] = look_mod.parse(answers[key]).to_dict()
                except ValueError:
                    pass
                continue
            val = _text(answers[key], key)
            if key == "purpose" and val not in purpose_mod.PURPOSES:
                continue
            if key == "few_points" and val not in FEW_POINTS_ANSWERS:
                continue
            if key == "axes" and val != "user":
                continue
            if key == "x_scale" and val not in X_SCALE_ANSWERS:
                continue
            if key == "y_scale" and val not in Y_SCALE_ANSWERS:
                continue
            if key == "replicates" and val not in REPLICATES_ANSWERS:
                continue
            if key == "wide" and val not in recipe_mod.WIDE_ANSWERS:
                continue
            if key == "sem" and val not in recipe_mod.SEM_ANSWERS:
                continue
            if val is not None:
                out[key] = val
    if "cells" in answers:
        out["cells"] = parse_cells(answers["cells"])
    if "signif" in answers:
        # 显著性标注：用户填的哪两组、P 值多少（不做检验）。不算接管列角色，进幂等键
        try:
            asked = signif_mod.parse(answers["signif"])
        except ValueError:
            raise ProposeError("propose_input_invalid", "signif") from None
        if asked is not None:
            out["signif"] = asked
    return out


def confirmed_from(answers: dict[str, str]) -> tuple[recipe_mod.Confirmed, dict]:
    """回答 → 用户确认过的事实 + 列角色的指定。`design` 只有 `independent` / `repeated` 才是确认；`unsure` 与别的值不是确认
    （走 `picks`，由 `default_candidates` 落到保守默认）。`unit` 列名只在 `repeated` 时才生效（且要是真的 id 列，那里再核）。"""
    design = answers.get("design")
    picks = {k: answers[k] for k in ("y", "group", "x", "color") if k in answers}
    if design == "unsure":
        picks["design"] = "unsure"
    if "unit" in answers:
        picks["unit"] = answers["unit"]
    if "x_measure" in answers:
        picks["x_measure"] = answers["x_measure"]
    if answers.get("axes") == "user":
        picks["axes"] = "user"
    if "group_keep" in answers:
        picks["group_keep"] = answers["group_keep"]
    if answers.get("few_points") in FEW_POINTS_ANSWERS:
        picks["few_points"] = answers["few_points"]
    if answers.get("x_scale") in X_SCALE_ANSWERS:
        picks["x_scale"] = answers["x_scale"]
    if answers.get("y_scale") in Y_SCALE_ANSWERS:
        picks["y_scale"] = answers["y_scale"]
    if answers.get("replicates") in REPLICATES_ANSWERS:
        picks["replicates"] = answers["replicates"]
    if answers.get("wide") in recipe_mod.WIDE_ANSWERS:
        picks["wide"] = answers["wide"]
    if answers.get("sem") in recipe_mod.SEM_ANSWERS:
        picks["sem"] = answers["sem"]
    if design == "repeated":
        return recipe_mod.Confirmed(
            "repeated", answers.get("unit") if "unit" in answers else None
        ), picks
    if (
        design == "paired"
    ):  # 同一批对象在两个条件下各测一次（右栏点选确认）；个体列同 `repeated` 的取法
        return recipe_mod.Confirmed(
            "paired", answers.get("unit") if "unit" in answers else None
        ), picks
    if design == "independent":
        return recipe_mod.Confirmed("independent"), picks
    return recipe_mod.Confirmed(), picks


def unplotted_unmet(rows: list[dict]) -> int:
    """没画的行里「有数据却没画上」的有多少（`goal.rows_plotted` 看这个数）：纵轴空着的行（`y_missing`）没有可画的点，是缺失，不算；
    分组列里没被选中的水平的行（`group_not_selected`）是已经如实说明的选择，也不算（不让任务因此变成「部分完成」）。
    大表的清单只有前 100 个样例、不逐行分原因，这个数由缩减那一遍单独记（`Examples.unmet`）。"""
    unmet = getattr(rows, "unmet", None)
    return (
        unmet
        if unmet is not None
        else sum(
            1
            for r in rows
            if r.get("reason") not in ("y_missing", GROUP_NOT_SELECTED, HEADER_REPEATED)
        )
    )


class Examples(list):
    """大表上「没画的行」只给前 100 个例子；`total` 是精确的总数（来自概览扫描）。小表直接是普通列表（`total` 同长度）。"""

    total: int = 0
    #: 「有数据却没画上」的行数（见 `unplotted_unmet`）；None = 没单独记，按每行的原因数
    unmet: int | None = None


def unplotted_total(rows: list[dict]) -> int:
    return getattr(rows, "total", len(rows))


def unplotted_rows(values: adf.DataSummary, recipe) -> list[dict]:
    """`_unplotted_rows` 加上读表时就没进图的数字行（`outside_sections`，见 `DataSummary.unread_rows`）。"""
    if recipe.convention == "analytes" and recipe.cells:
        # 此处只接受把明确的缺失标记当空值。与真正的空格一起逐行告知，不能因这列
        # 有处理规则而略过整列的缺值检查。每个面板的 n 也以同一份处理后数据为准。
        values = recipe_mod.with_cells_applied(values, recipe)
        recipe = replace(recipe, cells=())
    out = _short_pair_rows(values, recipe, _unplotted_rows(values, recipe))
    if extra := _unread_pair_rows(values, recipe):  # 大表的 `out` 带着总数，没有要加的就原样交回
        seen = {item["row"] for item in out}
        out = out + [item for item in extra if item["row"] not in seen]
    if values.unread_rows:
        out = out + [
            {"row": n, "column": "", "reason": OUTSIDE_SECTIONS} for n in values.unread_rows
        ]
    return out


def _unread_pair_rows(values: adf.DataSummary, recipe) -> list[dict]:
    """编号坐标表里配不成对、没画的纵轴列：有数的行照实报未计入。用户自己点了别的列时不报。"""
    # 转成长表后 `y` 是合成的值列：点的是哪几列看 `stack`
    used = set(recipe.stack or recipe.y)
    if not used <= {y for _, y in recipe_mod.indexed_readable(values)}:
        return []
    at = [values.columns.index(c) for c in recipe_mod.indexed_unread(values)]
    return [
        {"row": values.row_number(n), "column": "", "reason": OUTSIDE_SECTIONS}
        for n, row in enumerate(values.rows)
        if any(recipe_mod.indexed_has_value(row[i]) for i in at)
    ]


def _short_pair_rows(values: adf.DataSummary, recipe, out: list[dict]) -> list[dict]:
    """单独一对编号坐标：两格都空是这一对比别的对短，不是没画；只缺一格（空着或占位）的点照实计入。"""
    x, ys = recipe.x, recipe.y
    if recipe.stack_xs or len(ys) != 1 or not recipe_mod.indexed_named(values.columns):
        return out
    if (x, ys[0]) not in recipe_mod.indexed_readable(values):
        return out
    at = [values.columns.index(c) for c in (x, ys[0])]
    have = {
        values.row_number(n): sum(recipe_mod.indexed_has_value(row[i]) for i in at)
        for n, row in enumerate(values.rows)
    }
    out = [item for item in out if have.get(item["row"]) != 0]
    seen = {item["row"] for item in out}
    return out + [
        _unplotted(values, n, ys[0], "y_missing")
        for n in range(len(values.rows))
        if have[values.row_number(n)] == 1 and values.row_number(n) not in seen
    ]


def _unplotted_rows(values: adf.DataSummary, recipe) -> list[dict]:
    """配方画不出来的行（`row` 是文件里的行号，表头算第 1 行，XLSX 是表内行号）。**脚本里每一处跳过一行的地方，这里都有对应的一条**
    （sciviz G-055「没画的观测要有计数和规则」；每行只记一个原因）：

    * `x_not_a_value`：折线 / 散点的横轴没有值（空 / NaN / 不是数或日期），画不到坐标里；
    * `category_empty`：比较类的类别那一格是空的；
    * `group_empty` / `facet_empty` / `unit_empty`：分组 / 分面 / 个体那一格是空的，归不到任何一组里；
    * `not_a_number`：纵轴那一格是文字（用户还没选处理方式的）；
    * `group_not_selected`：只画分组列的几个水平（`keep_levels`）时，没被选中的水平的行（优先于下面几项：这一行不管别的格怎样都不画；分组那一格是空的仍记 `group_empty`）；
    * `y_missing`：比较类 / 分布类 / 散点类的纵轴是空的或 NaN——这一行没有可画的点。

    折线的纵轴空 / NaN 是缺失（线在那里断开，看得见），不算没画；夹着文字格的数值列用户已选了处理方式（`recipe.cells`）的，
    那些格子是用户明确决定过的，不在这里报（统计在 `cell_stats`）。大表只给总数与前 100 个行号，不逐行分原因（全都是横轴不是值记 `x_not_a_value`，全都是纵轴空着记 `y_missing`，混着的记 `row_not_plotted`；「有数据却没画上」的行数另记在 `Examples.unmet`）。"""
    if recipe.special is not None:  # 用到的列不许缺格（`ai_data_special.readings`）：每一行都画了
        return []
    if recipe.convention == "kaplan_meier":  # 一行一个个体；只有重复写的表头行不是个体
        header = list(values.columns)
        return [
            _unplotted(values, n, recipe.x, HEADER_REPEATED)
            for n, row in enumerate(values.rows)
            if [c.strip() for c in row] == header
        ]
    if recipe.stack_xs:
        # 每两列是一组 x / y：逐对看，纵轴有数、横轴不是数 = 这个点画不到坐标里（`x_not_a_value`）；散点的横轴有数、纵轴空着 = 没有这个点（`y_missing`）。
        # 两格都空是这一对比别的对短（常见），不算；按原表的行报、每行只记第一个原因
        out = []
        idx = {c: i for i, c in enumerate(values.columns)}
        for n, row in enumerate(values.rows):
            for xc, yc in zip(recipe.stack_xs, recipe.stack):
                x_ok = adf.parse_cell(row[idx[xc]])[0] == "numeric"
                y_kind, y_v = adf.parse_cell(row[idx[yc]])
                y_ok = y_kind == "numeric" and y_v == y_v
                if y_ok and not x_ok:
                    out.append(_unplotted(values, n, xc, "x_not_a_value"))
                    break
                # 编号坐标对只画点时看不出断口：缺纵坐标的也要数进去
                hidden = recipe.family == "relationship" or (
                    recipe.indexed_pairs and not any(t.mark == "line" for t in recipe.layers)
                )
                if x_ok and not y_ok and hidden:
                    why = "not_a_number" if y_kind == "text" else "y_missing"
                    out.append(_unplotted(values, n, yc, why))
                    break
        return out
    if recipe.stack_x is not None and recipe.family in ("trend", "relationship"):
        # 重复测量：原表里横轴不是值的那一行，几次重复一起没画（按原表的行报，不按长表报几遍）
        return _unplotted_rows(
            values,
            replace(
                recipe,
                family="trend",
                x=recipe.stack_x,
                y=recipe.stack,
                group=None,
                facet=None,
                stack=(),
                stack_labels=(),
                stack_x=None,
            ),
        )
    if recipe.stack_factors and recipe.stack_x is not None:
        # 两个条件 × 表里的分组列：没写组别的行归不到任何一组（`apply_stack` 同一个判据），两次测量都没画
        by = values.columns.index(recipe.stack_x)
        return [
            _unplotted(values, n, recipe.stack_x, "group_empty")
            for n, row in enumerate(values.rows)
            if not row[by].strip()
        ]
    if (
        recipe.stack
    ):  # 把列当分组：被转的列都是纯数值列，空格 / NaN 是缺失（不是「没画」），没有横轴
        return []
    if values.large is not None:
        total, numbers, counts = tpl.large_unplotted(values, recipe)
        if total == counts["x"]:
            why, col = "x_not_a_value", recipe.x
        elif total == counts["y"]:
            why, col = "y_missing", recipe.y[0]
        else:
            why, col = "row_not_plotted", recipe.x
        ex = Examples({"row": n, "column": col, "reason": why} for n in numbers)
        ex.total = total
        # 「有数据却没画上」的行数（横轴不是值、分组 / 分面 / 个体空）：纵轴空着的是缺失，不算（与小表同一口径）
        ex.unmet = counts["x"] + counts["key"]
        return ex
    out: list[dict] = []
    idx = {c: i for i, c in enumerate(values.columns)}
    keep_at = idx[recipe.keep_column] if recipe.keep_levels else None
    kept = set(recipe.keep_levels)
    x = recipe.x if recipe.family in ("trend", "relationship") else None
    # 配对（`paired_data`）：条件那一格 / 对象编号那一格空着的行与比较图的类别格一样画不进去
    category = recipe.x if recipe.family in ("comparison", "paired") else None
    keys = [
        (category, "category_empty"),
        (recipe.group, "group_empty"),
        (recipe.facet, "facet_empty"),
    ]
    if recipe.family in ("comparison", "trend", "paired"):
        keys.append((recipe.unit, "unit_empty"))
    keys = [(c, why) for c, why in keys if c and c in idx]
    # 比较 / 分布（都走 `comparison_data`）与散点：一行一个点，纵轴没有数就没有这个点；折线的缺失是断开，不在此列
    # 定量横轴上只画带误差的点，没有线能表示此处缺失，仍按点计数。
    point_needs_y = recipe.family != "trend" or (recipe.why == "points_err" and len(recipe.y) == 1)
    covered = {c.column for c in recipe.cells}
    # 横轴列有处理规则时按**规则作用之后**的格子判：「取数字部分」取出了数的行画得出来，不算；「不画那几行」之后是空格，算没画
    applied = (
        adf.apply_cells(values.columns, values.rows, [c.args() for c in recipe.cells])[0]
        if x in covered
        else values.rows
    )
    for n, row in enumerate(values.rows):
        if keep_at is not None:
            level = row[keep_at].strip()
            if level and level not in kept:
                out.append(_unplotted(values, n, recipe.keep_column, GROUP_NOT_SELECTED))
                continue
        if x is not None:
            cell = applied[n][idx[x]]
            if values.per_column[x].kind == "date":
                ok = adf.parse_when(cell) is not None
            else:
                ok = adf.parse_cell(cell)[0] == "numeric"
            if not ok:
                out.append(_unplotted(values, n, x, "x_not_a_value"))
                continue
        empty = next(((c, why) for c, why in keys if not row[idx[c]].strip()), None)
        if empty is not None:
            out.append(_unplotted(values, n, *empty))
            continue
        if (
            values.sections == "sparse_series"
            and recipe.family == "trend"
            and recipe.why == "scatter"
        ):
            # 一条曲线在这一行缺点，另一条仍有数，不算整行漏画。两条都没数时按来源行报一次。
            if not any(adf.parse_cell(row[idx[c]])[0] == "numeric" for c in recipe.y):
                out.append(_unplotted(values, n, recipe.y[0], "y_missing"))
            continue
        for yi, y in enumerate((*recipe.y, *((recipe.color,) if recipe.color else ()))):
            if y in covered:
                continue
            kind = adf.parse_cell(row[idx[y]])[0]
            if kind == "text" or (
                kind == "empty"
                and (
                    (values.sections == "depth_profile" and y == values.columns[1])
                    or (values.sections == "station_profiles" and y == values.section_details[3])
                )
            ):
                out.append(_unplotted(values, n, y, "not_a_number"))
                break  # 每行只记一条：同一行多个 y 都是文字时记第一个，条数 = 行数（不是文字格数）
            elif kind != "numeric" and point_needs_y:
                if yi > 0 and recipe.family == "comparison":
                    continue  # 排序点图的第 2、3 个数值列在这一名字上是空的：只是少一个颜色的点，这一行仍画着（第一列才定这一行有没有位置）
                out.append(_unplotted(values, n, y, "y_missing"))
                break
    return out


def _unplotted(values: adf.DataSummary, n: int, column: str, reason: str) -> dict:
    item = {"row": values.row_number(n), "column": column, "reason": reason}
    src = values.row_source(n)
    if src is not None:  # 合画：行号是那一份自己的文件行号，要带上是哪一份
        item["file"] = src
    return item


def reduced_of(values: adf.DataSummary, recipe) -> dict | None:
    """大表：`{"rows": 整表行数, "kept": 缩减后画出的行数}`（缩减结果在 `large_reduce` 的缓存里，不再读文件）；小表 None。"""
    if values.large is None:
        return None
    _rows, info = tpl.large_reduce(values, recipe)
    return {"rows": info["rows"], "kept": info["kept"]}


def cell_stats(values: adf.DataSummary, recipe) -> list[dict]:
    """处理规则实际作用了多少格（`[{column, mode, ignored, extracted, mapped}]`），统计与脚本里套规则用的是同一个 `adf.apply_cells`。"""
    if not recipe.cells:
        return []
    return adf.apply_cells(values.columns, values.rows, [c.args() for c in recipe.cells])[2]


# =========================================================================== 候选渲染
@dataclass
class _Rendered:
    png: Path | None = None
    manifest: dict | None = None
    reason: str | None = None
    fallback: bool = False  # 项目自己的解释器没画成、回退到默认链条才画成的（诊断用，不给界面文案）
    #: 画出来的文字里还有字形画不出（manifest 元素的 `glyphs_missing` 非空）：图上会是方框，界面据此在图下写一句
    glyphs_missing: bool = False


def _has_missing_glyphs(manifest: dict | None) -> bool:
    """manifest 里任何一段文字报了 `glyphs_missing`（引擎按真正解析到的字体链逐字核过的缺字，不是按字体名猜的）。"""
    return any(
        bool(el.get("glyphs_missing"))
        for el in (manifest or {}).get("elements", [])
        if isinstance(el, dict)
    )


def _reason_for_error(err: dict) -> str:
    code = str(err.get("code") or "")
    cause = str((err.get("params") or {}).get("worker_code") or "")
    if "timeout" in code or "timeout" in cause:
        return "candidate_timeout"
    if ai_figure_edit.tripped_write_roots(code, cause):
        return "candidate_write_blocked"
    return "candidate_render_failed"


def _project_pin(root: Path):
    """项目**此刻已经定下来**的解释器（`pool.peek_worker_python`：纯读，不起进程、不体检、不触发依赖流程）；没有 → None（走默认链条）。"""
    try:
        got = pool.peek_worker_python(root)
    except Exception:  # noqa: BLE001 —— 读不出来就当没有
        return None
    return pool.EnvironmentDecision(python=got[0], source=got[1]) if got else None


def _render_one(sdir: Path, rel: str, stem: str, thumb: Path, pin=None) -> _Rendered:
    """先用项目渲染本来会用的解释器（`pin`，safe 档）画；起不来 / 缺 matplotlib / 画不出就**静默**回退到默认链条再画一次
    （不报错、不装依赖）；超时与写入被拦不回退（换解释器救不了）。两条都不行才是这个备选的失败原因。"""
    if pin is not None:
        with pool.pinned_interpreter(str(sdir), pin):
            out = _render_attempt(sdir, rel, stem, thumb)
        if out.png is not None or out.reason in ("candidate_timeout", "candidate_write_blocked"):
            return out
        retry = _render_attempt(sdir, rel, stem, thumb)
        retry.fallback = retry.png is not None
        return retry
    return _render_attempt(sdir, rel, stem, thumb)


def _render_attempt(sdir: Path, rel: str, stem: str, thumb: Path) -> _Rendered:
    """在候选目录这个小项目里用 safe worker 真跑一遍 `rel`，取 manifest 与 PNG 缩略图。**必有超时**（探测与 `render_png` 走 worker 池
    的请求超时）；返回前一定退役这条 worker（状态未知的不复用、kill 后 reap 由池负责）。"""
    roots = (str(sdir),)
    worker_key_args = (rel, str(sdir))
    try:
        result = probe.probe(str(sdir), rel, entries=["main"], write_roots=roots)
        err = result.get("error")
        if err:
            return _Rendered(reason=_reason_for_error(err))
        if list(result.get("stems") or []) != [stem]:
            return _Rendered(reason="candidate_render_failed")
        worker = pool.peek(*worker_key_args, write_roots=roots)
        if worker is None:
            return _Rendered(reason="candidate_render_failed")
        try:
            man = json.loads(
                Path(figcapture.usable_preview_path(worker.out_dir, stem, ".json")).read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, ValueError):
            return _Rendered(reason="candidate_render_failed")
        try:
            src = Path(worker.render_png(stem, THUMB_WIDTH_PX))
            if src.is_symlink() or not src.is_file() or src.stat().st_size > MAX_THUMB_BYTES:
                return _Rendered(manifest=man, reason="candidate_thumbnail_failed")
            thumb.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, thumb)
        except Exception:  # noqa: BLE001 —— 取不到缩略图只少一张卡
            return _Rendered(manifest=man, reason="candidate_thumbnail_failed")
        return _Rendered(png=thumb, manifest=man)
    except Exception as exc:  # noqa: BLE001 —— 单个备选的任何意外只少一张卡
        code = str(getattr(exc, "code", "") or type(exc).__name__)
        LOG.info("数据出图候选渲染失败：%s", code)
        return _Rendered(
            reason="candidate_timeout" if "timeout" in code.lower() else "candidate_render_failed"
        )
    finally:
        try:
            pool.invalidate(rel, str(sdir), None, only_run=True, force=True, write_roots=roots)
        except Exception:  # noqa: BLE001 —— 退役失败不改变结论；池按 LRU 淘汰
            LOG.warning("数据出图候选渲染后 worker 退役失败", exc_info=True)


def _stage_table(sdir: Path, source: Path, table_rel: str, tracked: bool = False) -> None:
    """把选中的那一张数据文件的**字节副本**放进候选目录（布局与将来落盘后相同）。只复制不链接；源文件只读。"""
    dest = sdir.joinpath(*PurePosixPath(normalize_rel(table_rel)).parts)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if tracked and progress.active():
        # 大表副本按块复制：每块记字节进度并查取消（`shutil.copyfile` 一口气拷 500 MB 不能中途停）。取消 / 出错由调用方删整个会话目录
        total = source.stat().st_size
        done = 0
        with source.open("rb") as src, dest.open("wb") as out:
            for chunk in iter(lambda: src.read(8 * 1024 * 1024), b""):
                out.write(chunk)
                done += len(chunk)
                progress.tick("stage", done, total)
        shutil.copystat(source, dest)
        return
    shutil.copyfile(source, dest)


@dataclass
class _Planned:
    """一个备选的渲染素材（脚本与公共模块已写进候选目录）；`bad` 非空 = 模板不认这个配方，不渲染。"""

    n: int
    stem: str
    recipe: recipe_mod.FigureRecipe
    bad: str | None
    expected: list


def _plan_candidates(
    sdir: Path,
    entry: adf.TableEntry,
    values: adf.DataSummary,
    recipes: list[recipe_mod.FigureRecipe],
    style: dict | None = None,
) -> list[_Planned]:
    """每个备选出脚本 + 公共模块写进候选目录、算期望指纹。**不渲染**（便宜，毫秒级）。"""
    figures = sdir / "tavotto_figures"
    figures.mkdir(parents=True, exist_ok=True)
    data_rel = script_data_rel(entry.path)
    plan: list[_Planned] = []
    if values.large is not None:
        progress.set_passes("reduce", max(1, tpl.large_reduce_pending(values, recipes)))
    for n, recipe in enumerate(recipes, start=1):
        stem = f"cand_{n}"
        try:
            rendered = tpl.render_recipe_script(
                entry,
                recipe,
                data_rel=data_rel,
                stem=stem,
                style=style,
                fits=tpl.fit_report(values, recipe),
            )
            expected = tpl.expected_fingerprints(values, recipe)
        except tpl.TemplateError:
            plan.append(_Planned(n, stem, recipe, "candidate_template_unsupported", []))
            continue
        except tpl.LargeRuleError as exc:  # 大表：整表流过才知道的资格判据没过（折线的 x 重复 / 没排序等），码与小表上同一条规则一致
            plan.append(_Planned(n, stem, recipe, exc.code, []))
            continue
        (figures / rendered.runtime_name).write_bytes(rendered.runtime)
        (figures / f"{stem}.py").write_text(rendered.script, encoding="utf-8")
        plan.append(_Planned(n, stem, recipe, None, expected))
    return plan


def _render_planned(
    sdir: Path, stem: str, n: int, expected: list, pin=None
) -> tuple[str | None, Path | None, bool, bool]:
    """画一个备选 → `(剔除原因 | None, 缩略图, 是否回退过解释器, 图上是否还有画不出的字)`：真渲染 + 数据指纹对拍（画出来的数据与文件对不上就剔除）。"""
    out = _render_one(sdir, f"tavotto_figures/{stem}.py", stem, sdir / "thumbs" / f"{n}.png", pin)
    reason = out.reason
    if reason is None and out.manifest is not None:
        checks = figureverify.data_matches_expected(out.manifest, expected, stage="precommit")
        if any(c.verdict == "failed" for c in checks):
            reason = "candidate_fingerprint_mismatch"
    return reason, out.png, out.fallback, _has_missing_glyphs(out.manifest)


def _render_candidates(
    sdir: Path,
    entry: adf.TableEntry,
    values: adf.DataSummary,
    recipes: list[recipe_mod.FigureRecipe],
    pin=None,
    style: dict | None = None,
) -> list[tuple[recipe_mod.FigureRecipe, dict | None, str | None, Path | None, bool, bool]]:
    """每个备选 → `(配方, 覆盖情况, 剔除原因 | None, 缩略图, 是否回退过解释器, 图上是否还有画不出的字)`。覆盖情况 = `fingerprint_coverage`；剔除原因在 `DROP_REASONS` 里。"""
    plan = _plan_candidates(sdir, entry, values, recipes, style)

    def work(p: _Planned):
        if p.bad:
            return p.recipe, None, p.bad, None, False, False
        reason, png, fb, gaps = _render_planned(sdir, p.stem, p.n, p.expected, pin)
        return (
            p.recipe,
            tpl.fingerprint_coverage(p.recipe, expected=p.expected).to_dict(),
            reason,
            png,
            fb,
            gaps,
        )

    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as ex:
        return list(ex.map(work, plan))


class _PriorityGate:
    """限流的闸：同时最多 `slots` 个在里面；空位出现时，等着的里**序号最小的先进**（同序号先到先进）。
    懒渲染用它让推荐那张（序号 1）永远排在前面，不被同时发出的别的取图抢走空位。"""

    def __init__(self, slots: int):
        self._cv = threading.Condition()
        self._free = slots
        self._waiting: list[tuple[int, int]] = []
        self._seq = 0

    def __call__(self, priority: int):
        return _GateSlot(self, priority)

    def acquire(self, priority: int) -> None:
        with self._cv:
            self._seq += 1
            me = (priority, self._seq)
            self._waiting.append(me)
            while not (self._free > 0 and min(self._waiting) == me):
                self._cv.wait()
            self._waiting.remove(me)
            self._free -= 1
            self._cv.notify_all()

    def release(self) -> None:
        with self._cv:
            self._free += 1
            self._cv.notify_all()


class _GateSlot:
    def __init__(self, gate: _PriorityGate, priority: int):
        self._gate, self._priority = gate, priority

    def __enter__(self):
        self._gate.acquire(self._priority)

    def __exit__(self, *exc):
        self._gate.release()


#: 懒渲染时全进程同时在画的缩略图上限（取图请求各占一条 Flask 线程；超出的排队，推荐那张优先）
_RENDER_SLOTS = _PriorityGate(MAX_PARALLEL)


def ensure_thumbnail(project: str, session_id: str, item_id: str) -> Path:
    """取图（懒渲染的唯一画图入口）：该项还没画就在这里画并等它画完；同一项并发取图只画一次（项上的锁），后来的等到状态落定。
    画失败 → `ProposeError("propose_thumbnail_failed", params={"reason": 码})`（结果记在项上，再取不重画）。
    已画好（含旧模式出的）直接回路径。"""
    sess, item = get_item(project, session_id, item_id)
    if item.state == "pending":
        with item.lock:
            if item.state == "pending":
                if sess.large:
                    progress.enter(
                        "render"
                    )  # worker 里读 + 缩减 + 画图：没有字节进度，如实标「不确定」
                _finish_lazy_item(sess, item)
    if item.state == "failed":
        raise ProposeError("propose_thumbnail_failed", params={"reason": item.reason})
    return thumbnail_path(project, session_id, item_id)


def thumbnail_facts(project: str, session_id: str, item_id: str) -> dict:
    """缩略图已画好之后才有的事实（只读，不渲染）：`{glyphs_missing}`。没画好（`pending` / `failed`）= False。"""
    _sess, item = get_item(project, session_id, item_id)
    return {"glyphs_missing": bool(item.state == "ready" and item.glyphs_missing)}


def _finish_lazy_item(sess: Session, item: Item) -> None:
    with _RENDER_SLOTS(item.n):
        pin = _project_pin(sess.root) if sess.root is not None else None
        reason, png, fb, gaps = "candidate_render_failed", None, False, False
        # 失败结果会记在项上、不再重画，所以 `candidate_render_failed` 这种可能是瞬时的（池在内存吃紧时回收了刚起的 worker）失败先重试一次；
        # 超时 / 写入被拦 / 指纹对不上是确定的结论，不重试
        for _attempt in range(2):
            try:
                reason, png, fb, gaps = _render_planned(
                    sess.dir, item.stem or "", item.n, item.expected, pin
                )
            except Exception:  # noqa: BLE001 —— 任何意外都只是这一张画不出
                LOG.info("数据出图候选懒渲染意外失败", exc_info=True)
                reason, png, fb, gaps = "candidate_render_failed", None, False, False
            if reason != "candidate_render_failed":
                break
    item.fallback = fb
    item.glyphs_missing = gaps
    if reason is None and png is not None:
        item.thumb = png
        item.state = "ready"
    else:
        item.reason = reason or "candidate_render_failed"
        item.state = "failed"
        LOG.info(
            "数据出图候选缩略图失败：%s（%s）", item.reason, item.code
        )  # 只记稳定码与画法码，不记列名 / 路径


# =========================================================================== 出备选
def with_explicit_table(
    profile: adf.FolderProfile,
    folder: Path,
    table: str | None,
    sheet: str | None,
    header_rows: dict[str, int] | None = None,
    region: str | None = None,
) -> adf.FolderProfile:
    """用户**显式选中**的表（含指定工作表）不受发现预算（`MAX_PROFILE_TABLES`）限制：不在截断后的 profile 里就单独读一份摘要并补进去。
    只认发现遍历实际列得出的文件（所选数据文件夹内、链接不跟随、隐藏项与剪枝目录不读、表格后缀）、只读。
    不满足就原样返回（随后 `pick_table` 报 `table_not_found`）；文件本身读不了抛 `DataSourceError`（稳定码）。
    `region`（ADR 0249 第 3 期）：只读点名的那一块，**换掉** profile 里这份文件（这张工作表）原来的摘要（整表读法读出来的不是这一块）；
    `header_rows` 点名了这张表的表头行同理：profile 里缓存的摘要（XLSX 读法不带表头行）不算数，按点名的行重读并替换。"""
    if not table:
        return profile
    explicit_header = (header_rows or {}).get(table) is not None
    if (
        region is None
        and not explicit_header
        and any(t.path == table and (sheet is None or t.sheet == sheet) for t in profile.tables)
    ):
        return profile
    # 不拿请求里的字符串拼路径：用发现时的同一次遍历（`discover.walk_files`：隐藏 / `PRUNE_DIRS` 剪枝、不进链接目录、
    # 不列链接文件）把文件夹里的表列出来，只认其中**逐字相等**的那一项，路径取自遍历结果。于是规则与发现天然一致，
    # 文件夹外、链接、隐藏项、非表格后缀都落不进来。
    found, _ = adf.walk_data_files(folder, legacy=False, scan_max=adf.PROFILE_SCAN_MAX, want=table)
    rel = next(
        (f[0] for f in found if f[0] == table and not Path(f[0]).name.startswith("~$")), None
    )
    if rel is None:
        return profile
    header_row = (header_rows or {}).get(rel)
    if region is not None and header_row is None:
        # 块的第一格是图号（`Figure 6B`）、第二格才是列名：与列出这一块时读到的是同一行表头
        header_row = layout_mod.titled_header(folder / PurePosixPath(rel), sheet, region)
    values = adf.inspect_data_source(
        folder / PurePosixPath(rel),
        sheet,
        v2=True,
        header_row=header_row,
        allow_large=True,
        region=region,
    )
    summary = replace(
        values,
        rows=[],
        row_numbers=[],
        row_count=values.row_count if values.large is not None else len(values.rows),
    )
    entry = adf.TableEntry(rel, values.sheet, False, summary)
    kept = profile.tables
    if region is not None or explicit_header:
        kept = tuple(t for t in kept if not (t.path == rel and t.sheet == values.sheet))
    return adf.FolderProfile(
        (*kept, entry), profile.skipped, profile.truncated, profile.truncated_reason
    )


def _table_for_values(
    root_folder: Path, entry: adf.TableEntry, region: str | None = None
) -> adf.DataSummary:
    # 同一读法：表头行取摘要里实际用的那一行（预览 / 资格判定 / 脚本读出来的是同一张表）
    if entry.summary.large is not None:
        return entry.summary  # 大表：概览那一遍扫描就是整表摘要（没有行数据），不再整份扫第二遍
    return adf.inspect_data_source(
        root_folder / PurePosixPath(entry.path),
        entry.sheet,
        v2=True,
        header_row=entry.summary.header_line,
        allow_large=True,
        region=region,
    )


def _recipe_key(rec: recipe_mod.FigureRecipe) -> str:
    return json.dumps({k: v for k, v in rec.to_dict().items() if k != "why"}, sort_keys=True)


def _split_column(rec: recipe_mod.FigureRecipe, splittable: tuple[str, ...]) -> str:
    """「按某列再分开」那一张实际用来拆的列：配方里（分面 / 分组 / 横轴）真用到的那个可拆分列；都没用到才退回第一个。"""
    used = [c for c in (rec.facet, rec.group, rec.x) if c]
    return next((c for c in used if c in splittable), splittable[0])


def _with_file_only_variants(
    res, merged, values, confirmed, hint, picks, rules
) -> recipe_mod.Candidates:
    """合画且文件里**原本就有**在文件内取多个值的分组列（`MergeSpec.splittable`）：除了现状的画法（按文件上色、再按那一列拆开 / 分面），
    再给一份**只按文件比较**的（把那些列当不存在重新出一遍备选）。两份各自走完整的 `default_candidates`（同一套校验与排序），这里只负责并起来：
    现状的顺序不变（推荐仍是它的第一张），每张后面紧跟它只按文件比较的那一张；两种画法画出来一样的（配方除 `why` 外逐项相同）只留一张、不加标记。
    成对的两张各自带上 `Candidate.variant`；返回并好的 `Candidates`。"""
    if any(c.recipe.err is not None for c in res.items):
        # 已汇总的表（每个位置一行 + 现成误差列）：「只按文件比较」会对各组的汇总值再算一次均值 ± 误差 / 分布（G-053），不给这一对
        return res
    keep = {k: n for k, n in merged.summary.groups.items() if k not in merged.merge.splittable}
    entry_b = replace(merged, summary=replace(merged.summary, groups=keep))
    res_b = recipe_mod.default_candidates(
        adf.FolderProfile((entry_b,), (), False, None),
        table=entry_b.path,
        sheet=entry_b.sheet,
        confirmed=confirmed,
        hint=hint,
        values=replace(values, groups=keep),
        picks=picks,
        cells=rules,
    )
    if not isinstance(res_b, recipe_mod.Candidates) or not res_b.items:
        return res
    seen = {_recipe_key(c.recipe) for c in res.items}
    only_b = [c for c in res_b.items if _recipe_key(c.recipe) not in seen]
    by_code = {c.code: c for c in only_b}
    splittable = merged.merge.splittable
    out: list[recipe_mod.Candidate] = []
    used: set[str] = set()
    for cand in res.items:
        twin = by_code.get(cand.code)
        if twin is None:
            out.append(cand)
            continue
        split = recipe_mod.CandidateVariant("split", _split_column(cand.recipe, splittable))
        out.append(replace(cand, variant=split))
        out.append(replace(twin, variant=recipe_mod.CandidateVariant("by_file")))
        used.add(cand.code)
    out += [
        c for c in only_b if c.code not in used
    ]  # 只有「只按文件」才画得出来的（现状那一边被剔除了）排在最后
    return replace(res, items=tuple(out))


#: 决定「怎么理解这张表」的回答键：另一种理解从头定这几项，其余回答（刻度、目的……）照用
_ROLE_KEYS = ("x", "y", "group", "wide", "x_measure", "axes", "group_keep")


def _with_asked_error(res: recipe_mod.Candidates, ans: dict) -> recipe_mod.Candidates:
    """用户点选了误差线 / 误差带画哪一种：换掉每个备选里「均值 ± 某种误差」的层（其余不动）。"""
    if ans.get("error") not in ERROR_SUMMARY:
        return res
    # 合画成对的标记长在候选上（`Candidate.variant`），`replace` 换配方时跟着走
    swapped = [replace(c, recipe=with_error_summary(c.recipe, ans["error"])) for c in res.items]
    return replace(res, items=tuple(swapped))


def _picked_columns(ans: dict) -> frozenset[str]:
    """用户在右栏亲手选的列（`answers.axes`）；模型建议的不算。"""
    if ans.get("axes") != "user":
        return frozenset()
    named = (ans.get(k) for k in ("x", "y", "group", "color"))
    return frozenset(c for v in named for c in (v if isinstance(v, list) else [v]) if c)


def _as_asked(res: recipe_mod.Candidates, ans: dict, hint: str, profile, values):
    """按用户点选（与那句话里明说的）调整一批备选：误差线种类、看图目的的顺序、热图优先、参考图的画法。返回 `(备选, 看图目的, 参考图做到了什么)`。
    推荐那一批与另一种理解那一批走同一份：点小图换过去时回答原样带着，换出来的推荐就得是小图上那一张。"""
    res = _with_asked_error(res, ans)
    # 看图目的：只重排（纯排列，不新增 / 不复活备选）；没点 `answers.purpose` 时是恒等，只多响应里的 `purpose` 一项
    # 没点时看那句话里有没有明说（目前只认「看分布」，`said_purpose`）；明说的与点选同一档
    # 排前面的是哪几种画法可以来自线上内容（ADR 0257）；能动什么由 `usable_order` 把关
    online = onlinecontent.recommend_order()
    order = purpose_mod.usable_order(online[1]) if online else purpose_mod.BUILTIN_ORDER
    purpose = purpose_mod.resolve(
        res.items, ans.get("purpose") or purpose_mod.said_purpose(hint), order
    )
    if online and purpose.source == "user":
        purpose = replace(purpose, order_rev=online[0])
    res = replace(res, items=purpose.items)
    # 话里明说热图 / 矩阵：热图排第一（ADR 0178 修订 2026-12-15），由那句话推出的看图目的不再把它挤下去（Codex #2963）；
    # 用户在界面上点选的目的更晚、更明确，仍按点选的排
    if not ans.get("purpose") and purpose_mod.said_heatmap(hint):
        heat = [c for c in res.items if c.code == "heatmap"]
        if heat:
            res = replace(res, items=(*heat, *(c for c in res.items if c.code != "heatmap")))
    looked = None
    if ans.get("look") is not None and res.items:  # 用户给了参考图：同种画法排第一，压过上面几条
        res, looked = look_mod.apply(
            profile,
            res,
            look_mod.parse(ans["look"]),
            values=values,
            base_palette=tpl.PALETTE,
            error_asked=ans.get("error") in ERROR_SUMMARY,
            linear=frozenset(a for a in "xy" if ans.get(f"{a}_scale") == "linear"),
            signif=ans.get("signif"),
            named=_picked_columns(ans),
        )
        res = _with_asked_error(res, ans)  # 参考图换画法时图层是新写的：用户点的那一种再套一遍
        if purpose.source == "user" and looked["matched"]:
            # 给了参考图之后又点了看图目的（前端加图时会去掉旧的目的）：目的更晚，按它排；第一张因此换了就不再说「按参考图画」
            first = res.items[0]
            res = replace(res, items=purpose_mod.reorder(res.items, purpose.code, order))
            if res.items[0] is not first:
                looked = {**looked, "matched": False, "unmet": ["chart"]}
    return res, purpose, looked


def _sem_reading(res, profile, chosen, values, confirmed, hint, picks, rules, asked, ans, plain):
    """名字有歧义的 SEM 列按另一种含义画的那一张：默认按测量值画时给「是标准误」；按标准误画着时（点出来的或话里说的）给「按测量值画」。
    没有歧义 / 这种理解画不出来 = None。"""
    picks = {k: v for k, v in picks.items() if k != "sem"}
    if plain is not None:
        profile, values = plain
        # 话里说了要误差线时，「换回」必须带上 `sem=measure`，不然那句话又把它认回去
        said = recipe_mod.said_sem_error(hint)
        code, answers = "columns", {"sem": "measure"} if said else {}
        # 主循环替这张图自动填的角色（按「SEM 是误差」填的）不带过来：点它时发出的只有用户自己给过的回答，
        # 预览要和点完的结果同一套列
        picks = {k: v for k, v in picks.items() if k not in _ROLE_KEYS or k in asked}
        picks = picks | {"sem": "measure"}
    else:
        found = recipe_mod.ambiguous_sem_columns(values)
        said = adf._mentioned(hint or "", values.columns)
        if not found or any(c in said and mate in said for c, mate in found):
            return None  # 话里点名了要画这两列
        profile = recipe_mod.profile_with_sem_errors(profile, chosen)
        values = recipe_mod.with_sem_errors(values)
        code, answers = "sem_error", {"sem": "error"}
        drop = ("y", "wide", "axes", "color")
        picks = {k: v for k, v in picks.items() if k not in drop} | answers
    alt = _settled(profile, chosen, values, confirmed, hint, picks, rules)
    if alt is None:
        return None
    first = _as_asked(alt, ans, hint, profile, values)[0].items[0]
    if (code == "sem_error" and first.recipe.err is None) or _recipe_key(first.recipe) in {
        _recipe_key(c.recipe) for c in res.items if code == "columns"
    }:
        return None
    return replace(first, reading=recipe_mod.Reading(code, answers))


def _settled(profile, chosen, values, confirmed, hint, picks, rules):
    """与出备选的主循环同一条路：问到哪个角色就取「不确定」，直到出备选；出不了 = None。"""
    for _ in range(len(_ROLE_KEYS) + 1):
        alt = recipe_mod.default_candidates(
            profile,
            table=chosen.path,
            sheet=chosen.sheet,
            confirmed=confirmed,
            hint=hint,
            values=values,
            picks=picks,
            cells=rules,
        )
        if not isinstance(alt, recipe_mod.NeedsChoice) or alt.unsure is None:
            break
        picks = {**picks, **confirmed_from(dict(alt.unsure.answer))[1]}
    return alt if isinstance(alt, recipe_mod.Candidates) and alt.items else None


def _with_other_reading(
    res, profile, chosen, values, confirmed, hint, picks, rules, asked, ans, plain=None
):
    """SEM 的含义（`_sem_reading`）排第二，其余的理解（`_with_role_readings`）照旧。"""
    out = _with_role_readings(
        res, profile, chosen, values, confirmed, hint, picks, rules, asked, ans
    )
    if values.large is not None or not values.rows or rules:
        return out
    sem = _sem_reading(
        res, profile, chosen, values, confirmed, hint, picks, rules, asked, ans, plain
    )
    if sem is None:
        return out
    # 两张「换回默认」画的是同一件事，只留 SEM 的那张；同一张图已在备选里时以带说明的为准
    key = _recipe_key(sem.recipe)
    rest = [
        c
        for c in out.items[1:]
        if _recipe_key(c.recipe) != key
        and not (c.reading is not None and c.reading.code == sem.reading.code)
    ]
    return replace(out, items=(out.items[0], sem, *rest))


def _with_role_readings(res, profile, chosen, values, confirmed, hint, picks, rules, asked, ans):
    """横轴 / 纵轴是规则猜的（`asked` = 调用方原本给的回答里没有 x / y / 分组 / 排布）时，把别的说得通的理解各画一张首选图，紧跟在推荐后面，
    `reading` 标明是哪一种（`READINGS`）与点它时该换成的回答。已经换成其中一种时反过来给一张规则默认的，好换回去。推荐的那一张不变。"""
    if values.sections:
        # 读表时已用表段、标题或统计量确定了列的含义。首列可能是实验条件，不能再自动拿它拟合其它列。
        return res
    if values.large is not None or not values.rows or rules:
        return res
    top = res.items[0].recipe
    if top.family == "matrix" and res.items[0].quantity is not None:
        # 各指标已分别成图。按第一列另猜一张会把同一组的两个指标挑出来做回归。
        return res
    # 用户切换读法时保留换回默认的入口。只有自动猜测时，才按推荐本身的结构证据限制改派。
    automatic = not any(k in asked for k in ("x", "y", "group", "wide", "x_measure"))
    if automatic and (
        recipe_mod.reading_axes_fixed(values, res.items[0])
        or any(c.code == "scatter_identity" for c in res.items)
    ):
        return res
    keep = {k: v for k, v in picks.items() if k not in _ROLE_KEYS}
    found: list[tuple[str, dict, dict]] = []  # (哪一种, 点它时的回答, 出图用的 picks)
    first = recipe_mod.first_as_result(values, ())
    if asked.get("wide") == "groups" and recipe_mod.wide_groups(values):
        found.append(("columns", {}, {}))
    elif first is not None and asked.get("y") == first:
        if not any(k in asked for k in ("x", "group", "wide")):
            # 换回规则默认的那一张：列名说自己是组的表，默认就是「每列是一组」
            found.append(("groups" if recipe_mod.named_groups(values) else "columns", {}, {}))
    elif automatic and top.stack and (cols := recipe_mod.named_groups(values)):
        # 每列一组的表仍可按列选时，列出实际用的那几列；编号列不当横轴。
        by_col = {"x": cols[0], "y": list(cols[1:4])}
        found.append(("columns", by_col, by_col))
        if first is not None and recipe_mod.named_groups(values, unnamed=False) is None:
            # 只是看不出横轴、名字没说自己是组：第一列仍可能是结果，这种理解照旧给一张
            found.append(("first_result", {"y": first}, {"y": first}))
    elif automatic:
        if recipe_mod.groups_reading(values):
            found.append(("groups", {"wide": "groups"}, {"wide": "groups"}))
        if first is not None and first not in top.y:
            found.append(("first_result", {"y": first}, {"y": first}))
    seen = {_recipe_key(c.recipe) for c in res.items}
    extra = []
    for code, answers, other in found:
        alt = _settled(profile, chosen, values, confirmed, hint, {**keep, **other}, rules)
        if alt is None:
            continue
        first_item = _as_asked(alt, ans, hint, profile, values)[0].items[0]
        key = _recipe_key(first_item.recipe)
        if key in seen:
            continue
        seen.add(key)
        extra.append(replace(first_item, reading=recipe_mod.Reading(code, answers)))
    head, *rest_items = res.items
    return replace(res, items=(head, *extra, *rest_items))


def _read_merged(
    root: Path,
    folder_path: Path,
    folder_rel: str,
    tables: list[tuple[str, str | None]],
    hrows: dict[str, int],
    table_rows: list[int | None] | None = None,
) -> tuple[merge_mod.MergedEntry, adf.DataSummary, Path, str] | str:
    """合画：逐份按单份的读法读（用户指定的表头行按文件各管各的）→ 要求列名集合与顺序一致 → 拼成一张逻辑表。
    返回 `(拼好的条目, 带行数据的摘要, 落点目录, 落点的项目相对路径)`；某份不是所选文件夹里发现遍历认得的表 → 原因码 `table_not_found`
    （与单份指名一张不存在的表同一形状）；读不了 / 没认准表头沿用单份的 `DataSourceError`；列名不一致 `tables_columns_differ`；
    合计字节超 `MAX_TOTAL_BYTES` 沿用 `data_too_large`。只读，不往任何地方写。"""
    # 与 `with_explicit_table` 同一条规则：只认发现遍历实际列得出的文件，路径取自遍历结果（隐藏 / 剪枝 / 链接 / 非表格后缀都落不进来）
    found, _ = adf.walk_data_files(folder_path, legacy=False, scan_max=adf.PROFILE_SCAN_MAX)
    known = {f[0] for f in found if not Path(f[0]).name.startswith("~$")}
    rels: list[str] = []
    summaries: list[adf.DataSummary] = []
    seen: set[tuple[str, str | None]] = set()
    total = 0
    for i, (path, sheet) in enumerate(tables):
        picked = table_rows[i] if table_rows else None
        try:
            rel = normalize_rel(path)
        except ValueError:
            raise adf.DataSourceError("data_path_outside_project") from None
        if rel not in known:
            return "table_not_found"
        values = adf.inspect_data_source(
            folder_path / PurePosixPath(rel),
            sheet,
            v2=True,
            header_row=hrows.get(rel) if picked is None else picked,
        )
        if (rel, values.sheet) in seen:  # 同一份（同文件同工作表）给了两次
            raise ProposeError("propose_input_invalid", "tables")
        if not any(
            r == rel for r in rels
        ):  # 同一个工作簿的几张表只算一次（候选目录里也只有一份副本）
            total += values.size
        seen.add((rel, values.sheet))
        if total > merge_mod.MAX_TOTAL_BYTES:
            raise adf.DataSourceError("data_too_large", str(total))
        rels.append(rel)
        summaries.append(values)
    try:
        merge_mod.check_same_columns(summaries)
        landing = merge_mod.common_parent(rels)
        labels = merge_mod.unique_labels([(r, v.sheet) for r, v in zip(rels, summaries)])
        sources = [
            merge_mod.Source(
                path=r,
                rel=merge_mod.rebase(r, landing),
                sheet=v.sheet,
                label=lab,
                sha256=v.sha256,
                size=v.size,
                header_line=v.header_line,
            )
            for r, v, lab in zip(rels, summaries, labels, strict=True)
        ]
        entry, values = merge_mod.build(sources, summaries, landing)
    except merge_mod.MergeError as exc:
        raise ProposeError(exc.code, params=exc.params) from None
    landing_rel = "/".join(p for p in (folder_rel, landing) if p)
    real = datalink.resolve(root, landing_rel)
    if real is None or not Path(real).is_dir():
        raise adf.DataSourceError("data_path_outside_project")
    return entry, values, Path(real), landing_rel


def item_to_dict(sess: Session, item: Item, recommended: bool) -> dict:
    r = item.recipe
    bounds, lower = (
        adf.bin_error_names(r.x, r.err) if r.convention == "binned_errors" else (None, None)
    )
    if r.convention == "qualified_errors":
        lower = r.err.removesuffix(" +") + " -"
    # 逐通道分格时，group 是转长表的内部列，界面只显示原始测量列及对应的格号。
    panels = list(range(len(r.stack))) if r.channel_panels else list(r.panels)
    pairs = r.indexed_pairs
    by = r.stack_x if r.stack_factors else None  # 两个条件 × 表里的分组列：那一列是组别，不是横轴
    return {
        "id": item.id,
        "title_code": item.code,
        "why_code": item.code,
        "values": {
            "table": sess.merge.sources[0].path if sess.merge is not None else r.table,
            "sheet": r.sheet,
            "family": r.family,
            # 把列当分组：`y` 是被当分组的那几列（与响应里 `roles.y` 一致），配方里转换后的值 / 类别列是内部的，不对外；多一项 `stack` 标明
            "x": None if by else r.stack_x if r.stack else r.x,
            "y": list(r.stack or r.y),
            "group": by if r.stack else r.group,
            "facet": None if r.channel_panels else r.facet,
            "unit": r.unit,
            "layers": [layer.to_dict() for layer in r.layers],
            **({"bin_bounds": list(bounds)} if bounds else {}),
            **({"pairs": [list(pair) for pair in pairs]} if pairs else {}),
            # 平面分布图：用颜色表示的数值列（`x` / `y[0]` 是两个坐标）；别的备选没有这一项
            **({"color": r.color} if r.color is not None else {}),
            **({"stack": list(r.stack)} if r.stack and not r.stack_labels else {}),
            **(
                {"replicates": True}
                if r.stack_labels
                and not r.stack_err
                and not by
                and not r.channel_panels
                and not pairs
                else {}
            ),
            # 坐标刻度：线性是缺省，不写（别的响应逐字不变）
            **({"scale": r.scale} if r.scale != "linear" else {}),
            **({"panel_scales": list(r.panel_scales)} if r.panel_scales else {}),
            # 横过来画（名字在左、数值在横轴）：界面把数值列那一行写成「数值」
            **({"orient": r.orient} if r.orient == "h" else {}),
            # 只画分组列的几个水平（列名在响应的 `group_levels.column`）：这张图画的水平，按缺省顺序；没用到子集的备选没有这一项
            **({"group_keep": list(r.keep_levels)} if r.keep_levels else {}),
            # 上下分格：与 `y` 等长，每列画在第几格（0 起、自上而下）；不分格的备选没有这一项
            **({"panels": panels} if panels else {}),
            # 占比图（ADR 0178 修订 2026-12-15）：「整体」列 / 一根 100% 的柱；别的备选没有这两项
            **({"whole": r.whole} if r.whole is not None else {}),
            **({"one_whole": True} if r.one_whole else {}),
            **({"matrix_kind": r.matrix_kind} if r.matrix_kind is not None else {}),
        },
        "recommended": recommended,
        "coverage": item.coverage,
        "cells": item.cells,
        "unplotted": {
            "count": item.unplotted,
            "code": UNPLOTTED_CODE if item.unplotted else None,
        },
        "thumbnail_url": f"/api/ai/data-figure/thumbnail/{sess.id}/{item.id}",
        "thumbnail_status": item.state,
        **({"reduced": item.reduced} if item.reduced is not None else {}),
        # 有拟合线才有：每条线的截距 / 斜率 / n（描述性的最小二乘直线；对数轴那一维是 log10）
        **({"fits": item.fits} if item.fits else {}),
        **({"facts": item.facts} if item.facts is not None else {}),
        **({"series_facts": item.series_facts} if item.series_facts is not None else {}),
        # 有误差线 / 误差带才有：画的是哪一种（`sd` / `sem` / `ci95`）
        **({"error": error_of(r)} if error_of(r) is not None else {}),
        # 误差线从哪来（`column` 现成的误差列 / `computed` 用重复值算的）；取自列的另带列名与「列名自己说明了是哪一种」
        **({"error_source": error_source(r)} if error_source(r) is not None else {}),
        **({"error_lower_column": lower} if lower else {}),
        **({"error_column": r.err} if isinstance(r.err, str) and not r.stack_err else {}),
        **({"error_columns": item.error_columns} if item.error_columns else {}),
        **({"error_stated": True} if item.error_stated else {}),
        # 柱上叠了每个原始点（照参考图来画才会有）：说明不再写「点会藏在柱里」
        **({"bar_points": True} if {"bar", "jitter"} <= {ly.mark for ly in r.layers} else {}),
        # 算出来的误差线 / 带里 n < 2 因而没有误差线的位置（标签与图上一致）
        **({"error_missing_for": item.error_missing} if item.error_missing else {}),
        # 比较几组的图才有：能标显著性的位置，与此刻标上了几处
        **(
            {"signif": {"at": [list(p) for p in item.signif_at], "count": len(r.signif)}}
            if item.signif_at
            else {}
        ),
        **({"variant": item.variant} if sess.merge is not None and sess.merge.splittable else {}),
        **({"reading": item.reading} if item.reading is not None else {}),
        **({"quantity": item.quantity} if item.quantity is not None else {}),
        **({"why_not": item.why_not} if item.why_not is not None and not recommended else {}),
    }


def feedback_key_of(folder_rel: str, table: str | None, sheet: str | None, prepared=None) -> str:
    """「最近一次出图尝试」的表标识：**键的唯一定义**，出备选（`_note_feedback`）与提交（`feedback_key`）都从这里取——
    合画改基后（`_read_merged` 把文件夹换成落点目录、表路径换成改基后的路径）两边也是同一个键。只作内存里的键。"""
    if prepared is not None:
        return feedback_mod.table_key("prepared", prepared.session, prepared.cand_sid)
    return feedback_mod.table_key(folder_rel, table, sheet)


def feedback_key(sess: "Session") -> str:
    """候选会话（提交时）对应的表标识。"""
    return feedback_key_of(sess.folder_rel, sess.table, sess.sheet, sess.prepared)


def attach_context_sig(raw) -> str | None:
    """发送窗口带来的「表上下文」（`{table, sheet?}` | `{tables: [{path, sheet?}]}` | `{prepared}`，可带 `folder`）→ 请求签名（与出备选时登记用的同一个键，
    `attach_mod.request_sig`）。形状不对一律 None（不抛）。只做形状校验，不碰文件系统。"""
    if not isinstance(raw, dict) or not set(raw) <= {
        "folder",
        "table",
        "sheet",
        "tables",
        "prepared",
    }:
        return None
    try:
        folder = _text(raw.get("folder"), "folder", 1024)
        table = _text(raw.get("table"), "table")
        sheet = _text(raw.get("sheet"), "sheet")
        tabs = parse_tables(raw.get("tables"))
        prepared = _text(raw.get("prepared"), "prepared", 128)
    except Exception:  # noqa: BLE001 — 形状不对就是没有上下文
        return None
    if sum([table is not None, tabs is not None, prepared is not None]) != 1:  # 恰好指名一种读法
        return None
    return attach_mod.request_sig(folder, table, sheet, tabs, prepared)


def attach_failed_prepare_sid(raw) -> str | None:
    """发送窗口的表上下文恰好是 `{prepared: 会话号}`（可带 `folder`）时取出会话号，否则 None（不抛、不碰文件系统）。
    给整理失败 / 取消的会话用（`datafigattach.resolve` 的 `failed_sid`）；会话号只作内存会话表的键。"""
    if not isinstance(raw, dict) or not set(raw) <= {"folder", "prepared"}:
        return None
    try:
        _text(raw.get("folder"), "folder", 1024)
        return _text(raw.get("prepared"), "prepared", 128)
    except Exception:  # noqa: BLE001 — 形状不对就是没有
        return None


def _attach_files(seen: dict, prepared) -> tuple[list[tuple[str, str, int]], str | None]:
    """这次出备选读了哪几个项目内文件（项目相对路径、读表那一刻的 sha256 与字节数）与整理会话号——给诊断包的两个可选附件用
    （`datafigattach`，ADR 0231 二期）。读整理好的表取**原始来源文件**（整理出的表不单独附）；合画取各份文件；单份取这一张表所在的文件。"""

    def join(folder: str, path: str) -> str:
        return "/".join(p for p in (folder, path) if p)

    if prepared is not None:
        facts = prepared.facts
        try:
            return [(prepared.source_rel, facts["source_sha256"], int(facts["source_bytes"]))], str(
                prepared.session
            )
        except (KeyError, TypeError, ValueError):
            return [], str(prepared.session)
    if seen.get("merge_files"):
        return list(seen["merge_files"]), None
    chosen, values = seen.get("chosen"), seen.get("values")
    if chosen is None or values is None:
        return [], None
    return [(join(seen.get("folder_rel") or "", chosen.path), values.sha256, values.size)], None


def _note_feedback(project, folder_rel, response, seen, prepared, merged, req_sig=None) -> None:
    """把这一次 `propose` 的结局记进「最近一次出图尝试」，并在「这张表画不出」时发匿名统计（ADR 0231；任何意外都当没发生）。
    表标识 = 文件夹 + 表路径 + 工作表的哈希，只作内存里的键。**两件事互相独立**：记录受开关 `ai.data_figure.feedback` 管，
    匿名统计只受遥测同意管（`datafigsettle.nothing` 自己带「每表第一次」的内存键，不读那份记录）。"""
    try:
        chosen, values, res = seen.get("chosen"), seen.get("values"), seen.get("res")
        if chosen is not None or prepared is not None:
            key = feedback_key_of(
                folder_rel, getattr(chosen, "path", None), getattr(chosen, "sheet", None), prepared
            )
        else:
            key = feedback_mod.table_key(folder_rel, "*")
        try:
            settle_mod.nothing(
                project,
                key,
                response,
                values,
                prepared=prepared is not None,
                merged=merged,
                rounds=prepared.rounds if prepared is not None else 0,
            )
        except Exception:  # noqa: BLE001 - 统计不影响出备选
            LOG.debug("data figure result event failed", exc_info=True)
        if not feedback_mod.enabled():
            return
        items = getattr(res, "items", None) or ()
        recipe = items[0].recipe if items else None
        first_nothing = feedback_mod.note_propose(
            project,
            key,
            response,
            values,
            recipe=recipe,
            prepared=prepared is not None,
            merged=merged,
        )
        if prepared is not None:
            feedback_mod.ai_prepared(project, key, rounds=prepared.rounds)
        seen["first_nothing"] = first_nothing
        if req_sig is not None:
            files, prepare = _attach_files(seen, prepared)
            if files:
                attach_mod.register(project, req_sig, files, prepare=prepare)
    except Exception:  # noqa: BLE001 - 记不下不影响出备选
        LOG.debug("data feedback record failed", exc_info=True)


def _check_group_keep(ans: dict, values: adf.DataSummary) -> None:
    """`answers.group_keep` 读了表之后的核对（形状在 `parse_answers` 判过）：必须同时点名了分组列（`answers.group`）、那一列是「水平很多的分组列」
    （`recipe_mod.subset_pick_ok`：9–12 个水平的分组列，或 13–200 个水平且平均每水平至少两行的文字列）、每个水平都真在那一列里出现（去首尾空白后整格相同）。
    否则 `propose_input_invalid`（`params.key = "group_keep"`，不带水平名）。"""
    col = ans.get("group")
    if isinstance(col, str) and col not in ("none", "unsure"):
        if not recipe_mod.subset_pick_ok(values, col) or (
            len(ans["group_keep"]) > adf.MAX_KEEP_LEVELS
            or not all(adf.keep_name_ok(v) for v in ans["group_keep"])
        ):
            raise ProposeError("propose_input_invalid", "group_keep")
    else:
        # 横向排序点图（名字很多的标签列做类别横轴，ADR 0178 修订 2026-12-05）：没点名分组列时，被选的名字属于点名的横轴（`answers.x`）、
        # 没点名横轴时属于表里唯一一个「每行一个名字」的标签列
        x = ans.get("x")
        if isinstance(x, str) and x not in ("none", "unsure"):
            col = x
        elif len(values.labels) == 1:
            col = next(iter(values.labels))
        if (
            not isinstance(col, str)
            or col not in values.labels
            or len(ans["group_keep"])
            < adf.MIN_RANK_KEEP  # 排序至少要 2 个名字：1 个不会被悄悄换成别的图，如实回 400
        ):
            raise ProposeError("propose_input_invalid", "group_keep")
    at = values.columns.index(col)
    present = {r[at].strip() for r in values.rows}
    if any(v not in present for v in ans["group_keep"]):
        raise ProposeError("propose_input_invalid", "group_keep")


def _group_levels_of(
    res, values: adf.DataSummary, ans: dict, merged: bool, suggested
) -> dict | None:
    """响应里的 `group_levels`：子集成立（`res.roles.group_levels`，`recipe_mod.group_levels_info`）或点名的分组列被拒绝（`recipe_mod.group_rejection`：
    点名了、又没法按分组也没法按子集画的文字列——原来在 `suggested_answers` / 规则里被静默丢掉）；没有这件事 = None（响应里没有这一项）。"""
    got = (res.roles or {}).get("group_levels") if res is not None else None
    if got is not None:
        return got
    col = ans.get("group") if ans.get("group") not in (None, "none", "unsure") else suggested
    return recipe_mod.group_rejection(values, values, col, merged=merged)


def _fold_mount(kwargs: dict) -> tuple[dict, set[str]]:
    """关联的外部数据文件夹（`datalink`）：前端发的是清单里的路径（`@data/…`，folder 缺省 = 项目根）。出备选按「文件夹 + 相对文件夹的表」读，
    所以这里把「所有表都在 `@data/` 下、没给 folder」折成 `folder="@data"` + 去掉前缀的表路径（`header_rows` 的键同理）；返回折掉的相对路径集合，
    `_unfold` 在响应里把它们写回带前缀的样子，前端拿到的路径与它发出去的一致。混着项目内外的合画不折（按「找不到这张表」收场）。"""
    if kwargs.get("folder") or kwargs.get("prepared") is not None:
        return kwargs, set()
    table, tables = kwargs.get("table"), kwargs.get("tables")
    paths: list[str] = []
    if isinstance(table, str) and table:
        paths.append(table)
    elif isinstance(tables, list):
        for t in tables:
            if not isinstance(t, dict) or not isinstance(t.get("path"), str):
                return kwargs, set()
            paths.append(t["path"])
    if not paths:
        return kwargs, set()
    try:
        norm = [normalize_rel(x) for x in paths]
    except ValueError:
        return kwargs, set()
    if not all(datalink.is_mounted(n) and n != datalink.MOUNT for n in norm):
        return kwargs, set()
    cut = len(datalink.MOUNT) + 1
    out = dict(kwargs, folder=datalink.MOUNT)
    if isinstance(table, str) and table:
        out["table"] = normalize_rel(table)[cut:]
    elif isinstance(tables, list):
        out["tables"] = [dict(t, path=normalize_rel(t["path"])[cut:]) for t in tables]
    hr = kwargs.get("header_rows")
    if isinstance(hr, dict):
        folded = {}
        for k, v in hr.items():
            try:
                nk = normalize_rel(k) if isinstance(k, str) else k
            except ValueError:
                nk = k
            folded[
                nk[cut:]
                if isinstance(nk, str) and datalink.is_mounted(nk) and nk != datalink.MOUNT
                else k
            ] = v
        out["header_rows"] = folded
    return out, {n[cut:] for n in norm}


def _unfold(node, rels: set[str]):
    """响应里 `table` / `path` 恰好等于折掉的相对路径的字符串，写回 `@data/` 前缀（新结构，不动缓存里的那份）。"""
    if isinstance(node, dict):
        return {
            k: (
                f"{datalink.MOUNT}/{v}"
                if k in ("table", "path") and isinstance(v, str) and v in rels
                else _unfold(v, rels)
            )
            for k, v in node.items()
        }
    if isinstance(node, list):
        return [_unfold(v, rels) for v in node]
    return node


def propose(*args, **kwargs) -> dict:
    """出备选。关联的外部数据文件夹里的表：先折成「`@data` 文件夹 + 相对表路径」（`_fold_mount`），响应里路径再写回前缀；其余见 `_propose_folded`。"""
    kwargs, rels = _fold_mount(kwargs)
    out = _propose_folded(*args, **kwargs)
    return _unfold(out, rels) if rels else out


class _SuggestionFailed(Exception):
    """带着模型建议的画法（`prepared.roles`）一张也画不出。"""


def _propose_once_more(*args, **kwargs) -> dict:
    """模型建议只是默认值：照它画不出时去掉建议、按规则再出一次（用户自己选的照旧），不让有建议比没建议更糟。
    第一次的「画不出」不缓存、不记尝试、不发统计。建议的横轴被拒（`x_not_usable`，如名叫 Sample 的列）时不退：去掉它会把
    不同的样本并成一组来画，照旧如实说画不出。"""
    try:
        return _propose(*args, **kwargs)
    except _SuggestionFailed:
        return _propose(*args, **{**kwargs, "prepared": replace(kwargs["prepared"], roles={})})


def _propose_folded(*args, **kwargs) -> dict:
    """出备选（说明见 `_propose`）。读**已采用的表**（`prepared.table_bytes`）时，先把核验过的那份字节写进一个临时目录（`CANDIDATE_ROOT` 下、用完即删），
    出备选只读 / 复制这份，不再按项目里的路径读（路径可能在核验之后被换成链接）。"""
    prepared = kwargs.get("prepared")
    if prepared is None or prepared.table_bytes is None:
        return _propose_once_more(*args, **kwargs)
    tmp = CANDIDATE_ROOT / f"_table_{secrets.token_hex(8)}"
    tmp.mkdir(parents=True, exist_ok=False)
    try:
        path = tmp / "table.csv"
        path.write_bytes(prepared.table_bytes)
        return _propose_once_more(
            *args, **{**kwargs, "prepared": replace(prepared, table_path=path)}
        )
    finally:
        _rmtree(tmp)


def _propose(
    root: Path,
    *,
    project: str,
    folder: str | None,
    table: str | None = None,
    sheet: str | None = None,
    hint: str | None = None,
    answers=None,
    header_rows=None,
    client_request_id: str | None = None,
    render: str | None = None,
    user_text: str | None = None,
    tables=None,
    spec=None,
    font_range=None,
    understand=None,
    prepared: PreparedSource | None = None,
    region: str | None = None,
    agent_names: set | None = None,
) -> dict:
    """出备选。返回三选一：`{"kind": "ask", question_code, options, unsure}` / `{"kind": "candidates", session, items, dropped}` /
    `{"kind": "nothing", reasons}`。数据读不了（文件夹不存在 / 不在项目内）抛 `DataSourceError`（app 转 400 + 稳定码）。

    `render`：不给 / `"eager"` = 旧行为（缩略图在这一次里画完，渲染失败的备选不进列表，可能返回 `ask`）；`"lazy"` = **文字先到**：
    不渲染，每项 `thumbnail_status: "pending"`，缩略图在取图（`ensure_thumbnail`）时画；**永不返回 `ask`**——每个问题都用它的默认答案继续
    （选表 = 第一张、列角色 = 各问题的「不确定」默认、夹着文字格的数值列 = 不画那几行、表头行 = 读表猜的那一行），响应里说清用了什么
    （`defaults` / `header_row` / `roles` / `mixed_cells`），用户在面板上改了就把改动放进 `answers`（`y` / `x` / `group` 的列名或 `none`、
    `cells`）与 `header_rows` 重来。

    `tables`（合画，`[{path, sheet?}]`，2 到 `merge_mod.MAX_TABLES` 份；与 `table` 互斥）：几份列名相同的数据拼成一张逻辑表（`ai_data_merge`），
    加一列合成的分组列（值是各份的文件标签），分组角色默认就是这一列；响应另有 `sources`（各份的路径 / 工作表 / 标签）与 `group_column`；
    单份请求的响应逐字不变。

    **不往用户文件夹写任何东西**（候选目录在 `data_dir()/cache/`，见模块说明）；幂等：同一 `(项目, client_request_id)` 在 TTL 内回同一份响应。

    `spec`（可选）：前端按画布绑定解析好的出版规范（期刊覆盖已并入；快照优先那套取舍在前端 `resolveDocumentSpec`，这里不重做）。
    过 `profiles.validate_spec` 后只取模板要的数字（`tpl.style_from_profile`）；不给 = 默认规范，响应逐字不变。规范不合法**不让出图失败**：
    退回默认规范，响应带 `spec_fallback: true`。规范有效时响应带 `figure_style`（实际用的栏宽、起始字号，以及接受了的期刊字号范围 `font_min_pt` / `font_max_pt`）。
    `font_range`（可选，`{min_pt?, max_pt?}`，随 `spec` 一起才有意义）：期刊自己规定的字号上下限，读法见 `tpl.style_from_profile`。规范进幂等键：换了期刊必须重新出图。只在本机用，不进给模型的内容。

    `understand`（可选，布尔）：给 `False` = **不起「读懂数据」的后台任务**（响应里没有 `understanding` 键，不会有一次模型出站）；候选逐字不变。
    不给 / `True` = 与从前逐字相同。给「点选误差线换类型」这类**不是用户在看数据**的重出用：那一次没人在等模型的判断，不该悄悄多发一次。
    非布尔 = `propose_input_invalid`。进幂等键（有无 `understanding` 键是响应的一部分）。

    `prepared`（ADR 0215 接线第 2 期，由 app 层按会话取出）：读「让 AI 整理数据」整理好的表，与 `table` / `tables` / `sheet` / `header_rows` 互斥
    （给了 = `propose_input_invalid`）；`folder` 取原始数据所在的文件夹（请求里的 `folder` 忽略）。表是候选目录里的只读文件，**不起「读懂数据」**
    （不发任何模型请求）；模型在 `finish(plot=…)` 里建议的画法换算成默认 `answers`（用户显式给的优先）。响应多一块 `prepared`（核对档位 B 与来源证明事实）。
    提交（`ai_data_prepare_figure`）把准备脚本、整理好的表、画图脚本三样一起新建。

    `region`（ADR 0249 第 3 期，外部 agent 看过表的结构后点名一块）：只对 `table` 点名的那份 XLSX、只读这一块（`"B7:F40"`），表头行仍由 `header_rows` 给或在块里找；
    要有 `table`，与 `tables` / `prepared` 互斥，写法不对 `propose_input_invalid`；块读不成照常抛 `DataSourceError`。进幂等键；提交按同一块重读。不给 = 逐字不变。"""
    sweep()
    progress.check()
    if render is not None and render not in RENDER_MODES:
        raise ProposeError("propose_input_invalid", "render")
    auto = render == "lazy"
    if understand is not None and not isinstance(understand, bool):
        raise ProposeError("propose_input_invalid", "understand")
    folder = _text(folder, "folder", 1024)
    hint = _text(hint, "hint", _HINT_MAX)
    # 应用里用户在这份文件上亲手打的那句话（只有应用的数据页填，Codex 插件不传；`hint` 由 Agent 写，不能当用户的确认）。只在本机判
    # 「是不是说了同一批对象」（`recipe_mod.said_paired`），不进模型请求
    # 不合格（不是字符串 / 带 NUL）当没给、过长截断：这句话跟着这份文件的每次请求发，绝不因为它让出候选失败
    user_text = (
        user_text[:_HINT_MAX] if isinstance(user_text, str) and "\x00" not in user_text else None
    )
    table = _text(table, "table")
    sheet = _text(sheet, "sheet")
    ans = parse_answers(answers)
    hrows = parse_header_rows(header_rows)
    user_took_over = _user_took_over(
        ans
    )  # 懒模式的循环会往 `ans` 里补默认答案，所以在它之前记下请求原本带没带
    tabs = parse_tables(tables)
    table_rows = parse_table_header_rows(tables) if tabs is not None else None
    #: 请求签名（ADR 0231 二期）：与发送窗口带来的「表上下文」同一个键；用的是请求原样的参数，不是后面补默认答案之后的值
    req_sig = attach_mod.request_sig(
        folder, table, sheet, tabs, prepared.session if prepared is not None else None
    )
    style, spec_digest, spec_bad = parse_spec(spec, font_range)
    if tabs is not None and table is not None:  # `table` 与 `tables` 只能给一个
        raise ProposeError("propose_input_invalid", "tables")
    if region is not None and (
        adf.region_bounds(region) is None or table is None or prepared is not None
    ):
        raise ProposeError("propose_input_invalid", "region")
    if prepared is not None:
        # 整理好的表只有一张、没有工作表、表头由整理脚本定：与 `table` / `tables` / `sheet` / `header_rows` 互斥；文件夹取原始数据所在的那个
        if table is not None or tabs is not None or sheet is not None or header_rows:
            raise ProposeError("propose_input_invalid", "prepared")
        folder = prepared.folder_rel
    # 幂等键 = (项目, 请求号, 请求内容的摘要)：同一请求号带了不同的回答（换了处理方式）必须重新出图，不回旧的
    digest_parts = [folder, table, sheet, hint, _answers_digest(ans), hrows]
    if user_text:
        digest_parts.append(user_text)
    if auto:
        digest_parts.append("lazy")
    if tabs is not None:
        digest_parts.append(["tables", tabs])
    if table_rows is not None:
        digest_parts.append(["table_header_rows", table_rows])
    if understand is False:
        digest_parts.append("no_understanding")
    if prepared is not None:
        digest_parts.append(["prepared", prepared.session, prepared.cand_sid])
    if spec_digest is not None:
        digest_parts.append(["spec", spec_digest])
    if region is not None:
        digest_parts.append(["region", region])
    digest = hashlib.sha256(
        json.dumps(digest_parts, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    if client_request_id is not None:
        with _LOCK:
            hit = _REQUESTS.get((project, client_request_id, digest))
        if hit is not None and (hit[2] is None or hit[2] in _SESSIONS):
            if agent_names is not None:  # 缓存的回包不会再读表：名字跟回包一起存着
                agent_names.update(hit[3])
            return hit[1]

    #: 「最近一次出图尝试记录」（ADR 0231）要的现场：读到的表与排第一的配方；循环里随读随记，`remember` 收口时一并交出
    seen: dict = {}
    by_suggestion: dict = {}  # 这一次由模型建议补上的 `answers`

    def remember(response: dict, session_id: str | None = None) -> dict:
        if (
            response.get("kind") == "nothing"
            and by_suggestion
            and all(d.get("reason_code") != "x_not_usable" for d in response.get("dropped") or [])
        ):
            raise _SuggestionFailed
        _note_feedback(
            project, folder_rel_hint(), response, seen, prepared, tabs is not None, req_sig
        )
        named = adf.names_of(seen["values"]) if "values" in seen else set()
        if agent_names is not None:
            agent_names.update(named)
        if session_id is not None:
            with _LOCK:
                if session_id in _SESSIONS:
                    _SESSIONS[session_id].names = frozenset(named)
        return _remember(project, client_request_id, response, session_id, digest, named)

    def folder_rel_hint() -> str:
        return seen.get("folder_rel") or folder or ""

    if prepared is not None:
        table, sheet = PREVIEW_TABLE, None  # 请求里 `answers` 的 table / sheet 在这里没有意义
    elif tabs is None:
        table = table or ans.get("table")
        sheet = sheet or ans.get("sheet")
    try:
        folder_rel = normalize_rel(folder)
    except ValueError:
        raise adf.DataSourceError("data_path_outside_project") from None
    real = datalink.resolve(
        root, folder_rel
    )  # `@data/…` 钉在关联的外部数据文件夹里（只读），其它钉在项目里
    if real is None:
        raise adf.DataSourceError(
            "data_not_found" if datalink.is_mounted(folder_rel) else "data_path_outside_project"
        )
    folder_path = Path(real)
    if not folder_path.is_dir():
        raise adf.DataSourceError("data_not_found")
    if datalink.is_mounted(folder_rel):
        link_real = datalink.linked_root(root)
        inner = folder_path.relative_to(link_real).as_posix() if folder_path != link_real else ""
        folder_rel = f"{datalink.MOUNT}/{inner}" if inner else datalink.MOUNT
    else:
        root_real = Path(os.path.realpath(root))
        folder_rel = (
            folder_path.relative_to(root_real).as_posix() if folder_path != root_real else ""
        )
    seen["folder_rel"] = folder_rel
    merged: merge_mod.MergedEntry | None = None
    merged_values: adf.DataSummary | None = None
    prepared_values: adf.DataSummary | None = None
    if prepared is not None:
        prepared_values = adf.inspect_data_source(
            prepared.table_path, None, v2=True, allow_large=True
        )
        if (
            prepared.adopted_sha256 is not None
            and prepared_values.sha256 != prepared.adopted_sha256
        ):
            raise ProposeError("propose_data_changed")  # 采用后这张表被改了：不读
        prepared_values = with_stated_errors(prepared_values, prepared.roles or {})
        summary = replace(
            prepared_values,
            rows=[],
            row_numbers=[],
            row_count=prepared_values.row_count
            if prepared_values.large is not None
            else len(prepared_values.rows),
        )
        profile = adf.FolderProfile(
            (adf.TableEntry(PREVIEW_TABLE, prepared_values.sheet, False, summary),),
            (),
            False,
            None,
        )
        by_suggestion.update(
            merge_suggested(ans, suggested_answers(prepared_values, prepared.roles))
        )
        ans.update(by_suggestion)
    elif tabs is not None:
        got = _read_merged(root, folder_path, folder_rel, tabs, hrows, table_rows)
        if isinstance(got, str):
            return remember({"kind": "nothing", "reasons": [got], "dropped": []})
        orig_folder_rel = folder_rel
        merged, merged_values, folder_path, folder_rel = got  # 落点目录成了这一次的「数据文件夹」
        seen["merge_files"] = [
            ("/".join(p for p in (orig_folder_rel, src.path) if p), src.sha256, src.size)
            for src in merged.merge.sources
        ]
        profile = adf.FolderProfile((merged,), (), False, None)
        table, sheet = merged.path, merged.sheet
    else:
        folder_profile = adf.profile_folder(folder_path, hrows)
        for bad in folder_profile.skipped:
            # 用户指定了表头行、按它读不出来：直说原因（不是悄悄「没有可画的」）。只管这次要画的那一份——
            # 前端把所有文件的表头行号一并带来，别的文件按它的行号读不成，不该让这份读得好的也出不了备选
            if bad.path in hrows and (table is None or bad.path == table):
                if bad.sheet is not None and table is not None:
                    continue  # 工作簿的概览不带行号：由下面按点名的行重读，读不成照样抛稳定码
                if region is not None and bad.path == table:
                    continue  # 点名了一块：整张工作表读不成不算数，由下面按这一块读来判（读不成照样抛稳定码）
                raise adf.DataSourceError(bad.code)
        profile = with_explicit_table(folder_profile, folder_path, table, sheet, hrows, region)
    rules: dict[str, recipe_mod.CellRule] = dict(ans.get("cells") or {})
    defaults: list[dict] = []
    mixed_auto: list[dict] = []
    values: adf.DataSummary | None = None
    values_key: tuple | None = None
    res = None
    chosen = None
    # 合画：分组角色默认是合成的那一列（用户在右栏换了 / 选「无」就用他的；这一列成不了分组——如每份只有一行——就按原规则）
    file_group = None
    if merged is not None and merged_values is not None:
        col = merged.merge.column
        if col in merged_values.groups and col not in merged_values.id_like:
            file_group = col
            if auto and "group" not in ans:
                others = [
                    c for c in merged_values.groups if c != col and c not in merged_values.id_like
                ]
                if others:  # 原本要问「按哪一列分组」：记下替用户选了合成列
                    defaults.append({"question_code": "pick_group", "answer": {"group": col}})
    # 点名的横轴（用户 / 模型建议）：懒模式的自动补默认答案会把 `answers.x` 覆盖成 `unsure`，所以「点名的是什么」在循环之前记下，
    # 编号列 / 常数列被拒的说明由这一层统一判（`x_rejection`）、统一挂到最终响应（出备选 / 出题 / nothing 都一样），不依赖每一轮里规则重新发现
    x_named = ans.get("x")
    y_named = ans.get("y")
    asked = dict(ans)

    def x_notes(adopted: frozenset = frozenset()) -> list[dict]:
        """`adopted`：这次出的备选里真被用作横轴 / 分组 / 分面的列。点名的横轴已经被采用（名字像编号的文字列当类别横轴、排序点图的名字列）时不再附「未采用」——
        那句话说的是点名的横轴**没被采用**；数值样的编号列被当有序横轴拒掉、整列同值的原有情形不受影响（它们不会出现在 `adopted` 里）。"""
        if (
            x_named in adopted
            or not isinstance(x_named, str)
            or not isinstance(chosen, adf.TableEntry)
            or values is None
            or (isinstance(y_named, list) and x_named in y_named)
            or x_named == y_named
        ):
            return []
        why = recipe_mod.x_rejection(
            chosen.summary, x_named, recipe_mod.constant_with_cells(chosen.summary, values, rules)
        )
        return (
            []
            if why is None
            else [{"reason_code": "x_not_usable", "params": {"column": why[1], "why": why[0]}}]
        )

    plain_reading = None  # 用户说明 SEM 是标准误之前的 `(概览, 数据)`：给「恢复初始选列」那一张用
    for _round in range(MAX_AUTO_ROUNDS if auto else 1):
        chosen = recipe_mod.pick_table(profile, table, sheet, hint)
        if isinstance(chosen, recipe_mod.NeedsChoice):
            if auto and chosen.options:  # 懒模式：不问，用第一张（发现遍历的顺序）
                ans_pick = chosen.options[0].answer
                table, sheet = ans_pick["table"], ans_pick.get("sheet")
                defaults.append({"question_code": chosen.question_code, "answer": dict(ans_pick)})
                continue
            return remember({"kind": "ask", **chosen.to_dict()})
        if isinstance(chosen, str):
            return remember({"kind": "nothing", "reasons": [chosen], "dropped": []})
        if values_key != (chosen.path, chosen.sheet):
            values = (
                merged_values
                if merged is not None
                else prepared_values
                if prepared_values is not None
                else _table_for_values(
                    folder_path, chosen, region if chosen.path == table else None
                )
            )
            values_key = (chosen.path, chosen.sheet)
            seen["chosen"], seen["values"], seen["folder_rel"] = chosen, values, folder_rel
        if agent_names is not None:
            # AI 按占位名点列：照实际读到的这张表换回本机列名。换不出来（指不清是哪张表的、这张表没有）就让它重选
            agent_names.update(adf.names_of(values))  # 之后的报错也按它换名
            _check_neutral(values, asked)  # 只核调用方给的；下面自动补的「不确定」不是列名
            back = adf.local_names([values])
            ans = adf.rename_text(ans, back)
            asked = adf.rename_text(asked, back)
            x_named, y_named = ans.get("x", x_named), ans.get("y", y_named)
            x_named, y_named = adf.rename_text([x_named, y_named], back)
            hint = adf.rename_text(hint, back)
            # 点的列是占位名而读到的是普通表（那个名字是别的表的、或重启前发的）同样报错；普通表的那句话不拦
            plain = not (values.neutral_columns or values.neutral_cells)
            _check_stale(values, asked if plain else [asked, hint])
            # `answers.cells` 按列名记规则（值是规则对象，上面的换名进不去）
            rules = {
                back.get(name, name): replace(rule, column=back.get(name, name))
                for name, rule in rules.items()
            }
            if "cells" in ans:
                ans["cells"] = dict(rules)
        confirmed, picks = confirmed_from(ans)
        if "design" not in ans and recipe_mod.said_paired(user_text):
            picks["said_paired"] = True
        if file_group is not None and "group" not in picks:
            picks["group"] = file_group
        if "group_keep" in ans:
            _check_group_keep(ans, values)
        # 话里说的只在给得出「按测量值画」那一张时照办（不是懒模式、合画、大表、带处理规则的给不出）；不是懒模式照旧问 `pick_sem`
        said = (
            "sem" not in ans
            and auto
            and merged is None
            and not rules
            and values.large is None
            and recipe_mod.said_sem_error(hint)
        )
        if (said or ans.get("sem") == "error") and recipe_mod.ambiguous_sem_columns(values):
            picks["sem"] = "error"
            plain_reading = (profile, values)
            profile = recipe_mod.profile_with_sem_errors(profile, chosen)
            values = recipe_mod.with_sem_errors(values)
            chosen = recipe_mod.pick_table(profile, chosen.path, chosen.sheet, hint)
            seen["chosen"], seen["values"] = chosen, values
        if rules:
            bad = recipe_mod.check_cell_rules(list(rules.values()), chosen.summary, values)
            if bad:
                raise ProposeError(
                    "propose_cells_invalid", params={"reason": bad[0].code, "key": bad[0].detail}
                )
        res = recipe_mod.default_candidates(
            profile,
            table=chosen.path,
            sheet=chosen.sheet,
            confirmed=confirmed,
            hint=hint,
            values=values,
            picks=picks,
            cells=rules,
            layout=tpl.analyte_layout(style or tpl.style_from_profile()),
        )
        seen["res"] = res
        if not isinstance(res, (recipe_mod.NeedsChoice, recipe_mod.MixedCells)):
            break
        if not auto:
            notes = x_notes()
            return remember(
                {"kind": "ask", **res.to_dict(), **({"dropped": notes} if notes else {})}
            )
        if isinstance(
            res, recipe_mod.MixedCells
        ):  # 默认「不画那几行」（用户点「取数字部分」等再带 `cells` 重来）
            for col in res.columns:
                rules[col["column"]] = recipe_mod.CellRule.from_dict(
                    {"column": col["column"], "mode": "skip"}
                )
                mixed_auto.append(
                    {
                        "column": col["column"],
                        "non_numeric": col["non_numeric"],
                        "rows": col["rows"],
                        "mode": "skip",
                    }
                )
            defaults.append({"question_code": res.question_code})
            continue
        opt = res.unsure or (res.options[0] if res.options else None)
        if opt is None:  # 没有任何选项可替用户选：不会发生（每个问题都有「不确定」），防御
            break
        ans.update(opt.answer)
        defaults.append({"question_code": res.question_code, "answer": dict(opt.answer)})
    if (
        isinstance(res, recipe_mod.Candidates)
        and picks.get("said_paired") is True
        and res.confirmed.design == "paired"
        and "design" not in ans
    ):  # 按用户那句话认的配对：报成替用户答了 `pick_pairing`，前端据此把右栏那一行显示成「是」（可改回）
        defaults.append({"question_code": "pick_pairing", "answer": {"design": "paired"}})
    if (
        res is None
        or isinstance(res, (recipe_mod.NeedsChoice, recipe_mod.MixedCells))
        or not isinstance(chosen, adf.TableEntry)
    ):
        # 懒模式迭代用尽仍没落定（防御）：不出 ask，当「没有可画的」
        return remember({"kind": "nothing", "reasons": ["no_renderable_family"], "dropped": []})
    if (
        merged is not None
        and file_group is not None
        and merged.merge.splittable
        and "group" not in ans
        and res.items
    ):
        res = _with_file_only_variants(res, merged, values, confirmed, hint, picks, rules)

    purpose = looked = None
    if res.items:
        res, purpose, looked = _as_asked(res, ans, hint, profile, values)

    if auto and merged is None and res.items:
        # 放在按目的重排之后：另一种理解固定在第二张，不参与「为什么不是这张」
        res = _with_other_reading(
            res, profile, chosen, values, confirmed, hint, picks, rules, asked, ans, plain_reading
        )
    if ans.get("signif") and res.items:
        # 对不上这张图的那几处不放（换过列、换过排布）；排在选图与排序之后，标不标不影响推荐哪一张
        res = replace(
            res,
            items=tuple(
                replace(
                    c,
                    recipe=signif_mod.marked(
                        c.recipe, ans["signif"], recipe_mod.signif_positions(values, c.recipe)
                    ),
                )
                for c in res.items
            ),
        )

    gl = _group_levels_of(
        res,
        values,
        ans,
        merged is not None,
        (prepared.roles or {}).get("group") if prepared is not None else None,
    )
    glx = {"group_levels": gl} if gl is not None else {}
    # `roles` 里不重复放水平清单（它在顶层 `group_levels`）
    roles_out = (
        {k: v for k, v in res.roles.items() if k != "group_levels"}
        if res.roles and "group_levels" in res.roles
        else res.roles
    )
    # 右栏「数据排布」：这张表能选哪几种（`wide_options`），用户点了且生效的是哪一种（`wide`）；都没有就不出这两项（其余响应逐字不变）
    wide_opts = recipe_mod.wide_options(values) if merged is None and values.large is None else []
    if wide_opts and roles_out is not None:
        roles_out = {**roles_out, "wide_options": wide_opts}
        if roles_out.get("stack") and (
            ans.get("wide") == "groups"
            or (recipe_mod.named_groups(values) and not any(k in ans for k in ("x", "y", "group")))
        ):
            roles_out["wide"] = "groups"
            # 每列是一组时没有横轴可换；横轴那一行仍要能换回按列选，所以给原表的数值列
            opts = dict(roles_out.get("options") or {})
            if not opts.get("x"):
                opts["x"] = list(recipe_mod.wide_groups(values) or ())
                roles_out["options"] = opts

    def merged_info() -> dict:
        """合画：各份是哪几份（路径与请求里一致）、各自的标签、合成的分组列名；单份没有这两项。"""
        if merged is None:
            return {}
        return {
            "sources": [
                {
                    "path": src.path,
                    "sheet": src.sheet,
                    "label": src.label,
                    "header_row": src.header_line,
                    "units_row": bool(src.entry and src.entry.summary.units_row),
                }
                for src in merged.merge.sources
            ],
            "group_column": merged.merge.column,
        }

    def prepared_info() -> dict:
        """整理好的表：核对档位与来源证明事实（闭集字段；不含文件名 / 列名 / 脚本内容）。"""
        if prepared is None:
            return {}
        return {
            "prepared": {
                "tier": PREPARED_TIER,
                "session": prepared.session,
                **prepared.facts,
                "suggested_roles": bool(prepared.roles),
                **({"reused_table": True} if prepared.adopted_table is not None else {}),
            }
        }

    def basics() -> dict:
        """懒模式响应里**说清这次用了什么**：表 / 表头行 / 列角色与可换的列 / 默认决定 / 自动跳过的文字格。"""
        if not auto:
            return {**merged_info(), **prepared_info()}
        return {
            **merged_info(),
            **prepared_info(),
            "render": "lazy",
            "table": merged.merge.sources[0].path if merged is not None else chosen.path,
            "sheet": chosen.sheet,
            "header_row": values.header_line,
            # 这次读的那份数据文件的原始字节 sha256（单份；合画没有）：前端把它记进图的来历，之后「数据变了没有」只看它（`data_digest` 同一口径）
            **({"data_sha256": values.sha256} if merged is None and prepared is None else {}),
            "units_row": values.units_row,  # 表头后紧跟的单位行已被切掉（它是 `header_row + 1` 行）；没有 = False
            "roles": roles_out,
            "defaults": defaults,
            "mixed_cells": mixed_auto,
            # 用户亲手点过「误差线画的是什么」才有这一项（没有 = 模板默认的均值 ± 标准差，界面把它列进「需要你确认」）
            **({"error_confirmed": True} if ans.get("error") in ERROR_SUMMARY else {}),
            # 照参考图来画：首选是不是同一种图、哪几处没做到（`ai_data_look.UNMET`）；没给参考图没有这一项
            **({"look": looked} if looked is not None else {}),
        }

    if not res.items:
        return remember(
            {
                "kind": "nothing",
                "reasons": list(res.reasons),
                "dropped": [
                    dropped_entry(p, res.roles)
                    for d in res.dropped
                    for p in d.problems[:1]
                    if p.code != "x_not_usable"
                ]
                + x_notes(),
                **glx,
                # 原因码的插值（`too_few_points` 的 `n`）；没有就没有这一项，别的响应逐字不变
                **({"params": dict(res.params)} if res.params else {}),
                **basics(),
            }
        )
    sid = secrets.token_hex(12)
    sdir = CANDIDATE_ROOT / sid
    sdir.mkdir(parents=True, exist_ok=False)
    # `x_not_usable` 由 `x_notes()` 统一给（规则那一轮自己发现的同一条不再重复）；点名的横轴已被某个备选用作类别轴 / 分组时不给（说它「未采用」自相矛盾）
    used = frozenset(
        c for it in res.items for c in (it.recipe.x, it.recipe.group, it.recipe.facet) if c
    )
    dropped: list[dict] = [
        dropped_entry(p, res.roles)
        for d in res.dropped
        for p in d.problems[:1]
        if p.code != "x_not_usable"
    ] + x_notes(used)
    fallback = False
    # 每个备选 → (配方, 剔除原因, 缩略图, 覆盖情况, 懒渲染素材)
    ready: list[
        tuple[recipe_mod.Candidate, dict | None, str | None, Path | None, _Planned | None, bool]
    ] = []
    try:
        if merged is not None:
            for src in merged.merge.sources:
                _stage_table(sdir, folder_path / PurePosixPath(src.rel), src.rel)
        elif prepared is not None:
            progress.check()
            make_room(prepared_values.size)
            _stage_table(sdir, prepared.table_path, PREVIEW_TABLE)
        else:
            progress.check()
            make_room(values.size)
            _stage_table(
                sdir,
                folder_path / PurePosixPath(chosen.path),
                chosen.path,
                tracked=values.large is not None,
            )
        if auto:
            plan = _plan_candidates(sdir, chosen, values, [c.recipe for c in res.items], style)
            for cand, p in zip(res.items, plan, strict=True):
                cov = (
                    None
                    if p.bad
                    else tpl.fingerprint_coverage(p.recipe, expected=p.expected).to_dict()
                )
                ready.append((cand, cov, p.bad, None, p, False))
        else:
            rendered = _render_candidates(
                sdir, chosen, values, [c.recipe for c in res.items], _project_pin(root), style
            )
            for cand, (_recipe, coverage, reason, png, fb, gaps) in zip(
                res.items, rendered, strict=True
            ):
                fallback = fallback or fb
                ready.append((cand, coverage, reason, png, None, gaps))
    except OSError as exc:
        _rmtree(sdir)
        if exc.errno not in (errno.ENOSPC, errno.EDQUOT):
            raise
        # 候选目录所在的磁盘放不下大表的副本：结构化的「没有备选」，不是 500（原因码复用既有的 `candidate_render_failed`）
        return remember(
            {"kind": "nothing", "reasons": ["candidate_render_failed"], "dropped": [], **basics()}
        )
    except BaseException:
        _rmtree(sdir)
        raise
    items: dict[str, Item] = {}
    order: list[str] = []
    for cand, coverage, reason, png, planned, gaps in ready:
        if reason is not None or (png is None and planned is None):
            dropped.append({"reason_code": reason or "candidate_render_failed"})
            continue
        iid = secrets.token_hex(6)
        items[iid] = Item(
            iid,
            cand.code,
            cand.recipe,
            coverage or {},
            png,
            unplotted_total(unplotted_rows(values, cand.recipe)),
            cell_stats(values, cand.recipe) or None,
            reduced=reduced_of(values, cand.recipe),
            state="pending" if planned is not None else "ready",
            glyphs_missing=gaps,
            variant=cand.variant.to_dict() if cand.variant is not None else None,
            reading=cand.reading.to_dict() if cand.reading is not None else None,
            quantity=cand.quantity,
            why_not=(
                None
                if purpose is None or not order or cand.reading is not None or looked is not None
                else purpose_mod.why_not(cand.code, purpose.code, purpose.source)
            ),
            fits=tpl.fit_report(values, cand.recipe),
            error_missing=error_missing_for(values, cand.recipe),
            error_stated=error_stated_of(chosen.summary, cand.recipe),
            error_columns=error_columns_of(chosen.summary, cand.recipe),
            signif_at=recipe_mod.signif_positions(values, cand.recipe),
            facts=candidate_facts(values, cand.recipe),
            series_facts=series_facts(values, cand.recipe),
            stem=planned.stem if planned is not None else None,
            n=planned.n if planned is not None else 0,
            expected=planned.expected if planned is not None else [],
        )
        order.append(iid)
    if not items:
        _rmtree(sdir)
        return remember(
            {
                "kind": "nothing",
                "reasons": sorted({d["reason_code"] for d in dropped}) or ["no_renderable_family"],
                "dropped": dropped,
                **glx,
                **basics(),
            }
        )
    sess = Session(
        id=sid,
        project=project,
        folder_rel=folder_rel,
        table=chosen.path,
        sheet=chosen.sheet,
        data_sha256=values.sha256,
        data_size=values.size,
        header_line=values.header_line,
        region=region if region is not None and chosen.path == table else None,
        merge=merged.merge if merged is not None else None,
        confirmed=res.confirmed,
        items=items,
        dir=sdir,
        touched=time.time(),
        root=Path(root),
        lazy=auto,
        large=values.large is not None,
        order_rev=purpose.order_rev if purpose is not None else None,
        style=style,
        prepared=(
            PreparedRef(
                prepared.session,
                prepared.cand_sid,
                prepared.source_rel,
                prepared.facts["out_sha256"],
                sdir,
                dict(prepared.facts),
                prepared.adopted_table,
                prepared.adopted_sha256,
                prepared.rounds,
            )
            if prepared is not None
            else None
        ),
    )
    with _LOCK:
        _SESSIONS[sid] = sess
    n_data_rows = len(values.rows) if values.rows else (values.row_count or 0)
    out = {
        "kind": "candidates",
        "session": sid,
        "items": [item_to_dict(sess, items[i], k == 0) for k, i in enumerate(order)],
        "dropped": dropped,
        **glx,
        # 这批是按什么看图目的排的、这个目的是用户点的（`user`）还是从数据推出的假设（`data`）、界面可让用户换成哪几个（不足两个 = 空）
        **(
            {
                "purpose": {
                    "code": purpose.code,
                    "source": purpose.source,
                    "options": list(purpose.options),
                }
            }
            if purpose is not None and purpose.code is not None
            else {}
        ),
        # 用户点了「仍然绘图」、且表里确实少于 `MIN_POINTS` 行：如实带上行数（界面 / 依据据此说「只有 N 个点」）；其余响应没有这一项
        **(
            {"few_points": {"n": n_data_rows}}
            if ans.get("few_points") == "draw" and n_data_rows < recipe_mod.MIN_POINTS
            else {}
        ),
        # 诊断标记：至少有一张小图是项目解释器没画成、回退到默认链条画的
        "interpreter_fallback": fallback,
        **({"spec_fallback": True} if spec_bad else {}),
        # 带了规范才有：这批图实际用的栏宽、起始字号与期刊字号范围（面板上如实显示，前端不另算一遍）
        **({"figure_style": figure_style(style)} if style is not None else {}),
        **basics(),
    }
    if (
        auto
        and understand is not False
        and not (hrows or table_rows)
        and not user_took_over
        and prepared is None
    ):
        # 第 1 步「读懂数据」：有可用的连接才起后台任务、响应里才多这一个键（`auto` 只认用户在 Tavotto 里连接的 Key / 账号登录，或他在菜单里指定的那一个）；没有时响应与从前逐字相同
        und = roles_mod.start(
            project=project,
            entry=chosen,
            values=values,
            hint=hint,
            data_path=None if merged is not None else folder_path / PurePosixPath(chosen.path),
        )
        if und is not None:
            out["understanding"] = und
    return remember(out, sid)


#: 整理好的表的核对档位（ADR 0215 第一节）：B = 画图这一段同 A（对象是准备好的表），准备这一段只有来源证明
PREPARED_TIER = "B"


def suggested_answers(values: adf.DataSummary, roles: dict) -> dict:
    """模型在 `finish(plot=…)` 里建议的画法 `{y: [列], x?, group?}` → 默认 `answers`（ADR 0215 修订 2026-11-28 的换算）：
    纵轴只收表里的数值列（去重，至多 `SUGGEST_MAX_Y` = `MULTI_Y_MAX` 个）；数值 / 日期的 x → `x`；**文字的 x → `x: <列>` 原样（类别横轴，比较类图；
    2026-12-04 起，原先是 `x: "none"` + 把它换成 `group`，那会让另给的分组列顶替成横轴、或在文字列取值太多时静默丢掉 x 再另挑一个数值横轴）**，`x_kind` 对它不生效；
    `group` 只收文字分组列 / 整数编码的类别列（与 x 同一列时丢）。
    列不存在 / 不合法逐项忽略；纵轴一个都不合法 = 整份忽略（回 `{}` 走规则），不报错。纯函数，不碰文件系统。"""
    if not isinstance(roles, dict):
        return {}
    cols = values.per_column
    ys: list[str] = []
    for c in roles.get("y") or []:
        if isinstance(c, str) and c in cols and c not in ys and recipe_mod.numeric_like(cols[c]):
            ys.append(c)
    ys = ys[: recipe_mod.MULTI_Y_MAX]
    if not ys:
        return {}
    out: dict = {"y": ys[0] if len(ys) == 1 else ys}
    x, group = roles.get("x"), roles.get("group")
    if not (isinstance(group, str) and group in cols and group not in ys):
        group = None
    elif not (
        group in values.groups
        or recipe_mod.numcat_pick_ok(values, group)
        or recipe_mod.subset_pick_ok(values, group)
    ):
        group = None
    if isinstance(x, str) and x in cols and x not in ys:
        c = cols[x]
        if c.kind == "date" or recipe_mod.numeric_like(c):
            out["x"] = x
            if roles.get("x_kind") == "measure" and recipe_mod.numeric_like(c):
                # 模型明确说「横轴是每个个体量到的值」：记下那一列的列名，`merge_suggested` 只在这个 x 真被采用时才转成 `answers.x_measure`
                out["x_measure"] = x
        elif recipe_mod.x_text_pick(values, x) is not None:
            # 文字列当横轴：只能是类别横轴（比较类图）。`x_kind` 对它不生效（文字列不可能是测量值，上面的 `x_measure` 只收数值列）；原样交给
            # 规则（`picks.x` 是文字列 = 类别轴，不再去另挑数值 / 日期当横轴）。当不了类别轴（取值太多、编号样）的由规则如实说画不出，不在这里悄悄丢掉
            out["x"] = x
    if group is not None:
        out["group"] = group
    # 纵轴刻度：模型只能建议对数（缺省线性不用说）；真不真画由配方层按取值判（`ai_data_recipe._ys_positive`）
    if roles.get("y_scale") == "log":
        out["y_scale"] = "log"
    # 平面分布图：`color` 是第三个角色——x 是数值横坐标、纵轴只有一列（另一个坐标）、颜色列是另一个数值列才收；否则丢掉颜色（`x` / `y` 照旧）
    color = roles.get("color")
    if (
        isinstance(color, str)
        and color in cols
        and color not in ys
        and color != x
        and len(ys) == 1
        and "x" in out
        and recipe_mod.numeric_like(cols[out["x"]])
        and cols[out["x"]].kind != "date"
        and recipe_mod.numeric_like(cols[color])
    ):
        out["color"] = color
        out.pop("x_measure", None)  # 场图的横坐标是位置，不是「每个个体量到的值」
    return out


def with_stated_errors(values: adf.DataSummary, roles: dict) -> adf.DataSummary:
    """模型在 `finish(plot.error)` 里说明的误差列（与 `y` 逐项对应）→ `DataSummary.stated_errors`。两列都得是表里的数值列；对不上的一项忽略。"""
    ys, errs = roles.get("y") or [], roles.get("error") or []
    cols = values.per_column
    pairs = tuple(
        (e, y)
        for y, e in zip(ys, errs, strict=False)
        if e in cols and y in cols and e not in ys and recipe_mod.numeric_like(cols[e])
    )
    return replace(values, stated_errors=pairs) if pairs else values


def merge_suggested(explicit: dict, suggested: dict) -> dict:
    """把模型建议的默认角色并进用户显式给的 `answers`，返回**要补上的那几项**（不含用户已给的键；建议里的 `x_measure` 随 x 一起，见下）。
    用户给的逐键优先；一列不能同时担两个角色——撞了**丢建议里的那一项，绝不丢用户的**：用户说 `x = temp_c` 而建议的纵轴正是 `temp_c`，
    就把它从建议的纵轴里拿掉（一个都不剩 = 不补纵轴，交给规则选），而不是悄悄画回建议的那张图。纯函数。"""

    def cols(v) -> list[str]:
        return [
            c for c in (v if isinstance(v, list) else [v]) if isinstance(c, str) and c != "none"
        ]

    user_axes = {c for k in ("x", "group") if k in explicit for c in cols(explicit[k])}
    out: dict = {}
    if "y" in suggested and "y" not in explicit:
        ys = [c for c in cols(suggested["y"]) if c not in user_axes]
        if ys:
            out["y"] = ys[0] if len(ys) == 1 else ys
    taken = set(cols(explicit["y"] if "y" in explicit else out.get("y"))) | user_axes
    for key in ("x", "group"):
        if key in suggested and key not in explicit:
            val = suggested[key]
            if val == "none" or val not in taken:
                out[key] = val
                taken.update(cols(val))
    # `color`（平面分布图）与坐标 x / y 成套：只有 x、y 都在（用户给的或建议补上的）、且这一列没被别的角色占着才补；用户已给 `color` 以用户的为准
    if "color" in suggested and "color" not in explicit:
        have_xy = ("x" in explicit or "x" in out) and ("y" in explicit or "y" in out)
        if have_xy and suggested["color"] not in taken:
            out["color"] = suggested["color"]
            taken.add(suggested["color"])
    if suggested.get("y_scale") in Y_SCALE_ANSWERS and "y_scale" not in explicit:
        out["y_scale"] = suggested[
            "y_scale"
        ]  # 用户点过「改用线性刻度」（`explicit.y_scale`）就以用户的为准
    # `x_measure` 不是独立的角色：它绑在建议的 x 上，只在那个 x 真的被采用（用户没给 x、也没因撞列被丢）时才带上；
    # 用户自己给了 `x_measure` 就以用户的为准。用户另选横轴 = 建议的 x 没进 `out` = 这里也不设，不会落到用户选的那一列上
    if (
        "x_measure" in suggested
        and "x_measure" not in explicit
        and out.get("x") == suggested["x_measure"]
    ):
        out["x_measure"] = suggested["x_measure"]
    return out


def _user_took_over(ans: dict) -> bool:
    """请求里已有用户（或前端替用户带上的模型建议）定下的列角色 / 处理规则：不再起模型任务，也避免「采纳建议 → 再来一次 → 再起任务」的循环。"""
    return any(k in ans for k in ("y", "x", "group", "cells", "x_measure", "color", "wide"))


def _answers_digest(ans: dict) -> dict:
    return {
        k: ({c: r.to_dict() for c, r in sorted(v.items())} if k == "cells" else v)
        for k, v in ans.items()
    }


def _remember(
    project: str,
    rid: str | None,
    response: dict,
    session_id: str | None,
    digest: str,
    names: set,
) -> dict:
    if rid is not None:
        with _LOCK:
            key = (project, rid, digest)
            _REQUESTS[key] = (time.time(), response, session_id, frozenset(names))
    return response


__all__ = [
    "CANDIDATE_ROOT",
    "DROP_REASONS",
    "ERROR_CODES",
    "Item",
    "RENDER_MODES",
    "ProposeError",
    "Session",
    "discard",
    "ensure_thumbnail",
    "get_item",
    "get_session",
    "normalize_rel",
    "parse_header_row",
    "parse_header_rows",
    "path_key",
    "propose",
    "script_data_rel",
    "sweep",
    "thumbnail_path",
]
