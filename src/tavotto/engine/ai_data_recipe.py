"""TAF 数据出图 v2 的「画法配方」层（ADR 0178）：配方数据结构、十二类科学问题（`FAMILIES`，唯一权威表）、资格判定、
排序护栏。纯标准库，Flask 父进程 import；**不执行**任何东西、不写任何文件、不渲染（模板是下一个 PR）。

边界（ADR 0138 §四、ADR 0178）：被执行的脚本出自 Tavotto 的模板，模型只交一份**闭集**的配方；表里的文字（列名、单元格）
只能作为「列名」被后端按 `FolderProfile` 逐项核对，不会成为代码。配方里没有任何自由文本会进脚本——`why` 是给用户看的
一句话，只显示、不进脚本。

一张表是唯一权威：

* `MARK_RULES`：每种图元的汇总要求、是否露出原始点、一句话含义；
* `REJECTIONS`：每个拒绝条件一个稳定码 + 一句中文（`data_figure_guidance()` 逐条渲染成准则，不另抄第二份）；
* `FAMILIES`：每类科学问题的列角色与类型要求、允许的图元、所属批次、专属拒绝码、「什么时候用 / 不用」。

判定分两层：**结构**（列名真实存在、类型对得上、图元组合合法、用户确认过的事实）只要 `FolderProfile`；**取值**
（每组 n、非负、重复 x、dose > 0……）需要带行数据的 `DataSummary`（`values=`，来自对选中的那张表 `inspect_data_source`）。
没给 `values` 就不判取值类规则、也不假装判过——`eligible()` 把它们列在 `Eligibility.unchecked`。
阈值全是下面具名常量。
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field, replace
from itertools import zip_longest
from pathlib import Path

from . import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_said as said_mod,
    ai_data_signif as signif_mod,
    ai_data_special as special_mod,
)

# --------------------------------------------------------------------------- 阈值（全部具名）
#: 每个箱 / 小提琴至少要有多少个值，否则分位数不可信
MIN_N_BOX = 5
#: 配对连线至少要几个两个条件都有值的对象
MIN_PAIRS = 3
#: 直方图 / 核密度每组至少多少个值
MIN_N_HIST = 10
#: 拟合线每组至少多少个点
MIN_N_FIT = 6
#: 趋势至少要有几个不同的 x
MIN_X_TREND = 3
#: 误差带 / 误差线按「均值 ± 误差」汇总时，一个横轴位置至少几个值才算得出误差（n=1 的位置没有误差）
MIN_N_BAND = 2
#: 误差带 / 误差线：横轴位置里有 `MIN_N_BAND` 个值以上的比例至少这么多；低于它（几乎每个 x 只有一个值）就拒——那条「带」多半是对一条没有重复的线硬画的。
#: 比例恰好等于它算过（ADR 0178 修订 2026-12-09）
MIN_BAND_REPLICATED_SHARE = 0.5
#: 整张表至少要有几行数据才直接出备选（G-068：少于 3 个点先建议文字 / 表格）；用户确认「仍要画」（`picks.few_points == "draw"`）就不拦
MIN_POINTS = 3
#: 各组第一列名字认不出、只凭严格有序认作横轴时至少要这么多行
OWN_AXIS_ROWS = 5
#: 分面最多几格
MAX_FACETS = 6
#: 颜色分组最多几组（再多颜色分不清）
MAX_GROUP_LEVELS = adf.RECIPE_GROUP_LIMIT
#: 矩阵行 / 列上限
MAX_MATRIX_ROWS = 200
MAX_MATRIX_COLS = 40
#: 排名条目上限；构成的部分上限；逐个体轨迹的个体数上限
MAX_RANKING_ITEMS = 30
assert (
    adf.MAX_RANK_KEEP == MAX_RANKING_ITEMS
)  # 横向排序点图最多选到的个数 = 竖向排序图放得下的个数（同一个「一张图放得下几个名字」）
MAX_COMPOSITION_PARTS = 8
MAX_TRAJECTORIES = 30
#: 配方里的列数 / 层数 / 文字长度
MAX_Y = adf.MAX_COLUMNS  # 配方 y 列数的硬上限 = 摘要的列数上限；各族更严的上限在 FamilySpec.y_max
#: 用户 / 模型一次**点名**的纵轴列数上限（2026-11-28 维护者定：从 3 放到 8）。同一根轴上的线靠颜色分，与颜色分组同一个上限
#: `MAX_GROUP_LEVELS`；调色板 `ai_data_template.PALETTE` 同日加到 8 种颜色（`tests/test_ai_data_multi_y_named.py` 看护两个上限都不超过它）。
#: 规则**自己**默认选列时仍至多 `DEFAULT_MULTI_Y`，不变：没人点名就不往一张图上堆线
MULTI_Y_MAX = MAX_GROUP_LEVELS
#: 规则自己把宽表的几列一起当纵轴时的上限（更多就问）
DEFAULT_MULTI_Y = 3
#: 配方里「按类别用的整数编码列」至多几列：分组 + 分面 + 类别横轴
MAX_NUMCAT = 3
#: 「把这几列当分组」（`FigureRecipe.stack`，宽表转长表）至多几列。这里是**类别个数**（每列一组，进颜色分组 / 类别横轴），不是同一根轴上的几条线，
#: 所以不沿用多列纵轴的 3：取颜色分组的上限 `MAX_GROUP_LEVELS`（8，再多颜色分不清）——这样每一种备选（含 ECDF 的颜色分组）都放得下，
#: 没有「某个备选因类别太多被剔掉」的参差；类别横轴本来的上限（12）更宽，不是瓶颈
STACK_MAX_COLUMNS = MAX_GROUP_LEVELS
#: 列名已经证明每列是一组（`conventions.columns_are_groups`）时的上限：这时各组只占类别轴上的一格，不靠颜色区分，颜色的上限管不着它
STACK_NAMED_MAX = 24
#: 「把这几列当分组」每一列至少要有几个数值格（一组只有一个值谈不上互相比较）
STACK_MIN_N = 2
#: 转成长表之后的两列的名字（只在这条配方内部、对应的脚本里存在；表里真有同名的列也不冲突——长表只有这两列）。值列名带上共同的单位后缀（`value_mM`），
#: 轴标题因此仍是 `value (mM)`
STACK_VALUE = "value"
STACK_CAT = "group"
#: 几个系列各带自己的误差列时（`FigureRecipe.stack_err`），长表里误差列的名字（`adf.apply_stack` 写的同一个）
STACK_ERR = "error"
#: 列名写成「条件 | 组别」时（`FigureRecipe.stack_factors`），长表里条件列的名字（`adf.apply_stack` 写的同一个）
STACK_FACTOR = "condition"
#: 数值列里夹着文字时，非数字的非空格子占比上限与数值格子的最少个数（`numeric_like`）
MAX_TEXT_SHARE = 0.2
MIN_NUMERIC_CELLS = 3
#: 夹着文字格的数值列的处理方式（闭集）与 `map` 规则的键个数上限。`describe`（用户用文字说明）不是可执行方式：
#: 要先由助手翻译成 `map`，直接带它的请求被拒绝（`propose_cells_need_rule`）
CELL_MODES = ("skip", "extract", "map")
CELL_REST = ("skip", "extract")
MAX_MAP_KEYS = 50
MAX_CELL_TEXT = 200
MIN_LAYERS = 1
MAX_LAYERS = 4
MAX_WHY = 80
MAX_NAME = 200
#: 给用户的备选个数
MIN_CANDIDATES = 2
MAX_CANDIDATES = 4

# --------------------------------------------------------------------------- 闭集：图元
SUMMARY_NONE = "none"
SUMMARIES = ("none", "mean_sd", "mean_sem", "mean_ci95", "median_iqr")
COORDS = ("cartesian", "polar")
#: `by_row` 只给趋势类：横轴来回扫描的曲线（循环伏安、滞回线，`sweep_x`）按行的先后连线，不按横轴排序；只有规则写
ORDERS = ("as_given", "value_desc", "value_asc", "by_row")
#: 比较类图的朝向：`v` 竖向（类别在横轴、值在纵轴，从前的唯一画法）、`h` 横向（类别名在左、值在横轴，从上到下排；只给「按值排序」的单值比较，横向排序点图）
ORIENTS = ("v", "h")
#: 同一行多个颜色的点（排序点图，ADR 0178 修订 2026-12-05 第二期）：被点名的同量纲数值列最多几个（维护者 2026-12-04：「最多 3 列」）
RANK_MULTI_MAX = 3
SCALES = ("linear", "log_y", "log_x", "log_xy")
#: 层的角色：main = 这一层是图的主体；overlay = 叠在主体上的汇总 / 拟合 / 误差；reference = 参考线
LAYER_ROLES = ("main", "overlay", "reference")
DESIGNS = ("independent", "paired", "repeated")
#: 「误差线来自表里这一列」时它是哪一种（`FigureRecipe.err_kind`，闭集；sciviz G-065：误差线必须写明 SD / SEM / 95% CI）。`unknown` = 名字只说「是误差」、
#: 没说是哪种——照画，但**不当成 SD**，也不当成已确认（界面把它列进「需要你确认」）
ERR_KINDS = ("sd", "sem", "ci95", "unknown")
#: `adf.error_kind` 的种类 → `ERR_KINDS`（`ci` 在名字上不分 95%，这里按列名认作 `ci95`；`unknown` 原样）
ERR_KIND_OF_NAME = {"sd": "sd", "sem": "sem", "ci": "ci95", "unknown": "unknown"}
#: 名字恰好是这些（不分大小写）、又有误差列「陪着」的数值列是样本量列：不当纵轴 / 横轴（`sample_size_columns`）
SAMPLE_SIZE_NAMES = frozenset({"n", "count"})
#: 带 `err`（误差线取自现成误差列）的配方只许这些图元，且都不带汇总：比较类只画点（一个类别一个点，抖动会让误差线对不上点），趋势类的点 / 线 / 阶梯线
ERR_MARKS = {
    "comparison": frozenset({"points", "bar"}),
    "trend": frozenset({"points", "line", "step"}),
}


@dataclass(frozen=True)
class MarkRule:
    """`summary`：`none` = 只画原始值、不许带汇总；`required` = 必须写明怎么汇总（误差线必须写明 SD / SEM / 95% CI）；
    `optional` = 可汇总可不汇总。`raw` = 把一个个原始观测露出来（排序护栏认的「含原始点」）。`meaning` 是一句中文，渲染进准则。"""

    summary: str
    raw: bool
    meaning: str


MARK_RULES: dict[str, MarkRule] = {
    "points": MarkRule("none", True, "原始点：每个数据点原样画出来，读者看得到每个观测。"),
    "jitter": MarkRule("none", True, "抖动点：同上，沿类别方向随机错开，避免点叠在一起。"),
    "line": MarkRule(
        "optional",
        False,
        "折线：横轴有序连续、且同一对象被连续跟踪时才连线；连线暗示两点之间的值可内插，所以无序类别（组 A / 组 B）绝不连线。"
        "同一 x 有重复测量时只画汇总线（均值或中位数）。",
    ),
    "step": MarkRule(
        "optional",
        False,
        "阶梯线：值在两次测量之间保持不变（计数、状态、档位），不暗示中间有渐变。",
    ),
    "band": MarkRule(
        "required", False, "误差带：围着汇总线的一圈范围，必须写明是 SD、SEM、95% CI 还是 IQR。"
    ),
    "errorbar": MarkRule(
        "required",
        False,
        "误差线：必须写明是 SD、SEM 还是 95% CI（`summary`）；不写明的误差线读者没法解读。",
    ),
    "bar": MarkRule(
        "optional",
        False,
        "柱：只用于从 0 起算才有意义的量（计数、总量、占比、均值本身有零点意义）；轴必须含 0，不许对数轴、不许截断；"
        "比较各组均值而每组值不多时，优先画原始点，柱会藏起分布。",
    ),
    "stacked_bar": MarkRule(
        "optional", False, "堆叠柱：只用于「部分之和是整体」的构成；各部分非负、合计为正。"
    ),
    "box": MarkRule("none", False, "箱线：显示中位数、四分位与离群，每个箱至少要有一定数量的值。"),
    "violin": MarkRule("none", False, "小提琴：显示分布的形状，每组值要足够多才有意义。"),
    "hist": MarkRule("none", False, "直方图：看单个量的分布形状，每组值要足够多。"),
    "ecdf": MarkRule("none", False, "经验累积分布：不分箱地看整个分布，适合比较两组分布。"),
    "density": MarkRule("none", False, "核密度曲线：平滑的分布形状，每组值要足够多。"),
    "fit_line": MarkRule("none", False, "拟合线：描述性的趋势线，只在点够多时画；图上不报显著性。"),
    "identity_line": MarkRule(
        "none",
        False,
        "y = x 参考线：横纵两轴是同一个量（同单位、同量级）时用，两轴取同样的范围与比例，偏离一眼可见。",
    ),
    "hline_summary": MarkRule(
        "required", False, "汇总水平线：一条表示均值或中位数的横线，必须写明汇总方式。"
    ),
    "heatmap": MarkRule("none", False, "热图：用颜色表示一个矩阵里的数值大小。"),
    "field_map": MarkRule(
        "none",
        True,
        "平面分布图：两个坐标是位置（空间坐标、二维参数扫描）、每个位置一个数值，用颜色表示数值并带色条；不插值、不平滑，坐标轴同单位时等比例。"
        "空间坐标对高度（或别的量）不画散点加拟合线。",
    ),
    "dot_matrix": MarkRule(
        "none", True, "点阵：每个数值一个点（大小或位置表示数值），不靠柱的面积。"
    ),
    "paired_lines": MarkRule(
        "none", True, "配对连线：同一对象的两次测量连成一条线，只用于已确认配对的数据。"
    ),
}
MARKS = tuple(MARK_RULES)
#: 排序护栏认的「原始点」类图元
RAW_MARKS = frozenset(m for m, r in MARK_RULES.items() if r.raw)
#: 汇总线型图元：`summary` 为 none 就是逐点连线（要确认个体才许）
POINTWISE_LINES = frozenset({"line", "step"})
#: 带汇总方式的「误差」类图元（`band_n_small` 判它们）
BAND_MARKS = frozenset({"band", "errorbar"})
BAR_MARKS = frozenset({"bar", "stacked_bar"})
BOX_MARKS = frozenset({"box", "violin"})
HIST_MARKS = frozenset({"hist", "density"})

# --------------------------------------------------------------------------- 拒绝条件表（稳定码 + 一句话）
#: 码 → 一句中文。`COMMON_REJECTIONS` 是跨族通用的（准则里放在「通用」一节），其余各属一个族（`FamilySpec.rejects`）。
REJECTIONS: dict[str, str] = {
    # 通用：配方与表对不上
    "table_not_found": "配方指的表（文件 / 工作表）不在这个文件夹的摘要里。",
    "column_not_found": "配方里的列名在这张表里不存在；列名要逐字照抄摘要。",
    "column_type_mismatch": "列的类型和它在这类图里的角色对不上（例如把文字列当数值轴）。",
    "roles_invalid": "这类图要的列角色（横轴、纵轴个数、分组、分面）没给对，或给了它不用的。",
    "no_usable_columns": "这张表里找不到这类图需要的列。",
    "mark_not_allowed": "这个图元不在这类图允许的范围里。",
    "no_primary_mark": "没有一层是这类图的主体画法。",
    "layer_role_invalid": "层的角色不对：至少要有一层 main，同一种图元不许在同一角色里重复叠。",
    "summary_missing": "误差线、误差带、汇总线必须写明怎么汇总（SD、SEM、95% CI 或 IQR），不能留空。",
    "summary_misplaced": "画原始值的图元（点、箱、直方图等）不能带汇总方式。",
    # 通用：用户确认过的事实
    "unit_unconfirmed": "个体编号列只有用户在对话里确认过才能用；列名像编号只是线索，不算确认。",
    "unit_required": "这种画法必须有用户确认过的个体编号列；先问用户这些数据是不是同一对象的重复测量。",
    "paired_unconfirmed": "「配对」只有用户确认过才成立；没确认就不许画配对连线。",
    # 通用：取值规则
    "box_violin_n_small": f"每组少于 {MIN_N_BOX} 个值时不画箱线和小提琴，改画原始点。",
    "hist_density_n_small": f"每组少于 {MIN_N_HIST} 个值时不画直方图和核密度，改画原始点或 ECDF。",
    "fit_line_n_small": f"每组点少于 {MIN_N_FIT} 个时不画拟合线。",
    "band_n_small": f"误差带和误差线要求至少一半的横轴位置有 {MIN_N_BAND} 个以上的值；几乎每个位置只有一个值时算不出误差，改画原始点或折线。",
    "bar_baseline_invalid": "柱和堆叠柱要求数值不为负、坐标轴含 0，不许用对数轴。",
    "bar_needs_summary": "柱的每个位置只能对应一个值；一个位置有多行数据时要写明按均值还是中位数汇总。",
    "line_duplicate_x_unconfirmed": "同一个 x 有多个值、又没有确认的个体编号时，不许逐点连线，只许画汇总线加误差带。",
    "log_nonpositive": "对数轴上不能有 0 或负数。",
    "dual_axis_unsupported": "不支持双 y 轴：两个量纲不同的量要分面，各画各的坐标轴。",
    "facet_limit_exceeded": f"分面最多 {MAX_FACETS} 格。",
    "group_limit_exceeded": f"颜色分组最多 {MAX_GROUP_LEVELS} 组。",
    "group_keep_invalid": f"只画分组列的几个水平没给对：必须是分组列里真有的水平、1–{adf.MAX_KEEP_LEVELS} 个、互不相同，且该列在这份配方里做分组或类别横轴。",
    "coord_not_allowed": "极坐标只用于沿角度或方位的剖面；其它问题一律用直角坐标。",
    "field_not_planar": "平面分布图要求两个坐标各自至少有 2 个取值，且几乎每个位置（横纵坐标的组合）只有一行；同一位置有多行时颜色会互相盖住，不画。",
    "x_single_valued": "横轴只有一个取值（整列相同，或横纵都有值的那些行里只有一个）时，点全落在一条竖线上；关系图画出来的点至少要有 2 个不同的横坐标。",
    "x_not_usable": "点名的横轴没有被采用：编号列（每行一个编号）和取值全相同的列都不能当横轴。",
    # 排序 / 备选
    "bar_before_raw_points": "能露出原始点时，只有柱加误差线的画法不许排在含原始点的画法前面。",
    "duplicate_candidate": "这个备选和前面的某个备选画法完全相同。",
    "too_many_candidates": f"备选最多给 {MAX_CANDIDATES} 个，多出来的被丢弃。",
    "summarised_not_raw": "这张表每个位置只有一行、还带着现成的误差列（已经汇总过）：不再对它的值算均值 ± 误差、箱线、分布或均值线（sciviz G-053：汇总值不是观测，不能再汇总一次）。",
    # 误差线取自现成的误差列（`FigureRecipe.err`）
    "error_values_negative": "误差列里有负数：误差是离散程度的大小，不能为负。",
    "error_cells_not_unique": "误差线取自现成的误差列时，每个位置（类别 × 分组 × 分面，趋势是分组 × 分面 × 横轴取值）只能有一行；有重复测量的表不画现成的误差列。",
    # 族专属
    "trend_too_few_x": f"不同的横轴取值少于 {MIN_X_TREND} 个时画不出趋势，改画分组比较。",
    "paired_incomplete": f"配对要求横轴恰好两个条件、每个个体在每个条件下至多一个值，且至少 {MIN_PAIRS} 个个体两个条件都有值。",
    "matrix_too_large": f"矩阵最多 {MAX_MATRIX_ROWS} 行、{MAX_MATRIX_COLS} 列。",
    "composition_negative": "构成图的各部分不能为负。",
    "composition_total_not_positive": "构成图每个位置的各部分之和必须为正。",
    "composition_too_many_parts": f"构成图最多 {MAX_COMPOSITION_PARTS} 个部分。",
    "ranking_too_many_items": f"排名最多 {MAX_RANKING_ITEMS} 个条目。",
    "ranking_needs_order": "排名图必须按数值排序（value_desc 或 value_asc）。",
    "interval_bounds_invalid": "区间图要求每一行都是 下限 ≤ 估计值 ≤ 上限。",
    "trajectories_limit_exceeded": f"逐个体轨迹最多 {MAX_TRAJECTORIES} 个个体，多了改画汇总线加误差带。",
    "dose_nonpositive": "剂量反应要求剂量大于 0。",
    # 夹着文字格的数值列的处理规则（`FigureRecipe.cells`）
    "cell_rule_invalid": "这条处理规则不对：列不存在、不是这次画图用到的数值列、没有夹着文字、或同一列写了两条。",
    "cell_map_too_large": f"映射规则最多写 {MAX_MAP_KEYS} 项。",
    "cell_map_value_invalid": "映射到的值必须是有限的数，或写成缺失（null）。",
    "cell_map_key_unknown": "映射里写的原文在这一列的文字格里找不到（去掉首尾空白后要逐字相同）。",
    # 配方本身不合格（`from_dict`）
    "recipe_malformed": "配方的结构不对：不是对象，或字段类型不对。",
    "recipe_unknown_key": "配方里出现了不认识的字段。",
    "recipe_unknown_value": "配方里的画法、汇总、坐标、族等取值不在允许的范围内。",
    "recipe_layer_count": f"配方要有 {MIN_LAYERS} 到 {MAX_LAYERS} 层。",
    "recipe_why_invalid": f"给用户看的那句话要非空、不超过 {MAX_WHY} 字、不含换行。",
}
#: 拒绝码 → 属于哪个族；不在这里的就是通用。由 `FAMILIES[*].rejects` 反推，不另写一份。
_FAMILY_ONLY: dict[str, str] = {}

#: 这些原因的出路是「先问用户一个选择题」，不是换画法
ASK_FIRST = frozenset({"unit_required", "paired_unconfirmed", "unit_unconfirmed"})

#: 需要读行数据才能判的码（没给 `values` 时 `eligible()` 列在 `unchecked`）
VALUE_RULES = frozenset(
    {
        "box_violin_n_small",
        "hist_density_n_small",
        "fit_line_n_small",
        "band_n_small",
        "bar_baseline_invalid",
        "bar_needs_summary",
        "line_duplicate_x_unconfirmed",
        "log_nonpositive",
        "trend_too_few_x",
        "paired_incomplete",
        "composition_negative",
        "composition_total_not_positive",
        "interval_bounds_invalid",
        "trajectories_limit_exceeded",
        "dose_nonpositive",
        "field_not_planar",
    }
)

#: `RecipeError` 与 `Problem` 的稳定码闭集（前端 `errors:backend.<code>` 有中英文文案，`tests/test_error_codes.py` 读这张表）
ERROR_CODES = tuple(REJECTIONS)


class RecipeError(ValueError):
    """配方读不成结构化对象。`code` 必须在 `ERROR_CODES` 里（构造时校验：新码不登记当场抛）。"""

    def __init__(self, code: str, detail: str = ""):
        if code not in ERROR_CODES:
            raise ValueError(f"未登记的 RecipeError 码：{code}")
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Problem:
    """一条不合格：稳定码 + 它落在配方的哪个字段（`layers[1].mark`、`y`……）+ 一小段给模型看的细节。"""

    code: str
    field: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        if self.code not in ERROR_CODES:
            raise ValueError(f"未登记的 Problem 码：{self.code}")

    def to_dict(self) -> dict:
        return {"code": self.code, "field": self.field, "detail": self.detail}


# --------------------------------------------------------------------------- 十二类科学问题（唯一权威表）
@dataclass(frozen=True)
class FamilySpec:
    """一类科学问题。列角色类型 token：`num` 数值列、`ord` 数值或日期列（有顺序）、`cat` 分组列（2–12 个取值、有重复，
    即 `DataSummary.groups`）、`label` 文字列（标签，取值个数不限）。`unit`：`no` 不用个体编号 / `optional` 用户确认过才可带 /
    `required` 必须有确认过的。`x_free_marks`：这些图元不许同时给横轴（分布按颜色分组，不按横轴类别）。"""

    key: str
    title: str
    batch: int
    when_use: str
    when_not: str
    x_types: tuple[str, ...]
    x_required: bool
    y_types: tuple[str, ...]
    y_min: int
    y_max: int
    marks: tuple[str, ...]
    primary: tuple[str, ...]
    group: bool = True
    facet: bool = True
    unit: str = "no"
    paired: bool = False
    polar: bool = False
    explicit_bounds: bool = False
    order_required: bool = False
    x_free_marks: tuple[str, ...] = ()
    rejects: tuple[str, ...] = ()


_RAW_PLUS = ("points", "jitter")

FAMILIES: dict[str, FamilySpec] = {
    f.key: f
    for f in (
        FamilySpec(
            "comparison",
            "比较各组",
            1,
            when_use="读者要比较几组某个量的高低。每组值不多时画原始点并叠均值 / 中位数及写明的误差线；"
            "组多值多时可用箱线或小提琴看分布。",
            when_not="组之间有顺序且读者想看变化趋势（用 trend）；数据其实是同一对象前后测（先问，确认后用 paired）；"
            "只想要「均值柱加误差线」而每组值不多时不用，原始点信息更多。",
            x_types=("cat",),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=1,
            marks=("points", "jitter", "box", "violin", "bar", "errorbar", "hline_summary"),
            primary=("points", "jitter", "box", "violin", "bar"),
            unit="optional",
            rejects=("bar_before_raw_points",),
        ),
        FamilySpec(
            "trend",
            "看变化趋势",
            1,
            when_use="横轴有序连续（时间、温度、浓度梯度）、同一对象被连续跟踪，读者要看量随它怎么变。"
            "同一 x 有重复测量时画汇总线加误差带，个体编号确认过才可逐个体连线。",
            when_not="横轴是无序类别（用 comparison，不连线）；只有 2 个横轴取值（连线夸大了「趋势」）；"
            "两个量纲不同的量要放同一张图时（分面，不做双 y 轴）。",
            x_types=("ord",),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=MULTI_Y_MAX,
            marks=("line", "step", "band", "points", "errorbar", "fit_line", "hline_summary"),
            primary=("line", "step", "points"),
            unit="optional",
            rejects=("trend_too_few_x",),
        ),
        FamilySpec(
            "relationship",
            "看两个量的关系",
            1,
            when_use="两个都是数值的量，读者要看一个随另一个怎么变、有没有关联（散点，可叠描述性拟合线；不报显著性）。"
            "两个坐标本身是位置（空间坐标、二维参数扫描）、每个位置一个值时，用 field_map：两个坐标当横轴与纵轴，数值（`color`）用颜色表示，带色条、不插值。",
            when_not="其中一个是类别（用 comparison）；横轴是时间且同一对象连续跟踪（用 trend）；点很少时不叠拟合线；"
            "空间坐标对高度（或别的量）不画散点加拟合线，用 field_map。",
            x_types=("num",),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=1,
            marks=("points", "fit_line", "identity_line", "field_map"),
            primary=("points", "field_map"),
            rejects=("x_single_valued", "field_not_planar"),
        ),
        FamilySpec(
            "distribution",
            "看分布",
            1,
            when_use="读者要看一个量取值的分布：集中在哪、散多开、有没有离群或双峰。单组用直方图 / 密度，多组用 ECDF、箱线或小提琴叠原始点。",
            when_not="要比较的只是各组均值（用 comparison）；每组值太少时不画直方图 / 密度（画原始点）。直方图 / 密度 / ECDF 不用对数轴，也不与箱线、小提琴、原始点叠在同一张图里（值在横轴与纵轴不同）；ECDF 不与直方图 / 密度叠（纵轴含义不同）。",
            x_types=("cat",),
            x_required=False,
            y_types=("num",),
            y_min=1,
            y_max=1,
            marks=("hist", "ecdf", "density", "box", "violin", "jitter", "points"),
            primary=("hist", "ecdf", "density", "box", "violin"),
            x_free_marks=("hist", "ecdf", "density"),
        ),
        FamilySpec(
            "paired",
            "前后 / 配对比较",
            2,
            when_use="同一对象在两个条件下各测一次（给药前后、左右侧），读者要看每个对象各自的变化：用配对连线加原始点。现在能出图的只有长表写法：`x` 是两个取值的条件列、`unit` 是对象编号列、`y` 一个数值列，不给 `group` / `facet`；用户确认过是配对才能用。",
            when_not="没有用户确认的配对关系（先问，不猜；列名像编号只是线索）；条件多于两个（用 trajectories）；各组不同对象（用 comparison）。",
            x_types=("cat",),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=1,
            # 模板只实现连线 + 原始点 + 均值短线（ADR 0178 修订 2026-12-13 有意收窄：箱线 / 误差线叠在两个条件上遮住连线）
            marks=("paired_lines", "points", "hline_summary"),
            primary=("paired_lines",),
            group=False,
            unit="required",
            paired=True,
            rejects=("paired_incomplete",),
        ),
        FamilySpec(
            "matrix",
            "矩阵（热图）",
            2,
            when_use="行 × 列的一张数值表（相关矩阵、混淆矩阵、基因 × 样本），读者要找高低模式：热图，格子少时可用点阵。",
            when_not=f"行列太多（超过 {MAX_MATRIX_ROWS} × {MAX_MATRIX_COLS}，先聚合）；表是长格式的分组数据（用 comparison / distribution）。",
            x_types=("label",),
            x_required=True,
            y_types=("num",),
            y_min=2,
            y_max=MAX_Y,
            # 点阵（`dot_matrix`）没有模板，不列（允许的图元都要画得出，`tests/test_ai_data_template.py` 看护）
            marks=("heatmap",),
            primary=("heatmap",),
            group=False,
            facet=False,
            rejects=("matrix_too_large",),
        ),
        FamilySpec(
            "composition",
            "构成（占比）",
            2,
            when_use="整体由几个部分组成、部分之和有意义（比例、计数构成），读者要看各部分占多少：堆叠柱。现在能出图的只有宽表写法：`x` 是类别列、`y` 是 2 个以上的部分列、不给 `group`。",
            when_not=f"各部分可能为负或合计为零；部分多于 {MAX_COMPOSITION_PARTS} 个（合并小项）；读者要精确比较各部分（用 ranking，堆叠柱中间的段难比较）。",
            x_types=("cat", "label"),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=MAX_Y,
            marks=("stacked_bar", "bar"),
            primary=("stacked_bar", "bar"),
            rejects=(
                "composition_negative",
                "composition_total_not_positive",
                "composition_too_many_parts",
            ),
        ),
        FamilySpec(
            "ranking",
            "排名",
            2,
            when_use="一堆条目各有一个值（基因表达量、方法得分），读者要看谁高谁低：按数值排序的条形 / 点图。",
            when_not=f"条目超过 {MAX_RANKING_ITEMS} 个（只取前后若干）；值有重复测量而要比较分布（用 comparison）。",
            x_types=("label", "cat"),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=1,
            marks=("bar", "points", "errorbar", "hline_summary"),
            primary=("bar", "points"),
            order_required=True,
            rejects=("ranking_too_many_items", "ranking_needs_order"),
        ),
        FamilySpec(
            "interval",
            "区间估计",
            3,
            when_use="每个条目已有估计值和上下限（效应量及其区间、森林图）：点加区间线。区间的含义（CI、SD、范围）要问用户，写进图注。",
            when_not="只有原始数据、没有现成区间（用 comparison 自己汇总，写明 SD / SEM / 95% CI）；区间含义不明时不画。",
            x_types=("label", "cat", "ord"),
            x_required=True,
            y_types=("num",),
            y_min=3,
            y_max=3,
            marks=("errorbar", "points"),
            primary=("errorbar",),
            group=False,
            facet=False,
            explicit_bounds=True,
            rejects=("interval_bounds_invalid",),
        ),
        FamilySpec(
            "trajectories",
            "逐个体的变化轨迹",
            3,
            when_use="同一批个体被反复测量（每只小鼠的体重曲线），读者要看每个个体各自怎么变：每个个体一条线，可叠汇总线加误差带。",
            when_not=f"没有用户确认的个体编号（先问）；个体多于 {MAX_TRAJECTORIES} 个（改画汇总线加误差带）；横轴无序。",
            x_types=("ord",),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=1,
            marks=("line", "band", "points", "hline_summary"),
            primary=("line",),
            unit="required",
            rejects=("trajectories_limit_exceeded",),
        ),
        FamilySpec(
            "dose_response",
            "剂量反应",
            3,
            when_use="剂量（浓度）由低到高、反应随之变化：横轴常用对数，点加误差线，可叠描述性拟合线。",
            when_not="剂量不是数值或含 0 / 负数（0 剂量对照单独成组，用 comparison）；点太少不叠拟合线。",
            x_types=("num",),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=1,
            marks=("points", "errorbar", "line", "fit_line", "band"),
            primary=("points",),
            rejects=("dose_nonpositive",),
        ),
        FamilySpec(
            "profile",
            "沿位置的剖面",
            3,
            when_use="一个量沿位置 / 深度 / 波长 / 角度连续分布（光谱、色谱、深度剖面、方向图），一列横轴加一到几列曲线；角度数据才可用极坐标。",
            when_not="横轴是无序类别；多条曲线量纲不同（分面，不做双 y 轴）；不是角度的数据不用极坐标。",
            x_types=("ord",),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=4,
            marks=("line", "step", "band", "points", "hline_summary"),
            primary=("line", "step", "points"),
            polar=True,
        ),
        FamilySpec(
            "special",
            "固定列角色的专业图",
            3,
            when_use="列名写明了固定角色的表：气泡、事件栅格、SHAP 蜂群、信号堆叠、山脊、雷达、桑基、环形网络、饼、三维曲线。只由规则按列名与取值给出。",
            when_not="列名没有写明角色，或表里有交代不了的列（用普通的比较 / 趋势 / 关系图）。",
            x_types=("ord", "cat", "label"),
            x_required=True,
            y_types=("num",),
            y_min=1,
            y_max=6,
            marks=("points", "line"),
            primary=("points", "line"),
            facet=False,
        ),
    )
}
FAMILY_KEYS = tuple(FAMILIES)

#: 现在真有模板、能出图的族。**唯一出处在这里**（本模块是叶子，模板模块 import 本模块，不能反过来——import 环门禁）；
#: `ai_data_template` 在 import 时核它的 `RENDERERS` 与这张表逐项相同，多写少写当场抛。
#: 批次 2 / 3 与批次 1 里还没写模板的族有完整的资格判定，但不在表里，模板逐族打开。
RENDERABLE: tuple[str, ...] = (
    "comparison",
    "trend",
    "relationship",
    "distribution",
    "composition",
    "paired",
    "matrix",
    "interval",
    "special",
)
#: 只由规则写的族（ADR 0178 修订 2026-12-15）：热图只作规则给的备选，模型写的这一族的配方在解析时丢掉（`ai_data_model`），
#: 告诉模型「哪些族能画」时也不列它（`family_eligibility` 的 `renderable`）
RULE_ONLY_FAMILIES = frozenset({"matrix", "interval", "special"})


def renderable(family: str) -> bool:
    """这类图现在有模板能画吗（`RENDERABLE`）。"""
    if family not in FAMILIES:
        raise ValueError(f"未知的族：{family}")
    return family in RENDERABLE


for _f in FAMILIES.values():
    for _c in _f.rejects:
        if _c not in REJECTIONS or _c in _FAMILY_ONLY:
            raise ValueError(f"族 {_f.key} 的拒绝码 {_c} 未登记或被两个族共用")
        _FAMILY_ONLY[_c] = _f.key
COMMON_REJECTIONS = tuple(
    c for c in REJECTIONS if c not in _FAMILY_ONLY and not c.startswith("recipe_")
)
RECIPE_REJECTIONS = tuple(c for c in REJECTIONS if c.startswith("recipe_"))


# --------------------------------------------------------------------------- 配方
@dataclass(frozen=True)
class Layer:
    mark: str
    summary: str = SUMMARY_NONE
    role: str = "main"

    def to_dict(self) -> dict:
        return {"mark": self.mark, "summary": self.summary, "role": self.role}


_RECIPE_KEYS = (
    "table",
    "sheet",
    "family",
    "layers",
    "coord",
    "x",
    "y",
    "group",
    "facet",
    "unit",
    "paired",
    "order",
    "orient",
    "scale",
    "why",
    "cells",
    "numcat",
    "stack",
    "err",
    "err_kind",
    "keep_column",
    "keep_levels",
    "color",
)
_CELL_KEYS = ("column", "mode", "map", "rest")
_RECIPE_REQUIRED = ("table", "family", "layers", "y", "why")
_LAYER_KEYS = ("mark", "summary", "role")


def _name(value, what: str, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > MAX_NAME
        or _has_control(value)
    ):
        raise RecipeError("recipe_malformed", what)
    return value


def _names(value, what: str, limit: int = MAX_NUMCAT) -> tuple[str, ...]:
    """列名数组（`numcat` / `stack`）：必须是 0–`limit` 个列名的数组，否则 `recipe_malformed`。"""
    if not isinstance(value, list) or len(value) > limit:
        raise RecipeError("recipe_malformed", what)
    return tuple(_name(v, what) for v in value)


def _listed(v):
    return list(v) if isinstance(v, tuple) else v


def _err_field(value) -> str | tuple[str, ...] | None:
    """`err`：缺省 None；字符串 = 单个 y 的误差列；2–`MULTI_Y_MAX` 个列名的数组 = 多个 y 各自的误差列（一个元素的数组不是合法写法——单个就写字符串）。"""
    if isinstance(value, list):
        if not 2 <= len(value) <= MULTI_Y_MAX:
            raise RecipeError("recipe_malformed", "err")
        return tuple(_name(v, "err") for v in value)
    return _name(value, "err", optional=True)


def _err_kind_field(value) -> str | tuple[str, ...] | None:
    if value is None:
        return None
    if isinstance(value, list):
        if not 2 <= len(value) <= MULTI_Y_MAX:
            raise RecipeError("recipe_malformed", "err_kind")
        return tuple(_choice(v, ERR_KINDS, "err_kind") for v in value)
    return _choice(value, ERR_KINDS, "err_kind")


def _has_control(s: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in s)


def _choice(value, allowed: tuple[str, ...], what: str) -> str:
    if not isinstance(value, str):
        raise RecipeError("recipe_malformed", what)
    if value not in allowed:
        raise RecipeError("recipe_unknown_value", what)
    return value


def _cells_from(raw) -> tuple[CellRule, ...]:
    if not isinstance(raw, list) or len(raw) > MAX_Y:
        raise RecipeError("recipe_malformed", "cells")
    return tuple(CellRule.from_dict(c) for c in raw)


@dataclass(frozen=True)
class CellRule:
    """一列数值里夹着的文字格怎么处理（声明式，不含代码）。`mode`：`skip` 当缺失 / `extract` 取第一个数 / `map` 原文→数或缺失
    （`mapping` 是 `((原文, 数 | None), ...)`，`rest` 是不在映射里的按 `skip` 还是 `extract`）。用户的数据文件永不改写——规则只在读表时对内存里的副本生效
    （`ai_data_figure.apply_cells`，生成的脚本与父进程同一份源码）。"""

    column: str
    mode: str
    mapping: tuple[tuple[str, float | None], ...] = ()
    rest: str = "skip"

    def args(self) -> tuple:
        """`apply_cells` 要的 `(列, 方式, 映射字典, 其余)`。"""
        return (self.column, self.mode, dict(self.mapping), self.rest)

    def to_dict(self) -> dict:
        out: dict = {"column": self.column, "mode": self.mode}
        if self.mode == "map":
            out["map"] = {k: v for k, v in self.mapping}
            out["rest"] = self.rest
        return out

    @classmethod
    def from_dict(cls, data) -> CellRule:
        if not isinstance(data, dict):
            raise RecipeError("recipe_malformed", "cell rule")
        bad = [k for k in data if k not in _CELL_KEYS]
        if bad:
            raise RecipeError("recipe_unknown_key", "cells." + ",".join(sorted(map(str, bad)))[:60])
        if "column" not in data or "mode" not in data:
            raise RecipeError("recipe_malformed", "cell rule")
        mode = _choice(data["mode"], CELL_MODES, "mode")
        rest = _choice(data.get("rest", "skip"), CELL_REST, "rest")
        raw = data.get("map", {})
        if not isinstance(raw, dict) or (mode != "map" and raw):
            raise RecipeError("recipe_malformed", "cells.map")
        pairs = []
        for k, v in raw.items():
            if (
                not isinstance(k, str)
                or len(k) > MAX_CELL_TEXT
                or isinstance(v, bool)
                or not (v is None or isinstance(v, (int, float)))
            ):
                raise RecipeError("recipe_malformed", "cells.map")
            pairs.append((k, None if v is None else float(v)))
        return cls(_name(data["column"], "cells.column") or "", mode, tuple(pairs), rest)


@dataclass(frozen=True)
class FigureRecipe:
    """模型唯一能交的东西：一份闭集配方。`why` 是给用户看的一句话，只显示，不进脚本。"""

    table: str
    family: str
    layers: tuple[Layer, ...]
    y: tuple[str, ...]
    why: str
    sheet: str | None = None
    coord: str = "cartesian"
    x: str | None = None
    group: str | None = None
    facet: str | None = None
    unit: str | None = None
    paired: bool = False
    order: str = "as_given"
    scale: str = "linear"
    #: 朝向（`ORIENTS`）：`h` = 横向排序点图（类别名在左、从高到低排在上、每行一条极淡引导线；只有 `_is_ranked` 形状允许，`validate_recipe` 判）。`v` = 从前的画法，不进 `to_dict`。
    orient: str = "v"
    cells: tuple[CellRule, ...] = ()
    #: 「这一列是整数编码、按类别用」：被点名当分组 / 分面 / 类别横轴的数值列（`DataSummary.numcat` 里的列）。配方里这一条事实贯穿
    #: 校验（`validate_recipe` 把它们当类别列）→ 脚本（读表后 `apply_numcat` 规范成整数写法、类别按数值升序）→ 落盘再校验 → 指纹核对。
    #: 空 = 与从前逐字相同；规则（没有人点名）永远不写它。
    numcat: tuple[str, ...] = ()
    #: 「把这几列当分组」：被点名的 2–`STACK_MAX_COLUMNS` 个同一种量的数值列（宽表：每列一个条件 / 一次重复）在逻辑上转成长表——一列值（`stack_names` 的第一个）、
    #: 一列类别（第二个，取值 = 原来的列名原文、顺序 = `stack` 里的顺序）；`y` 是那个值列、类别列做 `x`（比较类）或 `group`（分布类）。这一条事实贯穿
    #: 校验（`validate_recipe` 按转换后的长表看）→ 脚本（读表后 `apply_stack`）→ 落盘再校验 → 指纹核对。空 = 与从前逐字相同；规则永远不写它。
    stack: tuple[str, ...] = ()
    #: `stack` 的几列是**重复测量**（`replicate_columns`：`Control_1..3`）：与 `stack` 等长，每列属于哪个条件（类别列的取值；只有一个条件时没有类别列）。
    #: 空 = 上面那种「每列自成一组」。`stack_x`：转成长表时一起带过去的横轴列（没有 = 比较 / 分布类）。只有规则自己写，脚本里是 `STACK_LABELS` / `STACK_X` 字面量。
    stack_labels: tuple[str, ...] = ()
    stack_x: str | None = None
    #: 每两列是一组 x / y（用户在右栏点选，`answers.wide == "xy_pairs"`）：与 `stack` 等长，`stack[i]` 的横轴列是 `stack_xs[i]`，长表的横轴列名是 `x`
    #: （`stack_x_name`）。与 `stack_x` 互斥；只有规则自己写。空 = 与从前逐字相同
    stack_xs: tuple[str, ...] = ()
    #: 每个系列自己的误差列（与 `stack` 等长；`grouped_error_columns`）：转成长表时并成一列 `STACK_ERR`，`err` 就是它。只有规则自己写。空 = 与从前逐字相同
    stack_err: tuple[str, ...] = ()
    #: 列名写成「条件 | 组别」时每一列的条件（与 `stack` 等长；`conventions.two_factors`，组别在 `stack_labels`）：长表的横轴列是 `STACK_FACTOR`。
    #: 组别也可以取自表里的分组列（`stack_x`，`condition_columns`：同一批对象在两个条件下各测一次）。只有规则自己写。空 = 与从前逐字相同
    stack_factors: tuple[str, ...] = ()
    #: 「误差线取自表里这一列」：被点名的现成误差列（数值列，名字在说「我是误差量」或用户点了它；每个位置只有一行，已汇总的表）。这一条事实贯穿
    #: 校验（`validate_recipe`：列要存在、是数值列、不是别的角色、画的行里非负、每个位置一行）→ 脚本（读表后按同一份行过滤取值，`ax.errorbar(..., yerr=列的值)`）→
    #: 来源注释。空 = 与从前逐字相同；规则只在 `paired_error` 配上了一列、且表是「每个位置一行」时才写它，模型 / 用户点名不写。
    #: 多个 y 列（趋势类，每个 y 各配各的误差列）时是与 `y` 等长的列名数组（`err_cols`）；单个 y 仍是字符串（与从前逐字相同）。
    err: str | tuple[str, ...] | None = None
    #: 上一列是哪一种误差（`ERR_KINDS`）：名字说了就是名字说的（`sd` / `sem` / `ci` → `ci95`），名字只说「误差」记 `unknown`（**绝不当成 SD**），
    #: 用户点选的（`answers.error`）覆盖名字。`err` 给了就必须有它（G-065：误差线必须写明是哪一种）。
    #: 多个 y 时同样是与 `err` 等长的数组（每个 y 一个种类，可以不同）。
    err_kind: str | tuple[str, ...] | None = None
    #: 「只画分组列的这几个水平」（ADR 0178 修订 2026-12-03）：被点名的、水平很多的文字分组列（`DataSummary.many`，或 `groups` 里水平数 > `MAX_GROUP_LEVELS` 的列）
    #: 与要画的水平（1–`adf.MAX_KEEP_LEVELS` 个、按缺省顺序）。列必须在这份配方里做 `group` 或比较类的 `x`。这一条事实贯穿校验（`validate_recipe` 按只剩这几个水平的表看）→
    #: 脚本（读表后 `apply_group_keep`，脚本里是 `KEEP_COLUMN` / `KEEP` 字面量）→ 期望指纹 → 没画的行（`group_not_selected`）。空 = 与从前逐字相同；规则永远不写它。
    keep_column: str | None = None
    keep_levels: tuple[str, ...] = ()
    #: 平面分布图（`field_map`）里用颜色表示的数值列：`x` / `y[0]` 是两个坐标，`color` 是每个位置的量。只有 `field_map` 配方有它，别的配方不许带
    #: （`validate_recipe` 判 `roles_invalid`）；空 = 与从前逐字相同（`to_dict` 不出这个键，来源注释与脚本文本都不变）。
    color: str | None = None
    #: 上下分格（ADR 0178 修订 2026-12-12，`panel_columns`）：与 `y` 等长，每个纵轴列画在第几格（0 起、自上而下，共 2–`MAX_PANELS` 格、共用横轴，
    #: 各格各有自己的纵轴）。只有趋势类、只有规则自己写（模型写不出这个键，与 `stack_labels` 同理）；空 = 与从前逐字相同。
    panels: tuple[int, ...] = ()
    #: 占比图里的「整体」列（ADR 0178 修订 2026-12-15，维护者裁决）：构成族、`y` 只有一个「部分」列、`x` 是类别列时，每根柱画「部分 / 整体」与
    #: 「整体 − 部分」两段（换算成占整体的百分比）。只有规则写（话里明说看占比 + `share_default` 认出「部分 ≤ 整体」）；模型写不出这个键。
    #: 空 = 与从前逐字相同（`to_dict` 不出这个键，脚本文本不变）。
    whole: str | None = None
    #: 占比图「这几行是同一个整体的几个部分」（同一修订）：构成族、`x` 是每行一个名字的类别列、`y` 只有一个计数列时，画**一根** 100% 的柱，
    #: 每行一段（换算成占合计的百分比）。只有规则写；False = 与从前逐字相同。与 `whole` 互斥。
    one_whole: bool = False
    #: 方阵热图（ADR 0178 修订 2026-12-17，维护者裁决）：行与列是同一组变量 / 对象（`square_matrix`）。`corr` = 相关系数矩阵（对角线全 1、值都在
    #: [−1, 1]、对称）：红蓝发散色、色阶固定 −1..1、0 为白；`square` = 其他方阵：顺序色、色阶取最小 / 最大。两种都画正方格。
    #: 只有规则写（模型写不出这个键）；None = 与从前逐字相同（「名字列 × 样本列」的热图）。
    matrix_kind: str | None = None
    #: 散点图上的水平参考线：表里整列同一个数的几列（`agreement_columns`：偏倚与一致性界限）。只有规则写；空 = 与从前逐字相同
    ref_lines: tuple[str, ...] = ()
    #: 堆叠柱顶上的误差线：表里「各部分合计的误差」那一列（`total_error_columns`，`Total_SD`）。只有规则写；空 = 与从前逐字相同
    total_err: str | None = None
    #: 固定列角色的专业图（`ai_data_special.SPECIALS`）是哪一种，以及按那一种的次序排的列（没有的角色是 None）。只有规则写；空 = 与从前逐字相同
    special: str | None = None
    special_cols: tuple[str | None, ...] = ()
    #: 分峰拟合图（`peak_fit_columns`；`PEAK_FITS`）：`y` 依次是 原始、背景、包络线、各个峰。`relative` = 峰列不含背景，画的时候叠到背景上；`absolute` = 峰列已含背景；
    #: `as_given` = 说不清，按原值画线、不填充。只有规则写；空 = 与从前逐字相同
    peak_fit: str | None = None
    #: 趋势类按领域惯例的画法（`ai_data_conventions.CONVENTIONS`：横轴反向、阻抗谱、0–1 对角线、决策曲线）。只有规则写（`_with_conventions`），不改数据角色；空 = 与从前逐字相同
    convention: str | None = None
    #: 照参考图来画时的分类配色（`ai_data_look.usable_palette`：`#rrggbb`，已核过彼此分得开）。只有规则写（模型写不出这个键）；空 = 缺省配色、与从前逐字相同
    palette: tuple[str, ...] = ()
    #: 参考图里每个类别一种颜色：比较类、没有分组时按类别取 `palette`（有分组时颜色仍表示分组）。只与 `palette` 一起由规则写；False = 与从前逐字相同
    color_by_x: bool = False
    #: 显著性标注（`ai_data_signif`）：`(类别, 分组, 类别, 分组, P 值)`，P 值只来自用户填的；`signif_as` 是图上写星号还是 P 值。空 = 与从前逐字相同
    signif: tuple[tuple[str, str, str, str, str], ...] = ()
    signif_as: str | None = None
    #: 编号坐标的独立小图可以选择不同刻度。仅在刻度不一致时由规则写入，与 stack_xs 一一对应。
    panel_scales: tuple[str, ...] = ()

    @property
    def channel_panels(self) -> bool:
        """每个原始值列独占一格并使用自己的坐标。用于脚本布局及界面回填。"""
        return bool(
            self.family == "trend"
            and self.stack_xs
            and self.facet == STACK_CAT
            and not self.group
            and len(set(self.stack_labels)) == len(self.stack_xs)
        )

    @property
    def indexed_pairs(self) -> tuple[tuple[str, str], ...]:
        """当前这张图用到的带序号的坐标对。多张图可以分别取用原表中不同的组。"""
        if not self.stack_xs or len(self.stack_xs) != len(self.stack):
            return ()
        return indexed_axes([c for pair in zip(self.stack_xs, self.stack) for c in pair])

    @property
    def err_cols(self) -> tuple[str, ...]:
        """误差列名（单 y 一个、多 y 与 `y` 等长；没有 = 空）。"""
        return () if self.err is None else ((self.err,) if isinstance(self.err, str) else self.err)

    @property
    def err_kinds(self) -> tuple[str, ...]:
        """与 `err_cols` 逐项对应的种类（缺 = 空）。"""
        k = self.err_kind
        return () if k is None else ((k,) if isinstance(k, str) else k)

    @classmethod
    def from_dict(cls, data) -> FigureRecipe:
        """严格：不是对象 / 未知键 / 缺必填键 / 类型不对 → `recipe_malformed`、`recipe_unknown_key`；取值不在闭集 →
        `recipe_unknown_value`；层数不是 1–4 → `recipe_layer_count`；`why` 不合格 → `recipe_why_invalid`。"""
        if not isinstance(data, dict):
            raise RecipeError("recipe_malformed", "not an object")
        unknown = [k for k in data if k not in _RECIPE_KEYS]
        if unknown:
            raise RecipeError("recipe_unknown_key", ",".join(sorted(map(str, unknown)))[:80])
        missing = [k for k in _RECIPE_REQUIRED if k not in data]
        if missing:
            raise RecipeError("recipe_malformed", "missing " + ",".join(missing))
        raw_layers = data["layers"]
        if not isinstance(raw_layers, list):
            raise RecipeError("recipe_malformed", "layers")
        if not MIN_LAYERS <= len(raw_layers) <= MAX_LAYERS:
            raise RecipeError("recipe_layer_count", str(len(raw_layers)))
        layers = []
        for item in raw_layers:
            if not isinstance(item, dict):
                raise RecipeError("recipe_malformed", "layer")
            bad = [k for k in item if k not in _LAYER_KEYS]
            if bad:
                raise RecipeError(
                    "recipe_unknown_key", "layer." + ",".join(sorted(map(str, bad)))[:60]
                )
            if "mark" not in item:
                raise RecipeError("recipe_malformed", "layer.mark")
            layers.append(
                Layer(
                    _choice(item["mark"], MARKS, "mark"),
                    _choice(item.get("summary", SUMMARY_NONE), SUMMARIES, "summary"),
                    _choice(item.get("role", "main"), LAYER_ROLES, "role"),
                )
            )
        ys = data["y"]
        if not isinstance(ys, list) or not 1 <= len(ys) <= MAX_Y:
            raise RecipeError("recipe_malformed", "y")
        why = data["why"]
        if not isinstance(why, str):
            raise RecipeError("recipe_malformed", "why")
        if not why.strip() or len(why) > MAX_WHY or _has_control(why):
            raise RecipeError("recipe_why_invalid")
        paired = data.get("paired", False)
        if not isinstance(paired, bool):
            raise RecipeError("recipe_malformed", "paired")
        sheet = data.get("sheet")
        if (data.get("keep_column") is None) != (not data.get("keep_levels")):
            raise RecipeError("recipe_malformed", "keep_levels")
        return cls(
            table=_name(data["table"], "table"),
            family=_choice(data["family"], FAMILY_KEYS, "family"),
            layers=tuple(layers),
            y=tuple(_name(c, "y") for c in ys),
            why=why,
            sheet=_name(sheet, "sheet", optional=True),
            coord=_choice(data.get("coord", "cartesian"), COORDS, "coord"),
            x=_name(data.get("x"), "x", optional=True),
            group=_name(data.get("group"), "group", optional=True),
            facet=_name(data.get("facet"), "facet", optional=True),
            unit=_name(data.get("unit"), "unit", optional=True),
            paired=paired,
            order=_choice(data.get("order", "as_given"), ORDERS, "order"),
            scale=_choice(data.get("scale", "linear"), SCALES, "scale"),
            orient=_choice(data.get("orient", "v"), ORIENTS, "orient"),
            cells=_cells_from(data.get("cells", [])),
            numcat=_names(data.get("numcat", []), "numcat"),
            stack=_names(data.get("stack", []), "stack", STACK_NAMED_MAX),
            err=_err_field(data.get("err")),
            err_kind=_err_kind_field(data.get("err_kind")),
            keep_column=_name(data.get("keep_column"), "keep_column", optional=True),
            color=_name(data.get("color"), "color", optional=True),
            keep_levels=_names(
                data.get("keep_levels", []),
                "keep_levels",
                adf.MAX_RANK_KEEP if data.get("orient") == "h" else adf.MAX_KEEP_LEVELS,
            ),
        )

    def to_dict(self) -> dict:
        return {
            "table": self.table,
            "sheet": self.sheet,
            "family": self.family,
            "layers": [layer.to_dict() for layer in self.layers],
            "coord": self.coord,
            "x": self.x,
            "y": list(self.y),
            "group": self.group,
            "facet": self.facet,
            "unit": self.unit,
            "paired": self.paired,
            "order": self.order,
            "scale": self.scale,
            "why": self.why,
            **({"orient": self.orient} if self.orient != "v" else {}),
            **({"cells": [c.to_dict() for c in self.cells]} if self.cells else {}),
            **({"numcat": list(self.numcat)} if self.numcat else {}),
            **({"stack": list(self.stack)} if self.stack else {}),
            **({"stack_labels": list(self.stack_labels)} if self.stack_labels else {}),
            **({"stack_x": self.stack_x} if self.stack_x is not None else {}),
            **({"stack_xs": list(self.stack_xs)} if self.stack_xs else {}),
            **({"panel_scales": list(self.panel_scales)} if self.panel_scales else {}),
            **({"stack_err": list(self.stack_err)} if self.stack_err else {}),
            **({"stack_factors": list(self.stack_factors)} if self.stack_factors else {}),
            **({"err": _listed(self.err)} if self.err is not None else {}),
            **({"err_kind": _listed(self.err_kind)} if self.err_kind is not None else {}),
            **({"keep_column": self.keep_column} if self.keep_column is not None else {}),
            **({"keep_levels": list(self.keep_levels)} if self.keep_levels else {}),
            **({"color": self.color} if self.color is not None else {}),
            **({"panels": list(self.panels)} if self.panels else {}),
            **({"whole": self.whole} if self.whole is not None else {}),
            **({"one_whole": True} if self.one_whole else {}),
            **({"matrix_kind": self.matrix_kind} if self.matrix_kind is not None else {}),
            **({"ref_lines": list(self.ref_lines)} if self.ref_lines else {}),
            **({"total_err": self.total_err} if self.total_err is not None else {}),
            **(
                {"special": self.special, "special_cols": list(self.special_cols)}
                if self.special is not None
                else {}
            ),
            **({"peak_fit": self.peak_fit} if self.peak_fit is not None else {}),
            **({"convention": self.convention} if self.convention is not None else {}),
            **({"palette": list(self.palette)} if self.palette else {}),
            **({"color_by_x": True} if self.color_by_x else {}),
            **(
                {"signif": [list(m) for m in self.signif], "signif_as": self.signif_as}
                if self.signif
                else {}
            ),
        }


@dataclass(frozen=True)
class Confirmed:
    """用户在对话里点选确认过的事实。`design`：独立 / 配对 / 重复测量；`unit_col`：个体编号列。**只有这里有的才算数**——
    `DataSummary.id_like` / `repeats` 只是线索，绝不当成已确认。"""

    design: str | None = None
    unit_col: str | None = None

    def __post_init__(self) -> None:
        if self.design is not None and self.design not in DESIGNS:
            raise ValueError(f"未知的设计：{self.design}")


# --------------------------------------------------------------------------- 列类型
def _find(profile: adf.FolderProfile, table: str, sheet: str | None) -> adf.TableEntry | None:
    for t in profile.tables:
        if t.path == table and t.sheet == sheet:
            return t
    return None


def single_valued(s: adf.DataSummary, col: str) -> bool:
    """这一列整表只有 1 个不同的有限取值（数值列 / 日期列；`DataSummary.constant`）：当横轴只会是一条竖线。横轴候选（`_resolve_roles_raw` 的 `xs` / 宽表首列）、
    关系图资格（`validate_recipe` 的 `x_single_valued`）与大表退路（`_large_fallback_x`）都用这一个谓词——判据只有这一份。"""
    return col in s.constant


def constant_with_cells(
    s: adf.DataSummary, values: adf.DataSummary | None, cells: dict[str, CellRule] | None
) -> list[str]:
    """套用用户已确认的文字格规则（`cells`）**之后**实际会画的值里，哪些列只有 1 个不同的有限取值：纯数值 / 日期列沿用摘要里的事实（`s.constant`，规则不碰它们），
    夹着文字格的列（`mixed`）按规则处理后的值现算——`extract` 可能让一个「原始值只有一个」的列有了两个取值，`skip` 也可能让它只剩一个。
    没有行数据（大表）或没有规则的 mixed 列一律不算常数（保守：不因原始值拒绝一个会被规则改写的列）。"""
    out = list(s.constant)
    rules = [
        r
        for r in (cells or {}).values()
        if r.column in s.per_column and s.per_column[r.column].kind == "mixed"
    ]
    if not rules or values is None or not values.rows or values.columns != s.columns:
        return out
    rows, _notes, _stats = adf.apply_cells(values.columns, values.rows, [r.args() for r in rules])
    for r in rules:
        i = values.columns.index(r.column)
        seen = {v for cls, v in (adf.parse_cell(row[i]) for row in rows) if cls == "numeric"}
        if len(seen) == 1:
            out.append(r.column)
    return out


def x_rejection(s: adf.DataSummary, named, constant) -> tuple[str, str] | None:
    """点名的横轴 `named`（`picks.x` / `answers.x`，含模型建议）为什么没被采用：`("id_like", 列)` 编号列 / `("single_valued", 列)` 整列同一个取值（`constant` 是
    `constant_with_cells` 的结果）；采用了或不是点名（`none` / `unsure` / 不是表里的列）= None。纯函数；`default_candidates` 与 `ai_data_propose`（出题 / 自动补默认答案的几轮
    之后，点名已被覆盖成 `unsure`，仍要把这条说明带到最终响应）共用这一份。"""
    if not isinstance(named, str) or named in ("none", "unsure") or named not in s.per_column:
        return None
    if named in s.id_like and named not in s.id_axis:
        return ("id_like", named)
    c = s.per_column[named]
    if (c.kind == "date" or numeric_like(c)) and named in constant:
        return ("single_valued", named)
    return None


def numeric_like(c: adf.ColumnSummary) -> bool:
    """这列能当数值列：全是数，或「数里夹着少量文字」——非数字的非空格子占比不超过 `MAX_TEXT_SHARE`、数值格子至少
    `MIN_NUMERIC_CELLS` 个（`<0.1`、`n/a` 这类检出限 / 缺失标记）。夹着的文字格那一行不画并逐行报告（`unplotted_rows`），
    不让用户先去整理数据；超过阈值的列不当数值列（多半是文字列）。日期列不算（`kind` 是 `date`）。
    分不清百分数尺度的格子（`unscaled`）是数不是文字：多少格都不让整列落选，走「数值列混了文字」请用户定。"""
    if c.kind == "numeric":
        return True
    if c.kind != "mixed":
        return False
    return c.numeric + c.unscaled >= MIN_NUMERIC_CELLS and c.text_count - c.unscaled <= (
        MAX_TEXT_SHARE * (c.numeric + c.text_count)
    )


def _type_ok(token: str, s: adf.DataSummary, col: str, mixed_ok: bool = False) -> bool:
    """`mixed_ok`：数值列里夹着少量文字（`numeric_like`）也算数值——结构资格（`eligible`）与「用户已给了处理规则」的配方校验才开；
    没有规则的配方里这样的列仍是 `column_type_mismatch`（不静默只画数值行）。"""
    kind = s.per_column[col].kind
    if token == "num":
        return kind == "numeric" or (mixed_ok and numeric_like(s.per_column[col]))
    if token == "ord":
        # 有序横轴：数值 / 日期；数值列里夹着少量文字（与 y 列同一判据 `numeric_like`）在有处理规则 / 结构资格时也算
        return kind in ("numeric", "date") or (mixed_ok and numeric_like(s.per_column[col]))
    if token == "cat":
        return col in s.groups
    if token == "reference":
        return bool(s.reference_axis and col == s.columns[0])
    if token == "label":
        return kind == "text"
    raise ValueError(token)


def _fits(tokens: tuple[str, ...], s: adf.DataSummary, col: str, mixed_ok: bool = False) -> bool:
    return any(_type_ok(t, s, col, mixed_ok) for t in tokens)


def _unit_of(col: str, s: adf.DataSummary | None = None) -> str | None:
    """这一列的单位，供「是不是同一个单位」的判定用（`ai_data_figure.column_unit`：列名后缀优先，其次单位行——不给摘要就只看列名）；认不出 → None。"""
    return adf.column_unit(col, s)


def _agreement_unit(col: str, s: adf.DataSummary) -> str | None:
    """`_unit_of`，另认写在算法说明前面的单位（`LoA (mV) (-1.96 SD)`）；单位行仍按原列名查。"""
    name = conventions.agreement_without_level(col)
    return adf.unit_key(name) or adf._bracket_unit(name, s) or _unit_of(col, s)


def _without_unit(col: str, s: adf.DataSummary) -> str:
    """列名去掉算法说明和它自己写着的单位（`Bias A (mV)`、`Bias_A_mV` → `Bias A`、`Bias_A`）。"""
    col = conventions.agreement_without_level(col)
    key = adf.unit_key(col)
    if key:
        m = adf.unit_suffix(col)
        return m["name"] if m else col.removesuffix(key).rstrip("_") or col
    return adf._NAME_BRACKET.sub("", col) if adf._bracket_unit(col, s) else col


def multi_y_ok(s: adf.DataSummary, cols: list[str]) -> bool:
    """用户 / 模型点名的**多列纵轴**能不能用（`_resolve_roles` 与 `ai_data_roles.suggest` 共用这一处）：2 到 `MULTI_Y_MAX` 列、互不相同、
    都在表里、都是数值列（`numeric_like`）、没有 `id_like` 列、列名后缀里认得出的单位至多一种（不同单位 = 双轴，`dual_axis_unsupported`）。"""
    if not 2 <= len(cols) <= MULTI_Y_MAX or len(set(cols)) != len(cols):
        return False
    if any(
        c not in s.per_column or c in s.id_like or not numeric_like(s.per_column[c]) for c in cols
    ):
        return False
    return len({u for u in (_unit_of(c, s) for c in cols) if u}) <= 1


def id_group_ok(s: adf.DataSummary, col: str) -> bool:
    """名字 / 结构像编号（`id_like`）的列，能不能被点名当分组：它得是分组列（`s.groups`：文字、2–12 个取值、有取值重复出现——
    每行都不同的是标签不是分组）。数字编号（批次 1 2 3）不在 `s.groups`，不算。"""
    return col in s.id_like and col in s.groups


def numcat_pick_ok(s: adf.DataSummary, col: str) -> bool:
    """用户 / 模型点名的列能不能当「整数编码的分组」（`_resolve_roles` 与 `ai_data_roles` 共用这一处）：它得在 `DataSummary.numcat` 里
    （客观条件的唯一实现 `adf.numcat_levels`：非空值全是整数、2–`NUMCAT_MAX_LEVELS` 个取值、有取值重复、不是编号样的列）。"""
    return col in s.numcat and col not in s.groups


def numcat_view(s: adf.DataSummary, cols) -> adf.DataSummary:
    """把这些整数编码列当分组列看的摘要（`groups` 里加上它们的取值个数）：配方校验 / 资格判定里所有「是不是类别列」「有几个取值」的判据
    都读 `groups`，这样不必每处都分叉。`cols` 为空原样返回。"""
    extra = {c: s.numcat[c] for c in cols if c in s.numcat and c not in s.groups}
    return replace(s, groups={**s.groups, **extra}) if extra else s


def subset_pick_ok(s: adf.DataSummary, col: str) -> bool:
    """用户 / 整理建议点名的列能不能当「水平很多的分组列」、按子集画（`_resolve_roles` / `validate_recipe` / `suggested_answers` 共用这一处）：
    它得是 `DataSummary.many`（文字、13–`MAX_MANY_LEVELS` 个水平、平均每水平至少两行——客观条件的唯一实现 `adf.many_levels`），
    或是 `s.groups` 里水平数超过 `MAX_GROUP_LEVELS`（8）的文字分组列（9–12 个水平，原来只会报 `group_limit_exceeded`）。"""
    return col in s.many or (col in s.groups and s.groups[col] > MAX_GROUP_LEVELS)


def subset_view(s: adf.DataSummary, col: str, keep) -> adf.DataSummary:
    """只画 `keep` 里这几个水平时的摘要：分组列的水平数就是留下的个数（配方校验 / 资格判定里所有「是不是类别列」「有几个取值」的判据都读 `groups`）。"""
    many = {c: n for c, n in s.many.items() if c != col}
    return replace(s, groups={**s.groups, col: len(keep)}, many=many)


def levels_kept(values: adf.DataSummary, col: str, keep) -> adf.DataSummary:
    """只留 `col` 那一格在 `keep` 里的行（与脚本读表后的 `apply_group_keep` 同一份源码）。`row_numbers` / `row_sources` 同步裁——
    行与行的对应不能因过滤错位（`unplotted_rows` 与「依据」按文件行号认行）；没有 `row_numbers` 时按「下标 + 2」补全再裁。"""
    idx = {c: i for i, c in enumerate(values.columns)}[col]
    wanted = set(keep)
    kept = [n for n, r in enumerate(values.rows) if r[idx].strip() in wanted]
    rows = adf.apply_group_keep(values.columns, values.rows, col, keep)
    return replace(
        values,
        rows=rows,
        row_numbers=[values.row_number(n) for n in kept],
        row_sources=[values.row_sources[n] for n in kept] if values.row_sources else [],
    )


def keep_problems(recipe: FigureRecipe, s: adf.DataSummary) -> list[Problem]:
    """`keep_column` / `keep_levels` 的结构校验（`s` 是原表摘要；水平是否真在表里要行数据，在取值那一步判）：两样同时给、与 `stack` / `numcat` 互斥、大表不支持、
    列要存在且是「水平很多的分组列」（`subset_pick_ok`）、这份配方里它做 `group` 或比较类的 `x`、水平 1–`MAX_KEEP_LEVELS` 个互不相同、水平名合格（`adf.keep_name_ok`）。
    `detail` 是闭集（`pair` / `exclusive` / `not_a_group` / `role` / `count` / `duplicate` / `name`），不放用户数据。有问题就不再往下判。"""
    bad = lambda detail: [Problem("group_keep_invalid", "keep_levels", detail)]  # noqa: E731
    if recipe.keep_column is None or not recipe.keep_levels:
        return bad("pair")
    if recipe.stack or recipe.numcat or recipe.paired:
        return bad("exclusive")
    if s.large is not None:
        return [Problem("mark_not_allowed", "keep_column", "large")]
    if recipe.keep_column not in s.per_column:
        return [Problem("column_not_found", "keep_column")]
    ranked_h = (
        recipe.orient == "h"
    )  # 横向排序点图：被选的是「每行一个名字」的标签列（`DataSummary.labels`），不是分组列
    if not (recipe.keep_column in s.labels if ranked_h else subset_pick_ok(s, recipe.keep_column)):
        return bad("not_a_group")
    if recipe.keep_column != recipe.group and not (
        recipe.family == "comparison" and recipe.keep_column == recipe.x
    ):
        return bad("role")
    lo, hi = (adf.MIN_RANK_KEEP, adf.MAX_RANK_KEEP) if ranked_h else (1, adf.MAX_KEEP_LEVELS)
    if not lo <= len(recipe.keep_levels) <= hi:
        return bad("count")
    if len(set(recipe.keep_levels)) != len(recipe.keep_levels):
        return bad("duplicate")
    name_limit = adf.MAX_RANK_NAME if ranked_h else adf.MAX_KEEP_NAME
    if not all(adf.keep_name_ok(v, name_limit) for v in recipe.keep_levels):
        return bad("name")
    return []


def stack_names(cols) -> tuple[str, str]:
    """转成长表之后的 `(值列名, 类别列名)`：值列名 = `STACK_VALUE`，各列名后缀里的单位认得出且都一样就接在后面（`value_mM`，轴标题 `value (mM)`）。"""
    keys = []
    for c in cols:
        m = adf.unit_suffix(c)  # 值列名接单一单位；各列是同一个复合单位写法时接它的原样写法
        keys.append(m.group("unit") if m else adf.unit_key(c))
    unit = keys[0] if keys and keys[0] and len(set(keys)) == 1 else None
    return (f"{STACK_VALUE}_{unit}" if unit else STACK_VALUE), STACK_CAT


def stack_ok(s: adf.DataSummary, cols) -> bool:
    """用户 / 模型点名的这几列能不能「当分组」（**客观条件的唯一实现**：`_resolve_roles`、`ai_data_roles`、`validate_recipe` 共用）：2 到 `STACK_MAX_COLUMNS` 列、
    互不相同、都在表里、**都是纯数值列**（`kind == "numeric"`：夹着文字的列要先有处理规则，这里不支持——干净地回到规则结果）、不是 `id_like` 列、每列至少
    `STACK_MIN_N` 个数值格、列名后缀里认得出的单位至多一种（不同量纲不放在同一根值轴上）；小表（大表没有行数据、缩减只认趋势 / 散点）、非矩阵。"""
    if not isinstance(cols, (list, tuple)) or not 2 <= len(cols) <= STACK_NAMED_MAX:
        return False
    if len(cols) > STACK_MAX_COLUMNS and not (
        all(isinstance(c, str) for c in cols) and conventions.columns_are_groups(cols)
    ):
        return False
    if len(set(cols)) != len(cols) or s.large is not None or s.layout == "matrix":
        return False
    for c in cols:
        col = s.per_column.get(c) if isinstance(c, str) else None
        if col is None or c in s.id_like or col.kind != "numeric" or col.numeric < STACK_MIN_N:
            return False
    return len({u for u in (_unit_of(c, s) for c in cols) if u}) <= 1


#: 列名末尾的重复序号：`Control_1`、`Control-1`、`Control 1`、`Control.1`、`Control (1)`、`Control#1`、`Control rep1`、`Control_R1`、`rep1`、`重复1`。
#: 序号前要么有分隔符 / 重复词，要么整个名字就是重复词；`PM10`、`T4`、`s1` 这类连写的不算
_REP_WORDS = r"(?:rep(?:licate)?|trial|repeat|重复|平行|复孔)"
_REP_SUFFIX = re.compile(
    rf"^(?P<name>.*?)(?:(?:^|[\s_\-.]){_REP_WORDS}[\s_\-.#]?|[\s_\-.]R|^R|[\s_\-.#]|[\s_]?\()(?P<n>\d{{1,2}})\)?$",
    re.I,
)
#: 末尾是小数（`Dose 0.1`、分层表头的下层 `· 1.5`）：是剂量 / 水平的取值，不是「第几次重复」。平铺的 `1.1`、`1.2` 可能是「样品.重复」，不算
_DECIMAL_TAIL = re.compile(rf"(?:(?:^|[^\w.])0|{re.escape(adf.LAYER_SEP)}\d+)\.\d+$")
#: 一个条件内各列中位数之比的上限；条件里至少几列
REPLICATE_MAX_RATIO = 5.0
REPLICATE_MAX_COLUMNS = 48


def _individual_columns(
    s: adf.DataSummary, x: str | None, rest: list[str]
) -> tuple[tuple[str, str], ...] | None:
    """表里既有算好的均值与误差、又有逐个个体的数据列 → 个体数据那几列与各自的条件名；认不准 = None。
    均值 / 误差列得两两配得上，剩下的列得全是 `conventions.nth_subjects` 或 `repeated_names`；条件名只留各条件不同的那一层。"""
    owners = error_owners(s)
    if x is None or not owners or None in owners.values():
        return None
    done = {*owners, *owners.values()}
    own = [c for c in rest if c not in done]
    found = conventions.nth_subjects(own) or conventions.repeated_names(own)
    if found is None:
        return None
    names = list(dict.fromkeys(n for _c, n in found))
    layers = [n.rpartition(adf.LAYER_SEP) for n in names]
    if len(names) > 1 and len({h for h, _sep, _leaf in layers}) == 1:
        short = {n: leaf for n, (_h, _sep, leaf) in zip(names, layers)}
        return tuple((c, short[n]) for c, n in found)
    return found


def replicate_columns(s: adf.DataSummary) -> tuple[str | None, tuple[tuple[str, str], ...]] | None:
    """宽表里「条件 × 重复」的几列（ADR 0178 修订 2026-12-11，维护者准许看列名）→ `(横轴列 | None, ((列名, 条件名), …))`；认不准 = None。**全部满足才认**：
    ① 带行数据的小表，首列是数值 / 日期横轴时它不算在内，其余列**全都**是纯数值列、都有重复序号——混着别的列就不猜；
    ② 去掉序号后同名的是一个条件，每个条件至少 2 列，序号从 1 起连续（另有 `Control`、`Control.1`、`Control.2`：pandas 给重名列改的名字）；
       只有一个条件时，名字得明说是重复（`rep1..3`、`Control_rep1..3`）——`sample_1..5` 更可能是五个样品，不合并；`x1, y1, x2, y2` 是成对的坐标，也不合并；
    ③ 各条件的列连着排、单位相同（都没写也行）；④ 一个条件内各列中位数相近（之比 ≤ `REPLICATE_MAX_RATIO`；有正有负时各中位数都落在别的列的取值范围里）。"""
    if s.large is not None or not s.rows or s.layout == "matrix" or s.groups or s.id_like:
        return None
    cols = list(s.columns)
    x = cols[0] if s.per_column[cols[0]].kind in ("numeric", "date") else None
    if x is not None and _REP_SUFFIX.match(x):
        x = None
    rest = [c for c in cols if c != x]
    if x in (STACK_VALUE, STACK_CAT) or not 2 <= len(rest) <= REPLICATE_MAX_COLUMNS:
        return None
    if any(
        s.per_column[c].kind != "numeric" or s.per_column[c].numeric < STACK_MIN_N for c in rest
    ):
        return None
    if (individual := _individual_columns(s, x, rest)) is not None:
        return x, individual
    if any(_DECIMAL_TAIL.search(c) for c in rest):
        return None
    found: dict[str, list[tuple[int, str]]] = {}
    if conventions.numbered_subjects(
        rest
    ):  # 每列一个编了号的个体：同一个条件下的重复，编号可以不连续
        found[""] = [(i, c) for i, c in enumerate(rest, 1)]
    explicit = True
    for c in () if found else rest:
        m = _REP_SUFFIX.match(c)
        if m is None or (m.group("name") + ".0" == c):
            name, n = c, 0  # 可能是 `Control`（它的重复是 `Control.1`）
        else:
            name, n = m.group("name").strip(" _-.#(·"), int(m.group("n"))
            explicit &= (
                re.search(rf"{_REP_WORDS}[\s_\-.#]?\d+\)?$|(?:^|[\s_\-.])R\d+$", c, re.I)
                is not None
            )
        found.setdefault(name, []).append((n, c))
    for name, members in found.items():
        ns = [n for n, _c in members]
        dotted = ns[0] == 0 and all(c == f"{name}.{n}" for n, c in members[1:])
        if len(ns) < 2 or ns != list(range(0 if dotted else 1, len(ns) + (0 if dotted else 1))):
            return None
        explicit |= dotted and len(found) == 1
    if len(found) > MAX_GROUP_LEVELS or (len(found) == 1 and not explicit):
        return None
    if len(found) > 1 and ("" in found or {k.lower() for k in found} <= {"x", "y", "z"}):
        return None
    if [c for members in found.values() for _n, c in members] != rest:
        return None  # 交错着排（`strain_1, stress_1, strain_2, stress_2`）：更像成对的坐标
    # 单位看去掉序号之后的名字（`stress_MPa_1` 的单位写在序号前面）；有的条件有单位、有的没有 = 说的不是同一个量
    units = {
        _unit_of(c, s) or _unit_of(name) for name, members in found.items() for _n, c in members
    }
    if len(units) > 1:
        return None
    v = _Values(s)
    # 名字已经说清是同一个量、同一批编了号的个体：不再凭数量级猜（在 0 上下的量，中位数没有可比性）
    told = "" in found and conventions.numbered_subjects(rest) and conventions.same_leaf(rest)
    for members in () if told else found.values():
        ranges = []
        for _n, c in members:
            ys = sorted(y for y in v.nums(c) if y is not None)
            ranges.append((ys[len(ys) // 2], ys[0], ys[-1]))
        meds = [abs(m) for m, _lo, _hi in ranges]
        same_sign = all(m > 0 for m, *_ in ranges) or all(m < 0 for m, *_ in ranges)
        if same_sign and max(meds) / min(meds) <= REPLICATE_MAX_RATIO:
            continue
        if not all(lo <= m <= hi for m, *_ in ranges for _m, lo, hi in ranges):
            return None
    return x, tuple(
        (c, name or STACK_VALUE) for name, members in found.items() for _n, c in members
    )


#: 每行各部分之和都等于其中一个（容差 `COMPOSITION_TOLERANCE`，按比例）：百分比（100）或比例（1）
COMPOSITION_TOTALS = (100.0, 1.0)
COMPOSITION_TOLERANCE = 0.02


def composition_columns(s: adf.DataSummary | None) -> tuple[str, tuple[str, ...]] | None:
    """宽表里「每行是一个整体、其余几列是它的组成部分」（外部评审 2026-12-11 P6-3，ADR 0178 修订 2026-12-12）→ `(类别列, (部分列…))`；认不准 = None。
    **全部满足才认**（只看取值，不看列名）：① 带行数据的小表、宽表，恰好一列文字（每行一个名字），其余 2–`MAX_COMPOSITION_PARTS` 列全是数值列；
    ② 至少 2 行，每一格都有数、都不为负；③ 每一行各部分之和**都**等于 100（百分比）或**都**等于 1（比例），容差 2%。"""
    if s is None or s.large is not None or not s.rows or s.layout != "wide" or len(s.rows) < 2:
        return None
    text = [c for c in s.columns if s.per_column[c].kind == "text"]
    parts = tuple(c for c in s.columns if c not in text)
    if len(text) != 1 or not 2 <= len(parts) <= MAX_COMPOSITION_PARTS:
        return None
    if any(s.per_column[c].kind != "numeric" for c in parts):
        return None
    v = _Values(s)
    cols = [v.nums(c) for c in parts]
    if any(x is None or x < 0 for col in cols for x in col):
        return None
    names = [cell.strip() for cell in v.cells(text[0])]
    if any(not n for n in names) or len(set(names)) != len(names):
        return None
    totals = [sum(row) for row in zip(*cols)]
    for whole in COMPOSITION_TOTALS:
        if all(abs(t - whole) <= whole * COMPOSITION_TOLERANCE for t in totals):
            return text[0], parts
    return None


def total_error_columns(
    s: adf.DataSummary | None,
) -> tuple[str, tuple[str, ...], str] | None:
    """`类别, 部分…, Total_SD` → `(类别列, 部分列, 合计误差列)`；认不准 = None。除了形状（`_beside_total_error`），各列的名字还要说明它们是同一个整体的
    几个部分（`conventions.additive_parts`）：`Total_SD` 也可能是「总体标准差」，单凭它和同一个单位不能把均值、中位数、P95 加起来。"""
    found = _beside_total_error(s)
    if found is None or not conventions.additive_parts(found[1], tuple(adf.UNITS)):
        return None
    return found


def _beside_total_error(
    s: adf.DataSummary | None,
) -> tuple[str, tuple[str, ...], str] | None:
    """形状像 `类别, 几列数, Total_SD`：合计误差那一列的名字写明了（`conventions.total_error`），其余各列都有数、不为负、至多一种单位，类别每行一个名字。
    这几列能不能相加另判。"""
    if s is None or s.large is not None or len(s.rows) < 2 or s.layout != "wide":
        return None
    text = [c for c in s.columns if s.per_column[c].kind == "text"]
    nums = [c for c in s.columns if s.per_column[c].kind == "numeric"]
    errs = [c for c in nums if conventions.total_error(c)]
    parts = tuple(c for c in nums if c not in errs)
    if len(text) != 1 or len(errs) != 1 or len(text) + len(nums) != len(s.columns):
        return None
    if not 2 <= len(parts) <= MAX_COMPOSITION_PARTS or len({_unit_of(c, s) for c in parts}) > 1:
        return None
    v = _Values(s)
    if any(a is None or a < 0 for c in (*parts, errs[0]) for a in v.nums(c)):
        return None
    names = v.cells(text[0])
    if any(not n for n in names) or len(set(names)) != len(names):
        return None
    if any(c in error_columns(s) for c in parts):
        return None
    return text[0], parts, errs[0]


#: 上下分格最多几格、最多几个纵轴列（再多一张图里看不清）
MAX_PANELS = 3
PANEL_MAX_Y = 6


#: 归一化的量带噪声时会略微超出 [0, 1]：超出不多于这么多仍当同一个量（不为 1.03 单独分一格）
UNIT_RANGE_SLACK = 0.1


def _same_bracket(ys) -> bool:
    """几个列名末尾的括号里写的是同一个词（`cA3 (mAU)`、`WT + cA3 (mAU)`）：同一个量。"""
    tails = {m[1].strip() if (m := adf._NAME_BRACKET.search(c)) else None for c in ys}
    return len(tails) == 1 and None not in tails


def panel_columns(s: adf.DataSummary, ys: list[str] | tuple[str, ...]) -> tuple[int, ...] | None:
    """几个纵轴列该不该上下分格（外部评审 2026-12-11 P6-4，ADR 0178 修订 2026-12-12）→ 与 `ys` 等长的格号（按第一次出现的顺序从 0 编）；不该 = None。
    **只认两种、从紧**（只看取值与列名里的单位）：① 每列都认得出单位、单位不止一种 → 按单位分格；② 每列都认不出单位、有的列全部取值在 [0, 1] 里、
    有的不全在 → 按「是不是全在 [0, 1]」分两格（训练日志里的损失与准确率）；归一化的测量值略微超出（`UNIT_RANGE_SLACK`）仍算在里面，
    列名末尾括号里写的是同一个单位（`150 C PL (a.u.)` / `175 C PL (a.u.)`）就是同一个量，不分：返回全 0，
    调用方据此把这几列画在同一根轴上（一列不少）。格数 2–`MAX_PANELS`、列数 2–`PANEL_MAX_Y`；有一列一个数都没有 = None。
    「取值范围相差 10 倍」不在判据里：它会把同一个量的几条宽表曲线拆开（ADR 修订节写明）。"""
    # 名字说明是同一个量（`30 C Transmittance (%)`、`80 C Transmittance (%)`…），或每条都写明了同一个单位（`WT (mAU)`、`R112A (mAU)`…）：
    # 同一根轴，一条不少，不退回默认的前 3 列
    if s.indexed_traces and list(ys) == s.columns[1:]:
        return (0,) * (len(ys) - 1) + (1,)  # 通道一格，另列的总量一格。各自的读数都按原表展示。
    if DEFAULT_MULTI_Y < len(ys) <= MULTI_Y_MAX:
        same = {_unit_of(c, s) for c in ys}
        # 单位相同不代表几列写在样品名前的量名相同。不要据此把所有列塞进同一格。
        if len(same) == 1 and any(conventions.signal_of(c) for c in ys):
            return (0,) * len(ys) if conventions.shared_quantity(ys) else None
        if len(same) == 1 and (
            None not in same or _same_bracket(ys) or conventions.shared_quantity(ys)
        ):
            return (0,) * len(ys)
    if not 2 <= len(ys) <= PANEL_MAX_Y:
        return None
    units = [_unit_of(c, s) for c in ys]
    if conventions.decision_curve(ys):  # 各条都是净获益，同一格才能比
        return (0,) * len(ys)
    listed = any(adf.unit_key(c) or s.col_units.get(c) for c in ys)  # 后缀 / 单位行里的单位
    if all(units) and (listed or len(set(units)) > 1):
        keys: list = list(units)
    elif listed:
        return None
    else:  # 都没有单位，或只在括号里写了（个别列写了、写的都是同一个）：按取值范围判
        v = _Values(s)
        cols = [[x for x in v.nums(c) if x is not None] for c in ys]
        if any(not col for col in cols):
            return None
        keys = [min(col) >= 0 and max(col) <= 1 for col in cols]
        if len(set(keys)) > 1 and (
            _same_bracket(ys)
            or all(
                min(col) >= -UNIT_RANGE_SLACK and max(col) <= 1 + UNIT_RANGE_SLACK for col in cols
            )
        ):
            return (0,) * len(ys)
    order = list(dict.fromkeys(keys))
    if not 2 <= len(order) <= MAX_PANELS:
        return None
    return tuple(order.index(k) for k in keys)


def _distribution_profiles(s: adf.DataSummary):
    """分段编号沿行展开，每个样品沿完整网格的和都为 1 或都为 100。
    按列逐个核对，不把编号当样本，不改量纲，也不强行归一化。
    """
    if not s.rows or s.large is not None or s.sections or len(s.grid) != 1:
        return None
    x = s.grid[0]
    if not re.fullmatch(
        r"(?:fractions?|bins?|channels?|馏分|组分|区间|通道)\s*(?:#|no\.?|number|index|序号|编号)?",
        x.strip(),
        re.I,
    ):
        return None
    start = s.columns.index(x)
    if start and (start != 1 or not _blank_column(s, s.columns[0])):
        return None
    ys = s.columns[start + 1 :]
    if (
        not 3 <= len(ys) <= MULTI_Y_MAX
        or s.per_column[x].numeric != len(s.rows)
        or not multi_y_ok(s, ys)
        or error_columns(s)
    ):
        return None
    scale = None
    for c in ys:
        if (
            s.per_column[c].numeric != len(s.rows)
            or _unit_of(c, s) not in (None, "%")
            or c in s.constant
            or c in s.row_index
            or re.fullmatch(r"n|count|样本量", c, re.I)
        ):
            return None
        data = _numbers(s, c)
        if min(data) < 0 or max(data) > 100:
            return None
        total = math.fsum(data)
        if scale is None:
            scale = 1 if total < 2 else 100
        if not math.isclose(total, scale, rel_tol=1e-6):
            return None
    return x, tuple(ys)


def _normalized_signal(s: adf.DataSummary) -> str | None:
    """时间、原信号、与初值的比、比值的自然对数。逐行验证三种表示确实等价，只选已给出的比值。"""
    if (
        len(s.columns) == 4
        and conventions.time_axis(s.columns[0])
        and adf.normalized_readings(s.columns, s.rows)
    ):
        return s.columns[2]
    return None


def _run_views(profile, out, s):
    """同一组时间序列给出叠图、分格、对数比及原信号。不同时间点不能当成一组独立重复。"""
    x, signal, ratio, logged, group = s.columns
    main = out.items[0].recipe
    if main.family != "trend" or main.x != x or main.y != (ratio,) or main.group != group:
        return out
    others = [
        replace(main, group=None, facet=group, why="trend_facets"),
        replace(main, y=(logged,)),
        replace(main, y=(signal,)),
    ]
    order = enforce_order(profile, [main, *others], confirmed=out.confirmed, values=s)
    if not order.kept:
        return out
    items = tuple(Candidate(r.why, r, quantity=r.y[0]) for r in order.kept)
    return _with_identified_axes(replace(out, items=items))


def _curves_only(values: adf.DataSummary | None, hint: str | None, picks: dict) -> dict:
    """宽表里有几列不是对着第一列画的曲线（`conventions.not_curves`：Tauc 图的数据、校准分箱的样本数）→ 纵轴只取其余几列。
    用户点过纵轴 / 横轴 / 分组、或话里点名了其中一列 = 照他说的，不动。"""
    s = values
    if s is None or s.layout != "wide" or len(s.columns) < 3:
        return picks
    if any(picks.get(k) not in (None, "unsure") for k in ("x", "y", "group", "unit")):
        return picks
    x, rest = s.columns[0], s.columns[1:]
    if (ratio := _normalized_signal(s)) and not adf._mentioned(hint or "", s.columns):
        return {**picks, "y": ratio}
    side = conventions.not_curves(x, rest)
    if not side or set(side) & set(adf._mentioned(hint or "", s.columns)):
        return picks
    return {**picks, "y": [c for c in rest if c not in side][:MULTI_Y_MAX]}


def _clock_roles(s: adf.DataSummary) -> tuple[str, str, list[str]] | None:
    """只有钟点的轮次表 → `(时间列, 分组列, 像测量值的几列)`。分组列是补出来的轮次号，或表里写明的那一列条件。"""
    if s.clock_mode != "cycles" or not s.rows:
        return None
    x = s.columns[0]
    numbered = s.columns[-1] == x + " · #"
    rows = [r[:-1] if numbered else list(r) for r in s.rows]
    hours = [int(float(r[0])) for r in rows]
    cycles, n = [], 0
    for i, hour in enumerate(hours):
        n += bool(i and hour <= hours[i - 1])
        cycles.append(n)
    conditions, results = adf.clock_columns(rows, cycles)
    group = s.columns[-1] if numbered else s.columns[conditions[0]]
    return x, group, [s.columns[j] for j in results]


def _clock_picks(s: adf.DataSummary, picks: dict, unasked: bool, hint: str | None = None) -> dict:
    """轮次表的默认角色。用户另选了横轴时不套轮次号，按时间分组（与不认轮次时一样）；横轴仍是时间、没说分组时按轮次分开，连线才不跨轮。
    自动补的分组列被用户（右栏或话里写明的横 / 纵轴）选走时，让用户的选择算数。"""
    if (found := _clock_roles(s)) is None:
        return picks
    x, number, results = found
    if unasked:
        return {**picks, "x": x, "group": number, **({"y": results[0]} if results else {})}
    if (group := picks.get("group")) not in (None, "unsure"):
        # 条件列是设定值不是读数：用户只定了分组时，纵轴仍取测量值
        keep = number.endswith(" · #") or picks.get("y") not in (None, "unsure") or not results
        if keep or results[0] in (group, picks.get("x")):
            return picks
        return {**picks, "y": results[0]}

    def written(axis: str) -> list[str]:
        """话里写明放在某个轴上的列（`y=dose`、`纵轴用 dose`）；只是提到列名不算。"""
        return [
            c
            for c in adf._mentioned(hint or "", s.columns)
            if re.search(rf"(?:{axis})[是为用:：=＝ ]*{re.escape(c)}", hint or "", re.I)
        ]

    px = picks.get("x")
    if px in (None, "unsure"):
        px = adf._x_from_phrase(hint, s.columns) if hint else None
        if px is None and (found_x := written(r"(?<![a-z])x\s*[=:：＝]|横(?:轴|坐标)")):
            px = found_x[0]
            picks = {**picks, "x": px}
    ys = picks.get("y")
    if ys in (None, "unsure"):
        ys = written(r"(?<![a-z])y\s*[=:：＝]|纵(?:轴|坐标)")
    ys = ys if isinstance(ys, list) else [ys]
    taken = {px, *ys}
    by_time = x if x not in taken and numcat_pick_ok(s, x) else "none"
    if px not in (None, x):
        return {**picks, "group": by_time}
    if number not in taken:
        return {**picks, "group": number}
    if px is None and ys == [number] and results and not number.endswith(" · #"):
        # 只要条件列当纵轴：横轴换成测量值、时间仍分组，不把各条件的设定值并成均值
        return {**picks, "x": results[0], "y": number, "group": by_time}
    return picks


def _wind_panels(s: adf.DataSummary):
    """在逐小时观测里，风速与风向用相同的时间轴，角度不连线、不取算术均值。"""
    if s.clock_mode != "calendar" or not s.rows:
        return None
    speed = [
        c
        for c in s.columns
        if re.fullmatch(r"(?:地面)?风速\s*[（(]?m/s[）)]?|wind speed\s*\(m/s\)", c, re.I)
    ]
    angle = [
        c
        for c in s.columns
        if re.fullmatch(r"(?:风向|wind direction)\s*[（(]?(?:°|deg|degrees?)[）)]?", c, re.I)
    ]
    if len(speed) != 1 or len(angle) != 1:
        return None
    v = _Values(s)
    if not all(a is not None and a >= 0 for a in v.nums(speed[0])) or not all(
        a is not None and 0 <= a <= 360 for a in v.nums(angle[0])
    ):
        return None
    return (speed[0], angle[0])


def panels_default(
    values: adf.DataSummary | None, hint: str | None, picks: dict
) -> tuple[str, tuple[str, ...], tuple[int, ...]] | None:
    """此刻该不该上下分格画趋势 → `(横轴, 纵轴列, 格号)`。表：带行数据的小表、宽表，第一列是有序横轴（数值严格递增或日期），其余全是数值列（没有文字列、编号列）；
    纵轴 = 其余各列，或右栏点名的其中 2 列以上；横轴没点或点的就是第一列，不分组；话里没点名别的列。分不出格（`panel_columns`）= None，回到原有规则。"""
    s = values
    if s is None or s.large is not None or not s.rows or s.layout != "wide" or len(s.rows) < 2:
        return None
    x, rest = s.columns[0], list(s.columns[1:])
    wind = _wind_panels(s)
    if (
        wind
        and not adf._mentioned(hint or "", s.columns)
        and picks.get("x") in (None, "unsure", x)
        and picks.get("y") in (None, "unsure", list(wind))
        and all(picks.get(k) in (None, "none", "unsure") for k in ("group", "unit", "facet"))
    ):
        return x, wind, (0, 1)
    if any(c in s.id_like or s.per_column[c].kind != "numeric" for c in rest):
        return None
    # 已汇总的表（均值 + 误差 / 样本量列）：误差列不是另一个量，交给现成误差列那条路
    if error_columns(s) or sample_size_columns(s):
        return None
    # 行号列（`index`、`#`）不当横轴也不当量；其余列里有像条件 / 顺序的列（`_effective_design`）= 不是「几个量对同一个横轴」，交给原有规则
    if x in s.row_index or any(c in s.row_index for c in rest):
        return None
    design = _effective_design(s)
    if any(c in design for c in rest):
        return None
    falling = False
    if s.per_column[x].kind != "date":
        xs = _Values(s).nums(x)
        if s.per_column[x].kind != "numeric" or any(a is None for a in xs):
            return None
        steps = [b - a for a, b in zip(xs, xs[1:])]  # type: ignore[operator]
        falling = all(d < 0 for d in steps)  # 从大到小记录的横轴（红外波数、结合能）
        if not falling and any(d <= 0 for d in steps):
            return None
    if picks.get("x") not in (None, "unsure", x):
        return None
    if any(picks.get(k) not in (None, "unsure", "none") for k in ("group", "unit")):
        return None
    y = picks.get("y")
    if isinstance(y, list) and len(y) >= 2 and len(set(y)) == len(y) and set(y) <= set(rest):
        ys = [c for c in rest if c in y]
    elif y in (None, "unsure"):
        ys = rest
    else:
        return None
    said = _hint_picks(values, hint, {})
    if said.get("x") not in (None, x):
        return None
    # 话里直接点名的列（`_hint_picks` 认不出「只点一列」；点了几列对横轴时它给 `y`，与下面同一个口径）：点的是其中 2 列以上 = 只画这几列（仍要分得出格）；点了别的、或只点一列 = 照他说的画
    # 点了几列却没说对着第一列画（「A 和 B 的相关性」这类两列之间的关系）= 不是分格的请求，交给原有规则
    named = set(adf._mentioned(hint or "", s.columns)) - {x}
    if named and said.get("x") != x:
        return None
    if named:
        if len(named) < 2 or not named <= set(ys):
            return None
        ys = [c for c in ys if c in named]
    panels = panel_columns(s, ys)
    if falling and panels and any(panels):  # 递减的横轴只用来认「同一个量的几条曲线」，不据此分格
        return None
    return (x, tuple(ys), panels) if panels else None


def _panel_groups(recipe: FigureRecipe) -> list[tuple[str, ...]]:
    """每一格里的纵轴列（不分格 = 整个 `y` 一格）。"""
    if not recipe.panels or len(recipe.panels) != len(recipe.y):
        return [tuple(recipe.y)]
    k = max(recipe.panels) + 1
    return [tuple(c for c, p in zip(recipe.y, recipe.panels) if p == i) for i in range(k)]


def _panel_problems(recipe: FigureRecipe) -> list[Problem]:
    """分格的形状：只给趋势类；与 `y` 等长、格号从 0 连续、2–`MAX_PANELS` 格；不分组 / 分面 / 个体 / 误差列 / 把列当分组 / 只画几个水平，线性或对数横轴。"""
    pn = recipe.panels
    k = max(pn) + 1 if pn else 0
    if (
        recipe.family != "trend"
        or len(pn) != len(recipe.y)
        or not 2 <= k <= MAX_PANELS
        or set(pn) != set(range(k))
        or any(
            v is not None
            for v in (recipe.group, recipe.facet, recipe.unit, recipe.err, recipe.keep_column)
        )
        or recipe.stack
        or recipe.numcat
        or recipe.scale not in ("linear", "log_x", "log_y", "log_xy")
    ):
        return [Problem("roles_invalid", "panels")]
    return []


#: 热图备选（ADR 0178 修订 2026-12-15）的形状下限：至少几行、几个数值列（再少用柱 / 点看得更清楚）
HEATMAP_MIN_ROWS = 6
HEATMAP_MIN_COLS = 4


def heatmap_columns(values: adf.DataSummary | None) -> tuple[str, tuple[str, ...]] | None:
    """「每行一个对象、每列一个样本、格子里是同一种量」的数值矩阵（基因 × 样本）→ `(名字列, (数值列…))`；认不准 = None。
    **全部满足才认**（只看取值与列名后缀里的单位）：带行数据的小宽表；恰好一列文字、每行一个不同的名字；其余 `HEATMAP_MIN_COLS`–`MAX_MATRIX_COLS` 列全是数值、
    写着的数都有限；`HEATMAP_MIN_ROWS`–`MAX_MATRIX_ROWS` 行；不是每行合计 100 的构成（`composition_columns`）；没有误差列；列名后缀里的单位至多一种
    （共用一条色阶才有意义）。空格子留白（维护者 2026-12-21 Desk c-36d7fbfabc）：允许缺格，但每行、每列至少一个数，不许 ±inf。"""
    s = values
    if s is None or s.large is not None or not s.rows or s.layout != "wide":
        return None
    text = [c for c in s.columns if s.per_column[c].kind == "text"]
    nums = [c for c in s.columns if s.per_column[c].kind == "numeric"]
    if len(text) != 1 or len(text) + len(nums) != len(s.columns):
        return None
    if not HEATMAP_MIN_COLS <= len(nums) <= MAX_MATRIX_COLS:
        return None
    if not HEATMAP_MIN_ROWS <= len(s.rows) <= MAX_MATRIX_ROWS:
        return None
    v = _Values(s)
    names = [c.strip() for c in v.cells(text[0])]
    if any(not n for n in names) or len(set(names)) != len(names):
        return None
    grid = [v.nums(c) for c in nums]
    if any(x in (math.inf, -math.inf) for col in grid for x in col):
        return None
    ok = [[x is not None and x == x for x in col] for col in grid]
    if not all(any(col) for col in ok) or not all(any(row) for row in zip(*ok)):
        return None
    if composition_columns(s) is not None or any(c in error_columns(s) for c in nums):
        return None
    if len({u for u in (_unit_of(c, s) for c in nums) if u}) > 1:
        return None
    return text[0], tuple(nums)


#: 森林图最多几行（再多一张图里看不清）
MAX_INTERVAL_ROWS = 40


def interval_columns(
    values: adf.DataSummary | None,
) -> tuple[str, tuple[str, str, str]] | None:
    """每行一个对象、已有估计值与置信区间 → `(名字列, (估计值, 下限, 上限))`；认不准 = None。名字判据见 `conventions.interval_names`，
    另要求：小表、第一个文字列每行一个不同的名字、2–`MAX_INTERVAL_ROWS` 行、三列每格都是有限的数且 下限 ≤ 估计值 ≤ 上限。"""
    s = values
    if s is None or s.large is not None or not 2 <= len(s.rows) <= MAX_INTERVAL_ROWS:
        return None
    text = [c for c in s.columns if s.per_column[c].kind == "text"]
    found = conventions.interval_names([c for c in s.columns if s.per_column[c].kind == "numeric"])
    if not text or found is None:
        return None
    v = _Values(s)
    names = [c.strip() for c in v.cells(text[0])]
    if any(not n for n in names) or len(set(names)) != len(names):
        return None
    for e, lo, hi in zip(*(v.nums(c) for c in found)):
        if any(a is None or not math.isfinite(a) for a in (e, lo, hi)) or not lo <= e <= hi:
            return None
    named = conventions.interval_owner(found[1], set())
    if conventions.standardized_only(found[0]) and not named:
        # 另有一列也逐行落在区间里：分不清区间是谁的，不猜
        lows, highs = v.nums(found[1]), v.nums(found[2])
        for c in s.columns:
            if c in found or s.per_column[c].kind != "numeric":
                continue
            if all(a is not None and lo <= a <= hi for a, lo, hi in zip(v.nums(c), lows, highs)):
                return None
    return text[0], found


def _interval_conflict(s: adf.DataSummary) -> bool:
    """效应量表里仅余 P 值可画，不能退回去拟合 P 与校正后的 P。只管默认推荐，不替用户改小数点、删行或换尺度。"""
    if s.large is not None or not 2 <= len(s.rows) <= MAX_INTERVAL_ROWS:
        return False
    numeric = [c for c in s.columns if s.per_column[c].kind == "numeric"]
    auxiliary = {
        c
        for c in numeric
        if re.fullmatch(r"(?:p(?:[ ._-]*(?:val(?:ue)?|fdr|adj))?|fdr|adj[ ._-]*p)", c, re.I)
    }
    if not auxiliary:
        return False
    estimates = set(numeric) - auxiliary
    v = _Values(s)
    if estimates:
        found = conventions.interval_names(numeric)
        if not found or estimates != set(found):
            return False
        return any(
            e is not None and lo is not None and hi is not None and not lo <= e <= hi
            for e, lo, hi in zip(*(v.nums(c) for c in found))
        )

    marked, cell = adf.interval_cell_patterns()
    for name in s.columns:
        if not marked.search(name):
            continue
        entries = [cell.fullmatch(t.strip()) for t in v.cells(name) if t.strip()]
        if sum(m is not None for m in entries) >= 2 and None in entries:
            return True  # 有几行写法不同，例如同一列还写了 OR，整列未拆
    return False


def _limits_recomputed(diffs: list[float], bias: float, lower: float, upper: float) -> bool:
    """表里写的偏倚与界限，是不是正好由这列差值算出来的（均值、均值 ± 1.96 或 2 倍 SD，容许写数时的舍入）。只用来核对，不拿来画。"""
    if len(diffs) < 3 or not all(math.isfinite(d) for d in diffs):
        return False
    m = statistics.fmean(diffs)
    return any(
        sd > 0
        and all(
            abs(a - b) <= 0.05 * sd
            for a, b in ((bias, m), (lower, m - k * sd), (upper, m + k * sd))
        )
        for sd in (statistics.stdev(diffs), statistics.pstdev(diffs))
        for k in (1.96, 2.0)
    )


def _agreement_names(s: adf.DataSummary | None) -> tuple[str, str, str, str, str] | None:
    if s is None or s.large is not None or not s.rows:
        return None
    return conventions.agreement_names([c for c in s.columns if s.per_column[c].kind == "numeric"])


def agreement_unpaired(values: adf.DataSummary | None) -> str | None:
    """像 Bland-Altman 的表，可均值列与差值列写着不同的对象（`Mean B` 对 `Difference A`）→ 差值列；否则 None。没点列时只画差值本身，不配横轴。"""
    found = _agreement_names(values)
    if values is None or found is None:
        return None
    mean, diff = (_without_unit(c, values) for c in found[:2])
    return None if conventions.agreement_axes_match(mean, diff) else found[1]


def agreement_columns(
    values: adf.DataSummary | None,
) -> tuple[str, str, tuple[str, ...]] | None:
    """Bland-Altman 的表 → `(均值列, 差值列, (偏倚, 下界限, 上界限))`；认不准 = None。名字判据见 `conventions.agreement_names`；
    后三列要各自整列同一个数（只写在头一行、其余留空也算），且 下界限 ≤ 偏倚 ≤ 上界限。

    后三列的归属与单位还要和差值列一致，否则第三项为空——只画差值对均值的散点，不挂线、不换算：写明的单位或对象不同 = 不挂；
    只有一边写了单位 / 对象时，三个数都能由这列差值算出来才挂。"""
    s = values
    found = _agreement_names(s)
    if s is None or found is None or agreement_unpaired(s) is not None:
        return None
    mean, diff, *refs = found
    v = _Values(s)
    levels = [{a for a in v.nums(c) if a is not None} for c in refs]
    if any(len(got) != 1 for got in levels):
        return None
    bias, lower, upper = (next(iter(got)) for got in levels)
    if not all(math.isfinite(a) for a in (bias, lower, upper)):
        return None
    units = {_agreement_unit(c, s) for c in (diff, *refs)}
    owned = conventions.agreement_owners_match(
        _without_unit(diff, s), [_without_unit(c, s) for c in refs]
    )
    if len(units - {None}) > 1 or owned is False:
        return mean, diff, ()
    if not lower <= bias <= upper:
        return None
    if (len(units) > 1 or owned is None) and not _limits_recomputed(
        [a for a in v.nums(diff) if a is not None], bias, lower, upper
    ):
        return mean, diff, ()
    return mean, diff, tuple(refs)


#: `FigureRecipe.peak_fit` 的闭集
PEAK_FITS = ("relative", "absolute", "as_given")


def peak_fit_columns(
    values: adf.DataSummary | None,
) -> tuple[str, tuple[str, ...], str] | None:
    """分峰拟合的表 → `(横轴, (原始, 背景, 包络线, 各个峰…), PEAK_FITS)`；认不准 = None。名字判据见 `conventions.peak_columns`；第一列是横轴、严格单调，
    其余列全是数值，至多 `MULTI_Y_MAX` 条。峰列含不含背景由数据判（`conventions.peak_relation`）。"""
    s = values
    if s is None or s.large is not None or len(s.rows) < 10 or len(s.columns) < 5:
        return None
    if any(s.per_column[c].kind != "numeric" for c in s.columns):
        return None
    x, rest = s.columns[0], s.columns[1:]
    found = conventions.peak_columns(rest)
    if found is None or 3 + len(found[3]) > MULTI_Y_MAX:
        return None
    raw, background, envelope, peaks = found
    v = _Values(s)
    xs = [a for a in v.nums(x) if a is not None]
    steps = [b - a for a, b in zip(xs, xs[1:])]
    if not (all(d > 0 for d in steps) or all(d < 0 for d in steps)):
        return None
    full = [
        r
        for r in zip(*(v.nums(c) for c in (background, envelope, *peaks)))
        if all(a is not None and math.isfinite(a) for a in r)
    ]
    relation = conventions.peak_relation(
        [r[0] for r in full],
        [r[1] for r in full],
        [[r[k] for r in full] for k in range(2, 2 + len(peaks))],
    )
    return x, (raw, background, envelope, *peaks), relation or "as_given"


#: 类别 × 系列的误差图：至多几个系列、几个类别（再多并排的点就挤在一起了）
GROUPED_ERROR_SERIES = 6
GROUPED_ERROR_CATS = 12


def grouped_error_columns(
    values: adf.DataSummary | None,
) -> tuple[str, tuple[str, ...], tuple[str, ...], str] | None:
    """每行一个类别、几个系列各带自己的误差列（`A, A_SD, B, B_SD`）→ `(类别列, 系列, 误差列, 误差种类)`；认不准 = None。
    **全部满足才认**：小表；恰好一列文字、每行一个不同的名字、2–`GROUPED_ERROR_CATS` 行；其余列恰好分成 2–`GROUPED_ERROR_SERIES` 个系列与它们各自的误差列
    （`_y_pairs`，一列不多）；系列列名后缀里的单位至多一种；误差种类都写明且相同（混着 SD 与 SEM 不能放在一张图上比）；每格都有数。"""
    s = values
    if s is None or s.large is not None or not 2 <= len(s.rows) <= GROUPED_ERROR_CATS:
        return None
    text = [c for c in s.columns if s.per_column[c].kind == "text"]
    nums = [c for c in s.columns if s.per_column[c].kind == "numeric"]
    if len(text) != 1 or len(nums) + 1 != len(s.columns):
        return None
    if {text[0], *nums} & {STACK_VALUE, STACK_CAT, STACK_ERR}:
        return None
    known = error_columns(s)
    ys = tuple(c for c in nums if c not in known)
    if not 2 <= len(ys) <= GROUPED_ERROR_SERIES or len(nums) != 2 * len(ys):
        return None
    pairs = _y_pairs(s, s, ys, ())
    if pairs is None or len({u for u in (_unit_of(c, s) for c in ys) if u}) > 1:
        return None
    kinds = {error_kind_of(s, e) for _y, e in pairs}
    if len(kinds) != 1 or "unknown" in kinds:
        return None
    v = _Values(s)
    names = [c.strip() for c in v.cells(text[0])]
    if any(not n for n in names) or len(set(names)) != len(names):
        return None
    if any(a is None or not math.isfinite(a) for c in nums for a in v.nums(c)):
        return None
    return text[0], ys, tuple(e for _y, e in pairs), kinds.pop()


#: 方阵热图的两种（`FigureRecipe.matrix_kind`）
MATRIX_KINDS = ("corr", "square")
#: 方阵至少几个变量（两个变量的相关矩阵只有一个数）
SQUARE_MIN_VARS = 3
#: 判相关矩阵时的容差：对角线与 1、对称两格之差、超出 [−1, 1] 的量（表里常见保留 2–3 位小数）
_CORR_TOL = 5e-3


def square_matrix(values: adf.DataSummary | None) -> tuple[str, tuple[str, ...], str] | None:
    """行与列是同一组变量 / 对象的方阵（`layout == "matrix"`：首列的名字正是其余列的表头）→ `(名字列, (按行顺序排的数值列…), "corr" | "square")`；
    认不准 = None。要求：带行数据、不是大表；恰好一列文字、每行一个不同的名字、行数 = 列数；`SQUARE_MIN_VARS`–`MAX_MATRIX_COLS` 个变量；每一格都有限。
    **相关系数矩阵**只认取值：对角线全是 1、所有值在 [−1, 1]、关于对角线对称（容差 `_CORR_TOL`）——这时 0 有确定的含义（不相关），才用发散色（G-023）。"""
    s = values
    if s is None or s.large is not None or not s.rows or s.layout != "matrix":
        return None
    text = [c for c in s.columns if s.per_column[c].kind == "text"]
    nums = [c for c in s.columns if s.per_column[c].kind == "numeric"]
    if len(text) != 1 or len(text) + len(nums) != len(s.columns):
        return None
    if not SQUARE_MIN_VARS <= len(nums) <= MAX_MATRIX_COLS or len(s.rows) != len(nums):
        return None
    v = _Values(s)
    names = [c.strip() for c in v.cells(text[0])]
    if len(set(names)) != len(names) or set(names) != set(nums):
        return None
    cols = tuple(names)  # 列按行的顺序排：对角线落在对角线上
    grid = [v.nums(c) for c in cols]  # grid[j][i] = 第 i 行、第 j 列
    if any(x is None or x != x or x in (math.inf, -math.inf) for col in grid for x in col):
        return None
    n = len(cols)
    corr = all(abs(grid[i][i] - 1.0) <= _CORR_TOL for i in range(n)) and all(
        abs(grid[j][i]) <= 1.0 + _CORR_TOL and abs(grid[j][i] - grid[i][j]) <= _CORR_TOL
        for i in range(n)
        for j in range(n)
    )
    return text[0], cols, "corr" if corr else "square"


def _heatmap_picks_ok(picks: dict, name: str, cols: tuple[str, ...]) -> bool:
    """右栏的选择与热图不冲突：什么都没点 / 点了「拿不准」/ 正是热图回传的那一组（横轴 = 名字列、纵轴 = 全部数值列、不分组）。"""
    x, y, g = picks.get("x"), picks.get("y"), picks.get("group")
    return (
        x in (None, "unsure", "none", name)
        and (y in (None, "unsure") or (isinstance(y, list) and set(y) == set(cols)))
        and g in (None, "unsure", "none")
        and not any(picks.get(k) not in (None, "unsure", "none") for k in ("facet", "unit"))
    )


#: 占比图最多几根柱 / 几段（再多一张图里看不清）
SHARE_MAX_BARS = 30
#: 列名在说「我已经是比例 / 百分比 / 比率」的：这样的列不是计数，不再换算（`share_default`；Codex #2953）
_ALREADY_SHARE_NAME = re.compile(
    r"%|‰|pct|percent|ratio|rate|frac|proportion|share|比例|占比|百分|比率|率", re.I
)


def _share_pick_ok(picks: dict, key: str, allowed: set) -> bool:
    v = picks.get(key)
    if v in (None, "unsure"):
        return True
    if isinstance(v, list):
        return len(v) == 1 and v[0] in allowed
    return v in allowed


def share_default(
    values: adf.DataSummary | None, hint: str | None, picks: dict
) -> tuple[str, str, str, str | None] | None:
    """话里明说看占比（`ai_data_said.said_share`）时，表能不能换算成占比画（ADR 0178 修订 2026-12-15）→
    `("long", 类别列, 计数列, None)`：一列名字（每行唯一）+ 一列非负数，几行是同一个整体的几个部分（流式分选各类细胞计数），画一根 100% 的柱；
    `("whole", 类别列, 部分列, 整体列)`：一列名字 + 两列非负数、每行「部分 ≤ 整体」且整体 > 0（阳性数与样本总数），每行一根柱、分「部分」与「整体 − 部分」两段；
    认不准 / 话里没说 = None。**只看取值，不看列名**；右栏点了别的列 / 分组 = None（照他点的画）。"""
    if (
        values is None
        or values.large is not None
        or not values.rows
        or not said_mod.said_share(hint)
    ):
        return None
    s = values
    text = [c for c in s.columns if s.per_column[c].kind == "text"]
    nums = [c for c in s.columns if s.per_column[c].kind == "numeric"]
    if len(text) != 1 or len(text) + len(nums) != len(s.columns) or not 1 <= len(nums) <= 2:
        return None
    # 已经是构成（每行合计 100 / 1）的表按构成图画（`composition_default`），不把其中一个部分当整体（Codex #2953 P1）；
    # 误差列（均值 + SD）、名字说自己已是比例 / 比率的列都不是计数（Codex #2953）
    if (
        composition_columns(s) is not None
        or any(c in error_columns(s) for c in nums)
        or any(_ALREADY_SHARE_NAME.search(c) for c in nums)
    ):
        return None
    name = text[0]
    v = _Values(s)
    names = [c.strip() for c in v.cells(name)]
    if any(not n for n in names) or len(set(names)) != len(names):
        return None
    if not 2 <= len(names) <= SHARE_MAX_BARS:
        return None
    cols = {c: v.nums(c) for c in nums}
    # 计数：非负整数（`0.32`、`5.2` 这样的不是计数）
    if any(x is None or x != x or x < 0 or x != int(x) for col in cols.values() for x in col):
        return None
    if not _share_pick_ok(picks, "x", {"none", name}) or not _share_pick_ok(
        picks, "group", {"none", name}
    ):
        return None
    if len(nums) == 1:
        (col,) = nums
        if len(names) > MAX_COMPOSITION_PARTS or sum(cols[col]) <= 0:
            return None
        if not _share_pick_ok(picks, "y", {col}):
            return None
        return ("long", name, col, None)
    a, b = nums
    if all(x <= y for x, y in zip(cols[a], cols[b])):
        part, whole = a, b
    elif all(y <= x for x, y in zip(cols[a], cols[b])):
        part, whole = b, a
    else:
        return None
    if cols[part] == cols[whole] or any(w <= 0 for w in cols[whole]):
        return None
    if not _share_pick_ok(picks, "y", {part}):
        return None
    return ("whole", name, part, whole)


def composition_default(
    values: adf.DataSummary | None, hint: str | None, picks: dict
) -> tuple[str, tuple[str, ...]] | None:
    """此刻该不该画成构成图：`composition_columns` 认得出，右栏的列角色与构成图一致（横轴是类别列或没点、纵轴是其中 2 个以上的部分列或没点、
    不分组），话里也没点名别的列（点名了就照他说的画）。回传的就是构成图自己的角色、或「读懂数据」自动套用了同样的建议时，仍画构成图；
    纵轴只勾了其中几个部分 = 只画这几段。"""
    found = composition_columns(values)
    if found is None:
        return None
    x, parts = found
    if picks.get("x") not in (None, "unsure", x):
        return None
    if any(picks.get(k) not in (None, "unsure", "none") for k in ("group", "unit")):
        return None
    y = picks.get("y")
    if isinstance(y, list) and len(y) >= 2 and len(set(y)) == len(y) and set(y) <= set(parts):
        parts = tuple(y)
    elif y not in (None, "unsure"):
        return None
    said = _hint_picks(values, hint, {})
    if said.get("x") not in (None, x) or "y" in said:
        return None
    # 话里直接点名的列（`_hint_picks` 认不出「只点一列」的说法，所以这里再看一遍）：点的是其中 2 个以上的部分 = 只画这几段；点了别的、或只点一个部分 = 照他说的画
    named = set(adf._mentioned(hint or "", values.columns)) - {x}
    if named:
        if len(named) < 2 or not named <= set(parts):
            return None
        parts = tuple(c for c in parts if c in named)
    return x, parts


def replicate_default(
    values: adf.DataSummary | None, hint: str | None, picks: dict
) -> tuple[str | None, tuple[tuple[str, str], ...]] | None:
    """此刻该不该按重复测量画：`replicate_columns` 认得出、用户没点「分别绘制各列」（`picks.replicates == "off"`）、也没点名别的列角色。
    话里点名了列（`_hint_picks`）时，点名的得恰好是其中几个条件的全部列——只画这几个条件；点名了一个条件里的一部分 = 他要的就是那几列。"""
    if values is None or picks.get("replicates") == "off":
        return None
    found = replicate_columns(values)
    if found is None:
        return None
    x, members = found
    if any(picks.get(k) not in (None, "unsure") for k in ("y", "group", "unit")):
        return None
    if picks.get("x") not in (None, "unsure", x):
        return None
    said = _hint_picks(values, hint, {})
    if said.get("x") not in (None, x):
        return None
    if "y" not in said:
        return found
    named = set(adf._mentioned(hint or "", values.columns)) - {x}
    keep = {label for c, label in members if c in named}
    kept = tuple((c, label) for c, label in members if label in keep)
    return (x, kept) if {c for c, _l in kept} == named else None


def _subject_profiles(s: adf.DataSummary):
    """按量拆开逐个体的曲线。保留缺口和孤立点，整列都缺值才略过。"""
    if not s.region or not s.header_layers or not s.rows or s.large or s.sections:
        return ()
    groups = conventions.subject_measures(s.columns)
    if not groups or s.id_like or error_columns(s) or not _sorted_column(s, s.columns[0]):
        return ()
    xs = _numbers(s, s.columns[0])
    out = []
    v = _Values(s)
    for title, cols in groups:
        if any(s.per_column[c].text_count for c in cols):
            return ()
        ys = [c for c in cols if s.per_column[c].numeric]
        shared = conventions.same_leaf(ys)
        if not shared or not conventions.subjects(shared[1]) or len(ys) > MAX_TRAJECTORIES:
            return ()
        # 趋势图按第一条曲线校验横轴。让能单独成线的第一条排在前面。
        for i, c in enumerate(ys):
            if len({x for x, y in zip(xs, v.nums(c)) if y is not None}) >= MIN_X_TREND:
                out.append((title, (c, *ys[:i], *ys[i + 1 :])))
                break
        else:
            return ()
    return tuple(out)


def _profile_candidates(profile, entry, s, confirmed, groups):
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    x = s.columns[0]
    if len(set(_numbers(s, x))) != len(s.rows):
        # 相同位置的观测保留原点，即使有两行完全相同，也不跨重复位置连线。
        code = "scatter"
        layers = [("points", "none", "main")]
    else:
        code = "line_units"
        layers = [("line", "none", "main"), ("points", "none", "overlay")]
    recs = [
        _recipe(entry, code, "trend", layers, ys, x=x, convention="subjects") for _, ys in groups
    ]
    kept = enforce_order(profile, recs, confirmed=confirmed, values=s).kept
    if len(kept) != len(groups):
        return None
    items = tuple(Candidate(code, r, quantity=q) for (q, _), r in zip(groups, kept))
    opts = [c for c in s.columns if s.per_column[c].numeric]
    roles = {
        "x": x,
        "y": list(kept[0].y),
        "group": None,
        "facet": None,
        "unit": None,
        "options": {"x": opts, "y": opts[1:], "group": []},
    }
    return Candidates(entry.path, entry.sheet, items, confirmed=confirmed, roles=roles)


def _subject_candidates(profile, entry, s, confirmed, picks):
    """同一批个体多种量，按指标各取一份重复测量候选；连线和汇总都限定在该指标的横轴内。"""
    if s.large or not s.rows or not s.header_layers or error_columns(s):
        return None
    candidates = []
    for i, quantity, members in conventions.subject_panels(s.columns):
        x = s.columns[i]
        if (
            not _sorted_column(s, x)
            or len(set(_numbers(s, x))) != len(s.rows)
            or any(s.per_column[c].numeric != len(s.rows) for c in members)
        ):
            return None
        found = replicate_columns(replace(s, columns=[x, *members]))
        if not found or found[0] != x:
            return None
        out = _replicate_candidates(profile, entry, found, confirmed, s, picks)
        if not out or out.items[0].recipe.family != "trend":
            return None
        candidates.append(replace(out, items=(replace(out.items[0], quantity=quantity),)))
    if not candidates:
        return None
    return replace(candidates[0], items=tuple(c.items[0] for c in candidates))


def _replicate_candidates(
    profile: adf.FolderProfile, entry: adf.TableEntry, found, confirmed, values, picks: dict
) -> Candidates | None:
    """按重复测量画：先把表转成长表，用**同一个** `default_candidates` 出备选（折线带 / 均值 ± SD / 分布都是现成的），再把「从哪几列转来」写回每个配方、对着原表重新校验。
    没有一个画得了 = None（调用方照原样逐列画）。"""
    x, members = found
    cols, labels = tuple(c for c, _l in members), tuple(label for _c, label in members)
    long_values = stack_view(values, cols, x, labels)
    vname, cname = stack_names(cols)
    split = cname in long_values.columns
    long_entry = replace(
        entry, summary=replace(long_values, rows=[], row_count=len(long_values.rows))
    )
    inner = default_candidates(
        replace(profile, tables=[long_entry]),
        table=entry.path,
        sheet=entry.sheet,
        confirmed=confirmed,
        values=long_values,
        picks={
            **{k: v for k, v in picks.items() if k not in ("x", "y", "group", "design")},
            "y": vname,
            "x": x or "none",
            "group": cname if split else "none",
            "replicates": "off",
        },
    )
    if not isinstance(inner, Candidates) or not inner.items:
        return None
    kept = []
    for item in inner.items:
        rec = replace(item.recipe, stack=cols, stack_labels=labels, stack_x=x)
        if split and cname not in (rec.x, rec.group, rec.facet):
            continue  # 这一种没把条件分开（不该有）：不给
        if x is not None and rec.family in ("comparison", "distribution") and not split:
            continue  # 只有一个条件：去掉横轴之后没有东西可比
        if not validate_recipe(profile, rec, confirmed=inner.confirmed, values=values):
            kept.append(replace(item, recipe=rec))
    if not kept:
        return None
    s = entry.summary
    nums = [c for c in s.columns if numeric_like(s.per_column[c])]
    return replace(
        inner,
        items=tuple(kept),
        roles={
            # 横轴依据那句不说了：依据行已经说了几列是重复测量，剩下的那一列自然是横轴
            **{k: v for k, v in (inner.roles or {}).items() if k != "x_basis"},
            "x": x,
            "y": list(cols),
            "group": None,
            "facet": None,
            "options": {
                "y": nums,
                "group": [],
                "x": list(dict.fromkeys([*([x] if x is not None else []), *nums])),
            },
            "replicates": {
                "groups": [
                    [label, [c for c, lab in members if lab == label]]
                    for label in dict.fromkeys(labels)
                ]
            },
        },
    )


#: 每行一组（ADR 0247 P2）：最多几行（几组）；多于这个数的「名字 × 编号重复列」表是矩阵（热图），不是分组比较
ROW_GROUPS_MAX = MAX_GROUP_LEVELS
#: 读表按横向合并的组名给铺开的几列编的号（`adf.xlsx_layers`：`Sham · 1`、`Sham · 2`…）
_LAYER_NUMBERED = re.compile(rf"^(?P<name>.+){re.escape(adf.LAYER_SEP)}(?P<n>\d{{1,2}})$")


def numbered_replicates(s: adf.DataSummary, cols) -> tuple[tuple[str, str], ...] | None:
    """`cols` 是不是读表按合并组名编号的几组重复（`组名 · 1`、`组名 · 2`…；同一组连着、序号从 1 起连续）→ `((列, 组名), …)`；不是 = None。
    这是「横排的几个数是同一组的几次重复」的语义证据（ADR 0247 P2：行数、基因名这类单一信号不能单独定读法）。"""
    out: list[tuple[str, str]] = []
    seen: dict[str, int] = {}
    prev = None
    for c in cols:
        m = _LAYER_NUMBERED.match(c)
        if m is None:
            return None
        name, n = m["name"], int(m["n"])
        if name != prev:
            if name in seen:
                return None
            seen[name], prev = 0, name
        seen[name] += 1
        if n != seen[name]:
            return None
        out.append((c, name))
    return tuple(out) if out else None


def row_groups_columns(s: adf.DataSummary | None) -> tuple[str, tuple[tuple[str, str], ...]] | None:
    """每行一组、几次重复横排（ADR 0247 P2「行组」：`(空) | Sham（合并 B:G）| TAC（合并 I:N）`，每行一个基因型）→ `(行名列, ((列, 组名), …))`；认不准 = None。
    **全部满足才认**：带行数据的小宽表；第一列是文字、每行一个不同的名字，2–`ROW_GROUPS_MAX` 行；其余列全是数值列（可以有空格），且是
    `numbered_replicates`（语义证据）；每行至少 2 个数（组内至少两个数）；列名后缀里的单位至多一种；没有误差列。"""
    if s is None or s.large is not None or not s.rows or s.layout != "wide":
        return None
    cols = list(s.columns)
    label, rest = cols[0], cols[1:]
    kept = [c for c in rest if not adf.summary_name(c)]
    repeats = conventions.repeat_columns(kept)
    if repeats:  # `n_1`…`n_11` 后面跟着算好的均值与误差：画原始数据，算好的那几列不用
        rest = kept
    if s.per_column[label].kind != "text" or not 2 <= len(rest) <= REPLICATE_MAX_COLUMNS:
        return None
    if not 2 <= len(s.rows) <= ROW_GROUPS_MAX:
        return None
    if any(s.per_column[c].kind != "numeric" for c in rest) or (error_columns(s) and not repeats):
        return None
    if repeats:
        members = tuple((c, label) for c in rest)
    else:
        members = numbered_replicates(s, rest) or conventions.repeated_names(rest)
    if members is None:
        return None
    v = _Values(s)
    names = [n.strip() for n in v.cells(label)]
    if repeats and adf._id_name(label):
        return None  # 这一列叫 `sample` / `Mouse`：行是一个个样品，不是一组一组的
    if any(not n for n in names) or len(set(names)) != len(names):
        return None
    grid = [v.nums(c) for c in rest]
    if any(sum(1 for x in row if x is not None and x == x) < 2 for row in zip(*grid)):
        return None
    # 单位看去掉序号之后的组名（`mass_mg · 1` 的单位写在序号前面），与 `replicate_columns` 同一个口径
    if len({u for u in (_unit_of(c, s) or _unit_of(name) for c, name in members) if u}) > 1:
        return None
    return label, members


def row_groups_default(
    values: adf.DataSummary | None, hint: str | None, picks: dict
) -> tuple[str, tuple[tuple[str, str], ...]] | None:
    """此刻该不该按「每行一组」画：`row_groups_columns` 认得出，且用户 / 模型没点名任何列角色——`picks` 里的、话里点名的（`_hint_picks` 落成横轴 / 纵轴）都算，点名了就照点名走原来的规则。"""
    if values is None or picks.get("replicates") == "off":
        return None
    if any(picks.get(k) not in (None, "unsure") for k in ("x", "y", "group", "unit")):
        return None
    if {"x", "y"} & set(_hint_picks(values, hint, {})):
        return None
    return row_groups_columns(values)


def _row_group_candidates(
    profile: adf.FolderProfile, entry: adf.TableEntry, found, confirmed, values, picks: dict
) -> Candidates | None:
    """按「每行一组」画（与 `_replicate_candidates` 同一个做法）：每行的数转成长表（行名带在每行最前面，`adf.apply_stack` 的 `x`），
    行名是分组、合并组名（不止一个时）是另一个分组，用**同一个** `default_candidates` 出比较 / 分布类备选，再写回「从哪几列转来」、对着原表重新校验。
    没有一个画得了 = None（调用方照原样走）。"""
    label, members = found
    cols, labels = tuple(c for c, _l in members), tuple(lab for _c, lab in members)
    long_values = stack_view(values, cols, label, labels)
    vname, cname = stack_names(cols)
    split = cname in long_values.columns
    long_entry = replace(
        entry, summary=replace(long_values, rows=[], row_count=len(long_values.rows))
    )
    inner = default_candidates(
        replace(profile, tables=[long_entry]),
        table=entry.path,
        sheet=entry.sheet,
        confirmed=confirmed,
        values=long_values,
        picks={
            **{k: v for k, v in picks.items() if k not in ("x", "y", "group", "design")},
            "y": vname,
            "x": "none",
            "group": label,
            "replicates": "off",
        },
    )
    if not isinstance(inner, Candidates) or not inner.items:
        return None
    kept = []
    for item in inner.items:
        rec = replace(item.recipe, stack=cols, stack_labels=labels, stack_x=label)
        if label not in (rec.x, rec.group, rec.facet):
            continue  # 这一种没把各行分开（不该有）：不给
        if split and cname not in (rec.x, rec.group, rec.facet):
            continue
        if not validate_recipe(profile, rec, confirmed=inner.confirmed, values=values):
            kept.append(replace(item, recipe=rec))
    if not kept:
        return None
    s = entry.summary
    nums = [c for c in s.columns if numeric_like(s.per_column[c])]
    return replace(
        inner,
        items=tuple(kept),
        roles={
            **{k: v for k, v in (inner.roles or {}).items() if k != "x_basis"},
            "x": None,
            "y": list(cols),
            "group": label,
            "facet": None,
            "options": {"y": nums, "group": [label], "x": list(nums)},
        },
    )


#: `answers.wide`（右栏「数据排布」，ADR 0178 修订 2026-12-13）：用户点选「每列是一组」/「每两列是一组 x / y」。闭集，别的值当没给；不自动生效
WIDE_ANSWERS = ("groups", "xy_pairs")
#: 备选里「另一种理解」的那一张（`Candidate.reading`）
READINGS = ("groups", "columns", "first_result", "sem_error")
#: 每两列是一组 x / y 最多几对
MAX_XY_PAIRS = 6


def _shared_tail(names) -> str:
    """几个列名结尾相同的整词（按空格切）；相同的只有单位括号、不足 `SHARED_NAME_MIN` 个字符 = 空串。"""
    words = [n.split() for n in names]
    n = 0
    while all(len(w) > n for w in words) and len({w[-1 - n] for w in words}) == 1:
        n += 1
    tail = " ".join(words[0][len(words[0]) - n :]).strip(" _-.·") if n else ""
    bare = adf._NAME_BRACKET.sub("", tail).strip()
    return tail if len(bare) >= adf.SHARED_NAME_MIN and not bare.isdigit() else ""


def _sheet_copies(cols, summary):
    """去掉消歧后缀前核对原表列号，不能把不同单位 (N)、(V) 当作列号。"""
    if summary is None or not summary.header_layers or len(set(cols)) < 2:
        return None
    names = conventions.unmarked(cols)
    if len(set(names)) != 1 or names[0] in ("", STACK_VALUE, STACK_CAT):
        return None
    letters = adf._sheet_letters(summary)
    return (
        names[0] if all(c in letters and c == f"{names[0]} ({letters[c]})" for c in cols) else None
    )


def stack_x_name(xs, summary=None) -> str:
    """每两列是一组 x / y 转成长表后横轴列的名字：几个横轴列去掉重复序号后同名（`strain_1`、`strain_2` → `strain`）就用它，结尾的几个词相同
    （`WT · Time (s)`、`KO · Time (s)` → `Time (s)`）就用那几个词，否则 `x`。"""
    if xs and all(_INDEXED_AXIS.fullmatch(c) for c in xs):
        # 各列单位都认得出且一致才写在轴名上；有一列没写就不写（`x[1] (s)`、`x[2] (s)` → `x (s)`）
        units = {adf.column_unit(c, summary) for c in xs}
        shown = adf.unit_shown(xs, summary) if len(units) == 1 and None not in units else ""
        return f"{xs[0][0].lower()} ({shown})" if shown else xs[0][0].lower()
    if (layered := conventions.common_leaf(xs)) is not None:
        return layered
    if (repeated := conventions.repeated_axis(xs)) is not None:
        return repeated
    if name := _sheet_copies(xs, summary):
        return name
    stems = set()
    for c in xs:
        m = _REP_SUFFIX.match(c)
        stems.add(m.group("name").strip(" _-.·") if m else c)
    name = stems.pop() if len(stems) == 1 else _shared_tail(xs)
    return name if name and name not in (STACK_VALUE, STACK_CAT) else "x"


def named_groups(s: adf.DataSummary | None, *, unnamed: bool = True) -> tuple[str, ...] | None:
    """宽表里「每列是一组」有**名字证据**（ADR 0178 修订 2026-12-23）→ 那几列；否则 None。`groups_reading` 成立、至少三列（两列也可能是同一批样品的两种测法，
    要更硬的证据：同一个写了单位的量下面的两组、第一列明说是对照、或每行写着 `n = 1`…），而且第一列的名字说的是一个组（对照、基线、参照……，它就不是横轴），或各列名是从 0 开始的剂量 / 时间点（`0 ng/mL Dox`），或每个列名都写成「条件 | 组别」。三列以上、名字看不出横轴的也算（`conventions.unnamed_axis_free`，维护者 2026-12-25；`unnamed=False` = 不算这一条，只问有没有名字证据）；其余照旧只作备选。
    每个列名都在说处理条件（`conventions.all_conditions`）时一列横轴都没有，不再要求各列像同一种量（计数表里没处理的几组可以全是 0，几行的小表也常碰巧有序）。"""
    if s is None or s.large is not None or not s.rows:
        return None
    cols = wide_groups(s)
    if cols is None or error_columns(s):
        return None
    # 每行写着 `n = 1`…：没有横轴，数值碰巧有序也不是。另外两种只凭列名，仍要各列像同一种量
    if any(_nth_rows(s, c) for c in s.columns) and conventions.sampled_groups(cols):
        return cols
    if s.sections in ("captioned", "sample_columns", "visits"):
        return cols
    # 每行有一个独立的编号，另外两列的名字写明同一个量的前后两次测量。
    # 只比较两列分布，不推断配对。纯时间标签没有共同量名，不够判定。
    visits = conventions.two_conditions(cols)
    if (
        visits
        and visits[1]
        and len(s.columns) == 2
        and conventions.numbered_visits(*visits[0])
        and groups_reading(s)
    ):
        # 两个带时间数字的前后测量先比较分布。没有对象 ID，不对齐各行或做配对检验。
        return cols
    if visits and visits[1] and len(s.columns) == 3 and groups_reading(s):
        identifier = next(c for c in s.columns if c not in cols)
        if identifier in s.row_index or identifier in s.id_like:
            names = _Values(s).cells(identifier)
            if all(names) and len(set(names)) == len(names):
                return cols
    if (
        conventions.headed_groups(cols)
        or conventions.compared_pair(cols)
        or conventions.quantity_pair(cols)
    ) and groups_reading(s):
        return cols
    if s.layout != "wide" and not any(_blank_column(s, c) for c in s.columns):
        return None
    if len(cols) < 3:
        return None
    if conventions.all_conditions(cols):
        return cols
    if conventions.quantity_groups(cols):  # 几个指标各有同样的几组；差得太多时分开画
        found = _quantity_columns(s)
        return cols if found and not quantity_blocks(s) else None
    if conventions.level_grid(cols):
        return cols  # 每列写明是「哪一组、哪个水平」的测量值，没有哪一列会是横轴；数值碰巧从小到大也不是
    if not groups_reading(s):
        return None
    if _outer_blocks(s):
        return None  # 最外层可能是几个不同的量：各画各的（`quantity_blocks`）
    if unnamed and conventions.unnamed_axis_free(cols):
        return cols  # 三列以上、像同一种量、第一列没排好序也不叫横轴的名字：连成线没有意义（维护者 2026-12-25）
    named = conventions.group_named(cols[0]) or conventions.zero_level(cols)
    named = named or conventions.one_quantity_groups(cols)
    return cols if named or conventions.two_factors(cols) else None


def _quantity_columns(s: adf.DataSummary | None) -> tuple[tuple[str, ...], ...] | None:
    """几个指标各有同样的几组（`conventions.quantity_groups`）→ 逐个指标的那几列；否则 None。第一个指标的各列都排好了序时不算：它可能是各组的横轴。"""
    if s is None or s.large is not None or not s.rows:
        return None
    found = conventions.quantity_groups(s.columns)
    if found is None or any(s.per_column[c].kind != "numeric" for c in s.columns):
        return None
    by: dict[str, list[str]] = {}
    for c, quantity, _group in found:
        by.setdefault(quantity, []).append(c)
    blocks = tuple(tuple(cols) for cols in by.values())
    if all(_sorted_column(s, c) for c in blocks[0]) or not all(stack_ok(s, b) for b in blocks):
        return None
    return blocks


def _outer_blocks(s: adf.DataSummary | None) -> tuple[tuple[str, ...], ...] | None:
    """三层表头按最外层分开的几块（`conventions.outer_blocks`），每一块自己都像几组观测（`_alike_groups`）→ 那几块；否则 None。"""
    if s is None or s.large is not None or not s.rows or error_columns(s):
        return None
    cols = [c for c in s.columns if not _only_counts(s, c) and not _blank_column(s, c)]
    blocks = conventions.outer_blocks(cols)
    if blocks is None or not conventions.unnamed_axis_free(cols):
        return None
    return blocks if all(stack_ok(s, b) and _alike_groups(s, b) for b in blocks) else None


def quantity_blocks(s: adf.DataSummary | None) -> tuple[tuple[str, ...], ...] | None:
    """`_quantity_columns` 的几个指标不能放在同一根轴上（单位不同，或量级差到 `GROUPS_READING_RATIO` 倍）→ 逐个指标的那几列；否则 None。"""
    blocks = _quantity_columns(s)
    if blocks is None:
        return _outer_blocks(s)
    mags = [statistics.median(abs(n) for c in b for n in _numbers(s, c)) for b in blocks]
    alike = min(mags) > 0 and max(mags) <= GROUPS_READING_RATIO * min(mags)
    units = conventions.told_units(
        [c.rpartition(" · ")[0] for c in conventions.unmarked(s.columns)]
    )
    return None if alike and len(units) == 1 and stack_ok(s, s.columns) else blocks


def _mean_with_error(s: adf.DataSummary | None) -> tuple[str, str] | None:
    """逐点汇总好的表：第一列是数值横轴，恰好一列就叫「均值」、恰好一列误差配着它 → `(横轴, 均值列)`；否则 None。其余列（变异系数、相对差分）是另算的量。"""
    if s is None or s.large is not None or not s.rows or s.layout != "wide":
        return None
    x, owners = s.columns[0], error_owners(s)
    if s.per_column[x].kind != "numeric" or len(owners) != 1:
        return None
    mean = next(iter(owners.values()))
    return (x, mean) if mean not in (None, x) and adf.summary_name(mean) else None


def _codes_told(s: adf.DataSummary, c: str, codes: set[int]) -> bool:
    """列名里写明了每个编码是哪一组，取值都在里面；或者列名整个就是「组别 / Group」，取值是从 0 或 1 起连续的几个编码，
    而且表里没有文字分组列（有的话它多半是同一个分组的编码）。"""
    told = conventions.coded_levels(c)
    if told:
        return codes <= told
    n = len(codes)
    return (
        not s.groups
        and conventions.group_heading(c)
        and codes in (set(range(n)), set(range(1, n + 1)))
    )


def coded_group(s: adf.DataSummary | None) -> str | None:
    """整数编码的列，列名里写明了每个编码是哪一组（`Group (0:placebo 1:L-Dopa)`），取值又都在这些编码里；或列名就是「组别」（`_codes_told`）→ 那一列；
    没有或不止一列 = None。"""
    if s is None or s.large is not None or not s.rows:
        return None
    found = [
        c
        for c in s.columns
        if numcat_pick_ok(s, c) and _codes_told(s, c, {int(n) for n in _numbers(s, c)})
    ]
    return found[0] if len(found) == 1 else None


def _category_comparison(s: adf.DataSummary | None) -> dict | None:
    """作图辅助坐标旁唯一的量，或明确的分级编码紧邻的测量值。只用于没有指定角色的初选。"""
    if s is None or not s.rows or s.large is not None:
        return None
    if any(
        s.per_column[c].kind == "date" or (c in s.design and conventions.pair_axis(c))
        for c in s.columns
    ):
        return None
    nums = [
        c
        for c in s.columns
        if s.per_column[c].kind == "numeric" and c not in s.id_like and c not in s.row_index
    ]
    if 1 <= len(s.groups) <= 2:
        factors = [c for c in s.groups if conventions.comparison_factor(c)]
        positions = [c for c in nums if conventions.plot_position(c)]
        if len(factors) != 1 or len(nums) != 2 or len(positions) != 1:
            return None
        if any(n > MAX_GROUP_LEVELS for c, n in s.groups.items() if c != factors[0]):
            return None  # 另一列分不了组，换掉位置列后它的区分就丢了
        v = _Values(s)
        placed: dict[tuple, set] = {}
        for key, at in zip(v.keys(list(s.groups)), v.nums(positions[0])):
            placed.setdefault(key, set()).add(at)
        if any(len(at) != 1 or None in at for at in placed.values()) or len(placed) * 2 > len(
            s.rows
        ):
            return None  # 位置要能由分组推出；同一组里还在变的是实际坐标
        y = next(c for c in nums if c not in positions)
        pick = {"x": factors[0]}
    elif not s.groups:
        grades = [c for c in nums if conventions.grade_heading(c)]
        if len(grades) != 1 or not numcat_pick_ok(s, grades[0]):
            return None
        grade = grades[0]
        codes = {int(v) for v in _numbers(s, grade)}
        if codes not in (set(range(len(codes))), set(range(1, len(codes) + 1))):
            return None
        j = s.columns.index(grade) + 1
        if j >= len(s.columns) or s.columns[j] not in nums:
            return None
        y = s.columns[j]
        # 还有别的测量列：只画紧邻的那一列会把它们从首图里丢掉，照原推荐
        if any(
            c not in (grade, y)
            and c not in s.numcat
            and not conventions.count_or_p(c)
            and not single_valued(s, c)
            for c in nums
        ):
            return None
        pick = {"x": "none", "group": grade}
    else:
        return None
    if (
        y in error_columns(s)
        or conventions.pair_axis(y)
        or conventions.count_or_p(y)
        or y in s.numcat
        or single_valued(s, y)
    ):
        return None
    return {**pick, "y": y}


def _pair_heads(xs, ys) -> tuple[str, ...] | None:
    """各组的两列上层同名、下层各是一个名字（`smooth · s, smooth · fMT, rough · s, rough · fMT`）→ 各组的名字；否则 None。"""
    a, b = conventions.same_leaf(xs), conventions.same_leaf(ys)
    return a[1] if a and b and a[1] == b[1] and a[0] != b[0] else None


def _same_axis_twice(s: adf.DataSummary) -> bool:
    """各组的第一列名字相同、数值逐行也完全相同（至少三个不同的数）：同一根横轴在每组里重写了一遍，不是测量。列名是不是横轴的叫法不用认得；
    同一批对象先后各测一次的两列（`前`、`后`）不会逐行相同。"""
    cols = list(s.columns)
    if not s.rows or len(cols) < 4 or len(cols) % 2:
        return False
    names = conventions.unmarked(cols)
    # 上层也同名（`wt · 时间 (A) | wt · 顶端 | wt · 时间 (D) | wt · 基底`）：横轴名逐字相同、各组的数值列不重名
    again = len(set(names[0::2])) == 1 and len(set(names[1::2])) == len(cols) // 2
    if not again and _pair_heads(cols[0::2], cols[1::2]) is None:
        return False
    if any(s.per_column[c].kind != "numeric" for c in cols):
        return False
    xs = [[r[j].strip() for r in s.rows] for j in range(0, len(cols), 2)]
    first = [adf.parse_cell(v) for v in xs[0]]
    return len(set(first)) >= 3 and all([adf.parse_cell(v) for v in x] == first for x in xs[1:])


def _own_axes(s: adf.DataSummary) -> bool:
    """各组自带一列认不出名字的横轴：每两列上层同名、下层同样是两个名字，而且各组的第一列朝同一个方向严格递增或递减、至少 `OWN_AXIS_ROWS` 行（行数太少时碰巧有序不算）。
    照旧画的话也是拿第一组的第一列当横轴，只是错配了别的组。"""
    cols = list(s.columns)
    if not s.rows or s.large is not None or not conventions.paired_leaves(cols):
        return False
    if any(s.per_column[c].kind != "numeric" for c in cols) or error_columns(s):
        return False

    steps = []
    for c in cols[0::2]:
        v = _numbers(s, c)
        if len(v) < OWN_AXIS_ROWS:
            return False
        steps += [b - a for a, b in zip(v, v[1:])]
    return all(d > 0 for d in steps) or all(d < 0 for d in steps)


def named_xy_pairs(s: adf.DataSummary | None) -> bool:
    """「每两列是一组 x / y」有名字证据（`conventions.named_pairs`）而且形状也成立（`xy_pairs`）：不必等用户点。"""
    if s is None or not (
        conventions.named_pairs(s.columns)
        or conventions.named_segments(s.columns)
        or _same_axis_twice(s)
        or _own_axes(s)
    ):
        return False
    return xy_pairs(s) is not None


def wide_groups(s: adf.DataSummary) -> tuple[str, ...] | None:
    """「每列是一组」可选吗：带行数据的小表，去掉只在编号的列（`Mouse #`、`Replicates` 1 2 3…：`id_like` / 行号 / 重复号）之后，
    每一列都是纯数值列、合起来能当分组（`stack_ok`）→ 那几列；否则 None。"""
    cols = tuple(c for c in s.columns if not _only_counts(s, c) and not _blank_column(s, c))
    if (
        s.rows and s.large is None
    ):  # 整列同一个时间点（`Time` 全是 30），其余列名都在说处理条件：它不是一组
        rest = tuple(c for c in cols if not (_time_name(c) and len(set(_numbers(s, c))) == 1))
        # 最大参考值不是实验条件。只有相邻的定时列和其余各列的处理名都能印证时才排除。
        if (
            len(cols) >= 5
            and rest == (cols[0], *cols[2:])
            and re.fullmatch(r"(?i)max(?:imum)?\s+.+", cols[0])
            and conventions.all_conditions(cols[2:])
        ):
            rest = cols[2:]
        if len(rest) < len(cols) and conventions.all_conditions(rest):
            cols = rest
    return cols if s.rows and stack_ok(s, cols) else None


def _blank_column(s: adf.DataSummary, c: str) -> bool:
    """一格内容都没有的列（表从第二列写起，第一列只是空着）。"""
    j = s.columns.index(c)
    return bool(s.rows) and all(not str(r[j]).strip() for r in s.rows)


def _time_name(c: str) -> bool:
    return bool(re.match(r"(?:time|时间)(?![a-z])", c.strip(), re.I))


def _nth_rows(s: adf.DataSummary, c: str) -> bool:
    """这一列每格写着第几个样本（`n = 1`、`axon = 2`）。"""
    j = s.columns.index(c)
    return conventions.nth_rows(r[j] for r in s.rows)


def _unnamed_serials(s: adf.DataSummary, c: str) -> bool:
    """没有列名的标签列，写的是编号（`sub01`、`sub02`…）：是个体，不是一组数。"""
    if not re.fullmatch(r"col\d+", c) or s.per_column[c].kind != "text" or len(s.rows) < 2:
        return False
    j = s.columns.index(c)
    names = [r[j].strip() for r in s.rows]
    return all(names) and len(set(names)) == len(names) and adf.serial_like(names)


def _only_counts(s: adf.DataSummary, c: str) -> bool:
    return (
        c in s.id_like
        or c in s.row_index
        or adf._row_index_name(c)
        or _counter_col(s, c)
        or _nth_rows(s, c)
        or _unnamed_serials(s, c)
    )


#: 「每列是一组」要各列像同一种量：各列绝对值的中位数，最大与最小之比的上限
GROUPS_READING_RATIO = 10.0


def groups_reading(s: adf.DataSummary) -> bool:
    """横轴 / 纵轴是规则猜的时，要不要把「每列是一组」也画出来给用户挑：选得了（`wide_groups`），而且各列像**同一种量**——没有一列是排好序的
    （时间、剂量）或带设计线索的，没有一部分列是整数编码而另一部分不是（区组号混在测量里），量级（绝对值的中位数）相差不到 `GROUPS_READING_RATIO` 倍
    （温度与风速不放在一起比）。"""
    cols = wide_groups(s)
    return cols is not None and _alike_groups(s, cols)


def _group_axes_fixed(s: adf.DataSummary, top: FigureRecipe) -> bool:
    """首图已分清条件和重复时，不能为了给「另一种理解」把组间的第 i 个读数自动配成一对。
    只限制规则主动提供的解读。只因量级相近而并列展示的测量、带对象编号的普通宽表仍可按列选。
    """
    if not top.stack:
        return False
    if top.stack_factors or len(set(top.stack_labels)) < len(top.stack_labels):
        return True  # 条件 × 组别，或同一条件的重复
    if conventions.all_conditions(top.stack) or conventions.zero_level(top.stack):
        return True  # 每一列都是处理条件，数目恰好一样也不代表同一个对象
    if s.id_like or s.row_index:
        return False
    if s.group_report or s.stat_rows:
        return True  # 主表已和各列汇总或列间比较报告分开，不能再用其中一组去拟合另一组
    # 只有列名也能证明是组时，样本数不等才有意义。一张普通的多变量表里也会有缺测。
    return (
        len({s.per_column[c].numeric for c in top.stack}) > 1
        and named_groups(s, unnamed=False) == top.stack
    )


def _alike_groups(s: adf.DataSummary, cols) -> bool:
    """`groups_reading` 里只看数值的那一半：没有一列排好了序或带设计线索，没有一部分列是整数编码而另一部分不是，量级相近。"""
    if any(c in s.design or _sorted_column(s, c) for c in cols):
        return False
    if len({_coded(s, c) for c in cols}) > 1:
        return False
    mags = [statistics.median(abs(n) for n in v) for c in cols if (v := _numbers(s, c))]
    if len(mags) != len(cols) or min(mags) <= 0:
        return False
    return max(mags) <= GROUPS_READING_RATIO * min(mags)


def coded_names(name: str, cells) -> bool:
    """这一列名字只是编号吗（`TR44`、`5-3-22`、`S01`）：列名在说编号 / 样品，或八成以上的名字去掉数字与标点后剩下的都一样。基因名、物种名、盐的化学式不算。"""
    tokens = adf._name_tokens(name)
    if adf._id_name(name) or (tokens and tokens[0] in adf._ID_WORDS):
        return True
    stems = Counter(re.sub(r"[\W\d_]+", "", c).casefold() for c in cells)
    return max(stems.values()) >= 0.8 * sum(stems.values())


def row_names(s: adf.DataSummary | None) -> tuple[str, list[str]] | None:
    """每行一个名字的表：带行数据的小表，恰好一列文字、每行都填、互不相同，也没有分组列 → `(列名, 名字)`；否则 None。"""
    if s is None or s.large is not None or len(s.rows) < MIN_POINTS or s.groups:
        return None
    texts = [c for c in s.columns if s.per_column[c].kind not in ("numeric", "date")]
    texts = [c for c in texts if not numeric_like(s.per_column[c])]
    if len(texts) != 1:
        return None
    j = s.columns.index(texts[0])
    names = [r[j].strip() for r in s.rows]
    return (texts[0], names) if all(names) and len(set(names)) == len(names) else None


def crossed_names(cols) -> bool:
    """几列的名字是两个因素交叉出来的吗（`Urban.M`、`Urban.F`、`Rural.M`、`Rural.F`）：每个名字恰好两段，组合齐全、不重复，每个因素至少两个水平。"""
    parts = [tuple(p for p in re.split(r"[.\s_|/\-·]+", c) if p) for c in cols]
    if any(len(p) != 2 or any(q.isdigit() for q in p) for p in parts):
        return False
    a, b = {p[0] for p in parts}, {p[1] for p in parts}
    return min(len(a), len(b)) >= 2 and len(set(parts)) == len(parts) == len(a) * len(b)


#: 名字表至少要这么多行，「排好了序」才算横轴的证据
NAMED_SORTED_MIN_ROWS = 6


def named_rows(s: adf.DataSummary | None, top: FigureRecipe) -> dict | None:
    """每行是一个有名字的对象（物种、变量、地区），规则却拿另一列测量值当了横轴 → 改用的 `picks`；不是 = None（ADR 0178 修订 2026-12-24）。

    全部满足才算：① `row_names` 成立，名字不是编号（`coded_names`：样品编号之间看两个量的关系是合理的）；② 推荐的是趋势 / 关系图，横轴是数值，没有顺序的证据
    （不叫时间 / 剂量，不带设计线索，取值不是排好序的）；③ 测量列不是同一个量的重复（`WT · 1`、`WT · 2`）。各列的名字是两个因素交叉出来的（`crossed_names`）时每列是一组；
    各列只是数值相近（`Urban`、`Rural`，也可能是身高、体重）、又没有 P 值列时说不准，散点不换、连线改成名字当类别轴并排放各列；否则名字当类别轴，画第一个结果列——有现成误差列时先取配着误差的那一列，
    P 值、步骤号、样本量不算结果。"""
    found = row_names(s)
    if found is None or top.family not in ("trend", "relationship") or coded_names(*found):
        return None
    x = top.x
    if x is None or not numeric_like(s.per_column[x]):
        return None
    if grid_named(x) or x in s.design:
        return None
    # 几行的表里，一列测量值碰巧从大到小很常见，不算「有顺序」
    few = len(s.rows) < NAMED_SORTED_MIN_ROWS
    if _sorted_column(s, x) and not few:
        return None
    aside = {*error_columns(s), *sample_size_columns(s), *s.id_like, *s.row_index, *s.constant}
    cols = [
        c
        for c in s.columns
        if numeric_like(s.per_column[c])
        and c not in aside
        and not adf.layer_stat_leaf(c)
        and (few or not _sorted_column(s, c))
        and not _counter_col(s, c)
    ]
    if not cols:
        return None
    if any(_REP_SUFFIX.match(c) or _LAYER_NUMBERED.match(c) for c in cols):
        return None
    owned = {o for o in error_owners(s).values() if o is not None}
    if not owned and stack_ok(s, cols):
        if crossed_names(cols):
            return {"x": "none", "y": cols, "group": "none"}
        # 旁边有 P 值列的是统计结果表（系数、t 值），各列本来就不是同一个量
        tested = any(
            adf.layer_stat_leaf(c) and c.strip().lower() not in SAMPLE_SIZE_NAMES for c in s.columns
        )
        mags = [statistics.median(map(abs, _numbers(s, c))) for c in cols]
        if not tested and min(mags) > 0 and max(mags) <= GROUPS_READING_RATIO * min(mags):
            # 散点也许正是要看的关系，不换；连线把没有先后的对象连了起来，改成每个名字下并排放各列
            return {"x": found[0], "y": cols} if top.family == "trend" else None
    return {"x": found[0], "y": next((c for c in cols if c in owned), cols[0])}


def _reported_quantity(s: adf.DataSummary | None) -> dict | None:
    """一行一个条目或样本的结果表。富集量按条目比较，多种多样性指数按样本展示分布。"""
    if s is None or s.large is not None or len(s.rows) < MIN_POINTS or s.groups:
        return None
    label = s.columns[0]
    if s.per_column[label].kind != "text":
        return None
    names = [r[0].strip() for r in s.rows]
    if not all(names) or len(set(names)) != len(names):
        return None
    fields = {c: re.sub(r"[\s._-]+", "", c.casefold()) for c in s.columns[1:]}
    nums = [c for c in fields if s.per_column[c].kind == "numeric"]
    enriched = [c for c in nums if fields[c] in {"foldenrichment", "enrichmentratio", "富集倍数"}]
    coded = coded_names(label, names)
    if len(enriched) == 1 and not coded:
        y = enriched[0]
        probs = [
            c for c in nums if fields[c] in {"fdr", "padj", "pvalue", "qvalue", "adjustedpvalue"}
        ]
        if (
            probs
            and not single_valued(s, y)
            and all(
                len(v := _numbers(s, c)) == len(s.rows) and all(0 <= x <= 1 for x in v)
                for c in probs
            )
            and len(ratios := _numbers(s, y)) == len(s.rows)
            and all(0 < x < math.inf for x in ratios)
        ):
            return {"x": label, "y": y, "group": "none"}
    if len(nums) != len(fields) or not coded:
        return None
    indices = [
        c
        for c in nums
        if fields[c]
        in {
            "chao",
            "chao1",
            "ace",
            "shannon",
            "shannonindex",
            "simpson",
            "invsimpson",
            "sobs",
        }
    ]
    if (
        len(indices) >= 2
        and len(indices) >= len(nums) - 1
        and all(not conventions.pair_axis(c) for c in nums)
        and not single_valued(s, indices[0])
        and len(_numbers(s, indices[0])) == len(s.rows)
    ):
        return {"x": "none", "y": indices[0], "group": "none"}
    return None


def _distribution_first(out: Candidates) -> Candidates:
    """样本编号本身没有排序意义，先展示全部样本的分布，排序图仍可选。"""
    items = sorted(out.items, key=lambda item: item.recipe.family != "distribution")
    return replace(out, items=tuple(items))


def _with_named_rows(out, values, picks: dict, hint: str | None, redo):
    """`named_rows` 成立：照它重算一遍排在前面，原来的备选跟在后面；名字只是编号、又多到要挑着画的排序图让到分布图后面。用户点过列、话里点了列名 = 原样返回。"""
    if (
        not isinstance(out, Candidates)
        or not out.items
        or any(
            picks.get(k) not in (None, "unsure")
            for k in ("x", "y", "group", "unit", "wide", "facet", "group_keep")
        )
        or adf._mentioned(hint or "", values.columns if values is not None else [])
    ):
        return out
    top = out.items[0].recipe
    names = row_names(values)
    if out.items[0].code == "ranking_dots" and names and coded_names(*names):
        return _distribution_first(out)
    reported = _reported_quantity(values) if top.family in ("trend", "relationship") else None
    use = reported or named_rows(values, top)
    again = redo({**picks, **use}) if use else None
    if not isinstance(again, Candidates) or not again.items:
        return out
    if reported:
        # 已识别结果列。不能再把参考计数与校正 P 值或不同的估计量自动配成一对坐标。
        return _distribution_first(again) if reported["x"] == "none" else again
    seen = {c.code for c in again.items}
    # 原来那张连线图把没有先后的对象连了起来，不留；散点留着
    kept = [c for c in out.items if c.code not in seen and c.recipe.family == "relationship"]
    kept = kept[: max(1, MAX_CANDIDATES - len(again.items))]
    items = (*again.items[: MAX_CANDIDATES - len(kept)], *kept)
    return replace(again, items=items)


def first_as_result(s: adf.DataSummary, ys) -> str | None:
    """横轴 / 纵轴是规则猜的时，「第一列是结果」这种理解里的纵轴：第一个测量列（跳过编号列、误差列；它若是排好序的或整数编码的，就是横轴 / 类别，不给）。
    统计软件的示例表常把结果放第一列，规则却默认取最后一列。推荐图已经拿它当纵轴、或没有这样的列 = None。"""
    errs = set(error_columns(s))
    for c in s.columns:
        col = s.per_column[c]
        if col.kind != "numeric" or _only_counts(s, c) or c in errs or c in s.constant:
            continue
        if c in ys or c in s.design or _coded(s, c) or _sorted_column(s, c):
            return None
        return c
    return None


def _coded(s: adf.DataSummary, c: str) -> bool:
    """整数编码的类别列：取值不多，而且平均每个取值至少出现两次（几行的小表里，整数测量也会「取值不多」）。"""
    return c in s.numcat and s.numcat[c] * 2 <= len(s.rows)


def _numbers(s: adf.DataSummary, c: str) -> list[float]:
    j = s.columns.index(c)
    return [v for r in s.rows if (cell := adf.parse_cell(r[j]))[0] == "numeric" for v in [cell[1]]]


def _sorted_column(s: adf.DataSummary, c: str) -> bool:
    """每一行都有数，而且从头到尾只升不降（或只降不升）：像横轴 / 编号。有空格子的不算（各组样本数不同时，几个数碰巧有序很常见）。"""
    nums = _numbers(s, c)
    if len(nums) < 2 or len(nums) != len(s.rows) or nums[0] == nums[-1]:
        return False
    pairs = list(zip(nums, nums[1:]))
    return all(a <= b for a, b in pairs) or all(a >= b for a, b in pairs)


def _one_unit_each(s: adf.DataSummary, pairs) -> bool:
    """各对的横轴列之间、纵轴列之间，认得出的单位都至多一种（含单位行）：几对画在同一根轴上不换算，`s` 与 `min` 不能合画。"""
    return all(len({u for p in pairs if (u := _unit_of(p[k], s))}) <= 1 for k in (0, 1))


def xy_pairs(s: adf.DataSummary) -> tuple[tuple[str, str], ...] | None:
    """「每两列是一组 x / y」可选吗：带行数据的小表，列数是偶数（2–`MAX_XY_PAIRS` 对）、每一列都是纯数值列（不是编号样的列）、
    横轴那几列与纵轴那几列各自认得出的单位至多一种 → `((x1, y1), (x2, y2), …)`；否则 None。只看形状、不看列名，也不看单调——它只在用户点选后才用。"""
    if s.trace_pairs and s.rows:
        return s.trace_pairs
    cols = list(s.columns)
    found = conventions.named_segments(cols) if s.rows and s.large is None else None
    if found is not None and len(found) <= REPLICATE_MAX_COLUMNS:  # 几个条件各带一列横轴
        plain = all(s.per_column[c].kind == "numeric" and c not in s.id_like for c in cols)
        return (
            tuple((x, y) for x, y, _name in found) if plain and _one_unit_each(s, found) else None
        )
    if (
        not s.rows
        or s.large is not None
        or len(cols) % 2
        or not 2 <= len(cols) // 2 <= MAX_XY_PAIRS
    ):
        return None
    for c in cols:
        col = s.per_column.get(c)
        if col is None or col.kind != "numeric" or c in s.id_like or col.numeric < 2:
            return None
    xs, ys = cols[0::2], cols[1::2]
    return tuple(zip(xs, ys)) if _one_unit_each(s, list(zip(xs, ys))) else None


def pairs_default(
    values: adf.DataSummary | None, hint: str | None, picks: dict
) -> tuple[tuple[str, str], ...] | None:
    """什么都没点时，该不该直接按「每两列是一组 x / y」画：形状成立（`xy_pairs`），而且单位证明了它——各组横轴列写的是同一个单位、纵轴列写的是同一个单位、
    两者不同（`Time (s)`、`angle (°)` 交替）。每条线只对着自己的横轴画；单位没写全 = None，仍由用户点选。"""
    if values is None or any(
        picks.get(k) not in (None, "unsure") for k in ("x", "y", "group", "unit", "color")
    ):
        return None
    if _hint_picks(values, hint, {}) or adf._mentioned(hint or "", values.columns):
        return None
    pairs = xy_pairs(values)
    if pairs is None:
        return None
    # 只认括号 / 单位行里写明的：`before_A`、`before_B` 末尾的字母是组名，不能当单位作证
    if any(adf.unit_key(c) for p in pairs for c in p):
        return None
    ux, uy = ({_unit_of(p[k], values) for p in pairs} for k in (0, 1))
    return pairs if len(ux) == len(uy) == 1 and None not in ux | uy and ux != uy else None


def wide_options(s: adf.DataSummary) -> list[str]:
    """右栏「数据排布」此刻能选哪几种（`WIDE_ANSWERS` 的子集，顺序固定）。"""
    paired = xy_pairs(s) is not None
    if _has_rows(s) and _looks_indexed(s.columns) and indexed_axes(s.columns):
        paired = bool(_indexed_pages(indexed_axes(s.columns))) and all(
            s.per_column[c].kind == "numeric" for c in s.columns
        )
    return [k for k, ok in (("groups", wide_groups(s) is not None), ("xy_pairs", paired)) if ok]


def xy_pair_labels(xs, cols, summary=None) -> tuple[str, ...]:
    """每一对在图例里的名字：表头写明了各组的名字就用它（`PVDF`），否则用纵轴列名。"""
    if len(set(xs)) < len(xs):  # 几列共用一列横轴（`named_segments`）：条件名写在横轴列的上层
        names = [x for x in dict.fromkeys(xs)]
        found = conventions.same_leaf(names)
        heads = dict(zip(names, found[1] if found else names))
        return tuple(heads[x] for x in xs)
    names = [c for pair in zip(xs, cols) for c in pair]
    if indexed_axes(names):
        return tuple(c[1:] for c in cols)
    if _sheet_copies(xs, summary) and _sheet_copies(cols, summary):
        letters = adf._sheet_letters(summary)
        return tuple(f"{letters[x]}–{letters[y]}" for x, y in zip(xs, cols))
    return conventions.named_pairs(names) or _pair_heads(xs, cols) or tuple(cols)


def _numbered_curve(v, x, ys):
    """只连一整段有序记录。相邻同坐标的所有响应必须逐列相同，重合的点也全部保留。"""
    if (x, *ys) not in v.s.numbered_axes:
        return False
    points = []
    ended = False
    for a, *row in zip(v.nums(x), *(v.nums(y) for y in ys)):
        if a is None:
            ended |= bool(points)
            continue
        if ended or None in row:
            return False
        points.append((a, row))
    return len({a for a, _ in points}) >= 8 and all(
        b > a or (a == b and left == right) for (a, left), (b, right) in zip(points, points[1:])
    )


def _numbered_candidates(profile, entry, values, confirmed):
    v = _Values(values)
    recipes = []
    for x, *ys in values.numbered_axes:
        line = _numbered_curve(v, x, ys)
        if not line and len(ys) != 1:
            return None
        cells = (CellRule(x, "skip"),) if values.per_column[x].text_count else ()
        recipes.append(
            _recipe(
                entry,
                "line_points" if line else "scatter",
                "trend" if line else "relationship",
                [("points", "none", "main")] + ([("line", "none", "overlay")] if line else []),
                ys,
                x=x,
                order="by_row" if line else "as_given",
                cells=cells,
            )
        )
    checked = enforce_order(profile, recipes, confirmed=confirmed, values=values)
    if checked.dropped:
        return None
    first = checked.kept[0]
    return Candidates(
        entry.path,
        entry.sheet,
        tuple(Candidate(r.why, r, quantity=r.x) for r in checked.kept),
        confirmed=confirmed,
        roles={
            "x": first.x,
            "y": list(first.y),
            "group": None,
            "facet": None,
            "options": {"x": list(values.columns), "y": list(values.columns), "group": []},
        },
    )


def _fixed_pair_axes(s):
    """同名 X/Y 表头反复出现，每一对有一个不同的固定坐标，坐标下有多次观测。缺 X 的观测不能借相邻行补值。"""
    if not s.rows or not s.header_layers or s.large or not 4 <= len(s.columns) <= 2 * MAX_XY_PAIRS:
        return ()
    pairs = xy_pairs(s)
    if not pairs or error_columns(s):
        return ()
    x, y = (_sheet_copies(cols, s) for cols in zip(*pairs))
    if not x or not y or x == y:
        return ()
    found = set()
    v = _Values(s)
    for x, y in pairs:
        loc = {a for a in v.nums(x) if a is not None}
        if (
            len(loc) != 1
            or loc & found
            or len({b for a, b in zip(v.nums(x), v.nums(y)) if a is not None and b is not None}) < 2
        ):
            return ()
        found.update(loc)
    return pairs


_INDEXED_AXIS = re.compile(r"([xy])\[([0-9]{1,6})\](?:\s+(.+))?", re.I)


def _looks_indexed(columns) -> bool:
    # 成套表头有一处残缺时也要停下来，不能把剩下的横轴当成数值列。
    if len(columns) < 4 or not any(c.lower().startswith("x[") for c in columns):
        return False
    axes = [m[1].lower() for c in columns if (m := _INDEXED_AXIS.fullmatch(c))]
    return len(axes) >= len(columns) - 1 and set(axes) == {"x", "y"}


def _indexed_label(text: str | None) -> str:
    """编号后面的组名；末尾的单位括号不算（`x[1] (s)` 与 `y[1] (mV)` 是同一组）。"""
    return adf._drop_unit_suffix(text or "").strip()


def indexed_axes(columns) -> tuple[tuple[str, str], ...]:
    """成套的 x[i] / y[i]。组名来自同一编号后的说明，说明相同也不能合并坐标。"""
    if len(columns) < 4 or len(columns) % 2:
        return ()
    ids = set()
    pairs = []
    for x, y in zip(columns[::2], columns[1::2]):
        a, b = _INDEXED_AXIS.fullmatch(x), _INDEXED_AXIS.fullmatch(y)
        if not a or not b or a[1].lower() != "x" or b[1].lower() != "y":
            return ()
        i = int(a[2])
        if i in ids or int(b[2]) != i or _indexed_label(a[3]) != _indexed_label(b[3]):
            return ()
        ids.add(i)
        pairs.append((x, y))
    return tuple(pairs)


def _indexed_conditions(pairs):
    """只有一组参数的不同水平能叠在一起。同名条件再出现时另起一组，以免将模型与观测混为一条。"""
    counts = Counter()
    keys = []
    for _, y in pairs:
        name = y.partition("]")[2].strip()
        term = re.fullmatch(r"([^\W\d]\w*)\s*=\s*([^=,;]+)", name)
        if term:
            pattern, n = re.subn(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", "#", term[2])
            if n:
                keys.append((term[1], pattern, counts[name]))
                counts[name] += 1
                continue
        keys.append(None)
    return keys


def _indexed_pages(pairs):
    """按原列顺序覆盖所有完整坐标对。在分格、分组和备选数上限内，先少分图，再尽量保留同参数组。
    一段必须至少有两对。只保留前几列可能漏掉重要读数，排不下时，不给出残缺的自动解读。
    """
    width = max(MAX_FACETS, MAX_GROUP_LEVELS)
    if not pairs or len(pairs) > width * MAX_CANDIDATES:
        return ()
    keys = _indexed_conditions(pairs)
    # 每个前缀只保留最优拆法；最后一项使相同条件下每张图的格数尽量接近。
    best = {0: ((0, 0, 0), ())}
    for end in range(2, len(pairs) + 1):
        for start in range(max(0, end - width), end - 1):
            if start not in best:
                continue
            (count, solo, weight), plan = best[start]
            group = keys[start] is not None and len(set(keys[start:end])) == 1
            size = end - start
            if count >= MAX_CANDIDATES or size > (MAX_GROUP_LEVELS if group else MAX_FACETS):
                continue
            score = count + 1, solo + (0 if group else size), weight + size**2
            if end not in best or score < best[end][0]:
                best[end] = (score, plan + ((pairs[start:end], group),))
    return best[len(pairs)][1] if len(pairs) in best else ()


#: 编号坐标表里当缺值读的占位（只在认出 `x[i]` / `y[i]` 表头时用，别的表不变）
_INDEXED_BLANKS = frozenset({"-", "--", "–", "—", "−"})


def _indexed_cell(cell: str) -> str:
    """编号坐标里的一格：`numeric` / `empty`（含占位）/ `text`。"""
    kind = adf.parse_cell(cell)[0]
    if kind == "numeric":
        return kind
    return "empty" if kind in ("empty", "nan") or cell.strip() in _INDEXED_BLANKS else "text"


def _indexed_column(s, i: int) -> bool:
    """这一列是数值列：有数，其余全是缺值。"""
    kinds = {_indexed_cell(row[i]) for row in s.rows}
    return "numeric" in kinds and "text" not in kinds


def _indexed_trace(s, xi, yi):
    """横纵轴同时有效才算一个点（缺一个的行不画，记在未画行数里）。留空的尾行是另一对的数据，中间缺口不能跨过去连线。"""
    xs, ys = [], []
    gap = False
    last = -1
    for i, row in enumerate(s.rows):
        x, y = adf.parse_cell(row[xi])[1], adf.parse_cell(row[yi])[1]
        xk, yk = _indexed_cell(row[xi]), _indexed_cell(row[yi])
        if xk == yk == "numeric":
            if last >= 0 and last + 1 != i:
                gap = True
            xs.append(x)
            ys.append(y)
            last = i
        elif "text" in (xk, yk):
            return None
    if not xs:
        return None
    ordered = (
        not gap
        and len(xs) >= MIN_X_TREND
        and (all(a < b for a, b in zip(xs, xs[1:])) or all(a > b for a, b in zip(xs, xs[1:])))
    )
    return ordered, (min(xs), max(xs)), (min(ys), max(ys))


def _indexed_scale(x_range, y_range, picks):
    def logarithmic(side, bounds, threshold):
        lo, hi = bounds
        choice = picks.get(side)
        return lo > 0 and choice != "linear" and (choice == "log" or hi / lo >= threshold)

    logx = logarithmic("x_scale", x_range, LOG_X_MIN_RATIO)
    if logarithmic("y_scale", y_range, RANKING_LOG_RATIO):
        return "log_xy" if logx else "log_y"
    return "log_x" if logx else "linear"


def valid_panel_scales(r: FigureRecipe) -> bool:
    """这些刻度只能属于一一对应、坐标独立的分格图，不能覆盖整张图的刻度。"""
    return not r.panel_scales or (
        r.channel_panels
        and r.scale == "linear"
        and len(r.indexed_pairs) == len(r.panel_scales)
        and all(v in SCALES for v in r.panel_scales)
        and all(layer.mark in ("points", "line") and layer.summary == "none" for layer in r.layers)
    )


def _indexed_item(entry, s, positions, pairs, overlay, picks):
    xs, cols = zip(*pairs)
    if not _one_unit_each(s, pairs):
        return None
    info = []
    for x, y in pairs:
        series = _indexed_trace(s, positions[x], positions[y])
        if series is None:
            return None
        info.append(series)

    def extent(ranges):
        return min(lo for lo, _ in ranges), max(hi for _, hi in ranges)

    connected, x_ranges, y_ranges = zip(*info)
    scales = ()
    if overlay:
        # 共用的轴只能选一次。只要有一组包含零或负值，就不能用对数。
        scale = _indexed_scale(extent(x_ranges), extent(y_ranges), picks)
    else:
        scales = tuple(_indexed_scale(xr, yr, picks) for _, xr, yr in info)
        scale = "linear"
        if len(set(scales)) == 1:
            scale, scales = scales[0], ()
    labels = xy_pair_labels(xs, cols, s)
    value, channel = stack_names(cols)
    ordered = all(connected)
    marks = [("points", "none", "main")]
    if ordered:
        marks.append(("line", "none", "overlay"))
    kind = ("line_points" if ordered else "scatter") if overlay else "trend_facets"
    return _recipe(
        entry,
        kind,
        "relationship" if overlay and not ordered else "trend",
        marks,
        [value],
        x=stack_x_name(xs, s),
        stack=cols,
        stack_xs=xs,
        stack_labels=labels,
        group=channel if overlay else None,
        facet=None if overlay else channel,
        scale=scale,
        panel_scales=scales,
    )


def indexed_named(columns) -> bool:
    """认得出是 `x[i]` / `y[i]` 的表（哪怕有几对配不上）：这些列之间只能按编号配对，通用读法会把别组的横轴当成数值画。"""
    axes = [m[1].lower() for c in columns if (m := _INDEXED_AXIS.fullmatch(c))]
    return len(axes) >= 3 and {"x", "y"} <= set(axes)


def _indexed_pair_recipe(entry, s, positions, pair, picks):
    """只有一对能读时的普通图：自己的横轴、自己的纵轴。"""
    x, y = pair
    ordered, xr, yr = _indexed_trace(s, positions[x], positions[y])
    marks = [("points", "none", "main")] + ([("line", "none", "overlay")] if ordered else [])
    return _recipe(
        entry,
        "line_points" if ordered else "scatter",
        "trend" if ordered else "relationship",
        marks,
        [y],
        x=x,
        scale=_indexed_scale(xr, yr, picks),
        cells=tuple(
            CellRule(c, "skip")
            for c in pair
            if any(row[positions[c]].strip() in _INDEXED_BLANKS for row in s.rows)
        ),
    )


def _indexed_xs(s, xi, yi) -> list[float]:
    """这一对画得出的点的横坐标。"""
    return [
        x
        for row in s.rows
        if (parsed := adf.parse_cell(row[xi]))[0] == "numeric"
        and adf.parse_cell(row[yi])[0] == "numeric"
        for x in (parsed[1],)
    ]


def indexed_readable(s) -> tuple[tuple[str, str], ...]:
    """编号坐标里单独读得成的那些对：同一编号恰好一个 `x`、一个 `y`，说明一致，两列都是数值。顺序按纵轴列在表里的位置。"""
    if not _has_rows(s) or not indexed_named(s.columns):
        return ()
    found: dict[int, dict[str, list]] = {}
    for c in s.columns:
        if m := _INDEXED_AXIS.fullmatch(c):
            found.setdefault(int(m[2]), {"x": [], "y": []})[m[1].lower()].append((c, m[3]))
    positions = {c: i for i, c in enumerate(s.columns)}
    out = []
    for sides in found.values():
        if len(sides["x"]) != 1 or len(sides["y"]) != 1:
            continue
        (x, xname), (y, yname) = sides["x"][0], sides["y"][0]
        if _indexed_label(xname) != _indexed_label(yname) or not all(
            _indexed_column(s, positions[c]) for c in (x, y)
        ):
            continue
        if _indexed_trace(s, positions[x], positions[y]) is None:
            continue
        if len(_indexed_xs(s, positions[x], positions[y])) >= 2:
            out.append((x, y))
    return tuple(sorted(out, key=lambda p: positions[p[1]]))


def _axis_ok(recipe, s, col: str, values=None) -> bool:
    """并排摆开的列得是纯数值列；编号坐标里另认缺值占位（`_INDEXED_BLANKS`，画的时候同样跳过那一点）。
    手里有整列取值（`values`）就逐格判；只有摘要时按摘要里的文字样本判。"""
    summary = s.per_column[col]
    if summary.kind == "numeric":
        return True
    if not (recipe.stack_xs and indexed_named(s.columns)):
        return False
    if values is not None and values.rows and col in values.columns:
        return _indexed_column(values, values.columns.index(col))
    return summary.numeric > 0 and all(t in _INDEXED_BLANKS for t in summary.text)


def indexed_has_value(cell: str) -> bool:
    return _indexed_cell(cell) != "empty"


def indexed_unread(s) -> tuple[str, ...]:
    """认得出是编号坐标、却配不成能读的一对的纵轴列。"""
    if not _has_rows(s) or not indexed_named(s.columns):
        return ()
    read = {y for _, y in indexed_readable(s)}
    return tuple(
        c
        for c in s.columns
        if (m := _INDEXED_AXIS.fullmatch(c)) and m[1].lower() == "y" and c not in read
    )


def _indexed_views(profile, entry, s, confirmed, picks):
    """显式编号是坐标关系，不代表所有序列可以共用纵轴，也不意味着可以做拟合。
    读得成的对照常画，读不成的不画（`indexed_unread` 计入未画行数）；一对都读不成 = 备选为空，绝不交给通用读法去错配。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    nothing = Candidates(
        entry.path,
        entry.sheet,
        (),
        reasons=("all_candidates_rejected",),
        confirmed=confirmed,
    )
    positions = {c: i for i, c in enumerate(s.columns)}

    def passes(recipe):
        return bool(enforce_order(profile, [recipe], confirmed=confirmed, values=s).kept)

    single = {}
    units: list[list[tuple[str, str]]] = []  # 单位相同的对才能合在一张里
    for pair in indexed_readable(s):
        recipe = _indexed_pair_recipe(entry, s, positions, pair, picks)
        if not passes(recipe):
            continue
        single[pair] = recipe
        bucket = next((b for b in units if _one_unit_each(s, [*b, pair])), None)
        if bucket is None:
            units.append([pair])
        else:
            bucket.append(pair)
    if len(single) > max(MAX_FACETS, MAX_GROUP_LEVELS) * MAX_CANDIDATES:
        return nothing
    built = []  # (配方, 这张画了哪几对)
    for bucket in units:
        # 点太少的那几对单独出图，不连累别的对合画
        long = tuple(
            (x, y)
            for x, y in bucket
            if len(set(_indexed_xs(s, positions[x], positions[y]))) >= MIN_X_TREND
        )
        pages = _indexed_pages(long)
        if len(long) > 1 and not pages:
            return nothing  # 排不下：不给出只画了头几组的解读
        recipes = [_indexed_item(entry, s, positions, p, o, picks) for p, o in pages]
        together = bool(recipes) and all(r is not None and passes(r) for r in recipes)
        if together:
            built += [(r, part) for r, (part, _) in zip(recipes, pages)]
        built += [(single[p], (p,)) for p in bucket if not (together and p in long)]
    built = built[:MAX_CANDIDATES]
    if not built:
        return nothing
    drawn = [p for _, part in built for p in part]
    items = []
    for r, part in built:
        first, last = (y.partition("]")[0] + "]" for y in (part[0][1], part[-1][1]))
        quantity = None
        if len(built) > 1:
            quantity = f"{first} … {last}" if len(part) > 1 else part[0][1]
        items.append(Candidate(r.why, r, quantity=quantity))
    roles = {
        "x": None,
        "y": [y for _, y in drawn],
        "group": None,
        "facet": None,
        "pairs": [list(pair) for pair in drawn],
        "options": {"x": list(s.columns), "y": list(s.columns), "group": []},
    }
    if len(built) == 1 and len(drawn) == 1:
        roles.update(x=drawn[0][0])
    if not indexed_unread(s) and len(drawn) * 2 == len(s.columns):
        roles["wide"] = "xy_pairs"
    # 读得成、这几张却排不下的对，和编号之外的数值列：都能在纵轴里选到，依据行照实说
    left = [y for _, y in single if y not in roles["y"]] + [
        c for c in s.columns if not _INDEXED_AXIS.fullmatch(c) and s.per_column[c].kind == "numeric"
    ]
    if left and max(positions[y] for y in roles["y"]) < min(positions[c] for c in left):
        roles["columns_left"] = {"shown": len(drawn), "total": len(drawn) + len(left)}
    return Candidates(entry.path, entry.sheet, tuple(items), confirmed=confirmed, roles=roles)


def _channel_candidates(profile, entry, values, confirmed, pairs):
    """每对使用自己的横轴。独立时钟的通道分格展示原值，固定坐标的各组只给原始点。"""
    timed = bool(values.trace_pairs)
    xs, cols = zip(*pairs)
    if timed and len(cols) > MAX_FACETS:
        return None
    labels = xy_pair_labels(xs, cols, values)
    value, channel = stack_names(cols)
    x = stack_x_name(xs, values)
    code = "trend_facets" if timed else "scatter"
    rec = _recipe(
        entry,
        code,
        "trend" if timed else "relationship",
        [("points", "none", "main")],
        [value],
        x=x,
        facet=channel if timed else None,
        group=None if timed else channel,
        stack=cols,
        stack_xs=xs,
        stack_labels=labels,
    )
    # enforce_order 已按原值校验配方。提前再验一次会把同一张多通道表展开两遍。
    kept = enforce_order(profile, [rec], confirmed=confirmed, values=values).kept
    if not kept:
        return None
    return Candidates(
        entry.path,
        entry.sheet,
        tuple(Candidate(code, r) for r in kept),
        confirmed=confirmed,
        roles={
            "x": None,
            "y": list(cols),
            "group": None,
            "facet": None,
            "wide": "xy_pairs",
            "pairs": [list(p) for p in pairs],
            "options": {"x": list(values.columns), "y": list(values.columns), "group": []},
        },
    )


def _xy_pair_candidates(
    profile: adf.FolderProfile, entry: adf.TableEntry, pairs, confirmed, values, picks: dict
) -> Candidates | None:
    """按「每两列是一组 x / y」画：先转成长表（横轴、值、哪一对），用**同一个** `default_candidates` 出趋势 / 散点备选（按对分组），再把「从哪几列转来」写回
    每个配方、对着原表重新校验。没有一个画得了 = None（调用方照原样画）。"""
    xs, cols = tuple(x for x, _y in pairs), tuple(y for _x, y in pairs)
    labels = xy_pair_labels(xs, cols, values)
    long_values = stack_view(values, cols, None, labels, xs)
    vname, cname = stack_names(cols)
    xname = stack_x_name(xs, values)
    long_entry = replace(
        entry, summary=replace(long_values, rows=[], row_count=len(long_values.rows))
    )
    inner = default_candidates(
        replace(profile, tables=[long_entry]),
        table=entry.path,
        sheet=entry.sheet,
        confirmed=Confirmed(),
        values=long_values,
        picks={
            **{
                k: v
                for k, v in picks.items()
                if k not in ("x", "y", "group", "design", "unit", "wide", "said_paired")
            },
            "y": vname,
            "x": xname,
            "group": cname,
            "replicates": "off",
        },
    )
    if not isinstance(inner, Candidates) or not inner.items:
        return None
    kept = []
    for item in inner.items:
        if item.recipe.family not in ("trend", "relationship") or item.recipe.group != cname:
            continue
        rec = replace(item.recipe, stack=cols, stack_labels=labels, stack_xs=xs)
        if not validate_recipe(profile, rec, confirmed=Confirmed(), values=values):
            kept.append(replace(item, recipe=rec))
    if not kept:
        return None
    # 衍射峰的整体斜率没有说明峰位。在同一组完整、有序的角度上另给逐样品分格，保留叠图作为首选。
    if (
        kept[0].code == "line_points"
        and conventions.diffraction_scans(xs, cols)
        and all(
            _sorted_column(values, c) and len(set(_numbers(values, c))) == len(values.rows)
            for c in xs
        )
        and all(values.per_column[c].numeric == len(values.rows) for c in cols)
    ):
        separate = replace(kept[0].recipe, group=None, facet=cname, why="trend_facets")
        if separate.channel_panels and not validate_recipe(
            profile, separate, confirmed=Confirmed(), values=values
        ):
            kept = [kept[0], Candidate("trend_facets", separate)]
    return replace(
        inner,
        items=tuple(kept),
        confirmed=confirmed,
        roles={
            **{k: v for k, v in (inner.roles or {}).items() if k != "x_basis"},
            "x": None,
            "y": list(cols),
            "group": None,
            "facet": None,
            "wide": "xy_pairs",
            "pairs": [list(p) for p in pairs],
            # 可换成的列按原表给（长表里的合成列不能点名）：用户换任何一个角色 = 回到按列选
            "options": {"y": list(values.columns), "group": [], "x": list(values.columns)},
        },
    )


def stack_view(
    s: adf.DataSummary, cols, x: str | None = None, labels=(), xs=(), errs=(), factors=()
) -> adf.DataSummary:
    """把 `cols` 当分组之后的长表摘要：两列 `[值, 类别]`（`stack_names`），类别是一个分组列（取值个数 = 列数）、值列是数值列；`s` 带行数据就同时转出行
    （`adf.apply_stack`，脚本读表后调用的同一个函数；按列逐列、类别顺序 = `cols` 顺序）。校验 / 资格判定里所有「是不是类别列」「每组 n」的判据都读这张表。
    调用方先过 `stack_ok`。`labels` 给了 = 几列是重复测量（`FigureRecipe.stack_labels`）：类别是条件名（只有一个条件时没有这一列），`x` 原样带在最前面。"""
    vname, cname = stack_names(cols)
    n = sum(s.per_column[c].numeric for c in cols)
    cats = list(dict.fromkeys(labels or cols))
    split = not labels or len(cats) > 1
    if xs:  # 每两列是一组 x / y：横轴列是合成的（几个横轴列的数值合在一起）
        x = stack_x_name(xs, s)
        xcol = replace(
            s.per_column[xs[0]], name=x, numeric=sum(s.per_column[c].numeric for c in xs)
        )
    # 每行一组（ADR 0247 P2）：带过去的是文字的行名列——它在长表里是分组列（每个名字重复出现），不是横轴
    # （不带行数据的摘要——校验用的——没有行可数：行名各不相同由 `row_groups_columns` 保证，组数就是这一列的文字格数）
    names: list[str] = []
    row_groups = x is not None and not xs and s.per_column[x].kind == "text"
    if row_groups:
        names = (
            list(dict.fromkeys(t.strip() for t in _Values(s).cells(x) if t.strip()))
            if s.rows
            else list(s.per_column[x].text)
        )
        n_names = len(names) if s.rows else s.groups.get(x, s.per_column[x].text_count)
        xcol = adf.ColumnSummary(x, text_count=n, text=names[: adf.TEXT_SAMPLES])
    levels = list(dict.fromkeys(factors))
    by = x if factors else None  # 组别取自表里的这一列
    if by is not None:
        cats = (
            list(dict.fromkeys(t.strip() for t in _Values(s).cells(by) if t.strip()))
            if s.rows
            else list(s.per_column[by].text)
        )
        split = True
    if factors:
        x, xs, row_groups = STACK_FACTOR, (), True
        xcol = adf.ColumnSummary(x, text_count=n, text=levels[: adf.TEXT_SAMPLES])
        n_names = len(levels)
    per = {
        **({x: (xcol if xs or row_groups else s.per_column[x])} if x is not None else {}),
        vname: adf.ColumnSummary(vname, numeric=n),
        **({STACK_ERR: adf.ColumnSummary(STACK_ERR, numeric=n)} if errs else {}),
        **(
            {cname: adf.ColumnSummary(cname, text_count=n, text=cats[: adf.TEXT_SAMPLES])}
            if split
            else {}
        ),
    }
    rows: list[list[str]] = []
    if s.rows:
        _header, rows = adf.apply_stack(
            s.columns,
            s.rows,
            list(cols),
            vname,
            cname,
            *(
                [list(xs), list(labels), x]
                if xs
                else ([by if factors else x, list(labels)] if labels else [])
            ),
            **({"errs": list(errs)} if errs else {}),
            keep_gaps=s.sections not in adf.GROUP_SECTIONS,
            **({"factors": list(factors), "x_name": STACK_FACTOR} if factors else {}),
        )
    return replace(
        s,
        columns=list(per),
        rows=rows,
        per_column=per,
        layout="long",
        trace_pairs=(),
        groups={
            **({x: n_names} if row_groups else {}),
            **(
                {cname: s.groups.get(by, s.numcat.get(by, len(cats))) if by else len(cats)}
                if split
                else {}
            ),
        },
        numcat={},
        design={},
        grid=[],
        row_index=[],
        constant=[],
        id_like=[],
        id_axis=[],
        repeats=None,
        row_count=None if s.rows else n,
        row_numbers=[],
        row_sources=[],
        units_row=s.units_row,
        # 每两列是一组 x / y：合成的横轴列带上那几个横轴列在单位行里共同的单位（轴标题不丢单位，Codex #2843）
        **(
            {"col_units": {**s.col_units, x: unit}}
            if xs and (unit := adf.shared_row_unit(xs, s))
            else {}
        ),
    )


def _stack_problems(
    recipe: FigureRecipe, s: adf.DataSummary, values: adf.DataSummary | None = None
) -> list[Problem]:
    """`recipe.stack` 的结构校验（`s` 是原表摘要）：族、与别的事实互斥、每一列客观合格、`y` / 类别角色与转换后的长表对得上。有问题就不再往下判（长表不存在）。"""
    P: list[Problem] = []
    if (
        recipe.family not in ("comparison", "distribution")
        and recipe.stack_x is None
        and not recipe.stack_xs
    ):
        P.append(Problem("roles_invalid", "stack", "family"))
    if recipe.stack_xs:  # 每两列是一组 x / y：横轴列与被转的列一一对应、都在原表里、都是纯数值列、不与被转的列重叠；只给趋势 / 散点
        declared = indexed_axes(s.columns)
        if (
            recipe.stack_x is not None
            or len(recipe.stack_xs) != len(recipe.stack)
            or (declared and not set(zip(recipe.stack_xs, recipe.stack)) <= set(declared))
            or recipe.stack_labels != xy_pair_labels(recipe.stack_xs, recipe.stack, s)
            or recipe.family not in ("trend", "relationship")
            or recipe.x != stack_x_name(recipe.stack_xs, s)
            or set(recipe.stack_xs) & set(recipe.stack)
        ):
            P.append(Problem("roles_invalid", "stack_xs"))
        elif any(
            c not in s.per_column or not _axis_ok(recipe, s, c, values) for c in recipe.stack_xs
        ):
            P.append(Problem("column_type_mismatch", "stack_xs", "num"))
    if recipe.stack_labels and (
        len(recipe.stack_labels) != len(recipe.stack)
        or not all(isinstance(v, str) and v for v in recipe.stack_labels)
    ):
        P.append(Problem("roles_invalid", "stack_labels"))
    if (
        recipe.stack_x is not None
    ):  # 横轴列得真在原表里、不是被转的列，而且真当横轴（比较 / 分布类不用它）
        if not recipe.stack_labels or recipe.stack_x in recipe.stack:
            P.append(Problem("roles_invalid", "stack_x"))
        elif recipe.stack_x not in s.per_column:
            P.append(Problem("column_not_found", "stack_x"))
        elif recipe.family in ("trend", "relationship") and recipe.x != recipe.stack_x:
            P.append(Problem("roles_invalid", "x", "stack"))
        elif (
            s.per_column[recipe.stack_x].kind == "text"
            and not recipe.stack_factors
            and recipe.stack_x not in (recipe.x, recipe.group, recipe.facet)
        ):  # 每行一组（ADR 0247 P2）：行名列是分组，得真的参与作图
            P.append(Problem("roles_invalid", "stack_x", "group"))
    if recipe.stack_factors and (
        recipe.family != "comparison"
        or recipe.stack_xs
        or recipe.stack_err
        or recipe.x != STACK_FACTOR
        or recipe.group != STACK_CAT
        or (
            conventions.two_factors(recipe.stack)
            != tuple(zip(recipe.stack_factors, recipe.stack_labels))
            if recipe.stack_x is None
            else (
                recipe.stack_x not in s.groups
                and not (recipe.stack_x in s.numcat and conventions.group_heading(recipe.stack_x))
            )
            or (conventions.condition_levels(recipe.stack) or (None,))[0] != recipe.stack_factors
        )
    ):  # 列名「条件 | 组别」，或两个条件 + 表里的分组列：逐列与名字拆出来的对得上
        P.append(Problem("roles_invalid", "stack_factors"))
    if recipe.stack_err and (
        len(recipe.stack_err) != len(recipe.stack)
        or recipe.stack_labels != recipe.stack
        or recipe.stack_x is None
        or recipe.stack_xs
        or recipe.family != "comparison"
        or recipe.err != STACK_ERR
        or len(set(recipe.stack_err)) != len(recipe.stack_err)
        or set(recipe.stack_err) & {*recipe.stack, recipe.stack_x}
        or any(c not in s.per_column or s.per_column[c].kind != "numeric" for c in recipe.stack_err)
    ):  # 每个系列自己的误差列：一一对应、都在原表里、都是数值列
        P.append(Problem("roles_invalid", "stack_err"))
    if s.large is not None:  # 大表没有行数据：转换没有流式实现
        P.append(Problem("mark_not_allowed", "stack", "large"))
        return P
    if recipe.cells or recipe.numcat or recipe.unit is not None or recipe.paired:
        P.append(Problem("roles_invalid", "stack", "exclusive"))
    # 每行一组（ADR 0247 P2）：一列是各组的「第几次重复」，只要有数；每组至少两个数由 `row_groups_columns` 管
    row_groups = (
        recipe.stack_x is not None
        and recipe.stack_x in s.per_column
        and s.per_column[recipe.stack_x].kind == "text"
    )
    for i, c in enumerate(recipe.stack):
        if c not in s.per_column:
            P.append(Problem("column_not_found", f"stack[{i}]"))
        elif (
            c in recipe.stack[:i]
            or c in s.id_like
            or not _axis_ok(recipe, s, c, values)
            or s.per_column[c].numeric < (1 if row_groups else STACK_MIN_N)
        ):
            P.append(Problem("column_type_mismatch", f"stack[{i}]", "num"))
    if len(recipe.stack) < 2:
        P.append(Problem("roles_invalid", "stack", "2+"))
    if P:
        return P
    if len({u for u in (_unit_of(c, s) for c in recipe.stack) if u}) > 1:
        return [Problem("dual_axis_unsupported", "stack")]
    vname, cname = stack_names(recipe.stack)
    if recipe.y != (vname,):
        P.append(Problem("roles_invalid", "y", "stack"))
    if (not recipe.stack_labels or len(set(recipe.stack_labels)) > 1) and cname not in (
        recipe.x,
        recipe.group,
        recipe.facet,
    ):  # 类别列得真的参与作图，否则几列被悄悄并成一堆
        P.append(Problem("roles_invalid", "stack", "category"))
    return P


def _err_problems(recipe: FigureRecipe, spec: FamilySpec, s: adf.DataSummary) -> list[Problem]:
    """`recipe.err` / `recipe.err_kind` 的结构校验：只有比较 / 趋势类；单个 `y` 配一个误差列，多个 `y`（只有趋势类）各配各的、与 `y` 等长且互不相同；每个 `err` 是另一列
    （不是 x / y / 分组 / 分面 / 个体）、是纯数值列；不与个体编号 / 配对 / 把列当分组并用；`err_kind` 在闭集里且与 `err` 同有同无、等长（G-065：误差线必须写明是哪一种）；
    图元只许 `ERR_MARKS` 里的、不带汇总（带汇总 = 对已汇总的值再汇总一次，G-053）。"""
    P: list[Problem] = []
    cols, kinds = recipe.err_cols, recipe.err_kinds
    if not cols:
        return [Problem("roles_invalid", "err_kind", "no_err")]
    if (
        not kinds
        or len(kinds) != len(cols)
        or isinstance(recipe.err, str) != isinstance(recipe.err_kind, str)
    ):
        P.append(Problem("summary_missing", "err_kind"))
    if spec.key not in ERR_MARKS:
        P.append(Problem("roles_invalid", "err", "family"))
    if len(cols) != len(recipe.y) or len(set(cols)) != len(cols):
        P.append(Problem("roles_invalid", "err", "y"))
    elif len(recipe.y) > 1 and spec.key != "trend":
        P.append(Problem("roles_invalid", "err", "multi_y"))
    for c in cols:
        if c in (recipe.x, recipe.group, recipe.facet, recipe.unit, *recipe.y):
            P.append(Problem("roles_invalid", "err", "role"))
        if c not in s.per_column:
            P.append(Problem("column_not_found", "err"))
        elif s.per_column[c].kind != "numeric":
            P.append(Problem("column_type_mismatch", "err", "num"))
    if recipe.unit is not None or recipe.paired or (recipe.stack and not recipe.stack_err):
        P.append(Problem("roles_invalid", "err", "exclusive"))
    allowed = ERR_MARKS.get(spec.key, frozenset())
    for i, layer in enumerate(recipe.layers):
        if layer.mark not in allowed or layer.summary != SUMMARY_NONE:
            P.append(Problem("mark_not_allowed", f"layers[{i}].mark", f"err:{layer.mark}"))
    return P


# --------------------------------------------------------------------------- 取值（需要带行数据的 DataSummary）
class _Values:
    def __init__(self, s: adf.DataSummary, rows: list | None = None):
        self.s = s
        #: 参与判定的行：缺省是整张表；`drawn_rows` 给出的是「这份配方真会画的行」
        self.rows = s.rows if rows is None else rows
        self.idx = {c: i for i, c in enumerate(s.columns)}
        self._cache: dict[str, list] = {}

    def cells(self, col: str) -> list[str]:
        return [r[self.idx[col]].strip() for r in self.rows]

    def nums(self, col: str) -> list[float | None]:
        """数值（日期折成天数）；缺失与非数 = None。"""
        if col not in self._cache:
            out: list[float | None] = []
            for cell in self.cells(col):
                cls, v = adf.parse_cell(cell)
                if cls == "numeric":
                    out.append(v)
                else:
                    d = adf.parse_when(cell) if cls == "text" else None
                    out.append(adf.date_number(d) if d is not None else None)
            self._cache[col] = out
        return self._cache[col]

    def keys(self, cols: list[str | None]) -> list[tuple]:
        cs = [self.cells(c) for c in cols if c]
        return list(zip(*cs)) if cs else [()] * len(self.rows)


#: `same_quantity` 的门槛：成对的点数、相关系数、较窄那一列落在另一列范围里的比例、两列跨度之比
IDENTITY_MIN_N = 6
IDENTITY_MIN_R = 0.8
IDENTITY_MIN_OVERLAP = 0.7
IDENTITY_MAX_SPAN_RATIO = 2.0
_NAME_WORDS = re.compile(r"[^\W\d_]{3,}")


def same_quantity(s: adf.DataSummary, x: str, y: str) -> bool:
    """横纵两列是不是**同一个量的两次测量**（实测 / 预测、方法 A / 方法 B、前 / 后）：是就画等比例散点 + y = x，不连线（G-018 / G-026）。
    全部满足才算，拿不准 = False（照旧；一对位置坐标也不算，见 `axis_pair`）：① 带行数据的小表，两列都是数值；② 单位相同——都没写单位时列名里得有同一个词（`SBP_before` / `SBP_after`）；
    ③ 横轴不是按行递增 / 递减的（那更像时间、剂量这类有序的横轴）；④ 较窄那一列的范围至少 70% 落在另一列里、两列跨度相差不超过一倍；⑤ 相关系数 ≥ 0.8。"""
    if s.large is not None or not s.rows or x == y:
        return False
    if axis_pair(x, y):
        return False  # 一对位置坐标（`x_nm` / `y_nm`、经纬度）：同单位、可能强相关，但不是同一个量测了两次
    if any(s.per_column[c].kind != "numeric" for c in (x, y)):
        return False
    ux, uy = _unit_of(x, s), _unit_of(y, s)
    if ux != uy:
        return False
    if ux is None and not (
        {w.lower() for w in _NAME_WORDS.findall(x)} & {w.lower() for w in _NAME_WORDS.findall(y)}
    ):
        return False
    v = _Values(s)
    pairs = [(a, b) for a, b in zip(v.nums(x), v.nums(y)) if a is not None and b is not None]
    if len(pairs) < IDENTITY_MIN_N:
        return False
    xs, ys = [a for a, _ in pairs], [b for _, b in pairs]
    steps = [b - a for a, b in zip(xs, xs[1:])]
    if all(d >= 0 for d in steps) or all(d <= 0 for d in steps):
        return False
    wx, wy = max(xs) - min(xs), max(ys) - min(ys)
    if min(wx, wy) <= 0 or max(wx, wy) / min(wx, wy) > IDENTITY_MAX_SPAN_RATIO:
        return False
    shared = min(max(xs), max(ys)) - max(min(xs), min(ys))
    if shared / min(wx, wy) < IDENTITY_MIN_OVERLAP:
        return False
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxy = sum((a - mx) * (b - my) for a, b in pairs)
    sxx, syy = sum((a - mx) ** 2 for a in xs), sum((b - my) ** 2 for b in ys)
    scale = math.sqrt(sxx) * math.sqrt(
        syy
    )  # 分开开方再乘：量级很小（1e-100）时 `sxx * syy` 会下溢成 0
    return scale > 0 and sxy / scale >= IDENTITY_MIN_R


def drawn_rows(r: FigureRecipe, s: adf.DataSummary) -> list:
    """这份配方真会画的行：类别（比较类的横轴）/ 分组 / 分面 / 个体（趋势）那一格是空的行，脚本不画（归不到任何一组里，
    `ai_data_propose.unplotted_rows` 会如实计数）。取值规则只看这些行——否则一格空的分组会被当成「只有一个点的一组」，
    把整张趋势图 / 箱线图判成画不了。没有这样的行时原样返回 `s.rows`。"""
    idx = {c: i for i, c in enumerate(s.columns)}
    cols = [r.x if r.family == "comparison" else None, r.group, r.facet]
    if r.family == "trend":
        cols.append(r.unit)
    at = [idx[c] for c in cols if c and c in idx]
    if not at:
        return s.rows
    kept = [row for row in s.rows if all(row[i].strip() for i in at)]
    return s.rows if len(kept) == len(s.rows) else kept


def _cat(s: adf.DataSummary, col: str | None) -> str | None:
    """作为类别维度参与分格的列：`cat` 列才算（数值横轴不分格）。"""
    return col if col is not None and col in s.groups else None


def _count_by(v: _Values, keys: list[tuple], col: str, unit: str | None = None) -> dict[tuple, int]:
    """每个格子里有几个数；给了个体编号列 = 有几个个体（均值、误差、箱线都按个体算，测量次数不算样本量）。"""
    if unit is not None:
        seen: dict[tuple, set[str]] = {}
        for k, u, y in zip(keys, v.cells(unit), v.nums(col)):
            if y is not None and u:
                seen.setdefault(k, set()).add(u)
        return {k: len(us) for k, us in seen.items()}
    out: dict[tuple, int] = {}
    for k, y in zip(keys, v.nums(col)):
        if y is not None:
            out[k] = out.get(k, 0) + 1
    return out


def _measured_again(s: adf.DataSummary | None, unit: str, x: str | None, ys, by=()) -> bool:
    """有没有个体在同一个位置（横轴 × 分组 × 分面）上测了不止一次。"""
    if s is None or not s.rows:
        return False
    v = _Values(s)
    at = v.nums(x) if x is not None and s.per_column[x].kind != "text" else None
    at = at if at is not None else v.keys([x])
    keys = list(zip(v.cells(unit), at, v.keys(list(by))))
    return any(k[0] and n > 1 for y in ys for k, n in _count_by(v, keys, y).items())


def is_field_recipe(r: FigureRecipe) -> bool:
    """平面分布图（`field_map`，relationship 族的一种画法）：两个坐标 + 用颜色表示的数值列（`color`）。判据只有这一处。"""
    return any(ly.mark == "field_map" for ly in r.layers)


#: 平面分布图容忍的颜色冲突比例上限（只在判定时将位置与着色值都相同的记录算一次）
FIELD_REPEAT_MAX = 0.02
#: 平面分布图至少这么多个有数据的位置（再少用散点或直接看表）
FIELD_MIN_POSITIONS = 12


def field_planar(xs, ys, cs) -> bool:
    """能铺成一张平面分布图吗：取横纵坐标与数值都有限的行，两个坐标各自至少 2 个不同取值、至少 `FIELD_MIN_POSITIONS` 个位置、
    同一位置不同着色值的冲突比例不超过 `FIELD_REPEAT_MAX`。完全相同的 (x, y, c) 既不遮住不同的颜色，也不能稀释冲突。
    只有推荐与验证判形状时看不同三元组，出图和指纹仍逐行取原始数据。缺失 = None。"""
    triples = {
        (x, y, c)
        for x, y, c in zip(xs, ys, cs)
        if x is not None and y is not None and c is not None
    }
    distinct = {(x, y) for x, y, _ in triples}
    if len(distinct) < FIELD_MIN_POSITIONS:
        return False
    if len({p[0] for p in distinct}) < 2 or len({p[1] for p in distinct}) < 2:
        return False
    return (len(triples) - len(distinct)) <= FIELD_REPEAT_MAX * len(triples)


#: 空间坐标 / 位置对的命名（小写、按 `[\s_(\[（/]+` 切成词之后）：每对的两个词各自出现在两列的名字里，其余的词（量名前缀、单位）两列相同
_AXIS_PAIRS = (("x", "y"), ("lon", "lat"), ("longitude", "latitude"), ("easting", "northing"))
_AXIS_SPLIT = re.compile(r"[\s_\-(\[（/]+")
#: 列名里认得出的长度单位（`ai_data_figure.UNITS` 的键）：两个坐标同用一个长度单位也算空间坐标
LENGTH_UNITS = frozenset({"m", "cm", "mm", "um", "nm", "km", "A"})


def axis_pair(a: str, b: str) -> bool:
    """两列的名字是一对位置坐标吗：切成词后，一列含 `x` / `lon` 之类、另一列含对应的 `y` / `lat`，**其余的词两列完全相同**
    （`x_A` / `y_A`、`Position X (nm)` / `Position Y (nm)`、`x` / `y`；`x_voltage` 对 `y_current` 不算）。只看名字、顺序无关。"""
    wa = [w for w in _AXIS_SPLIT.split(a.casefold()) if w]
    wb = [w for w in _AXIS_SPLIT.split(b.casefold()) if w]
    for p, q in _AXIS_PAIRS:
        for left, right in ((wa, wb), (wb, wa)):
            if p in left and q in right:
                rest_l = [w for w in left if w != p]
                rest_r = [w for w in right if w != q]
                if rest_l == rest_r and q not in left and p not in right:
                    return True
    return False


#: 平面分布图里「后缀 `_A` 的量按 Å（埃，长度）显示」的主名闭集（小写比较；`h` 是高度、不是小时）。电流（`I`、`current`）和不认识的主名不在里面、保持原样（不猜）
ANGSTROM_VALUE_NAMES = frozenset(
    {"h", "z", "height", "h_rel", "h_mean", "h_rel_mean", "z_rel", "z_mean", "z_rel_mean"}
    | {"thickness", "depth", "roughness", "rms", "displacement"}
)
_ANGSTROM_STEM = re.compile(r"(?P<stem>.+)_A")


def _angstrom_stem(column: str) -> str | None:
    m = _ANGSTROM_STEM.fullmatch(column)
    return m.group("stem") if m else None


def field_labels(x: str, y: str, color: str, summary=None) -> tuple[str, str, str]:
    """平面分布图的三个标题（横轴、纵轴、色条）。**坐标一定是长度**：后缀 `_A` 的坐标列写成「名 (Å)」（既有的单位规则会把 `_A` 读成安培）；
    颜色列只有在**两个坐标都是 `_A`（Å）**、自己也是 `_A`、主名在 `ANGSTROM_VALUE_NAMES`（高度 / 厚度 / 粗糙度一类）时才同样拆成「名 (Å)」，
    主名像电流或不认识的保持既有写法。只影响平面分布图（与它的颜色量直方图，见 `field_value_label`），别的图族的单位规则不动。"""

    def plain(c: str) -> str:
        return adf.axis_label(c, summary)

    def coord(c: str) -> str:
        stem = _angstrom_stem(c)
        return f"{stem} (Å)" if stem else plain(c)

    both = _angstrom_stem(x) is not None and _angstrom_stem(y) is not None
    stem = _angstrom_stem(color)
    value = (
        f"{stem} (Å)"
        if both and stem is not None and stem.casefold() in ANGSTROM_VALUE_NAMES
        else plain(color)
    )
    return coord(x), coord(y), value


def field_value_label(column: str, summary) -> str:
    """颜色量的直方图的横轴标题：表里有一对 `_A` 位置坐标、且这一列是 `ANGSTROM_VALUE_NAMES` 里的 `_A` 量时按 Å 写（与平面分布图的色条一致），否则就是既有的轴标题。"""
    names = list(summary.per_column) if summary is not None else []
    pair = next(
        (
            (a, b)
            for a, b in _coordinate_pairs(names)
            if _angstrom_stem(a) is not None and _angstrom_stem(b) is not None
        ),
        None,
    )
    if pair is None:
        return adf.axis_label(column, summary)
    return field_labels(pair[0], pair[1], column, summary)[2]


def field_equal_axes(x: str, y: str) -> bool:
    """两个坐标轴该不该等比例：成对的位置命名（`axis_pair`），或同用一个长度单位。二维参数扫描（温度 × 压力）不等比例。"""
    ux, uy = _unit_of(x), _unit_of(y)
    return axis_pair(x, y) or (ux is not None and ux == uy and ux in LENGTH_UNITS)


def _field_role_problems(recipe: FigureRecipe, need, P: list[Problem]) -> bool:
    """平面分布图的列角色：`color` 必须是数值列、与两个坐标互不相同；只有 `field_map` 一层；不分组 / 分面、不带个体 / 误差 / 把列当分组 / 只画几个水平、直角线性坐标。
    返回列角色是否都对得上（后面的取值规则只在对得上时判）。"""
    ok = True
    if not is_field_recipe(recipe) or recipe.color is None or recipe.family != "relationship":
        P.append(Problem("roles_invalid", "color"))
        return False
    if len(recipe.layers) != 1 or recipe.layers[0].role != "main":
        P.append(Problem("mark_not_allowed", "layers", "field_map_alone"))
        ok = False
    if recipe.color in (recipe.x, *recipe.y):
        P.append(Problem("roles_invalid", "color", "same_as_axis"))
        ok = False
    ok &= need(recipe.color, "color", ("num",))
    for name, val in (
        ("group", recipe.group),
        ("facet", recipe.facet),
        ("unit", recipe.unit),
        ("err", recipe.err),
        ("stack", recipe.stack),
        ("keep_column", recipe.keep_column),
        ("numcat", recipe.numcat),
    ):
        if val:
            P.append(Problem("roles_invalid", name, "field_map"))
            ok = False
    if recipe.scale != "linear":
        P.append(Problem("mark_not_allowed", "scale", "field_map"))
    return ok


#: `sweep_x`：每一段单向扫描至少几步、一条曲线最多几段（来回一次 = 2 段，10 圈 = 20 段上下）
SWEEP_MIN_STEPS = 5
SWEEP_MAX_RUNS = 60


#: 仪器连续记录的一条曲线：至少这么多行、这么多个不同的横坐标
LOGGED_MIN_ROWS = 200
LOGGED_MIN_X = 50
#: 相邻两行纵轴之差的中位数，不超过纵轴标准差的这个比例（一条连续的曲线；各测各的几次重复，差得远不止这么点）
LOGGED_MAX_STEP = 0.05


def logged_x(keys, xs, ys) -> bool:
    """仪器连续记录的曲线，横坐标因为取整连着重复了几行：同一个横坐标的几行不是重复测量，按行连线，不算均值。
    每一组都得够长、横坐标几乎只连着重复（个别点往回跳一格可以），而且各处重复的次数不一样多（重复测量是各处一样多，或只差一两次）；
    纵轴还得逐行连续（`LOGGED_MAX_STEP`）——每个站点测了几株、横轴是站点均值的表，横坐标也这样连着重复，那是真的重复测量。"""
    series: dict = {}
    for k, a, y in zip(keys, xs, ys):
        if a is not None and y is not None:
            series.setdefault(k, []).append((a, y))
    uneven = False
    for pairs in series.values():
        one, heights = [a for a, _y in pairs], [y for _a, y in pairs]
        runs = [1]
        for a, b in zip(one, one[1:]):
            if a == b:
                runs[-1] += 1
            else:
                runs.append(1)
        distinct = len(set(one))
        if len(one) < LOGGED_MIN_ROWS or distinct < LOGGED_MIN_X or len(runs) > 1.1 * distinct:
            return False
        steps = sorted(abs(b - a) for a, b in zip(heights, heights[1:]))
        if steps[len(steps) // 2] > LOGGED_MAX_STEP * statistics.pstdev(heights):
            return False
        uneven |= max(runs) > 2 and max(runs) >= 3 * min(runs)
    return bool(series) and uneven


def sweep_x(keys, xs) -> bool:
    """横轴是不是**来回扫描**的（循环伏安、磁滞、加载卸载）：按行的先后看，每一条曲线（`keys` 相同的行）的横轴先往一个方向走、再折回来，
    每一段至少 `SWEEP_MIN_STEPS` 步。这种表同一个横轴值有去程与回程两个数，按横轴排序连线会在两程之间来回跳，取平均则两程相互抵消。
    几条曲线首尾相接的长表（`0..24, 0..24`）折回只有一步，不算。"""
    curves: dict = {}
    for k, x in zip(keys, xs):
        if x is not None:
            curves.setdefault(k, []).append(x)
    for seq in curves.values():
        runs: list[list] = []
        for a, b in zip(seq, seq[1:]):
            if a == b:
                continue
            up = b > a
            if runs and runs[-1][0] == up:
                runs[-1][1] += 1
            else:
                runs.append([up, 1])
        if not 2 <= len(runs) <= SWEEP_MAX_RUNS or any(n < SWEEP_MIN_STEPS for _, n in runs):
            return False
    return bool(curves)


def _value_problems(
    r: FigureRecipe, spec: FamilySpec, s: adf.DataSummary, v: _Values, confirmed_unit: bool
) -> list[Problem]:
    P: list[Problem] = []
    marks = {layer.mark for layer in r.layers}
    y0 = r.y[0]
    xcat = _cat(s, r.x)
    cell_keys = v.keys([xcat, r.group, r.facet])
    finite_y = [y for c in r.y for y in v.nums(c) if y is not None]

    if marks & BOX_MARKS:
        n = _count_by(v, cell_keys, y0, r.unit)
        if n and min(n.values()) < MIN_N_BOX:
            P.append(Problem("box_violin_n_small", "layers", f"min_n={min(n.values())}"))
    if marks & HIST_MARKS:
        n = _count_by(v, v.keys([r.group, r.facet]), y0)
        if n and min(n.values()) < MIN_N_HIST:
            P.append(Problem("hist_density_n_small", "layers", f"min_n={min(n.values())}"))
    if any(layer.mark in BAND_MARKS and layer.summary != SUMMARY_NONE for layer in r.layers):
        # 每个横轴位置（类别 / 数值横轴取值 × 分组 × 分面）里纵轴有值的个数；没有横轴时整张图算一个位置。
        # 多条纵轴时**逐条**判：渲染器对每条纵轴各算一条带，任何一条几乎全是单值就会画出零宽带 / 假误差，
        # 只看第一条会让后面单值为主的那条混过去；报最差那条的占比
        worst: float | None = None
        for yc in r.y:
            if xcat is not None or r.x is None:
                per_pos = _count_by(v, cell_keys, yc, r.unit)
            else:
                at = list(zip(v.keys([r.group, r.facet]), v.nums(r.x)))
                per_pos = {
                    k: n for k, n in _count_by(v, at, yc, r.unit).items() if k[1] is not None
                }
            if per_pos:
                share = sum(1 for c in per_pos.values() if c >= MIN_N_BAND) / len(per_pos)
                worst = share if worst is None else min(worst, share)
        if worst is not None and worst < MIN_BAND_REPLICATED_SHARE:
            P.append(Problem("band_n_small", "layers", f"replicated={worst:.2f}"))
    if "identity_line" in marks and r.scale != "linear":  # 两轴同范围、同比例：只有线性刻度的写法
        P.append(Problem("roles_invalid", "scale", "identity_line"))
    if "fit_line" in marks and r.x is not None:
        xs = v.nums(r.x)
        gk = v.keys([r.group, r.facet])
        n: dict[tuple, int] = {}
        first = {}
        varied = set()
        for k, xv, yv in zip(gk, xs, v.nums(y0)):
            if xv is not None and yv is not None:
                n[k] = n.get(k, 0) + 1
                if first.setdefault(k, xv) != xv:
                    varied.add(k)
        if len(n) > 1 and len(varied) != len(n):
            P.append(Problem("x_single_valued", "x", r.x))
        if n and min(n.values()) < MIN_N_FIT:
            P.append(Problem("fit_line_n_small", "layers", f"min_n={min(n.values())}"))
    # 关系图的横轴「至少 2 个不同取值」按**真画出来的点**再判一次：整列有好几个取值、但别的取值对应的纵轴全缺失时，
    # 横纵配对之后点仍然全落在一条竖线上（整列判据 `single_valued` 看不出来）。一份配方有多条纵轴时把各条的点并起来算——
    # 只要图上的点不止一个横坐标就不是竖线。整列就是常数的情形已由 `validate_recipe` 报过，这里不重复报
    if spec.key == "relationship" and r.x is not None and not single_valued(s, r.x):
        xs = v.nums(r.x)
        drawn_x = {
            xv for c in r.y for xv, yv in zip(xs, v.nums(c)) if xv is not None and yv is not None
        }
        if len(drawn_x) == 1:
            P.append(Problem("x_single_valued", "x", r.x))
    if is_field_recipe(r) and r.x is not None and r.color is not None:
        if not field_planar(v.nums(r.x), v.nums(r.y[0]), v.nums(r.color)):
            P.append(Problem("field_not_planar", "x", r.x))
    if marks & BAR_MARKS:
        if r.scale in ("log_y", "log_xy") or any(y < 0 for y in finite_y):
            P.append(Problem("bar_baseline_invalid", "layers"))
    if any(layer.mark in BAR_MARKS and layer.summary == SUMMARY_NONE for layer in r.layers):
        seen: set[tuple] = set()
        dup = False
        for k, yv in zip(v.keys([r.x, r.group, r.facet]), v.nums(y0)):
            if yv is None:
                continue
            if k in seen:
                dup = True
                break
            seen.add(k)
        if dup:
            P.append(Problem("bar_needs_summary", "layers"))
    if r.x is not None and any(
        layer.mark in POINTWISE_LINES and layer.summary == SUMMARY_NONE for layer in r.layers
    ):
        # 生存率表同一时刻可以连着几行（每个事件一行），按行序就是阶梯
        if r.order != "by_row" and r.convention != "survival" and not (r.unit and confirmed_unit):
            xs = v.nums(r.x)
            gk = v.keys([r.group, r.facet])
            for c in r.y:
                seen2: set[tuple] = set()
                dup2 = False
                for k, xv, yv in zip(gk, xs, v.nums(c)):
                    if xv is None or yv is None:
                        continue
                    if (k, xv) in seen2:
                        dup2 = True
                        break
                    seen2.add((k, xv))
                if dup2:
                    P.append(Problem("line_duplicate_x_unconfirmed", "layers", c))
                    break
    if r.order == "by_row" and not (
        spec.key == "trend"
        and r.x is not None
        and marks <= {"points", "line"}
        and all(layer.summary == SUMMARY_NONE for layer in r.layers)
        and r.unit is None
        and not r.panels
        and r.err is None
        and (
            conventions.nyquist(r.x, r.y)
            or (r.group is r.facet is None and _numbered_curve(v, r.x, r.y))
            or sweep_x(v.keys([r.group, r.facet]), v.nums(r.x))
            or all(logged_x(v.keys([r.group, r.facet]), v.nums(r.x), v.nums(y)) for y in r.y)
        )
    ):
        P.append(Problem("roles_invalid", "order", "by_row"))
    if r.scale in ("log_y", "log_xy") and any(y <= 0 for y in finite_y):
        P.append(Problem("log_nonpositive", "scale", "y"))
    if (
        r.scale in ("log_x", "log_xy")
        and r.x is not None
        and any(x <= 0 for x in v.nums(r.x) if x is not None)
    ):
        P.append(Problem("log_nonpositive", "scale", "x"))
    if spec.key == "trend" and r.x is not None:
        gk = v.keys([r.group, r.facet])
        xs_by: dict[tuple, set[float]] = {}
        for k, xv, yv in zip(gk, v.nums(r.x), v.nums(y0)):
            if xv is not None and yv is not None:
                xs_by.setdefault(k, set()).add(xv)
        if trend_too_few_x(len(x) for x in xs_by.values()):
            P.append(Problem("trend_too_few_x", "x"))
    if spec.key == "paired" and r.x is not None and r.unit is not None:
        # 配对键含分面：每个分面格内逐个体判（同一个体在别的分面里的测量不算它的重复）
        per_unit: dict[tuple, dict[str, int]] = {}
        levels: set[str] = set()
        facet_cells = v.keys([r.facet])
        for f, u, lv, yv in zip(facet_cells, v.cells(r.unit), v.cells(r.x), v.nums(y0)):
            if yv is None:
                continue
            levels.add(lv)
            d = per_unit.setdefault((f, u), {})
            d[lv] = d.get(lv, 0) + 1
        # 每个对象在每个条件下至多一个值；只缺一个条件的对象不连线（它那一个点照画），两个条件都有的对象至少 `MIN_PAIRS` 个
        complete = sum(1 for d in per_unit.values() if set(d) == levels)
        ok = (
            len(levels) == 2
            and all(n == 1 for d in per_unit.values() for n in d.values())
            and complete >= MIN_PAIRS
        )
        if not ok or not per_unit:
            P.append(Problem("paired_incomplete", "unit"))
    if spec.key == "composition" and r.one_whole:
        # 一个整体的几个部分：每行都有非负计数，合计 > 0（`share_default` 同一口径）
        counts = v.nums(y0)
        if any(a is None or a < 0 for a in counts):
            P.append(Problem("composition_negative", "y"))
        elif sum(counts) <= 0:
            P.append(Problem("composition_total_not_positive", "y"))
    elif spec.key == "composition" and r.whole is not None:
        # 占比图「部分 / 整体」：每行部分、整体都是非负数，部分 ≤ 整体，整体 > 0（`share_default` 同一口径）
        parts, wholes = v.nums(y0), v.nums(r.whole)
        if any(a is None or w is None or a < 0 or w <= 0 or a > w for a, w in zip(parts, wholes)):
            P.append(Problem("roles_invalid", "whole"))
    elif spec.key == "composition":
        if any(y < 0 for y in finite_y):
            P.append(Problem("composition_negative", "y"))
        totals: dict[tuple, float] = {}
        if len(r.y) > 1:
            cols = [v.nums(c) for c in r.y]
            if any(x is None for col in cols for x in col):
                # 缺的那一格不是 0：画成没有高度的一段等于替用户填数（与 `composition_columns` 的「每一格都有数」同一口径，#2314）
                P.append(Problem("roles_invalid", "y", "构成图的每一格都要有数"))
            for i, row in enumerate(zip(*cols)):
                totals[(i,)] = sum(x or 0.0 for x in row)
        else:
            for k, yv in zip(v.keys([r.x, r.facet]), v.nums(y0)):
                totals[k] = totals.get(k, 0.0) + (yv or 0.0)
        if not totals or any(t <= 0 for t in totals.values()):
            P.append(Problem("composition_total_not_positive", "y"))
    if spec.key == "interval" and len(r.y) == 3:
        est, lo, hi = (v.nums(c) for c in r.y)
        if any(
            a is not None and b is not None and c is not None and not (b <= a <= c)
            for a, b, c in zip(est, lo, hi)
        ):
            P.append(Problem("interval_bounds_invalid", "y"))
    if spec.key == "trajectories" and r.unit is not None:
        per_panel: dict[tuple, set[str]] = {}
        for f, u in zip(v.keys([r.facet]), v.cells(r.unit)):
            per_panel.setdefault(f, set()).add(u)
        if max((len(us) for us in per_panel.values()), default=0) > MAX_TRAJECTORIES:
            P.append(Problem("trajectories_limit_exceeded", "unit"))
    if spec.key == "dose_response" and r.x is not None:
        if any(x <= 0 for x in v.nums(r.x) if x is not None):
            P.append(Problem("dose_nonpositive", "x"))
    P.extend(_rank_problems(r, s, v))
    for y_i, e_i in zip(r.y, r.err_cols):
        if e_i in v.idx and y_i in v.idx:
            P.extend(
                p for p in _err_value_problems(r, spec, v, y_i, e_i) if p not in P
            )  # 多个 y 各判一次，同一个问题只报一条
    return P


def _levels(s: adf.DataSummary, column: str | None) -> list[str]:
    """这一列的各个取值（没有行数据 = 空）。"""
    if column is None or column not in s.columns:
        return []
    i = s.columns.index(column)
    return list(dict.fromkeys(r[i].strip() for r in s.rows))


def _rank_problems(r: FigureRecipe, s: adf.DataSummary, v: _Values) -> list[Problem]:
    """按值排序的比较里，类别列只是「每行一个名字」的文字列（不在 `s.groups`）时才判：画的行里每个名字恰好一行（`_one_row_per_cell`，同一份判据；不是 =
    `column_type_mismatch`，x 的 detail 写 `one_row_per_label`），且 2–`MAX_RANKING_ITEMS` 个（太多 = `ranking_too_many_items`，太少同 `column_type_mismatch`）。
    类别列本来就是分组列（有重复取值）的配方不在此列：它们不靠 `label` 放行。"""
    if (
        not _is_ranked(r)
        or r.x is None
        or (
            r.x in s.groups and r.orient != "h"
        )  # 横向的：被选水平的标签列在 `subset_view` 里被当成分组，仍要判「每个名字恰好一行」
        or r.x not in v.idx
    ):
        return []
    y = r.y[0]
    if not _one_row_per_cell(v.s, [r.x], y):
        return [Problem("column_type_mismatch", "x", "one_row_per_label")]
    items = sum(1 for k, yv in zip(v.keys([r.x]), v.nums(y)) if yv is not None and all(k))
    if items > MAX_RANKING_ITEMS:
        return [Problem("ranking_too_many_items", "x", str(items))]
    return []


def _err_value_problems(
    r: FigureRecipe, spec: FamilySpec, v: _Values, y: str, err: str
) -> list[Problem]:
    """现成误差列（`recipe.err`）的取值规则，只看这份配方真会画的行里纵轴有值的那些：误差不能为负（空 / NaN 的误差格只是「这个点没有误差线」，不拒绝；
    数值列里的格子要么是有限数要么是缺失，没有 inf）；每个位置恰好一行（比较类：类别 × 分组 × 分面；趋势类：分组 × 分面 × 横轴取值）——有重复测量的表
    误差线对不上点，不画。"""
    P: list[Problem] = []
    ys, es = v.nums(y), v.nums(err)
    if any(y is not None and e is not None and e < 0 for y, e in zip(ys, es)):
        P.append(Problem("error_values_negative", "err"))
    if spec.key == "comparison":
        keys = v.keys([r.x, r.group, r.facet])
    else:
        keys = list(zip(v.keys([r.group, r.facet]), v.nums(r.x)))
    seen: set = set()
    for k, y in zip(keys, ys):
        if y is None:
            continue
        if k in seen:
            P.append(Problem("error_cells_not_unique", "err"))
            break
        seen.add(k)
    return P


# --------------------------------------------------------------------------- 夹着文字格的数值列：规则校验与套用
def _has_rows(values: adf.DataSummary | None) -> bool:
    return values is not None and values.large is None and bool(values.rows)


def signif_positions(values: adf.DataSummary, recipe: FigureRecipe) -> list[tuple[str, str]]:
    """这张图上能标显著性的位置（类别, 分组）；不能标 = 空。排序图每个类别只有一个数，不标。"""
    if not _has_rows(values) or not signif_mod.drawable(recipe) or _is_ranked(recipe):
        return []
    return signif_mod.positions(with_cells_applied(values, recipe), recipe)


def with_cells_applied(values: adf.DataSummary, recipe: FigureRecipe) -> adf.DataSummary:
    """套上配方的处理规则（夹着文字格的 `cells`、整数编码的 `numcat`、把列当分组的 `stack`）之后的带行数据摘要（取值规则、期望指纹都按「处理后的数据」算）；没有规则原样返回。
    `stack` 与前两者互斥（`validate_recipe` 判），转换后是只有 `[值, 类别]` 两列的长表摘要（`stack_view`）。
    `keep_levels`（只画分组列的几个水平）最后套：只留被选水平的行。"""
    if recipe.stack:
        return stack_view(
            values,
            recipe.stack,
            recipe.stack_x,
            recipe.stack_labels,
            recipe.stack_xs,
            recipe.stack_err,
            recipe.stack_factors,
        )
    rows = values.rows
    if recipe.cells:
        rows, _notes, _stats = adf.apply_cells(
            values.columns, values.rows, [c.args() for c in recipe.cells]
        )
    if recipe.numcat:  # 整数编码的类别列：规范成整数写法（脚本读表后套的同一份 `apply_numcat`）
        rows = adf.apply_numcat(values.columns, rows, list(recipe.numcat))
    out = values if rows is values.rows else replace(values, rows=rows)
    if recipe.keep_levels and recipe.keep_column in out.columns:
        # 只画分组列的几个水平：与脚本读表后 `apply_group_keep` 同一份；行数变了，`row_numbers` / `row_sources` 同步裁（这是唯一会改变行数的一步，
        # 所以按「处理后的行」逐行对齐的调用方要用处理后的摘要自己的行号，别拿原表的下标去对）
        out = levels_kept(out, recipe.keep_column, recipe.keep_levels)
    return out


def mixed_columns(s: adf.DataSummary, used: tuple[str, ...]) -> list[str]:
    """`used` 里夹着少量文字的数值列（`numeric_like` 且 kind 是 `mixed`），按给定顺序。"""
    return [
        c
        for c in used
        if c in s.per_column and s.per_column[c].kind == "mixed" and numeric_like(s.per_column[c])
    ]


def non_numeric_cells(values: adf.DataSummary, col: str) -> list[str]:
    """这一列里的文字格（去首尾空白，按首次出现的顺序去重）。"""
    i = values.columns.index(col)
    seen: dict[str, None] = {}
    for r in values.rows:
        if adf.parse_cell(r[i])[0] == "text":
            seen.setdefault(r[i].strip(), None)
    return list(seen)


def check_cell_rules(
    rules: tuple[CellRule, ...] | list[CellRule],
    s: adf.DataSummary,
    values: adf.DataSummary | None,
    used: tuple[str, ...] | None = None,
) -> list[Problem]:
    """处理规则的校验：列必须存在、是夹着文字的数值列（`used` 给了还必须是这次配方用到的），同一列只写一条；`map` 的键个数 ≤ `MAX_MAP_KEYS`、
    值是有限数或 null、键必须真的出现在该列的文字格里（给了 `values` 才判；`detail` 点名是哪个键）。"""
    P: list[Problem] = []
    seen: set[str] = set()
    for i, rule in enumerate(rules):
        field_ = f"cells[{i}]"
        if (
            rule.column in seen
            or (used is not None and rule.column not in used)
            or not mixed_columns(s, (rule.column,))
        ):
            P.append(Problem("cell_rule_invalid", field_, rule.column[:40]))
            continue
        seen.add(rule.column)
        if rule.mode == "map":
            if len(rule.mapping) > MAX_MAP_KEYS:
                P.append(Problem("cell_map_too_large", field_))
                continue
            for k, v in rule.mapping:
                if v is not None and not math.isfinite(v):
                    P.append(Problem("cell_map_value_invalid", field_, k[:40]))
            if values is not None and values.rows:
                have = set(non_numeric_cells(values, rule.column))
                for k, _v in rule.mapping:
                    if k not in have:
                        P.append(Problem("cell_map_key_unknown", field_, k[:40]))
    return P


def cell_rule_problems(
    recipe: FigureRecipe, s: adf.DataSummary, values: adf.DataSummary | None
) -> list[Problem]:
    used = (
        tuple(recipe.y)
        + ((recipe.x,) if recipe.x and recipe.family in ("relationship", "trend") else ())
        + ((recipe.color,) if recipe.color else ())
    )
    return check_cell_rules(recipe.cells, s, values, used)


# --------------------------------------------------------------------------- 校验
#: 大表（`DataSummary.large`，ADR 0178 修订·大表）能画的图元：家族 → 图元集合。**只放行「缩减后画出来的点就是要给人看的东西、不需要对全部行再算统计量」的画法**
#: （折线 / 阶梯 / 散点 / 点；汇总类图元——误差线、带、柱、箱、小提琴、直方图、密度、拟合线、水平汇总线——要对**全部**行算统计量，
#: 大表上还没有流式的精确实现，一律拒）。图元不在这里 = `mark_not_allowed`（复用既有稳定码，不新增前端文案）。
LARGE_MARKS: dict[str, frozenset[str]] = {
    "trend": frozenset({"line", "step", "points"}),
    "relationship": frozenset({"points"}),
}


def trend_too_few_x(counts) -> bool:
    """趋势的「不同横轴取值太少」判据（小表 `_value_problems` 与大表 `ai_data_template.large_reduce` 共用这一个谓词）：`counts` 是每个（分面, 分组）里
    **横轴与第一个 y 都有限**的观测的不同 x 个数（没有这样的观测的格子不在里面）；一个格子都没有、或最少的一个不足 `MIN_X_TREND` 就拒。"""
    counts = list(counts)
    return not counts or min(counts) < MIN_X_TREND


def _large_problems(recipe: FigureRecipe, s: adf.DataSummary) -> list[Problem]:
    """大表上这份配方的拒绝项：家族 / 图元不在 `LARGE_MARKS`、层带汇总（`summary` 不是 none）、带「夹着文字格」的处理规则（逐行规则没有流式实现）。"""
    allowed = LARGE_MARKS.get(recipe.family, frozenset())
    out: list[Problem] = []
    for i, layer in enumerate(recipe.layers):
        if layer.mark not in allowed or layer.summary != SUMMARY_NONE:
            out.append(Problem("mark_not_allowed", f"layers[{i}].mark", f"large:{layer.mark}"))
    if recipe.cells:
        out.append(Problem("mark_not_allowed", "cells", "large"))
    if (
        recipe.numcat
    ):  # 整数编码的分组：大表暂不支持（缩减的系列数上界读 `groups`，`numcat` 在大表摘要里恒为空）
        out.append(Problem("mark_not_allowed", "numcat", "large"))
    if recipe.stack:  # 把列当分组：大表没有行数据，转换没有流式实现（`_stack_problems` 也判一次）
        out.append(Problem("mark_not_allowed", "stack", "large"))
    if recipe.unit is not None:
        out.append(Problem("mark_not_allowed", "unit", "large"))
    if recipe.err is not None:  # 现成误差列：大表没有行数据可逐行对齐
        out.append(Problem("mark_not_allowed", "err", "large"))
    # 取值类规则里只靠「整表最小 / 最大」就能精确判的：对数轴上的非正值（概览扫描留下了每列的精确最小值）。
    # 要整表流过才知道的（折线的 x 重复 / 没排序、系列的 x 个数）在缩减那一遍判（`ai_data_template.large_reduce` 的 `LargeRuleError`）。
    if s.large is not None:
        stats = s.large.stats
        if recipe.scale in ("log_y", "log_xy") and any(
            c in stats and stats[c].lo is not None and stats[c].lo <= 0 for c in recipe.y
        ):
            out.append(Problem("log_nonpositive", "scale", "y"))
        if (
            recipe.scale in ("log_x", "log_xy")
            and recipe.x in stats
            and stats[recipe.x].lo is not None
            and stats[recipe.x].lo <= 0
        ):
            out.append(Problem("log_nonpositive", "scale", "x"))
    return out


def _special_recipe(entry, kind: str, cols: tuple) -> FigureRecipe:
    """专业图的配方：`special_cols` 是几何函数要的全部列，`x` / `y` / `group` 只是把角色报给右栏与说明。"""
    group = None
    if kind == "bubble":
        x, y, group = cols[0], (cols[1],), cols[3]
    elif kind == "event_raster":
        x, y, group = cols[1], (cols[0],), cols[2]
    elif kind in ("signal_stack", "ridgeline"):
        x, y, group = cols[0], (cols[2],), cols[1]
    elif kind == "sankey":
        x, y, group = cols[0], (cols[2],), cols[1]
    elif kind == "network":
        x, y, group = cols[1], (cols[3],), cols[2]
    elif kind in ("curves_3d", "ridges_3d"):
        x, y, group = cols[0], (cols[2],), cols[3]
    elif kind == "volcano":
        x, y, group = cols[0], cols[2:], cols[1]
    elif kind == "tauc":
        x, y = cols[2], (cols[3],)
    elif kind in ("beeswarm", "shap_dashboard"):
        x, y = cols[0], (cols[1],)
    else:  # 雷达、饼：名字列 + 数值列
        x, y = cols[0], cols[1:]
    mark = "points" if kind in ("bubble", "event_raster", "beeswarm", "volcano") else "line"
    return _recipe(
        entry,
        kind,
        "special",
        [(mark, "none", "main")],
        y,
        x=x,
        group=group,
        special=kind,
        special_cols=tuple(cols),
    )


def _special_problems(entry, recipe: FigureRecipe, values) -> list[Problem]:
    """专业图的配方必须正是规则对这张表会写的那一份：角色由列名与取值共同定，改一处就不是它了。"""
    if recipe.special not in special_mod.SPECIALS or recipe.family != "special":
        return [Problem("roles_invalid", "special")]
    s = entry.summary
    if getattr(entry, "merge", None) is not None or s.large is not None:
        return [Problem("roles_invalid", "special")]
    if any(c is not None and c not in s.per_column for c in recipe.special_cols):
        return [Problem("column_not_found", "special_cols")]
    if replace(
        _special_recipe(entry, recipe.special, recipe.special_cols), why=recipe.why
    ) != replace(recipe, convention=None):
        return [Problem("roles_invalid", "special_cols")]
    if values is not None and (recipe.special, recipe.special_cols) not in _special_readings(
        values
    ):
        return [Problem("roles_invalid", "special_cols")]
    return []


def validate_recipe(
    profile: adf.FolderProfile,
    recipe: FigureRecipe,
    *,
    confirmed: Confirmed,
    values: adf.DataSummary | None = None,
) -> list[Problem]:
    """配方对这份文件夹摘要 + 用户确认过的事实合不合格；空表 = 合格。**不执行、不渲染、不写文件**。

    结构类规则只要 `profile`；取值类规则（`VALUE_RULES`）只在给了 `values`（对那张表 `inspect_data_source` 得到的带行数据
    的摘要，列必须与 profile 里那张表一致）时才判——不给就不判，调用方要知道「合格」只代表结构合格（`eligible()`
    的 `unchecked` 同理）。结构问题（列不存在 / 类型不对）会让后面依赖它的规则不判，不会连环报错。"""
    entry = _find(profile, recipe.table, recipe.sheet)
    if entry is None:
        return [Problem("table_not_found", "table")]
    s = entry.summary
    if recipe.convention == "kaplan_meier":  # 整份配方只有一种写法，取值由 `event_table` 把关
        canonical = event_recipe(recipe.table, recipe.sheet, recipe.x, recipe.y)
        ok = replace(recipe, why=canonical.why) == canonical and (
            values is None or event_table(values) == (recipe.x, recipe.y)
        )
        return [] if ok else [Problem("roles_invalid", "convention")]
    if recipe.family == "special" or recipe.special is not None:
        return _special_problems(entry, recipe, values)
    if (
        recipe.cells
    ):  # 常数列按「套用处理规则之后实际会画的值」判（`constant_with_cells`），不看原始值
        s = replace(s, constant=constant_with_cells(s, values, {c.column: c for c in recipe.cells}))
    s0 = s  # 原表摘要（`values` 的列要对着它核；`stack` 之后 `s` 是转换后的长表）
    spec = FAMILIES[recipe.family]
    P: list[Problem] = []
    rule_cols = {c.column for c in recipe.cells}
    if recipe.orient == "h" and not _horizontal_ok(recipe):
        return [Problem("mark_not_allowed", "orient", "h")]
    if recipe.keep_levels or recipe.keep_column is not None:
        bad = keep_problems(recipe, s)
        if bad:
            return bad
        s = subset_view(
            s, recipe.keep_column, recipe.keep_levels
        )  # 分组列只剩被选的水平：下面的上限 / 类别判据读它
        if values is not None and values.rows and values.columns == s.columns:
            # 常数列也只看被选水平的行（与 `constant_with_cells` 先套规则再判同一思路）：整表横轴有变化、但被选的水平里只有一个取值时，关系图的点会全落在一条竖线上
            kept_rows = adf.apply_group_keep(
                values.columns, values.rows, recipe.keep_column, recipe.keep_levels
            )
            s = replace(
                s,
                constant=adf.constant_columns(
                    s.columns, kept_rows, s.per_column, adf.parse_cell, adf.parse_when
                ),
            )
    if not valid_panel_scales(recipe):
        return [Problem("roles_invalid", "panel_scales")]
    if recipe.stack:
        bad = _stack_problems(recipe, s, values)
        if bad:
            return bad
        if recipe.panel_scales and _has_rows(values) and values.columns == s.columns:
            if axis := adf.invalid_log_axis(
                values.columns, values.rows, recipe.stack_xs, recipe.stack, recipe.panel_scales
            ):
                return [Problem("log_nonpositive", "scale", axis)]
        s = stack_view(
            s,
            recipe.stack,
            recipe.stack_x,
            recipe.stack_labels,
            recipe.stack_xs,
            recipe.stack_err,
            recipe.stack_factors,
        )
    if recipe.numcat:
        cat_roles = {recipe.group, recipe.facet} | (
            {recipe.x} if "cat" in spec.x_types and "ord" not in spec.x_types else set()
        )
        for i, c in enumerate(recipe.numcat):
            if c not in s.numcat or c in s.groups or c in recipe.numcat[:i]:
                P.append(Problem("column_type_mismatch", f"numcat[{i}]", "num/cat"))
            elif c not in cat_roles:  # 点名的整数编码列必须真的在分组 / 分面 / 类别横轴里
                P.append(Problem("roles_invalid", f"numcat[{i}]"))
        s = numcat_view(s, recipe.numcat)

    def need(col: str | None, fieldname: str, tokens: tuple[str, ...]) -> bool:
        if col is None:
            return False
        if col not in s.per_column:
            P.append(Problem("column_not_found", fieldname))
            return False
        if not _fits(tokens, s, col, col in rule_cols):
            P.append(Problem("column_type_mismatch", fieldname, "/".join(tokens)))
            return False
        return True

    cols_ok = True
    # 角色个数与有无
    if recipe.x is None and spec.x_required or recipe.x is not None and not spec.x_types:
        P.append(Problem("roles_invalid", "x"))
        cols_ok = False
    y_max = RANK_MULTI_MAX if _is_ranked(recipe) else spec.y_max  # 排序点图：同一行多个颜色的点
    if recipe.convention == "subjects":  # 每列一个对象：同色细线，不靠颜色分辨，条数按轨迹的上限
        y_max = MAX_TRAJECTORIES
    if not spec.y_min <= len(recipe.y) <= y_max or (
        _is_ranked(recipe) and len(recipe.y) > 1 and not _multi_ranked_ok(recipe)
    ):
        P.append(Problem("roles_invalid", "y", f"{spec.y_min}-{y_max}"))
        cols_ok = False
    if recipe.group is not None and not spec.group or recipe.facet is not None and not spec.facet:
        P.append(
            Problem(
                "roles_invalid", "group" if recipe.group is not None and not spec.group else "facet"
            )
        )
        cols_ok = False
    if recipe.whole is not None and (
        spec.key != "composition"
        or len(recipe.y) != 1
        or recipe.x is None
        or recipe.group is not None
        or recipe.whole in (recipe.x, recipe.y[0])
        or recipe.whole not in s.per_column
        or not numeric_like(s.per_column[recipe.whole])
    ):
        # 「整体」列只属于构成族的「类别列 + 一个部分列」写法（`share_default`），且是另一个数值列
        P.append(Problem("roles_invalid", "whole"))
        cols_ok = False
    elif (recipe.signif or recipe.signif_as) and signif_mod.problems(
        recipe, signif_positions(values, recipe) if _has_rows(values) else None
    ):
        P.append(Problem("roles_invalid", "signif"))
    elif recipe.convention is not None and (
        recipe.convention not in conventions.CONVENTIONS
        or (recipe.convention == "binned_errors" and not _binned_error_shape(recipe, s.columns))
        or (recipe.convention == "qualified_errors" and not _qualified_shape(recipe, s.columns))
        or (values is not None and recipe.convention != convention_of(recipe, values))
    ):
        P.append(Problem("roles_invalid", "convention"))
    elif recipe.peak_fit is not None and (
        spec.key != "trend"
        or recipe.group
        or recipe.facet
        or recipe.unit
        or recipe.stack
        or recipe.panels
        or recipe.err is not None
        or recipe.scale != "linear"
        or recipe.peak_fit not in PEAK_FITS
        or (
            values is not None and peak_fit_columns(values) != (recipe.x, recipe.y, recipe.peak_fit)
        )
    ):
        P.append(Problem("roles_invalid", "peak_fit"))
        cols_ok = False
    elif recipe.total_err is not None and (
        spec.key != "composition"
        or [layer.mark for layer in recipe.layers] != ["stacked_bar"]
        or recipe.whole is not None
        or recipe.one_whole
        or recipe.group is not None
        or (
            values is not None
            and total_error_columns(values) != (recipe.x, recipe.y, recipe.total_err)
        )
    ):
        P.append(Problem("roles_invalid", "total_err"))
        cols_ok = False
    elif recipe.ref_lines and (
        spec.key != "relationship"
        or recipe.group
        or recipe.facet
        or recipe.scale != "linear"
        or [layer.mark for layer in recipe.layers] != ["points"]
        or (
            values is not None
            and agreement_columns(values) != (recipe.x, recipe.y[0], recipe.ref_lines)
        )
    ):
        P.append(Problem("roles_invalid", "ref_lines"))
        cols_ok = False
    elif recipe.matrix_kind is not None and (
        spec.key != "matrix" or recipe.matrix_kind not in MATRIX_KINDS
    ):
        P.append(Problem("roles_invalid", "matrix_kind"))
        cols_ok = False
    elif recipe.one_whole and (
        spec.key != "composition"
        or len(recipe.y) != 1
        or recipe.x is None
        or recipe.group is not None
        or recipe.whole is not None
    ):
        P.append(Problem("roles_invalid", "one_whole"))
        cols_ok = False
    elif (
        spec.key == "composition"
        and recipe.whole is None
        and not recipe.one_whole
        and (recipe.group is None) == (len(recipe.y) == 1)
    ):
        # 长格式：一个值列 + 部分列（group）；宽格式：多个值列、不给 group
        P.append(Problem("roles_invalid", "group"))
        cols_ok = False
    if (
        spec.key == "distribution"
        and recipe.x is not None
        and any(ly.mark in spec.x_free_marks for ly in recipe.layers)
    ):
        P.append(Problem("roles_invalid", "x", "hist/ecdf/density 不按横轴分类，用 group"))
        cols_ok = False
    if spec.order_required and recipe.order == "as_given":
        P.append(Problem("ranking_needs_order", "order"))
    # 列存在与类型
    # 已汇总的表（`err`）里每个类别只有一行：类别列的每个取值都不同，不在 `groups`（要有重复才算分组）里，按「标签」（任何文字列）认
    # 「每个类别恰好一行、按值排序」的比较（`ranking_points` / `ranking_bar`，`_is_ranked`：`order` 排序、没有 `err`）同理；「每格恰好一行、2–30 个」在取值规则里判（`_rank_problems`）
    x_tokens = spec.x_types + (
        ("label",)
        if spec.key == "comparison" and (recipe.err is not None or _is_ranked(recipe))
        else ()
    )
    # 仅在明确用类别标签的画法中接受带对照水平的首列。数值横轴仍要处理混入的文字。
    if (
        s.reference_axis
        and "label" in x_tokens
        and (spec.key == "composition" or (spec.key == "comparison" and recipe.err is not None))
    ):
        x_tokens += ("reference",)
    cols_ok &= need(recipe.x, "x", x_tokens) if recipe.x is not None and spec.x_types else True
    for i, c in enumerate(recipe.y):
        cols_ok &= need(c, f"y[{i}]", spec.y_types)
    cols_ok &= (
        need(recipe.group, "group", ("cat",)) if recipe.group is not None and spec.group else True
    )
    cols_ok &= (
        need(recipe.facet, "facet", ("cat",)) if recipe.facet is not None and spec.facet else True
    )
    if is_field_recipe(recipe) or recipe.color is not None:
        cols_ok &= _field_role_problems(recipe, need, P)
    if recipe.unit is not None:
        cols_ok &= _unit_col_ok(s, recipe.unit, P)
    if recipe.err is not None or recipe.err_kind is not None:
        bad = _err_problems(recipe, spec, s)
        P.extend(bad)
        cols_ok &= not bad
    # 画法组合
    marks = [layer.mark for layer in recipe.layers]
    for i, layer in enumerate(recipe.layers):
        if layer.mark not in spec.marks:
            P.append(Problem("mark_not_allowed", f"layers[{i}].mark", layer.mark))
            continue
        rule = MARK_RULES[layer.mark]
        needs_summary = rule.summary == "required" and not (
            spec.explicit_bounds and layer.mark == "errorbar"
        )
        if needs_summary and layer.summary == SUMMARY_NONE:
            P.append(Problem("summary_missing", f"layers[{i}].summary", layer.mark))
        if (
            rule.summary == "none"
            and layer.summary != SUMMARY_NONE
            or (spec.explicit_bounds and layer.mark == "errorbar" and layer.summary != SUMMARY_NONE)
        ):
            P.append(Problem("summary_misplaced", f"layers[{i}].summary", layer.mark))
    if not any(m in spec.primary for m in marks):
        P.append(Problem("no_primary_mark", "layers"))
    # 模板能画的组合（图元与坐标的搭配）：分类轴上没有对数 x；分布的「值在横轴」图元不与「值在纵轴」图元叠、不用对数轴、
    # ECDF（累积比例）不与直方图 / 密度（个数 / 密度）叠在同一纵轴上
    if recipe.family in ("comparison", "distribution") and recipe.scale in ("log_x", "log_xy"):
        P.append(Problem("mark_not_allowed", "scale", "log_x"))
    if recipe.family == "distribution":
        value_on_x = {"hist", "ecdf", "density"}
        ms = set(marks)
        if ms & value_on_x and ms - value_on_x:
            P.append(Problem("mark_not_allowed", "layers", "value_axis"))
        if "ecdf" in ms and ms & {"hist", "density"}:
            P.append(Problem("mark_not_allowed", "layers", "ecdf_with_hist"))
        if ms & value_on_x and recipe.scale != "linear":
            P.append(Problem("mark_not_allowed", "scale", "log"))
    if not any(layer.role == "main" for layer in recipe.layers) or len(
        set((ly.mark, ly.role) for ly in recipe.layers)
    ) != len(recipe.layers):
        P.append(Problem("layer_role_invalid", "layers"))
    # 用户确认过的事实
    unit_confirmed = (
        confirmed.design in ("paired", "repeated")
        and confirmed.unit_col is not None
        and confirmed.unit_col == recipe.unit
    )
    if recipe.unit is not None and not unit_confirmed:
        P.append(Problem("unit_unconfirmed", "unit"))
    if spec.unit == "no" and recipe.unit is not None:
        P.append(Problem("roles_invalid", "unit"))
    if spec.unit == "required" and recipe.unit is None:
        P.append(Problem("unit_required", "unit"))
    elif (
        confirmed.design == "repeated"
        and recipe.unit is None
        and confirmed.unit_col in s.per_column
        and cols_ok
        and not recipe.stack
        and any(
            ly.summary != SUMMARY_NONE
            or ly.mark == "fit_line"
            or (ly.mark in BOX_MARKS and spec.unit != "no")
            for ly in recipe.layers
        )
        and _measured_again(
            values, confirmed.unit_col, recipe.x, recipe.y, (recipe.group, recipe.facet)
        )
    ):
        # 确认了重复测量、同一个体在同一位置测了几次：均值、误差、拟合线都不许按行等权（不管配方是规则、AI 还是参考图给的）
        P.append(Problem("unit_required", "unit"))
    if recipe.paired and not spec.paired:
        P.append(Problem("roles_invalid", "paired"))
    elif spec.paired and confirmed.design != "paired":
        P.append(Problem("paired_unconfirmed", "paired"))
    elif spec.paired and not recipe.paired:
        P.append(Problem("roles_invalid", "paired", "paired=true"))
    # 规模
    if (
        recipe.facet is not None
        and recipe.facet in s.groups
        and s.groups[recipe.facet] > MAX_FACETS
    ):
        P.append(Problem("facet_limit_exceeded", "facet", str(s.groups[recipe.facet])))
    if (
        recipe.group is not None
        and recipe.group in s.groups
        and s.groups[recipe.group] > MAX_GROUP_LEVELS
    ):
        P.append(Problem("group_limit_exceeded", "group", str(s.groups[recipe.group])))
    if recipe.coord == "polar" and not spec.polar:
        P.append(Problem("coord_not_allowed", "coord"))
    if recipe.panels:
        P += _panel_problems(recipe)
    if len(recipe.y) > 1 and cols_ok:
        # 分格时每一格是一根纵轴：同一格里的几列单位不能不同，不同格之间不管
        for cols in _panel_groups(recipe):
            units = {u for u in (_unit_of(c, s) for c in cols) if u}
            if len(units) > 1:
                P.append(Problem("dual_axis_unsupported", "y", ",".join(sorted(units))))
    if spec.key == "matrix":
        rows = s.row_count if s.row_count is not None else len(s.rows)
        if rows > MAX_MATRIX_ROWS or len(recipe.y) > MAX_MATRIX_COLS:
            P.append(Problem("matrix_too_large", "y", f"{rows}x{len(recipe.y)}"))
    if spec.key == "composition":
        parts = len(recipe.y) if len(recipe.y) > 1 else (s.groups.get(recipe.group or "", 0))
        if parts > MAX_COMPOSITION_PARTS:
            P.append(Problem("composition_too_many_parts", "y", str(parts)))
        if any(ly.mark == "stacked_bar" for ly in recipe.layers) and conventions.several_statistics(
            recipe.y if len(recipe.y) > 1 else _levels(s, recipe.group)
        ):
            # 均值、中位数、P95 各说各的，摞起来的总高没有意义
            P.append(Problem("roles_invalid", "y", "several_statistics"))
    if spec.key == "ranking" and recipe.x is not None and recipe.x in s.per_column:
        items = s.groups.get(recipe.x) or (s.row_count if s.row_count is not None else len(s.rows))
        if items > MAX_RANKING_ITEMS:
            P.append(Problem("ranking_too_many_items", "x", str(items)))
    # 关系图（散点）的横轴整列只有一个取值：点全落在一条竖线上（G-018 / G-038：横轴要有变化才谈得上「关系」）。判的是**这一列整表的有限取值**（`DataSummary.constant`，
    # 大表也有），所以不需要行数据。趋势图不在这里：它的「不同横轴取值至少 `MIN_X_TREND` 个」已经覆盖（`trend_too_few_x`，取值规则），不重复报第二个码
    if (
        cols_ok
        and spec.key == "relationship"
        and recipe.x is not None
        and single_valued(s, recipe.x)
    ):
        P.append(Problem("x_single_valued", "x", recipe.x))
    P.extend(cell_rule_problems(recipe, s, values))
    if s.large is not None:
        P.extend(_large_problems(recipe, s))
    # 取值（只在列都对得上时）
    if values is not None and values.rows and cols_ok:
        if values.columns != s0.columns or values.sheet != s0.sheet:
            raise ValueError("values 与 profile 里那张表的列 / 工作表对不上")
        if recipe.keep_levels:  # 点名的水平得真在表里（比的是去首尾空白后的整格文字）
            col_at = values.columns.index(recipe.keep_column)
            present = {r[col_at].strip() for r in values.rows}
            if any(v not in present for v in recipe.keep_levels):
                P.append(Problem("group_keep_invalid", "keep_levels", "unknown_level"))
                return P
        if (recipe.cells or recipe.numcat or recipe.stack or recipe.keep_levels) and not any(
            p.code.startswith("cell_") for p in P
        ):
            values = with_cells_applied(values, recipe)
        P.extend(
            _value_problems(
                recipe, spec, s, _Values(values, drawn_rows(recipe, values)), unit_confirmed
            )
        )
    return P


def _unit_col_ok(s: adf.DataSummary, col: str, P: list[Problem]) -> bool:
    if col not in s.per_column:
        P.append(Problem("column_not_found", "unit"))
        return False
    if s.per_column[col].kind not in ("text", "numeric"):
        P.append(Problem("column_type_mismatch", "unit", "text/num"))
        return False
    return True


# --------------------------------------------------------------------------- 资格
@dataclass(frozen=True)
class Eligibility:
    """一张表对一类问题的资格。`status`：`ok`（能画）/ `no`（不能画，`reasons` 是稳定码；`ASK_FIRST` 里的码出路是先问用户）/
    `partial`（能画，但 `rejected_marks` 里的图元被拒，码在值里）。`unchecked`：没给取值、因此没判的规则码。
    `order_rules`：排序约束码（供 `enforce_order` 之外的调用方在模型排序后再强制一遍）。"""

    family: str
    status: str
    reasons: tuple[str, ...] = ()
    rejected_marks: dict[str, str] = field(default_factory=dict)
    unchecked: tuple[str, ...] = ()
    order_rules: tuple[str, ...] = ()
    renderable: bool = False

    def to_dict(self) -> dict:
        return {
            "family": self.family,
            "status": self.status,
            "reasons": list(self.reasons),
            "rejected_marks": dict(self.rejected_marks),
            "unchecked": list(self.unchecked),
            "order_rules": list(self.order_rules),
            "renderable": self.renderable,
        }


def _columns_of(s: adf.DataSummary, tokens: tuple[str, ...]) -> list[str]:
    return [c for c in s.columns if _fits(tokens, s, c, True)]


def _structure_reasons(spec: FamilySpec, s: adf.DataSummary, confirmed: Confirmed) -> list[str]:
    xs = _columns_of(s, spec.x_types) if spec.x_types else []
    ys = _columns_of(s, spec.y_types)
    reasons: list[str] = []
    # 需要不同的两列：x 与 y 不是同一列
    usable_y = [c for c in ys if len(xs) != 1 or c != xs[0]] if spec.x_required else ys
    if spec.x_required and not xs or len(usable_y) < spec.y_min:
        reasons.append("no_usable_columns")
    elif spec.key == "paired" and not any(s.groups[c] == 2 for c in xs if c in s.groups):
        reasons.append("no_usable_columns")
    elif spec.key == "matrix":
        rows = s.row_count if s.row_count is not None else len(s.rows)
        if s.layout not in ("matrix", "wide"):
            reasons.append("no_usable_columns")
        elif rows > MAX_MATRIX_ROWS or len(ys) > MAX_MATRIX_COLS:
            reasons.append("matrix_too_large")
    elif spec.key == "composition":
        long_form = len(_columns_of(s, ("cat",))) >= 2
        wide_form = s.layout == "wide" and len(ys) >= 2
        if not (long_form or wide_form):
            reasons.append("no_usable_columns")
    elif spec.key == "profile" and s.layout != "wide":
        reasons.append("no_usable_columns")
    if spec.unit == "required":
        if confirmed.design not in ("paired", "repeated") or confirmed.unit_col not in s.per_column:
            reasons.append("paired_unconfirmed" if spec.paired else "unit_required")
        elif confirmed.design != "paired" and spec.paired:
            reasons.append("paired_unconfirmed")
    return reasons


def eligible(
    entry: adf.TableEntry,
    confirmed: Confirmed,
    *,
    values: adf.DataSummary | None = None,
    numcat: tuple[str, ...] = (),
) -> list[Eligibility]:
    """一张表对十二类问题各自的资格（按 `FAMILIES` 顺序）。结构判定只看摘要；给了 `values`（同一张表带行数据的摘要）
    才在最有利的列组合（至多各取前几列试）上判取值类图元的拒绝，没给就把相关码列在 `unchecked`。
    `numcat`：被点名按类别用的整数编码列（`FigureRecipe.numcat`）——判定时当分组列看（`numcat_view`）；默认空 = 逐字不变。"""
    s = numcat_view(entry.summary, numcat)
    if numcat and values is not None and values.rows:
        values = replace(values, rows=adf.apply_numcat(values.columns, values.rows, list(numcat)))
    out: list[Eligibility] = []
    for spec in FAMILIES.values():
        reasons = _structure_reasons(spec, s, confirmed)
        if reasons:
            out.append(
                Eligibility(
                    spec.key,
                    "no",
                    tuple(reasons),
                    renderable=renderable(spec.key) and spec.key not in RULE_ONLY_FAMILIES,
                )
            )
            continue
        rejected: dict[str, str] = {}
        unchecked: tuple[str, ...] = ()
        relevant = _relevant_value_rules(spec)
        if values is not None and values.rows:
            rejected = _probe_marks(spec, s, values)
        else:
            unchecked = tuple(sorted(relevant))
        order_rules: tuple[str, ...] = ()
        if spec.key == "comparison" and not any(m in rejected for m in _RAW_PLUS):
            order_rules = ("bar_before_raw_points",)
        out.append(
            Eligibility(
                spec.key,
                "partial" if rejected else "ok",
                tuple(sorted(set(rejected.values()))),
                rejected,
                unchecked,
                order_rules,
                renderable(spec.key) and spec.key not in RULE_ONLY_FAMILIES,
            )
        )
    return out


def _relevant_value_rules(spec: FamilySpec) -> set[str]:
    rel = {c for c in spec.rejects if c in VALUE_RULES}
    m = set(spec.marks)
    if m & BOX_MARKS:
        rel.add("box_violin_n_small")
    if m & HIST_MARKS:
        rel.add("hist_density_n_small")
    if "fit_line" in m:
        rel.add("fit_line_n_small")
    if m & BAR_MARKS:
        rel |= {"bar_baseline_invalid", "bar_needs_summary"}
    if m & POINTWISE_LINES:
        rel.add("line_duplicate_x_unconfirmed")
    if m & BAND_MARKS:
        rel.add("band_n_small")
    return rel


#: 资格里最多试多少组（x, y）列组合，防止宽表上组合爆炸
_PROBE_PAIRS = 4


def _probe_marks(spec: FamilySpec, s: adf.DataSummary, values: adf.DataSummary) -> dict[str, str]:
    """最有利的列组合上，哪些图元仍被取值规则拒绝（所有试过的组合都拒绝才算拒绝）。只探「每组 n」与「非负」两类，
    其余取值规则依赖具体配方，留给 `validate_recipe`。"""
    v = _Values(values)
    ys = _columns_of(s, spec.y_types)
    xs: list[str | None] = list(_columns_of(s, spec.x_types)) if spec.x_types else []
    if not spec.x_required or not xs:
        xs.insert(0, None)  # x 可选的族（distribution）：「不带 x」也是一种配方，要探
    pairs = [(x, y) for x in xs[:_PROBE_PAIRS] for y in ys[:_PROBE_PAIRS] if x != y][:_PROBE_PAIRS]
    if not pairs:
        return {}
    rejected: dict[str, list[bool]] = {}
    for x, y in pairs:
        keys = v.keys([_cat(s, x)])
        n = _count_by(v, keys, y)
        small = bool(n) and min(n.values()) < MIN_N_BOX
        hist_small = (
            bool(n)
            and min(_count_by(v, [()] * len(values.rows), y).values(), default=0) < MIN_N_HIST
        )
        neg = any(t is not None and t < 0 for t in v.nums(y))
        for m in spec.marks:
            if m in BOX_MARKS:
                rejected.setdefault(m, []).append(small)
            elif m in HIST_MARKS:
                rejected.setdefault(m, []).append(hist_small)
            elif m in BAR_MARKS:
                rejected.setdefault(m, []).append(neg)
    code = {
        **{m: "box_violin_n_small" for m in BOX_MARKS},
        **{m: "hist_density_n_small" for m in HIST_MARKS},
        **{m: "bar_baseline_invalid" for m in BAR_MARKS},
    }
    return {m: code[m] for m, flags in rejected.items() if flags and all(flags)}


# --------------------------------------------------------------------------- 排序护栏
@dataclass(frozen=True)
class Dropped:
    index: int
    problems: tuple[Problem, ...]


@dataclass(frozen=True)
class OrderResult:
    """`kept`：合格且按约束重排后的备选（可能少于 `MIN_CANDIDATES`——如实返回，不凑数）；`dropped`：被剔除的（原序号 + 原因）；
    `moves`：被调序的备选（原序号 + `bar_before_raw_points`）；`short`：剩下不足两个。"""

    kept: tuple[FigureRecipe, ...]
    dropped: tuple[Dropped, ...]
    moves: tuple[Problem, ...]
    short: bool


def _is_ranked(r: FigureRecipe) -> bool:
    """比较类里「按值排序、没有现成误差列」的配方（`ranking_points` / `ranking_bar` 的形状）：类别列可以是每格都不同的文字列（`as_given` 的行为不变）。"""
    # 带误差列的只有横向排序点图（`_horizontal_ok`）；竖向的已汇总表走 `points_err`
    return (
        r.family == "comparison"
        and (r.err is None or r.orient == "h")
        and r.order in ("value_desc", "value_asc")
    )


def _multi_ranked_ok(r: FigureRecipe) -> bool:
    """排序点图画几个数值列（同一行 2–`RANK_MULTI_MAX` 个颜色的点）时的形状：比较类、按值排序（按**第一个** `y`）、没有现成误差列、只有一层「点」、没有分组 / 分面 / 个体 / 配对 /
    把列当分组 / 整数编码。柱（从 0 起）画几个量不是排序图的读法，不放行；同量纲由 `dual_axis_unsupported`（列名后缀里认得出的单位不能不同）判。"""
    return (
        _is_ranked(r)
        and r.err is None
        and r.x is not None
        and 2 <= len(r.y) <= RANK_MULTI_MAX
        and len(r.layers) == 1
        and r.layers[0].mark == "points"
        and r.layers[0].summary == SUMMARY_NONE
        and r.group is None
        and r.facet is None
        and r.unit is None
        and not r.paired
        and not r.stack
        and not r.numcat
    )


def _horizontal_ok(r: FigureRecipe) -> bool:
    """横向（`orient == "h"`）只给一个名字一个点的形状：比较类、按值排序（`_is_ranked`）或配着现成误差列、只有一层「点」、一个 y（或同量纲的 2–3 个，`_multi_ranked_ok`）、没有分组 / 分面 / 个体 / 配对 / 把列当分组 / 整数编码。
    别的形状要横着画是另一件事（箱线 / 柱 / 多组并排都有各自的读法），这里不放行。"""
    return (
        r.family == "comparison"
        and (_is_ranked(r) or isinstance(r.err, str))
        and r.x is not None
        and (len(r.y) == 1 or _multi_ranked_ok(r))
        and len(r.layers) == 1
        and r.layers[0].mark == "points"
        and r.layers[0].summary == SUMMARY_NONE
        and r.group is None
        and r.facet is None
        and r.unit is None
        and not r.paired
        and not r.stack
        and not r.numcat
    )


#: 类别名横排放不下、要斜过来时改成横向：最长的名字至少这么多个字宽（中文一字算两个），且「最长 × 个数」超过单栏放得下的字宽
LONG_NAME = 12
NAMES_IN_ONE_ROW = 56


def _long_names(names) -> bool:
    longest = max((sum(2 if ord(ch) > 0x2E7F else 1 for ch in n) for n in names), default=0)
    return longest >= LONG_NAME and longest * len(set(names)) > NAMES_IN_ONE_ROW


def _with_long_names_sideways(cands, profile, values):
    """一个名字一个点的图（`points_err`、`ranking_points`）名字太长时横过来画：名字在左、逐行读，不用斜着看。先后与取值不变；过不了校验 = 原图。"""
    if values is None or values.large is not None or not values.rows:
        return cands
    items = []
    for c in cands.items:
        r = c.recipe
        if c.code in ("points_err", "ranking_points") and r.x in values.columns and not r.stack:
            side = replace(r, orient="h")
            if (
                _horizontal_ok(side)
                and _long_names([t for t in _Values(values).cells(r.x) if t])
                and not validate_recipe(profile, side, confirmed=cands.confirmed, values=values)
            ):
                c = replace(c, recipe=side)
        items.append(c)
    return replace(cands, items=tuple(items))


def _is_bar_only(r: FigureRecipe) -> bool:
    marks = {layer.mark for layer in r.layers}
    return bool(marks & {"bar"}) and not marks & RAW_MARKS


def _has_raw(r: FigureRecipe) -> bool:
    return bool({layer.mark for layer in r.layers} & RAW_MARKS)


def enforce_order(
    profile: adf.FolderProfile,
    recipes: list[FigureRecipe],
    *,
    confirmed: Confirmed,
    values: adf.DataSummary | None = None,
) -> OrderResult:
    """模型给的 2–4 个备选经它校验、去重、重排之后才出给用户。不合格（`validate_recipe` 非空）的剔除并带原因；与前面某个
    完全相同的剔除（`duplicate_candidate`）；超过 4 个的多余部分剔除（`too_many_candidates`）；comparison 里
    「只有柱（无原始点）」的备选一律排在所有含原始点的备选之后（稳定重排，其余顺序保持模型原样）。
    剩不足 2 个时如实返回（`short=True`）。"""
    dropped: list[Dropped] = []
    seen: set[str] = set()
    ok: list[tuple[int, FigureRecipe]] = []
    for i, r in enumerate(recipes):
        if len(ok) >= MAX_CANDIDATES:
            dropped.append(Dropped(i, (Problem("too_many_candidates"),)))
            continue
        problems = validate_recipe(profile, r, confirmed=confirmed, values=values)
        if problems:
            dropped.append(Dropped(i, tuple(problems)))
            continue
        fp = repr(
            {k: val for k, val in r.to_dict().items() if k != "why"}
        )  # 指纹只含决定画面的字段
        if fp in seen:
            dropped.append(Dropped(i, (Problem("duplicate_candidate"),)))
            continue
        seen.add(fp)
        ok.append((i, r))
    moves: list[Problem] = []
    ordered = list(ok)
    raw_exists = any(r.family == "comparison" and _has_raw(r) for _, r in ok)
    if raw_exists:
        keep = [(i, r) for i, r in ok if not (r.family == "comparison" and _is_bar_only(r))]
        late = [(i, r) for i, r in ok if r.family == "comparison" and _is_bar_only(r)]
        ordered = keep + late
        # 被调序的 = 那些原先排在某个含原始点备选之前、现在被挪后的柱备选
        last_raw_pos = max((p for p, (_, r) in enumerate(ok) if _has_raw(r)), default=-1)
        for p, (i, r) in enumerate(ok):
            if r.family == "comparison" and _is_bar_only(r) and p < last_raw_pos:
                moves.append(Problem("bar_before_raw_points", "order", str(i)))
    kept = tuple(r for _, r in ordered)
    return OrderResult(kept, tuple(dropped), tuple(moves), len(kept) < MIN_CANDIDATES)


_SAID_PAIRED = re.compile(
    r"配对|成对|同一批|同一组(?:对象|动物|小鼠|大鼠|样本|病人|患者|受试者|个体)|"
    r"同一(?:只|个|位|名|些)?(?:小鼠|大鼠|动物|对象|样本|病人|患者|受试者|个体)|"
    r"\bpaired\b|\bmatched\b|\bsame\s+(?:subjects?|mice|mouse|rats?|animals?|patients?|participants?|samples?|individuals?|people|donors?)\b",
    re.IGNORECASE,
)
# 话里有任何否定、疑问、条件说法就不算（宁可再问一次，也不把「不要配对」「是否配对？」当成确认，Codex #2839 P1）：
# 否定字 / 疑问字 / 问号一律算，不去分辨它否定的是不是「配对」
_SAID_NOT_PAIRED = re.compile(
    r"[不没非别勿无否吗呢?？]|是否|如果|假如|独立|"
    r"\b(?:no|not|never|without|unpaired|independent|whether|if|instead)\b|n['’]t\b",
    re.IGNORECASE,
)


def said_paired(text: str | None) -> bool:
    """用户亲手打的那句话里肯定地说了「同一批对象 / 配对」（闭集短语，从紧）；话里有任何否定字、疑问（问号、「是否」「吗」、whether / if）
    或「独立」一律不算——宁可再问一次。
    只用来替用户答 `pick_pairing`（维护者 2026-12-13 裁决）；表的形状认不出配对时不生效。"""
    if not text:
        return False
    return bool(_SAID_PAIRED.search(text)) and not _SAID_NOT_PAIRED.search(text)


def _finite_cell(cell: str) -> bool:
    kind, v = adf.parse_cell(cell)
    return kind == "numeric" and v == v


def _pairing_unit(
    values: adf.DataSummary | None, cat: str, ids: list[str], y: str | None = None
) -> str | None:
    """表的形状像配对吗：类别列恰好两个取值、某一个编号列里每个编号在每个取值下至多一行，且至少 `MIN_PAIRS` 个编号两个取值都有。
    给了纵轴列 `y` 时只数那一格是数的行（与 `validate_recipe` 的 `paired_incomplete` 同一口径：问了、答「是」就画得出）。
    像就返回那一列（只用来**问**，绝不当成已确认）；不像 / 有两列都像 = None。"""
    if values is None or not values.rows or cat not in values.columns:
        return None
    ci = values.columns.index(cat)
    yi = values.columns.index(y) if y is not None and y in values.columns else None
    rows = [r for r in values.rows if yi is None or _finite_cell(r[yi])]
    levels = {r[ci].strip() for r in rows if r[ci].strip()}
    if len(levels) != 2:
        return None
    hits = []
    for col in ids:
        if col not in values.columns or col == cat:
            continue
        ui = values.columns.index(col)
        seen: dict[str, set[str]] = {}
        clean = True
        for r in rows:
            u, lv = r[ui].strip(), r[ci].strip()
            if not u or not lv:
                continue
            if lv in seen.setdefault(u, set()):
                clean = False
                break
            seen[u].add(lv)
        if clean and sum(1 for v in seen.values() if v == levels) >= MIN_PAIRS:
            hits.append(col)
    return hits[0] if len(hits) == 1 else None


# --------------------------------------------------------------------------- 确定性备选（不调模型；模型路径的底座）
#: 选择题的稳定码（前端 `errors` 之外的 `dataFigure.question.<码>`）与备选的标题 / 理由码（`dataFigure.candidate.<码>.title|why`）。
#: 后端不写界面文案；这两张表就是前端中英文文案要覆盖的闭集（`tests/test_ai_data_propose.py` 对着 locale 核）。
QUESTION_CODES = (
    "pick_table",
    "pick_value",
    "pick_group",
    "pick_x",
    "pick_design",
    "pick_pairing",  # 表的形状像「同一批对象、两个条件各测一次」：问是不是配对（不猜；懒模式默认「还不确定」= 照独立分组画）
    "pick_unit",
    "pick_sem",  # `SEM depth` 与 `depth` 并列：SEM 是扫描电镜的测量值还是标准误（懒模式默认「还不确定」= 按测量值画）
    "mixed_cells",
)
CANDIDATE_CODES = (
    "field_map",  # 两个空间坐标（或二维参数扫描）+ 每个位置一个数值：用颜色表示数值的平面分布图，带色条、不插值
    "ranking_dots",  # 每个名字恰好一行、名字多于竖向排序图放得下的（31–200 个）：横向排序点图，只画数值最高的几个（缺省 20、最多 30），名字在左
    "ranking_points",  # 每个类别恰好一行、只有一个数值（没有现成误差列）：按值从高到低排好的点图
    "ranking_bar",  # 同上的柱（从 0 起；只在所有值 ≥ 0 时给），排在 `ranking_points` 之后
    "line_err",  # 已汇总的趋势（每个位置一行 + 现成误差列）：点加线，误差线取自误差列
    "bar_err",  # 已汇总的分组：柱（从 0 起）+ 误差线取自误差列；排在 `points_err` 之后
    "points_err",  # 已汇总的分组（每个类别一行 + 现成误差列）：一个类别一个点，误差线取自误差列
    "points_mean",
    "box_points",
    "violin_points",
    "ecdf_groups",
    "bar_error",
    "line_points",
    "line_band",
    "line_units",
    "km_curve",  # 逐个个体记录的生存表（`event_table`）：算 Kaplan–Meier 曲线，排最前
    "step_line",  # 已经算好的生存率表（`survival_columns`）：阶梯线，排最前
    "trend_facets",  # 几个纵轴列单位不同 / 有的是 [0, 1] 的比例：上下分格、共用横轴（`panel_columns`）
    "paired_lines",  # 用户确认是同一批对象、两个条件各测一次：每个对象一条连线（`Confirmed.design == "paired"`）
    "stacked_bar",  # 每行是一个整体、几列是它的组成部分（`composition_columns`）：堆叠柱，排最前
    "grouped_bar",  # 同一批部分并排的柱（堆叠柱中间的段难比较时用）
    "scatter_identity",  # 两列是同一个量（`same_quantity`）：等比例散点 + y = x 参考线，排最前
    "scatter_fit",
    "scatter",
    "hist",
    "ecdf",
    "density",
    "box_points_single",
    "heatmap",
    "heatmap_corr",  # 方阵热图（ADR 0178 修订 2026-12-17）：相关系数矩阵
    "heatmap_square",  # 其他方阵
    "peak_fit",  # 原始、背景、包络线、各个峰都在表里（`peak_fit_columns`）：排最前
    "peak_fit_raised",  # 同上，峰列不含背景、画的时候叠到背景上
    *special_mod.SPECIALS,  # 列名写明角色的专业图（`ai_data_special.readings`）：排最前，饼图排最后
    "forest",  # 每行一个估计值 + 现成的置信区间（`interval_columns`）：森林图，排最前
)
#: 备选为空时的原因码（`Candidates.reasons`；备选被护栏剔除的原因另在 `dropped` 里，用 `REJECTIONS` 的码）
NOTHING_REASONS = (
    "no_usable_table",
    "interval_source_conflict",  # 效应量或区间需核对，不能用 P 值代替
    "value_column_mixed",  # 每一列要么文字太多、要么数值太少（`numeric_like`），没有能当数值的列
    "table_not_found",
    "no_numeric_column",
    "matrix_unsupported",
    "no_renderable_family",
    "all_candidates_rejected",
    "group_units_differ",  # 分组列水平很多、缺省要画的几个水平各用各的单位：先请用户自己选要画哪几个（`group_levels.mode == "unselected"`），不默认画「峰值最高的几个」
    "x_not_categorical",  # 点名的横轴是文字列、却当不了类别横轴（每名多行的长表、取值多于一张图放得下的）：不去另挑数值 / 日期当横轴，如实说画不出
    "x_serial_like",  # 点名的横轴每行一个名字、名字多于竖向排序图放得下的，但像编号（`adf.serial_like`）：按数值排序会打乱编号的顺序，不出横向排序点图
    "rank_too_many_labels",  # 点名的横轴每行一个名字、名字超过 `adf.MAX_MANY_LEVELS` 个（响应带 `params.max`）：一张图放不下
    "too_few_points",  # 整张表的数据行数少于 `MIN_POINTS`（响应带 `params.n`）；用户确认「仍要画」（`picks.few_points == "draw"`）就照常出备选
)
#: 一个选择题最多给几个列选项（不含「不确定」）
MAX_OPTIONS = 4
#: 选表的选择题最多列几张表（超出的用一句话点名列）
MAX_TABLE_OPTIONS = 8


@dataclass(frozen=True)
class Option:
    """选择题的一个选项：`code` 是文案码，`params` 是文案里的插值（文件名、列名、行数…），`answer` 是用户选它时前端原样并进
    下一次请求 `answers` 的键值（后端只认自己出过的键）。"""

    code: str
    params: dict
    answer: dict
    free_text: bool = False  # 前端据此显示输入框（用户用文字说明怎么办）

    def to_dict(self) -> dict:
        out = {"code": self.code, "params": dict(self.params), "answer": dict(self.answer)}
        if self.free_text:
            out["free_text"] = True
        return out


@dataclass(frozen=True)
class NeedsChoice:
    """决定科学含义的一件事只能由用户定：给 2–4 个选项（选表最多 `MAX_TABLE_OPTIONS`）和可选的「不确定」。「不确定」一定有
    安全的默认（每个问题的默认写在 `default_candidates` 的列角色定义里），所以任何回答都能继续走下去，不会卡死。"""

    question_code: str
    options: tuple[Option, ...]
    unsure: Option | None = None

    def to_dict(self) -> dict:
        return {
            "question_code": self.question_code,
            "options": [o.to_dict() for o in self.options],
            "unsure": self.unsure.to_dict() if self.unsure else None,
        }


#: 预览最多几行、单格文字最多显示多少字
MIXED_PREVIEW_ROWS = 5
MIXED_TEXT_SHOWN = 40


@dataclass(frozen=True)
class MixedCells:
    """数值列里夹着少量文字：**先问用户怎么处理**，不静默只画数值行。`columns` 一次列出这次画图用到的所有这样的列：
    `{column, non_numeric, rows, preview: [{row, text, others, extract}], more, options}`——`row` 是文件里的行号（表头算第 1 行，
    XLSX 是表内行号），`others` 是同一行其它用到的列的值，`extract` 是选「取数字部分」后这一格会得到的值（取不出 = None）；
    选项 `skip` / `extract` / `describe`（`free_text`），`answer` 原样并进下一次请求的 `answers.cells`。"""

    columns: tuple[dict, ...]
    question_code: str = "mixed_cells"
    identified_axes: bool = False  # 只在默认跳过缺值后已验证首图时使用，不进入提问载荷

    def to_dict(self) -> dict:
        return {"question_code": self.question_code, "columns": [dict(c) for c in self.columns]}


def _shown(text: str) -> str:
    t = text.strip()
    return t if len(t) <= MIXED_TEXT_SHOWN else t[: MIXED_TEXT_SHOWN - 1] + "…"


def mixed_cells_question(
    values: adf.DataSummary, cols: list[str], context: tuple[str, ...]
) -> MixedCells:
    """为 `cols` 里每一列做预览（最多 `MIXED_PREVIEW_ROWS` 行，超出写 `more`）。`context`：这次画图用到的其它列（预览里同行带出它们的值）。"""
    out = []
    for col in cols:
        i = values.columns.index(col)
        c = values.per_column[col]
        hits = [(n, r) for n, r in enumerate(values.rows) if adf.parse_cell(r[i])[0] == "text"]
        preview = []
        for n, r in hits[:MIXED_PREVIEW_ROWS]:
            got, _, _ = adf.apply_cells(["c"], [[r[i]]], [("c", "extract", {}, "skip")])
            ext = got[0][0]
            preview.append(
                {
                    "row": values.row_number(n),
                    **({"file": src} if (src := values.row_source(n)) is not None else {}),
                    "text": _shown(r[i]),
                    "others": {
                        o: _shown(r[values.columns.index(o)])
                        for o in context
                        if o != col and o in values.columns
                    },
                    "extract": float(ext) if ext != "" else None,
                }
            )
        out.append(
            {
                "column": col,
                "non_numeric": len(hits),
                "rows": c.numeric + c.text_count,
                "preview": preview,
                "more": max(0, len(hits) - MIXED_PREVIEW_ROWS),
                "options": [
                    Option("skip", {}, {"cells": {col: {"mode": "skip"}}}).to_dict(),
                    Option("extract", {}, {"cells": {col: {"mode": "extract"}}}).to_dict(),
                    Option(
                        "describe", {}, {"cells": {col: {"mode": "describe"}}}, free_text=True
                    ).to_dict(),
                ],
            }
        )
    return MixedCells(tuple(out))


@dataclass(frozen=True)
class CandidateVariant:
    """合画里成对的两种画法的标记：`split` = 按文件上色、再按文件内的那一列（`column`）拆开；`by_file` = 只按文件比较。
    长在候选自己身上（不旁挂在 `id(配方)` 上，#2179）：`replace(cand, recipe=…)` 换配方时标记自然跟着走。"""

    kind: str
    column: str | None = None

    def to_dict(self) -> dict:
        return {"kind": self.kind, **({"column": self.column} if self.kind == "split" else {})}


@dataclass(frozen=True)
class Reading:
    """备选是按哪一种理解画的：`code` ∈ `READINGS`（`groups` 每列是一组 / `columns` 按列选横轴纵轴 / `first_result` 第一列是结果 /
    `sem_error` 名字有歧义的 SEM 列是标准误）；
    `answers` = 用户点它时该换成的回答（空 = 去掉列角色的回答，回到规则默认）。"""

    code: str
    answers: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"code": self.code, "answers": dict(self.answers)}


@dataclass(frozen=True)
class Candidate:
    """一个备选：配方（已过 `validate_recipe`）+ 标题 / 理由文案码（`CANDIDATE_CODES`）。排在第一的就是推荐。
    `variant` 只在合画成对出现时有（见 `CandidateVariant`），其余一律 None。
    `reading`：这一张是按**另一种理解**画的（`Reading`），其余 None。
    `quantity`：几个指标分开画时（`_each_quantity`）这一张画的是哪个指标，其余 None。"""

    code: str
    recipe: FigureRecipe
    variant: CandidateVariant | None = None
    reading: Reading | None = None
    quantity: str | None = None
    #: 由核对过的分段、独立坐标或计数表生成。只标在这张候选上，不写入配方。
    identified_axes: bool = False


@dataclass(frozen=True)
class Candidates:
    """`items` 为空 = 这张表现在画不出（`reasons` 是 `NOTHING_REASONS` 里的码，`dropped` 是被护栏剔除的备选与原因）。
    `confirmed` 是实际生效的已确认事实（用户只有一个编号列时「重复测量」自动落到它上面）。"""

    table: str
    sheet: str | None
    items: tuple[Candidate, ...]
    dropped: tuple[Dropped, ...] = ()
    reasons: tuple[str, ...] = ()
    confirmed: Confirmed = field(default_factory=Confirmed)
    #: 这次实际用的列角色与每个角色可换成的列（`{x, y: [..], group, facet, unit, options: {x, y, group}}`）；还没走到列角色那一步就是 None
    roles: dict | None = None
    #: `reasons` 里原因码的插值（目前只有 `too_few_points` 的 `{"n": 行数}`）；没有 = 空
    params: dict = field(default_factory=dict)


def _with_identified_axes(out: Candidates) -> Candidates:
    """记住实际采用的首选。识别失败退回普通表、或后来首位换了另一张，都不影响模型判断。"""
    if not out.items:
        return out
    first, *others = out.items
    return replace(out, items=(replace(first, identified_axes=True), *others))


def _is_id_like_col(s: adf.DataSummary, col: str) -> bool:
    return col in s.id_like


def _usable_table(t: adf.TableEntry) -> bool:
    s = t.summary
    n = s.row_count if s.row_count is not None else len(s.rows)
    return n >= 1 and any(numeric_like(s.per_column[c]) and c not in s.id_like for c in s.columns)


def _table_option(t: adf.TableEntry) -> Option:
    s = t.summary
    rows = s.row_count if s.row_count is not None else len(s.rows)
    params = {"file": t.path, "rows": rows, "groups": len(s.groups)}
    answer = {"table": t.path}
    if t.sheet is not None:
        params["sheet"] = t.sheet
        answer["sheet"] = t.sheet
    return Option("table_sheet" if t.sheet is not None else "table", params, answer)


def _col_options(key: str, cols: list[str], s: adf.DataSummary) -> tuple[Option, ...]:
    return tuple(
        Option("column", {"column": c, "kind": s.per_column[c].kind}, {key: c})
        for c in cols[:MAX_OPTIONS]
    )


def _unsure(key: str) -> Option:
    return Option("unsure", {}, {key: "unsure"})


def pick_table(
    profile: adf.FolderProfile, table: str | None, sheet: str | None, hint: str | None
) -> adf.TableEntry | NeedsChoice | str:
    """选表：指名的表（`table` + 可选 `sheet`）；没指名且只有一张可用表就用它；多张 → 选择题（每张一句人话）；`hint` 里按词点名
    了唯一一张表的文件名或工作表名也算指名。返回表 / 选择题 / 原因码（`no_usable_table` / `table_not_found`）。"""
    if table is not None:
        hits = [
            t for t in profile.tables if t.path == table and (sheet is None or t.sheet == sheet)
        ]
        if not hits:
            return "table_not_found"
        if len(hits) > 1:  # 同一个 XLSX 的多张工作表又没指名工作表：先问是哪一张
            return NeedsChoice(
                "pick_table", tuple(_table_option(t) for t in hits[:MAX_TABLE_OPTIONS])
            )
        return hits[0]
    usable = [t for t in profile.tables if _usable_table(t)]
    shown = [t for t in usable if not t.hidden] or usable
    if not shown:
        mixed = any(
            c.kind == "mixed" for t in profile.tables for c in t.summary.per_column.values()
        )
        return "value_column_mixed" if mixed else "no_usable_table"
    if len(shown) == 1:
        return shown[0]
    if hint:
        names = [Path(t.path).name for t in shown] + [t.sheet for t in shown if t.sheet]
        named = adf._mentioned(hint, names)
        if named:
            hit = [t for t in shown if Path(t.path).name == named[0] or t.sheet == named[0]]
            if len(hit) == 1:
                return hit[0]
    return NeedsChoice("pick_table", tuple(_table_option(t) for t in shown[:MAX_TABLE_OPTIONS]))


@dataclass(frozen=True)
class _Roles:
    ys: tuple[str, ...]  # 数值列（trend 可多个，其余只用第一个）
    cats: tuple[str, ...]  # 分组列（非编号）
    x_ord: str | None  # 有序数值 / 日期 x（None = 没有或有歧义）
    x_numeric: bool  # x_ord 是数值（不是日期）：relationship 才可用
    #: 每个角色此刻**可换成**哪些列（给界面做下拉；换了就把列名放进 `picks` 重出）：`y` 数值列、`group` 分组列（含整数编码列）、`x` 有序横轴候选
    options: dict = field(default_factory=dict)
    #: `cats` 里被点名、按类别用的整数编码列（配方的 `numcat` 来源）；没人点名 = 空
    numcat: tuple[str, ...] = ()
    #: 「把这几列当分组」（`FigureRecipe.stack`）：被点名的宽表列（表里的列顺序）；这时 `ys` 就是它们（真列名）、`cats` 空、没有横轴。没有 = 空
    stack: tuple[str, ...] = ()
    #: 被点名的「水平很多的分组列」（`subset_pick_ok`；配方的 `keep_column` 来源）：它在 `cats` 的最前面。没人点名 = None
    subset: str | None = None
    #: 用户 / 模型点名（`picks.x`）却没被采用的横轴：`(原因, 列名)`，原因 `id_like`（编号列）/ `single_valued`（整列同一个取值）。`default_candidates` 把它记进 `dropped`
    #: （`x_not_usable`），响应里说清楚，不再静默忽略
    x_rejected: tuple[tuple[str, str], ...] = ()
    #: 点名的文字横轴（`x_text_pick`）不在可当分组 / 类别的列里（取值太多、名字像编号，或是「每行一个名字」的标签列）：先不挑别的横轴，
    #: 出完备选后若没有任何一个备选真用到它（做横轴 / 分组），`default_candidates` 如实说画不出（`x_not_categorical`）。没有 = None
    x_text_unplaced: str | None = None
    #: 有序横轴是凭什么定下的（`X_BASIS` 里的码；界面按码说一句「横轴采用……」）。没有有序横轴、或说不出来 = None。
    #: 点名一律记 `picked_user`（后端分不出用户还是读懂数据点的，界面用自己记的 `autoPicks` 把 AI 套用的改成 `picked_ai`）
    x_basis: str | None = None


def _stack_roles(entry: adf.TableEntry, hint: str | None, picks: dict) -> _Roles | None:
    """`picks.y` 给了多列、而最终**没有有序横轴**，且这几列客观上能「当分组」（`stack_ok`）→ 角色落成「列当分组」；否则 None（交给原有的规则）。
    **只有点名才进**（规则从不自己用）。不支持的情形一律返回 None、回到规则结果：合画（合成的文件列才是主分组）、大表、有文字分组列（「列当分组再分组」）、
    点名了分组列、整数编码的分组点名、有序横轴存在（`picks.x` 点名了它，或没说 `none` 而除这几列外还有日期 / 数值列——此时仍是每列一条线的趋势类）。
    点名的横轴是文字列（`x_text_pick`）时也不进（ADR 0178 修订 2026-12-04 的补漏）：文字横轴只能当类别横轴，交给 `_resolve_roles_raw` 照 #2571 的规则处理
    （当类别轴画，或如实说画不出 `x_not_categorical`），不能在这里被悄悄丢掉、退成「几列各自的分布」。
    类别顺序 = 表里的列顺序（不是点名的顺序）。"""
    p = picks.get("y")
    s = entry.summary
    if x_text_pick(s, picks.get("x")) is not None:
        return None
    if (
        not isinstance(p, list)
        or not all(isinstance(c, str) for c in p)
        or getattr(entry, "merge", None) is not None
        or not stack_ok(s, p)
    ):
        return None
    gp = picks.get("group")
    if isinstance(gp, str) and gp not in ("none", "unsure"):
        return None
    ids = set(s.id_like)
    cols = s.columns
    if any(c in s.groups and c not in ids for c in cols):  # 有文字分组列
        return None
    ys = [c for c in cols if c in p]
    xs = [
        c
        for c in cols
        if c not in ys
        and c not in ids
        and (s.per_column[c].kind == "date" or numeric_like(s.per_column[c]))
    ]
    if xs and picks.get("x") != "none":
        return None
    options = {
        "y": [c for c in cols if numeric_like(s.per_column[c]) and c not in ids],
        "group": [c for c in cols if c in s.numcat and c not in ys],
        "x": [*xs, *text_x_options(s)],
    }
    return _Roles(tuple(ys), (), None, False, options, (), tuple(ys))


def _structural_x(s: adf.DataSummary, cols: list[str]) -> str | None:
    """没人说横轴是谁时，结构上认得出的那一列（`cols` = 可当横轴的列，表里的列顺序；次序与 `_resolve_roles_raw` 的默认相同）：
    日期 > 等距网格 > `design` 线索 > 宽表第一列；都没有 = None（不按位置猜）。"""
    dates = [c for c in cols if s.per_column[c].kind == "date"]
    if dates:
        return dates[0]
    dz = _effective_design(s)
    gx = _grid_pick(s, cols, dz)
    if gx is not None:
        return gx[0]
    ranked = [c for c in cols if _design_rank(s, c, dz) is not None]
    if ranked:
        return min(ranked, key=lambda c: _design_rank(s, c, dz))
    return cols[0] if s.layout == "wide" and cols and cols[0] == s.columns[0] else None


#: 话里说的是**两列之间的关系**（散点），不是两条线：只用来让「点名两列」保持「第一列对第二列」，不凭它认任何角色
_PAIR_WORDS = re.compile(r"correlat|scatter|relationship|相关|散点|关系", re.I)


def _hint_picks(s: adf.DataSummary, hint: str | None, picks: dict) -> dict:
    """把整句话里点名的列落成 `picks` 的形状（**只补没有的键**，用户 / 模型给的 `picks` 一律优先），交给同一套校验：

    * 横轴：话里明说的那一列（`ai_data_figure._x_from_phrase`），得是日期 / 数值列（文字列仍走分组 / 类别横轴的既有规则）；
    * 纵轴：点名的数值列去掉横轴，**两列以上就一起当纵轴**（`multi_y_ok`：同单位、至多 `MULTI_Y_MAX` 列）。没明说横轴时先认结构上的横轴
      （`_structural_x`）——它也被点名了就是横轴，不算纵轴；结构上也认不出、或说的是两列的相关（`_PAIR_WORDS`）就不补，走原来的「第一列对第二列」；
    * 明说了横轴、而几列不能同轴（单位不同、太多）：横轴照认，纵轴只取点名的第一列，不再拿第二列去当横轴。"""
    if not hint or s.layout == "matrix":
        return picks
    plottable = [
        c
        for c in s.columns
        if c not in s.id_like and (s.per_column[c].kind == "date" or numeric_like(s.per_column[c]))
    ]
    # 整列一个值的列当不了横轴，但点名要画的仍是一条线（恒为 1 的对照）：只在挑横轴时排除，不从纵轴里悄悄丢掉
    usable = [c for c in plottable if not single_valued(s, c)]
    out = dict(picks)
    px = picks.get("x")
    x = adf._x_from_phrase(hint, s.columns)
    x = x if x in usable else None
    if x is not None and "x" not in picks and x not in _as_list(picks.get("y")):
        out["x"] = x
    if "y" in picks or x_text_pick(s, px) is not None or px == "none":
        return out
    axis = px if px in usable else x
    named = [c for c in adf._mentioned(hint, s.columns) if c in plottable and c != axis]
    ys = [c for c in named if s.per_column[c].kind != "date" and c != picks.get("group")]
    # 误差列 / 样本量列与测量值一起被点名（`plot mean and sd over dose`）：它们说的是误差线，不是另外几条线
    aside = {*error_columns(s), *sample_size_columns(s)}
    ys = [c for c in ys if c not in aside] or ys
    if axis is None:
        axis = _structural_x(s, [c for c in usable if not _counter_col(s, c)])
        if axis is None or len(named) < 2:
            return out
        if axis in named:
            out["x"] = axis
            ys = [c for c in ys if c != axis]
        elif len(ys) < 2 or not multi_y_ok(s, ys) or (len(ys) == 2 and _PAIR_WORDS.search(hint)):
            return (
                out  # 没说横轴、这几列又不能同轴，或说的就是两列之间的关系：照旧「第一列对第二列」
            )
    if ys:
        out["y"] = ys if len(ys) >= 2 and multi_y_ok(s, ys) else ys[0]
    return out


def _as_list(v) -> list:
    return v if isinstance(v, list) else [v]


def _resolve_roles(
    entry: adf.TableEntry, hint: str | None, picks: dict
) -> _Roles | NeedsChoice | str:
    picks = _hint_picks(entry.summary, hint, picks)
    stacked = _stack_roles(entry, hint, picks)
    if stacked is not None:
        return stacked
    res = _resolve_roles_raw(entry, hint, picks)
    if isinstance(picks.get("y"), list) and isinstance(res, _Roles) and len(res.ys) > 1:
        # 多列纵轴只在有有序横轴（趋势类每列一条线）时才用：分布 / 比较类配方只画第一列（`default_candidates` 的 `[y]`），
        # `roles.y` 报三列而图里只有一列 = 悄悄丢列。没有横轴就当没给这个 pick，回到规则结果
        if (res.x_ord is None or picks.get("y") != list(res.ys)) and not _multi_rank_pick(
            entry.summary, res, picks
        ):
            return _resolve_roles_raw(entry, hint, {k: v for k, v in picks.items() if k != "y"})
    return res


def _multi_rank_pick(s: adf.DataSummary, res: _Roles, picks: dict) -> bool:
    """点名了文字横轴（`x_text_pick`）又点名了 2–`RANK_MULTI_MAX` 个同量纲数值列（`multi_y_ok` 已把关，`res.ys` 就是点名的那几列、顺序不变）、没有分组列、没有有序横轴、
    表里没有名字在说「我是误差量」的列（有现成误差列的表是 `points_err` / `bar_err` 的事，第二期不碰）：保留多列纵轴，交给 `default_candidates` 判「每个名字一行」
    （判不成立时它退回这里从前的做法：当没给 `picks.y`、只画一列）。**只有点名才进**：没点名文字横轴的多列纵轴仍是「几列当分组」（`_stack_roles`），规则不自己去挑多列。"""
    return (
        x_text_pick(s, picks.get("x")) is not None
        and picks.get("y") == list(res.ys)
        and 2 <= len(res.ys) <= RANK_MULTI_MAX
        and res.x_ord is None
        and not res.cats
        and not res.stack
        and not error_columns(s)
    )


def _error_term(s: adf.DataSummary, name: str) -> str | None:
    """有原文误差声明的按声明，同一逻辑供误差选项和配方使用。"""
    if name in dict(s.stated_errors):
        if s.sections == "followup":
            return "ci"
        if s.sections == "treatments":
            return "sd"
        if s.sections == "reported":
            return name.rpartition(adf.LAYER_SEP)[2].lower()
        others = [o for o in s.columns if o != name]
        if adf.ambiguous_sem(name, others) is not None:
            return "sem"  # 名字有歧义，已说明是误差：那就是标准误
        return adf.error_kind(name, others) or "unknown"
    return adf.error_kind(name, [o for o in s.columns if o != name])


def error_columns(s: adf.DataSummary) -> dict[str, str]:
    """名字在说「我是误差量」的数值列 → 哪一种（`adf.error_kind`）。规则不把它们当测量值 / 横轴去画（sciviz G-053：误差量不是观测）。"""
    return {
        c: kind
        for c in s.columns
        if numeric_like(s.per_column[c]) and (kind := _error_term(s, c)) is not None
    }


#: `answers.sem`：名字有歧义的 SEM 列（`adf.ambiguous_sem`）是什么。`measure` 另一组测量值 / `error` 标准误 / `unsure` 不确定（按测量值画）
SEM_ANSWERS = ("measure", "error", "unsure")


def ambiguous_sem_columns(s: adf.DataSummary) -> tuple[tuple[str, str], ...]:
    """名字分不清是扫描电镜测量值还是标准误的数值列 → `((那一列, 它旁边的测量列), …)`；已说明是误差的不在内。"""
    stated = dict(s.stated_errors)
    nums = [c for c in s.columns if numeric_like(s.per_column[c])]
    return tuple(
        (c, mate)
        for c in nums
        if c not in stated
        and (mate := adf.ambiguous_sem(c, [o for o in s.columns if o != c])) in nums
    )


def with_sem_errors(s: adf.DataSummary) -> adf.DataSummary:
    """用户说明了 SEM 是标准误：把有歧义的那几列记成已说明的误差列，之后与 `depth SEM` 走同一条路。"""
    found = ambiguous_sem_columns(s)
    return replace(s, stated_errors=(*s.stated_errors, *found)) if found else s


def profile_with_sem_errors(profile: adf.FolderProfile, entry: adf.TableEntry) -> adf.FolderProfile:
    """`with_sem_errors` 落到文件夹概览里的那一张表（列角色与校验读的是概览里的摘要）。"""
    fixed = replace(entry, summary=with_sem_errors(entry.summary))
    return replace(profile, tables=tuple(fixed if t is entry else t for t in profile.tables))


#: 话里明说要误差线 / 标准误的写法。单说「误差」不算（「看看测量误差」「评估误差」）
_SEM_TERM = r"(?:误差[棒线]|标准误)"
_SEM_TERM_EN = r"(?:error[\s\-]*bars?|standard\s+errors?)"
_SEM_SAID_ERROR = re.compile(rf"{_SEM_TERM}|\b{_SEM_TERM_EN}\b", re.I)
#: 否定按词组认，只管紧挨着的误差棒类词：中间只许动词、量词这些虚的成分，或「图例和 / legend or」这样的并列。
#: 「分别」「区别」「组别」里的「别」不算；「不要图例只要误差棒」否定的是图例。「不是标准误」也按否定认。
#: 双重否定（「不能没有」「do not omit」）不另认，落到不表态：默认按测量值画，另给换回卡。
#: 虚词的各个写法不许能拼出彼此（有了「加」「上」就不列「加上」），否则长串会指数级回溯
_SEM_NOT_ZH = (
    r"(?:不要|不想|不用|不需要|无需|不必|不带|不加|不画|不显示|不含|不标|没有|去掉|去除|删掉|删除|取消"
    r"|隐藏|关掉|关闭|不是|并非|算不上"
    r"|(?<![分区特类级个性识鉴辨告差组])别|无)"
)
_SEM_FILL_ZH = (
    r"(?:\s|再|把|给(?:它们?|每[个组条][点线]?)?|在[^，。；,.;、在上中里]{0,4}[上中里]|添加|标注|绘制|显示|什么|这种"
    r"|画|加|带|要|放|标|出|上|任何|所有|全部|这些|那些|这个|的|了|掉)*"
)
_SEM_NOT_EN = (
    r"(?:\bno\b|\bnot\b(?!\s+(?:only|just)\b)|\bwithout\b|\b(?:don|isn|aren)['’]?t\b|\bnever\b|\bremove\b"
    r"|\bomit\b|\bhide\b|\bexclude\b|\bskip\b|\bdisable\b|\bleave\s+out\b|\bturn\s+off\b)"
)
_SEM_FILL_EN = (
    r"(?:\s+(?:add|adding|show|showing|draw|drawing|include|including|plot|plotting|display|put|need|want|for|to"
    r"|any|a|an|the|these|those|all|of|sem|vertical|horizontal))*"
)
_SEM_SAID_NOT = re.compile(
    rf"{_SEM_NOT_ZH}{_SEM_FILL_ZH}(?:[\u4e00-\u9fff]{{1,4}}?(?:和|与|或|及))?{_SEM_TERM}"
    rf"|{_SEM_TERM}(?:就|也|都|请|可以|先|\s)*"
    r"(?:不要|不用|不必|去掉|去除|删掉|隐藏|关掉|关闭|不画|不加|不显示|不需要)(?:了|吧)?"
    r"(?=$|[\s，。；,.;、!！?？])"
    rf"|{_SEM_NOT_EN}{_SEM_FILL_EN}(?:\s+\w+\s+n?or)?\s+{_SEM_TERM_EN}"
    rf"|{_SEM_TERM_EN}\s+(?:(?:are|is)\s+)?(?:not\s+(?:needed|required|necessary)|off\b)",
    re.I,
)


def said_sem_error(hint: str | None) -> bool:
    """那句话里明说了要误差线 / 标准误，且没有否定。"""
    return bool(hint and _SEM_SAID_ERROR.search(hint) and not _SEM_SAID_NOT.search(hint))


def _sem_question(s: adf.DataSummary, hint: str | None, picks: dict) -> NeedsChoice | None:
    """有歧义的 SEM 列先问清楚。已回答、点名要画这一列（选了它，或话里写了它的列名）时不问。"""
    if picks.get("sem") in SEM_ANSWERS:
        return None
    asked = {*_as_list(picks.get("y")), picks.get("x"), *adf._mentioned(hint or "", s.columns)}
    found = [(c, mate) for c, mate in ambiguous_sem_columns(s) if c not in asked]
    if not found:
        return None
    column, mate = found[0]
    return NeedsChoice(
        "pick_sem",
        (
            Option("sem_measure", {"column": column}, {"sem": "measure"}),
            Option("sem_error", {"column": column, "measure": mate}, {"sem": "error"}),
        ),
        _unsure("sem"),
    )


def _layer_companions(s: adf.DataSummary) -> list[str]:
    """分层表头里与误差列同组、只是附带统计的数值列：样本量、P 值；误差列配上了测量列时，同组其余的（计数）列也算。"""
    errs = error_columns(s)
    groups = {e: at[0] for e in errs if (at := adf.layer_of(e)) is not None}
    if not groups:
        return []
    owners = _owners(s, set(s.id_like))
    owned = {head: owners[e] for e, head in groups.items() if owners[e] is not None}
    out = []
    for c in s.columns:
        at = adf.layer_of(c)
        if at is None or c in errs or at[0] not in groups.values():
            continue
        if not numeric_like(s.per_column[c]) or c in owners.values():
            continue
        if adf.layer_stat_leaf(at[1]) or (at[0] in owned and c in s.numcat):
            out.append(c)
    return out


def _owners(s: adf.DataSummary, skip: set[str]) -> dict[str, str | None]:
    """每个误差列 → 它修饰的测量列（认不准 = None）；测量列池 = 数值列去掉 `skip`。名字规则是 `adf.error_match`（与 `error_kind` 同一份）。"""
    errs = error_columns(s)
    measures = [c for c in s.columns if numeric_like(s.per_column[c]) and c not in skip | set(errs)]
    out: dict[str, str | None] = {}
    stated = dict(s.stated_errors)
    for e in errs:
        if e in stated:
            out[e] = stated[e]
            continue
        _kind, partners = adf.error_match(e, [o for o in s.columns if o != e])
        if adf.stated_mean_error(e, [o for o in s.columns if o != e]) and len(partners) != 1:
            out[e] = None  # 没有同层同单位的唯一均值，不借别组的量，也不退回任一数值列
            continue
        if len(partners) > 1 and adf.layer_of(e) is not None:
            # 同一组里还有计数列（「Class B、n、Plants、SE」）：去掉整数编码的列（`numcat`）后恰好剩一列，它就是测量值；否则照旧不猜
            partners = [p for p in partners if not adf.bin_center(p)] or partners
            if len(partners) > 1:
                partners = [p for p in partners if p not in s.numcat] or partners
        if partners:
            out[e] = partners[0] if len(partners) == 1 and partners[0] in measures else None
        elif adf._cjk_error_core(e):
            # 已写明修饰哪个测量量，但表里没有搭档；不能降级为通用误差列。
            out[e] = None
        elif adf._layer_error(e, [o for o in s.columns if o != e])[0]:
            # 分组表头下的误差列只修饰同一组的列；组里没有测量值就不配，不借别组的。
            out[e] = None
        elif len(measures) == 1:
            # 唯一的「测量列」若叫 n / count，多半是样本量、误差列修饰的是别的列（`group, value, sd, n` 里 `value` 被当横轴 / 标签时）：不猜
            only = measures[0]
            out[e] = None if only.strip().lower() in SAMPLE_SIZE_NAMES else only
        else:
            means = [m for m in measures if adf._MEAN_WORDS & set(adf._name_tokens(m))]
            out[e] = means[0] if len(means) == 1 else None
    return out


def sample_size_columns(s: adf.DataSummary) -> list[str]:
    """样本量列：名字恰好是 `n` / `count`（不分大小写）的数值列，**且表里有一个误差列明确配着另一列**（把它们也算进测量列池再配对）——已汇总的表
    `group, mean, sd, n` 里的 `n` 是每个均值背后的样本数，不是测量值也不是横轴。`n` / `count` 自己就是某个误差列的配对对象（`group, count, sd`）、
    或配对有歧义（`group, value, sd, n`、`time, count, sd`）时它仍是普通数值列，规则不动它。分层表头里与误差列同组的样本量 / P 值 / 计数列
    （`_layer_companions`）也在内。"""
    layered = _layer_companions(s)
    cands = [
        c
        for c in s.columns
        if (c.strip().lower() in SAMPLE_SIZE_NAMES or conventions.count_or_p(c))
        and numeric_like(s.per_column[c])
    ]
    if cands and any(
        adf._MEAN_WORDS & set(adf._name_tokens(c)) and numeric_like(s.per_column[c])
        for c in s.columns
        if c not in cands
    ):  # 表里另有一列写明是均值：误差列夹着「-」认不成数值时也一样
        # 自己带着误差列的计数（`count`、`count_sd`）是测量值，不因为另有一列均值就不画
        own = set(_owners(s, set(s.id_like)).values())
        return layered + [c for c in cands if c not in layered and c not in own]
    if not cands or not error_columns(s):
        return layered
    owners = _owners(s, set(s.id_like))
    if not any(o is not None and o not in cands for o in owners.values()):
        return layered
    taken = {o for o in owners.values() if o is not None}
    return layered + [c for c in cands if c not in taken]


def error_owners(s: adf.DataSummary, axes: tuple[str, ...] = ()) -> dict[str, str | None]:
    """每个误差列（`error_columns`）→ 它修饰的测量列；**认不准就是 None（不猜）**：

    * 名字里的误差词有它修饰的那一列（`mass_sd` ↔ `mass`、`response_sem` ↔ `mean_response`、`sem` ↔ 名字带 `mean` / `avg` 的列）：恰好一个、且是测量列才算；多个 = None；
    * 光秃秃的 `sd` / `sem` / `err` / 中文词：表里（去掉误差列、样本量列、编号列和 `axes`）恰好一个数值测量列就是它；多个时只认名字带
      `mean` / `avg` / `average` 的那一列，不唯一 = None。

    `axes`：这次画图里不是测量值的列（有序横轴等）；列角色还没定时传空。"""
    owners = _owners(s, {*sample_size_columns(s), *s.id_like, *axes})
    # 名字找到搭档不代表原始误差值能直接用在这条轴上。单位不一致时不换算、不改配其它列。
    return {
        error: owner if owner is not None and adf.error_units_compatible(error, owner) else None
        for error, owner in owners.items()
    }


def paired_error(s: adf.DataSummary, y: str, axes: tuple[str, ...] = ()) -> str | None:
    """测量列 `y` 配着的误差列（名字规则同 `adf.error_kind`，见 `error_owners`）；**同一个测量列有不止一个误差列、或配对有歧义 = None**（宁可不画，不猜）。
    sciviz G-053：误差列是误差量、不是观测——这一对关系只用来「把现成的误差画成误差线」，不放宽哪一列算误差列。"""
    mine = [e for e, owner in error_owners(s, axes).items() if owner == y]
    # 同时有 SD 与 SEM 两列时，说明了用哪一列就用哪一列
    mine = [e for e in mine if (e, y) in s.stated_errors] or mine
    return mine[0] if len(mine) == 1 else None


def error_kind_of(s: adf.DataSummary, err: str) -> str:
    """误差列名字说的是哪一种（`ERR_KINDS`）；名字没说（`unknown`）或认不出都记 `unknown`——**绝不当成 SD**。"""
    kind = _error_term(s, err)
    return ERR_KIND_OF_NAME.get(kind or "", "unknown")


#: 默认横轴的偏好次序（越小越先）：日期 > 块内严格递增、块间重置 > 整列按行不减 > 少量重复水平
_DESIGN_RANK = {"date": 0, "block": 1, "monotone_levels": 2, "levels": 3}

#: 横轴依据码（`_Roles.x_basis` / 响应 `roles.x_basis`，发布后不得改名；前端 `dataBasis` 按码翻译）
X_BASIS = (
    "wide_first",
    "grid",
    "grid_named",
    "design_block",
    "design_levels",
    "date",
    "picked_user",
    "picked_ai",
)
#: 等距网格列的名字闭集（规范化后逐字相等，或后面接单位后缀：`time_h`、`conc_uM`）。**只给等距网格列加分**，单凭名字什么都不认（ADR 0178 修订 2026-12-09，维护者裁决：允许）
GRID_NAMES = frozenset(
    {
        "time",
        "t",
        "hour",
        "h",
        "min",
        "s",
        "day",
        "week",
        "date",
        "dose",
        "conc",
        "concentration",
        "temp",
        "temperature",
        "wavelength",
        "wavenumber",
        "x",
    }
)
_GRID_NAME_SPLIT = re.compile(r"[\s_(\[（/]+")


def grid_named(col: str) -> bool:
    """列名是不是 `GRID_NAMES` 里的词（不分大小写；词后可接 `_h` / ` (min)` / `[uM]` 一类单位后缀，后缀至多 8 个字符）。"""
    parts = _GRID_NAME_SPLIT.split(col.strip().lower(), maxsplit=1)
    return parts[0] in GRID_NAMES and (len(parts) == 1 or len(parts[1]) <= 8)


def _grid_pick(s: adf.DataSummary, xs: list[str], dz: dict[str, str]) -> tuple[str, str] | None:
    """有序横轴的「等距网格」加分（只在规则原本按位置猜的地方用，永不推翻点名）→ `(列, 'grid_named' | 'grid')` 或 None：
    候选 = 横轴候选 `xs` 里的等距网格列（`DataSummary.grid`）；名字在闭集里的优先（多个取最左）；没有名字佐证时只有**恰好一列**等距才认——
    两列以上都等距（等距的测量值也满足）说不出谁是横轴，不加分（判不了）；名字像横轴的列自己不是网格时（线索打架）同样不加分。"""
    cands = [c for c in xs if c in s.grid and c not in dz]
    named = [c for c in cands if grid_named(c)]
    if named:
        return named[0], "grid_named"
    if any(grid_named(c) for c in xs if c not in s.grid):
        return None  # 线索打架：名字像横轴的列（`time_s`）取值不是等距网格，而另一列恰好等距——等距的测量值，不加分
    if len(cands) == 1:
        return cands[0], "grid"
    return None


#: 列名在说「我是第几次重复」（规范化后逐字相等的闭集）：重复号 1..k 在每个处理里各出现一遍，取值结构与「每个个体各自的时间点」一模一样，只看取值分不开
_REPLICATE_NAMES = frozenset(
    {
        "rep",
        "reps",
        "repl",
        "replicate",
        "replicates",
        "replication",
        "重复",
        "重复号",
        "平行",
        "平行样",
    }
)


def _replicate_name(name: str) -> bool:
    """列名像重复号（`_REPLICATE_NAMES`）。只用来**去掉**「像条件 / 顺序」的线索（这一列不当默认横轴），不凭它认任何角色。"""
    return re.sub(r"[\s_.\-:]+", "", name.strip().lower()) in _REPLICATE_NAMES


def _counter_col(s: adf.DataSummary, c: str) -> bool:
    """这一列只是在数「第几次 / 第几行」，不是条件也不是测量：列名是重复号（`_replicate_name`），或列名像行号（`adf._row_index_name`）而取值在每组里各自从头数一遍
    （取值结构是 `block`——整表从头数到尾的那种已由 `DataSummary.row_index` 管）。两种都要**列名**在闭集里；后一种还要取值结构对得上。"""
    return _replicate_name(c) or (adf._row_index_name(c) and s.design.get(c) == "block")


def _effective_design(s: adf.DataSummary) -> dict[str, str]:
    """这张表里真正当「像条件 / 顺序」用的线索（`DataSummary.design` 去掉打架的）。**线索打架或不明确时保持原行为**：`block` 有两列及以上
    （几列都是「组内递增、组间重置」的斜坡，如一组重复列）时谁是时间分不开，`block` 不用；`levels` / `monotone_levels` 不受影响。
    只是在计数的列（`_counter_col`：重复号、每组各自从头数的行号）先去掉：它不是条件，也不该让真正的时间列因为「两列 block」而失去资格。"""
    d = {c: k for c, k in s.design.items() if not _counter_col(s, c)}
    blocks = [c for c, k in d.items() if k == "block"]
    if len(blocks) >= 2:
        d = {c: k for c, k in d.items() if k != "block"}
    return d


def _levels_code(s: adf.DataSummary, c: str, dz: dict[str, str]) -> bool:
    """两个水平的整数编码列（`DataSummary.numcat` 里恰两个取值、取值结构是无序的 `levels`）：是二分类编码（敲除 0 / 1、group 1 / 2），不是默认横轴。
    三个以上水平（温度 4 / 25 / 37、剂量 1 / 2 / 3）当横轴当分组都说得通，保持原行为。"""
    return s.numcat.get(c) == 2 and dz.get(c) == "levels"


def numeric_like_date(s: adf.DataSummary, c: str, dz: dict[str, str]) -> bool:
    """日期列或「像条件 / 顺序」的数值列（`dz` = `_effective_design`）。"""
    return s.per_column[c].kind == "date" or c in dz


def _design_rank(s: adf.DataSummary, c: str, dz: dict[str, str]) -> int | None:
    """这一列作默认横轴的偏好等级；不像条件 / 顺序（`DataSummary.design` 里没有，也不是日期）或是整数编码的类别列 = None。**只看取值结构，不看列名。**"""
    if s.per_column[c].kind == "date":
        return _DESIGN_RANK["date"]
    kind = dz.get(c)
    if kind is None or _levels_code(s, c, dz):
        return None
    return _DESIGN_RANK[kind]


def x_text_pick(s: adf.DataSummary, pick) -> str | None:
    """点名的横轴（`picks.x`）是不是一列文字（表里的列、不是日期、也不是数值样的）：是就返回列名。文字列只能当类别横轴，不可能是测量值——
    `suggested_answers` 与 `_resolve_roles_raw` 共用这一处判法（模型给的 `x_kind` 对它不生效）。"""
    if not isinstance(pick, str) or pick in ("none", "unsure") or pick not in s.per_column:
        return None
    col = s.per_column[pick]
    return None if col.kind == "date" or numeric_like(col) else pick


def text_x_options(s: adf.DataSummary) -> list[str]:
    """右栏「横轴」下拉里可以另列出的**文字列**（用户自己点它当类别横轴；ADR 0178 修订 2026-12-05）：`x_text_pick` 认的列（不是日期、不是数值样的），
    表里的列顺序；只去掉一类——整列没有任何文字格（全空 / 全 NaN）：没有名字可当横轴，列出来只是一个点不出东西的空位。其余一律列出，不按取值个数 / 像不像编号 /
    是不是单位列再筛一遍：点了之后能不能画、画不出时说什么，全部由 `_resolve_roles_raw` 与 `default_candidates` 既有的判据与原因码如实给（`x_not_categorical` /
    `x_serial_like` / `rank_too_many_labels`），不在这里另立一套。"""
    return [
        c for c in s.columns if x_text_pick(s, c) is not None and s.per_column[c].text_count > 0
    ]


def _resolve_roles_raw(
    entry: adf.TableEntry, hint: str | None, picks: dict
) -> _Roles | NeedsChoice | str:
    """列角色的挑选规则（**一处文字定义，下面是实现**；保守：能由结构或用户点名唯一确定就确定，有歧义就问，绝不猜）。

    记号：`ids` = `id_like` 列（**永不**当 y / x / 分组，只可能经用户确认成 `unit`）；`nums` = 数值列（`numeric_like`：全是数，或夹着不超过 20% 文字格的，去掉 ids，
    再去掉名字在说「我是误差量」的列（`error_columns`：`sd` / `sem` / `mass_se` 一类——误差量不是测量值；用户自己点了它（`picks` 或 `hint` 里点名）、或去掉后一个数值列都不剩时不去）；夹着的文字格那行不画并报告）；
    `dates` = 日期列；`cats` = `groups` 里的列（去掉 ids，列顺序）。`hint` 里按词点名的列（`ai_data_figure._mentioned`，
    不做语义猜测）和选择题的回答 `picks`（键 `y` / `group` / `x`，值是列名或 `unsure`）都算「指定」。

    0. 话里的点名先由 `_hint_picks` 落成 `picks`（明说的横轴、点名的多列纵轴），下面的「点名」是它没补时的退路（散点的两列、只点名一列）。
    1. **y（测的量）**：`picks.y` → 点名的第一个数值列 → 只有一个 `nums` 就是它 → 宽表（layout `wide`、第一列是数值 / 日期）：
       第一列是 x、其余数值列都是 y（至多 3 个，更多就问）→ 其它情况有多个数值列：**问**（选项 = 前 4 个数值列）；
       `unsure` 的默认 = 最后一个数值列（惯例：条件 / 时间在前、测量值在后）；没有数值列 → 画不了（`no_numeric_column`）。
    2. **分组列**：`cats` 只有一个就是它；多个：`picks.group` → 点名的第一个 → **问**（选项 = 各分组列，前 4 个）；`unsure` 的默认
       = 最左的分组列（它是比较的横轴，另一个——恰好两个分组列时——当颜色分组，否则不用）。
    3. **x（有序横轴）**：除 y 外还剩下的日期列 + 数值列（`xs`）：恰好一个就是它；多个：`picks.x` → 点名的第一个 → 宽表第一列；
       都没有且**没有分组列** → **问**（`unsure` 的默认 = 最左的日期列，没有就最左的数值列）；有分组列时不问，不出 trend /
       relationship（分组比较与分布是主图，不拿一个猜出来的横轴去换）。有横轴时分组列做颜色分组（恰好两个分组列时另一个做分面）。
    （横轴候选 `xs` 里的数值列可以是夹着少量文字的（`numeric_like`，与 y 同一阈值）：那几行不画、先问 / 懒模式默认跳过，处理规则同 y 列；文字占多数的列不进。）
    （`picks.group == "none"` / `picks.x == "none"`：用户在右侧面板明确不要分组 / 不要有序横轴——当没有这个角色，不问。）
    （读懂数据的三处例外，条件各一处实现：`picks.y` 可以是 2–`MULTI_Y_MAX` 个列名的数组（`multi_y_ok`，不合格当没给）；`picks.group` 点名一个名字像编号、但文字且有重复
    取值的列（`id_group_ok`）时它进分组列；`picks.x` 在有分组列时本来就认。没有这些 `picks` 时与上面逐字相同。）
    4. layout 是 `matrix`（对称矩阵）→ 画不了（`matrix_unsupported`）：热图模板只接「名字列 + 数值列」的宽表（`heatmap_columns`），对称矩阵还没做。"""
    s = entry.summary
    cols = s.columns
    ids = set(s.id_like)
    if picks.get("x") in s.id_axis:
        ids.discard(picks["x"])  # 名叫 Sample、其实是分组名的文字列：被点名当横轴才当类别列
    nums = [c for c in cols if numeric_like(s.per_column[c]) and c not in ids]
    # 误差列（名字是 `sd` / `sem` / `mass_se` 一类）不是测量值：不进纵轴 / 横轴的候选——除非用户自己点了它（`picks`），
    # 或者去掉之后一个数值列都不剩（那就当普通数值列，别让表画不了）
    py = picks.get("y")
    asked = {
        v for v in [*(py if isinstance(py, list) else [py]), picks.get("x")] if isinstance(v, str)
    }
    # 用户在话里按词点名的列（`hint`）同样算「自己点了」：`plot stderr` 要画的就是 stderr 那一列
    asked |= set(adf._mentioned(hint, cols)) if hint else set()
    nums_all = list(nums)  # 下拉里仍然列得出误差列：用户自己点它是允许的
    # 行号列（`s.row_index`：名字像行号、取值恰是从 0 / 1 起逐行 +1）：「随行号变化」没有科学意义，默认不当 y / x；用户自己点了它、或去掉后一个数值列都不剩时不去。
    # 它不是 `id_like`（不进 `ids`、不影响重复测量的提问），也不挡下拉：`options` 里仍列得出，用户可以自己选
    rowidx = {c for c in s.row_index if c not in asked}
    if rowidx and any(c not in rowidx for c in nums):
        nums = [c for c in nums if c not in rowidx]
    else:
        rowidx = set()
    # 只是在计数的列（`_counter_col`：重复号、每组各自从头数的行号）：同理默认不当 y / x（「随第几次重复变化」不是要看的关系）；点名了、或去掉后不剩数值列时不去；下拉里照旧列得出
    reps = {c for c in nums if _counter_col(s, c) and c not in asked}
    if reps and any(c not in reps for c in nums):
        nums = [c for c in nums if c not in reps]
    else:
        reps = set()
    errs = {c for c in error_columns(s) if c not in asked}
    if errs and any(c not in errs for c in nums):
        nums = [c for c in nums if c not in errs]
    else:
        errs = set()
    # 已汇总的表里的样本量列（`n` / `count`，有误差列明确配着另一列）也不是测量值 / 横轴；用户自己点了它则不去。分两步：去掉它绝不会把误差列放回来
    sizes = {c for c in sample_size_columns(s) if c not in asked}
    if sizes and any(c not in sizes for c in nums):
        nums = [c for c in nums if c not in sizes]
    else:
        sizes = set()
    errs_and_sizes = errs | sizes | rowidx | reps  # 默认不当轴、但下拉里仍列得出的列
    dates = [c for c in cols if s.per_column[c].kind == "date" and c not in ids]
    cats = [c for c in cols if c in s.groups and c not in ids]
    # 分层表头下与误差列同组的 P 值 / 样本量列，夹着「-」这类字时会变成文字列：它是统计结果，不是分组
    stat_text = {at[0] for e in error_columns(s) if (at := adf.layer_of(e)) is not None}
    if stat_text:
        cats = [
            c
            for c in cats
            if c in asked
            or c == picks.get("group")  # 点名当分组的照用
            or (at := adf.layer_of(c)) is None
            or not adf.layer_stat_leaf(at[1])
        ]
    cats_all = list(cats)
    # 点名的横轴是文字列（模型建议 / 调用方给的 `picks.x`）：文字列不是有序横轴、更不是测量值——它只能当类别横轴（比较类图）。
    # 取到它就不再去挑数值 / 日期当横轴（那是悄悄换了一张没人要求的折线 / 散点图）；它当不了类别轴（取值太多、编号样）就如实说画不出（`x_not_categorical`）
    text_x = x_text_pick(s, picks.get("x"))
    # 点名当分组的整数编码列（`knockout` 0 / 1）：它不再是测量值 / 横轴候选；剩不下任何数值列就当没点名（回到规则结果）
    nc: str | None = None
    gp_named = picks.get("group")
    if isinstance(gp_named, str) and numcat_pick_ok(s, gp_named) and gp_named not in cats:
        if any(c != gp_named for c in nums):
            nc = gp_named
            nums = [c for c in nums if c != nc]
    if s.layout == "matrix":
        return "matrix_unsupported"
    if not nums:
        mixed = any(s.per_column[c].kind == "mixed" for c in cols)
        return "value_column_mixed" if mixed else "no_numeric_column"
    named = adf._mentioned(hint, cols) if hint else []
    # 宽表的第一列：约定是横轴，其余数值列是系列（y 的挑法照旧只看它）；它整列同一个取值时当不了横轴（`wide_x`），但仍不是系列
    wide_first = cols[0] if s.layout == "wide" and cols[0] in (nums + dates) else None
    wide_x = None if wide_first is not None and single_valued(s, wide_first) else wide_first
    # 默认纵轴只从「像测量」的列里挑（`DataSummary.design` 里没有、也不是整数编码的类别列）；一个都没有就保持现有行为。只影响**默认**：用户 / 模型点名、下拉选项都不变
    dz = _effective_design(s)
    ynums = [c for c in nums if c not in dz]
    if not ynums:
        ynums = nums
    if any(not conventions.count_of(c) for c in ynums):
        ynums = [c for c in ynums if not conventions.count_of(c)]
    # --- y
    ys: list[str]
    wide_many: list[str] | None = None
    if wide_first is not None and not cats:
        wide_rest = [c for c in nums if c != wide_first]
        if (
            len(wide_rest) > DEFAULT_MULTI_Y
            and not any(dz.get(c) == "block" for c in wide_rest)
            and multi_y_ok(s, wide_rest[:DEFAULT_MULTI_Y])
        ):
            wide_many = wide_rest[:DEFAULT_MULTI_Y]
    p = picks.get("y")
    multi: list[str] | None = None
    if isinstance(p, list):  # 点名多列纵轴（只在列客观上合格时采纳，否则当没给）
        if len(p) == 1 and p[0] in nums:
            p = p[0]
        else:
            multi = list(p) if all(isinstance(c, str) for c in p) and multi_y_ok(s, p) else None
            p = None
    named_y = [c for c in named if c in nums and c != picks.get("x")]  # 已定为横轴的不再当纵轴
    if multi is not None:
        ys = multi
    elif p in nums:
        ys = [p]
    elif p == "unsure":
        # 宽表的系列多于 `DEFAULT_MULTI_Y` 列：默认画前 `DEFAULT_MULTI_Y` 列，而不是只画最后一列（用户可在右栏「纵轴」里加到 `MULTI_Y_MAX` 列；ADR 0178 修订 2026-12-09）
        last = ynums[-1]
        # 别的测量列配着误差列、最后一列没有：配着误差的才是汇总好的结果，画其中第一个
        owned = {o for o in error_owners(s).values() if o is not None}
        if last not in owned:
            last = next((c for c in ynums if c in owned), last)
        ys = list(wide_many) if wide_many else [last]
    elif named_y:
        ys = [named_y[0]]
    elif len(nums) == 1:
        ys = [nums[0]]
    elif (
        wide_first is not None
        and 2 <= len([c for c in nums if c != wide_first]) <= DEFAULT_MULTI_Y
        and not cats
        # 别的列是「块内递增、块间重置」的时间（个体 × 时间）：不是「第一列当横轴、其余都是系列」
        and not any(dz.get(c) == "block" for c in nums if c != wide_first)
    ):
        ys = [c for c in nums if c != wide_first]
    elif len(ynums) == 1 and ynums != nums:
        ys = [ynums[0]]  # 其余数值列都像条件 / 顺序 / 类别编码：唯一像测量的那一列就是纵轴，不问
    else:
        return NeedsChoice("pick_value", _col_options("y", nums, s), _unsure("y"))
    # --- 分组列（`picks.group == "none"`：用户明确不要分组，不走下面的挑选与提问）
    gp0 = picks.get("group")
    if isinstance(gp0, str) and gp0 != "none" and gp0 not in cats and id_group_ok(s, gp0):
        # 名字像编号、但取值重复出现的文字列（`sample` 一类）：被点名当分组才采纳；没点名时仍永不当分组
        cats = [gp0] + cats
        cats_all = [c for c in cols if c in cats_all or c == gp0]
    if nc is not None:
        cats = [nc] + cats
        cats_all = [c for c in cols if c in cats_all or c == nc]
    # 水平很多的分组列（物种 / 菌株 / 样品名，`subset_pick_ok`）：只有被点名才进，进了就是分组列里最前面的那一个（配方只画它的几个水平，`keep_column`）；
    # 规则（没有点名）永远不拿它分组。9–12 个水平的列本来就在 `cats` 里，点名时同样走这条路
    sub: str | None = None
    gk = picks.get("group")
    if isinstance(gk, str) and gk != "none" and gk not in nums_all and subset_pick_ok(s, gk):
        sub = gk
        if sub not in cats:
            cats = [sub] + cats
            cats_all = [c for c in cols if c in cats_all or c == sub]
    if text_x is not None:
        # 类别横轴是点名的那一列；分组（颜色）只取点名的那一列（`picks.group`，且得是这张表里能当分组的列）。没点名分组时规则自己的补法不变
        # （恰好再有一个分组列时它当颜色分组）；明确不要分组（`none`）就没有
        gp = picks.get("group")
        named_g = [gp] if isinstance(gp, str) and gp not in ("none", text_x) and gp in cats else []
        rest = [] if named_g or gp == "none" else [c for c in cats if c != text_x]
        cats = [text_x, *named_g, *rest] if text_x in cats_all else [*named_g, *rest]
    elif picks.get("group") == "none":
        cats = []
    elif len(cats) > 1:
        gp = picks.get("group")
        named_c = [c for c in named if c in cats]
        if gp in cats:
            cats = [gp] + [c for c in cats if c != gp]
        elif gp == "unsure":
            pass
        elif named_c:
            cats = [named_c[0]] + [c for c in cats if c != named_c[0]]
        else:
            return NeedsChoice("pick_group", _col_options("group", cats, s), _unsure("group"))
    # --- x
    # 横轴候选：日期列 + 数值列；夹着少量文字的数值列（`numeric_like`，与 y 同一阈值）也行——那几行不画并报告（`default_candidates` 的 `mixed_cells`）
    # 整列只有一个取值的列（`single_valued`）不是横轴：点全落在一条竖线上。用户 / 模型点名了它也不采纳（下面记进 `x_rejected`，不再静默）
    xs = [
        c
        for c in dates + nums
        if c not in ys
        and (s.per_column[c].kind == "date" or numeric_like(s.per_column[c]))
        and not single_valued(s, c)
    ]
    # ADR 0247 P1b：已汇总的「一行一个名字 × 几个量」表（`stage, width·mean, width·std, height·mean, height·std, n`）——每个数值测量列都配着自己的误差列、
    # 表里另有一列文字名字——测量列是被测的量，默认不拿它当有序横轴（点名的照旧）。没有文字名字列的表（物理里「温度 ± sd 对速率 ± sd」）不受影响
    xs_selectable = xs  # 选择器里仍可点：这条只改默认横轴，不收窄下拉
    owned = {o for o in error_owners(s).values() if o is not None}
    if (
        owned
        and set(nums) <= owned
        and any(
            s.per_column[c].kind == "text" and c not in s.groups and s.per_column[c].text_count >= 2
            for c in cols
        )
    ):
        xs = [c for c in xs if c not in owned or c == picks.get("x") or c in named]
    # 记录的属性列（摆放位置、各自的计数）：默认不当横轴；点名的照旧，下拉里照旧列得出
    xs = [c for c in xs if c not in s.attributes or c == picks.get("x") or c in named]
    x_rejected: list[tuple[str, str]] = []
    px0 = picks.get("x")
    if isinstance(px0, str) and px0 not in ys and (r0 := x_rejection(s, px0, s.constant)):
        x_rejected.append(r0)
    dx = sorted(
        (c for c in xs if _design_rank(s, c, dz) is not None),
        key=lambda c: (_design_rank(s, c, dz), xs.index(c)),
    )
    x_ord: str | None = None
    x_basis: str | None = None
    px = picks.get("x")
    named_x = [c for c in named if c in xs]
    # 等距网格加分：没有分组列（有分组列时分组比较是主图，不拿网格去换横轴）、没有点名、日期不在候选里时才用（日期排在最前，网格次之，其后才是 `design` 线索）
    gx = (
        _grid_pick(s, xs, dz)
        if not cats and not any(s.per_column[c].kind == "date" for c in xs)
        else None
    )
    if (
        px == "none" or text_x is not None
    ):  # 用户明确不要有序横轴 / 点名的横轴是文字列（类别轴）：不出 trend / relationship，也不问
        pass
    elif len(xs) == 1:
        c = xs[0]
        # 唯一的候选：像条件 / 顺序就是横轴；二分类编码列不是横轴；去掉行号列之后才只剩它、像测量、而表里有分组列时也不是（去掉行号之前本来有歧义、没有横轴，走比较 / 分布；一开始就只有它的表照旧）；其余照旧
        if c in dx or px == c or c in named_x:  # 用户 / 模型 / 话里点名了它：照点名
            x_ord = c
        elif not (_levels_code(s, c, dz) or (cats and rowidx and not numeric_like_date(s, c, dz))):
            x_ord = c
        if x_ord is not None:
            x_basis = _x_basis(s, c, dz, px, named_x, wide_x, gx)
    elif len(xs) > 1:
        if px in xs:
            x_ord = px
        elif named_x:
            x_ord = named_x[0]
        elif gx is not None:
            x_ord = gx[0]
        elif dx:
            # 只从像条件 / 顺序的列里挑：日期 > 块内递增块间重置 > 按组排好序的少量取值 > 无序的少量重复水平，再按最左（宽表的第一列若也像条件，自然在里面）
            x_ord = dx[0]
        elif wide_x in xs:
            x_ord = wide_x
        elif not cats:
            if px == "unsure":
                x_ord = (dates or xs)[0]
            else:
                return NeedsChoice("pick_x", _col_options("x", xs, s), _unsure("x"))
        if x_ord is not None:
            x_basis = _x_basis(s, x_ord, dz, px, named_x, wide_x, gx)
    # 下拉里的分组：文字分组列，再加上客观上能当整数编码分组的列（不含此刻的测量值）。没有模型时默认选择不变，只是多一个可选项
    options = {
        "y": nums_all,
        "group": [
            c for c in cols if c in cats_all or (c in s.numcat and c not in ys) or c in s.many
        ],
        # 数值 / 日期列在前（原有顺序与取值不变），文字列排在它们之后（用户可自己点它当类别横轴）
        "x": [
            *(c for c in cols if c in xs_selectable or (c in errs_and_sizes and c not in ys)),
            *text_x_options(s),
        ],
    }
    return _Roles(
        tuple(ys),
        tuple(cats),
        x_ord,
        bool(x_ord and numeric_like(s.per_column[x_ord])),
        options,
        (nc,) if nc is not None and nc in cats else (),
        subset=sub if sub in cats else None,
        x_rejected=tuple(x_rejected),
        x_text_unplaced=text_x if text_x is not None and text_x not in cats_all else None,
        x_basis=x_basis,
    )


def _x_basis(
    s: adf.DataSummary,
    c: str,
    dz: dict[str, str],
    px,
    named_x: list[str],
    wide_x: str | None,
    gx: tuple[str, str] | None,
) -> str | None:
    """有序横轴 `c` 是凭什么定下的（`X_BASIS`）：点名（`picks.x` / 话里点名）> 日期 > 等距网格 > `design` 线索 > 宽表第一列；说不出来 = None（其余情形，如问了用户之后的默认）。"""
    if px == c or c in named_x:
        return "picked_user"
    if s.per_column[c].kind == "date":
        return "date"
    if gx is not None and gx[0] == c:
        return gx[1]
    kind = dz.get(c)
    if kind == "block":
        return "design_block"
    if kind in ("monotone_levels", "levels"):
        return "design_levels"
    if c == wide_x:
        return "wide_first"
    return None


#: 列角色挑选的公开入口（`ai_data_roles` 用：问「规则此刻会怎么选 / 问什么」，不绕开它）；返回值同 `_resolve_roles`
Roles = _Roles


def resolve_roles(
    entry: adf.TableEntry, hint: str | None, picks: dict
) -> Roles | NeedsChoice | str:
    return _resolve_roles(entry, hint, picks)


def _recipe(entry: adf.TableEntry, code: str, family: str, layers, ys, **roles) -> FigureRecipe:
    return FigureRecipe(
        table=entry.path,
        sheet=entry.sheet,
        family=family,
        layers=tuple(Layer(*lay) for lay in layers),
        y=tuple(ys),
        why=code,  # 确定性备选的 `why` 就是理由码（前端按码取文案）；模型备选才是一句话
        **roles,
    )


#: 对值算汇总 / 分布的图元：已汇总的表（每个位置一行、带现成误差列）不画它们（`summarised_not_raw`）。带汇总方式的层（均值 ± 误差、均值线）另外按 `summary` 认
_SUMMARISING_MARKS = frozenset(
    {"box", "violin", "hist", "ecdf", "density", "band", "errorbar", "hline_summary"}
)


def summarising_mark(rec: FigureRecipe) -> str | None:
    """这份配方里第一个「对 y 值算汇总 / 分布」的层（`图元` 或 `图元:汇总方式`）（均值 ± 误差、箱线、小提琴、ECDF、直方图、核密度、误差带 / 误差线、均值线；带汇总方式的层也算）；没有 = None。"""
    for layer in rec.layers:
        if layer.summary != SUMMARY_NONE:
            return f"{layer.mark}:{layer.summary}"
        if layer.mark in _SUMMARISING_MARKS:
            return layer.mark
    return None


def _one_row_per_cell(
    values: adf.DataSummary, cols: list[str], y: str, x: str | None = None
) -> bool:
    """这份表「每个位置恰好一行」：只看真会画的行（`cols` 的格子都非空、纵轴有数、`x`（趋势的数值 / 日期横轴）有值），这些行的（`cols` 取值[, x 取值]）互不相同，
    且至少两行。已汇总的表（均值 + 误差，一行一个均值）才满足；有重复测量的表不满足。"""
    v = _Values(values)
    ys = v.nums(y)
    keys = v.keys(list(cols))
    xs = v.nums(x) if x is not None else [0.0] * len(ys)
    seen: set = set()
    for k, yv, xv in zip(keys, ys, xs):
        if yv is None or xv is None or any(not part for part in k):
            continue
        key = (k, xv)
        if key in seen:
            return False
        seen.add(key)
    return len(seen) >= 2


def _y_pairs(
    s: adf.DataSummary, values: adf.DataSummary, ys: tuple[str, ...], axes: tuple[str, ...]
) -> list[tuple[str, str]] | None:
    """每个 y 各配一个误差列：`[(y, err)]`；**任何一个 y 配不上 / 配得不唯一、两个 y 共用一个误差列、误差列不是纯数值列、画的行里有负误差，整体 = None**
    （宁可不画，不猜）。"""
    out: list[tuple[str, str]] = []
    v = _Values(values)
    for y in ys:
        err = paired_error(s, y, axes)
        if err is None or err in axes or s.per_column[err].kind != "numeric":
            return None
        if any(e is not None and e < 0 and yy is not None for e, yy in zip(v.nums(err), v.nums(y))):
            return None
        out.append((y, err))
    if len({e for _y, e in out}) != len(out):
        return None
    return out


#: 排序点图改用对数纵轴的门槛：画出来的值全是正数、最大 / 最小 ≥ 这个倍数（三个数量级）
RANKING_LOG_RATIO = 1000.0
#: 趋势图横轴改对数的判据（`_geometric_x`）：至少几个不同取值、最大 / 最小至少多少倍、相邻对数间距的变异系数上限
LOG_X_MIN_LEVELS = 4
LOG_X_MIN_RATIO = 1000.0
LOG_X_MAX_CV = 0.3


def _label_columns(
    s: adf.DataSummary, values: adf.DataSummary, *, skip: object = None
) -> list[str]:
    """「每行一个名字」的文字列：不在 `s.groups`（分组要有重复取值）、取值互不相同、2–`MAX_RANKING_ITEMS` 个；`skip` 是要略过的列名（误差列）。
    名字像编号的列（`sample` / `id`）也算：一行一个名字的表里它就是那一行的名字，表里没有别的轴可当类别。`_summarised_shape` 与 `_ranking_shape` 共用这一处。"""
    v = _Values(values)
    labels = []
    for c in s.columns:
        if s.per_column[c].kind != "text" or c in s.groups or c == skip:
            continue
        cells = [t for t in v.cells(c) if t]
        if 2 <= len(cells) <= MAX_RANKING_ITEMS and len(set(cells)) == len(cells):
            labels.append(c)
    return labels


Y_SCALE_PICKS = ("log", "linear")


def _ys_positive(
    values: adf.DataSummary | None,
    ys: tuple[str, ...] | list[str],
    cells: dict[str, CellRule] | None,
    entry: adf.TableEntry,
    keep: tuple[str, ...] = (),
    keep_column: str | None = None,
) -> bool | None:
    """画出来的纵轴值是不是全部 > 0（对数纵轴的前提，与 `validate_recipe` 的 `log_nonpositive` 同一口径）。True / False；读不到取值（没有行数据又不是大表）= None。
    夹着文字的格子先套上用户定的处理规则（与 `_geometric_x` 同理）；只画分组列的几个水平（`keep`）时只看被选水平的行（没画的水平里的 0 / 负数不挡对数）；大表只看概览扫描留下的每列最小值。"""
    if values is not None and values.rows:
        if keep and keep_column is not None and keep_column in values.columns:
            values = levels_kept(values, keep_column, keep)
        rules = [cells[c].args() for c in ys if c in (cells or {})]
        if rules:
            rows, _notes, _stats = adf.apply_cells(values.columns, values.rows, rules)
            values = replace(values, rows=rows)
        v = _Values(values)
        return all(y > 0 for c in ys for y in v.nums(c) if y is not None)
    large = entry.summary.large
    if large is not None:
        los = [large.stats[c].lo if c in large.stats else None for c in ys]
        return None if any(lo is None for lo in los) else all(lo > 0 for lo in los)
    return None


#: 「横轴没有顺序」要至少这么多个点，且相邻两步里方向掉头的占比至少这么大（完全随机的次序约为 2/3，来回扫描接近 0）
UNORDERED_MIN_N = 8
UNORDERED_MIN_TURNS = 0.4


# 两列观测的量名。别名归到同一个量，不能只凭这张表判定横纵轴。
_MEASURE_NAMES = {
    word: names[0]
    for names in (
        ("length", "长度"),
        ("height", "ht", "高度", "身高"),
        ("width", "宽度"),
        ("diameter", "直径"),
        ("distance", "dist", "距离"),
        ("area", "面积"),
        ("volume", "体积"),
        ("weight", "wt", "mass", "体重", "质量", "重量"),
        ("density", "密度"),
        ("speed", "velocity", "速度", "速率"),
        ("acceleration", "accel", "加速度"),
        ("pressure", "压力", "压强"),
        ("power", "horsepower", "hp", "功率", "马力"),
        ("permeability", "perm", "渗透率"),
        ("mpg", "油耗"),
        ("bmi", "体质指数"),
    )
    for word in names
}


def _measured_pair(s: adf.DataSummary) -> bool:
    """原始记录按某一测量值排过序，或另一列因取整而多次出现同一个读数。
    只有两个量名、完整的记录和非等距的重复读数或乱序观测共同支持时才优先画原始点。
    """
    if (
        not _has_rows(s)
        or len(s.columns) != 2
        or s.sections
        or s.id_like
        or s.row_index
        or s.groups
        or s.layout == "matrix"
    ):
        return False
    x, y = s.columns
    if x in s.design or s.design.get(y) not in (None, "levels"):
        return False
    names = []
    for c in (x, y):
        if s.per_column[c].kind != "numeric":
            return False
        label = c.strip()
        if suffix := adf.unit_suffix(label):
            label = suffix["name"]
        elif _unit_of(c, s):
            label = adf._drop_unit_suffix(label).strip()
        # 小写 wt 也可指体重。保留 WT/KO 等对照名的解释。
        if label.casefold() == "wt" and label != "wt":
            return False
        names.append(_MEASURE_NAMES.get(label.casefold()))
    if not all(names) or names[0] == names[1] or same_quantity(s, x, y):
        return False
    v = _Values(s)
    xs, ys = v.nums(x), v.nums(y)
    if any(a is None or not math.isfinite(a) for seq in (xs, ys) for a in seq):
        return False
    counts = Counter(xs)
    if min(len(counts), len(set(ys))) < UNORDERED_MIN_N:
        return False
    if adf.grid_values(sorted(counts)) or sweep_x([None] * len(xs), xs):
        return False
    if y in s.design or conventions.compared_pair(s.columns):
        # 有多个不同的非等距读数，一列有重复也不代表它就是设计水平。
        if y in s.design and adf.grid_values(sorted(set(ys))):
            return False
        if _unordered_scatter(s, _Roles(ys=(y,), cats=(), x_ord=x, x_numeric=True)):
            return True
        if y in s.design:
            return False
    if len(counts) >= 0.8 * len(xs) or len(set(counts.values())) == 1:
        return False
    # 至少两个横轴位置有不同的纵轴读数。重复粘贴相同的一行不算。
    varying = set()
    first = {}
    for a, b in zip(xs, ys):
        if first.setdefault(a, b) != b:
            varying.add(a)
    return len(varying) >= 2


def _unordered_scatter(values: adf.DataSummary | None, roles: _Roles) -> str | None:
    """G-018：两种测量值没有插值依据。按组看有效的数值对，不能把组与组之间的跳变当作掉头。
    原来几乎没有重复的单组保留拟合优先。分组或取整使横轴重复时只优先展示原始点。
    每组都要有足够多的不同位置；重复次数完全相同或等距的水平可能来自实验设计。
    """
    x = roles.x_ord
    if (
        values is None
        or values.large is not None
        or not values.rows
        or x is None
        or not roles.x_numeric
        or roles.stack
        or len(roles.cats) > 1
        or len(roles.ys) != 1
        or roles.x_basis not in (None, "wide_first", "picked_user")
        or grid_named(x)
        or x in values.design
    ):
        return None
    v = _Values(values)
    grouped: dict[tuple, list[float]] = {}
    for key, a, b in zip(v.keys(list(roles.cats)), v.nums(x), v.nums(roles.ys[0])):
        if a is not None and b is not None and math.isfinite(a) and math.isfinite(b):
            grouped.setdefault(key, []).append(a)
    if not grouped:
        return None
    for xs in grouped.values():
        counts = Counter(xs)
        if len(xs) < UNORDERED_MIN_N:
            return None
        if not roles.cats and len(counts) >= 0.8 * len(xs):
            method = "scatter_fit"
        else:
            if (
                len(counts) < UNORDERED_MIN_N
                or adf.grid_values(sorted(counts))
                or (len(counts) < len(xs) and len(set(counts.values())) == 1)
            ):
                return None
            method = "scatter"
        steps = [b > a for a, b in zip(xs, xs[1:]) if a != b]
        turns = sum(a != b for a, b in zip(steps, steps[1:]))
        if turns < UNORDERED_MIN_TURNS * (len(steps) - 1):
            return None
    return method


def repeated_axis_name(s: adf.DataSummary, x: str) -> str | None:
    """name / unit 表里同名坐标带着原列号，列号不是单位。必须有其他同名同单位列且都对得上原列号。"""
    if not s.header_layers or not s.col_units.get(x):
        return None
    letters = adf._sheet_letters(s)
    if x not in letters:
        return None
    stem = x.removesuffix(f" ({letters[x]})")
    if stem != x and any(
        other != x and other == f"{stem} ({letter})" and s.col_units.get(other) == s.col_units[x]
        for other, letter in letters.items()
    ):
        return stem
    return None


def _observed_curves(s: adf.DataSummary | None) -> dict | None:
    """有独立横轴的几组数据，先画写明误差的观测。横轴相同的分箱观测可一起画。
    只用原有列；所有坐标、测量、误差必须逐行齐全，不能借用相邻拟合曲线的网格。
    """
    if s is None or s.large or not s.rows or len(s.columns) < 5 or s.groups:
        return None
    x, y, _err, other = s.columns[:4]
    bins = adf.bin_center(x)
    if bins:
        axes = [c for c in s.columns if adf.bin_center(c)]
    elif (stem := repeated_axis_name(s, x)) and repeated_axis_name(s, other) == stem:
        axes = [x]
    else:
        return None
    v = _Values(s)
    coords = v.nums(x)
    present = [a for a in coords if a is not None]
    if len(present) < 3 or not all(b > a for a, b in zip(present, present[1:])):
        return None
    if not bins and v.nums(other) == coords:
        return None
    owners = error_owners(s, tuple(axes))
    ys = []
    for axis in axes:
        start = s.columns.index(axis)
        if start + 2 >= len(s.columns) or v.nums(axis) != coords:
            return None
        value, err = s.columns[start + 1 : start + 3]
        if owners.get(err) != value or any(
            s.per_column[c].kind != "numeric" for c in (axis, value, err)
        ):
            return None
        if (adf.layer_of(value) or ("", value))[1] != (adf.layer_of(y) or ("", y))[1]:
            return None
        for a, b, u in zip(coords, v.nums(value), v.nums(err)):
            if (
                (a is None) != (b is None)
                or (a is None) != (u is None)
                or (u is not None and u < 0)
            ):
                return None
        ys.append(value)
    if len(ys) > 1 and not multi_y_ok(s, ys):
        return None
    return {"x": x, "y": ys if len(ys) > 1 else y}


def _followed_objects(s: adf.DataSummary, days: list[str], date: str) -> bool:
    """这张表像不像对同一批对象的随访：编号列有重复值；或按某一列分开后，每个对象内部日期都是顺着记的。"""
    v = _Values(s)
    for c in s.columns:
        if c == date:
            continue
        cells = [t.strip() for t in v.cells(c)]
        groups: dict[str, list[str]] = {}
        for cell, day in zip(cells, days):
            groups.setdefault(cell, []).append(day)
        if c in s.id_like and len(groups) < len(cells):
            return True
        if (
            len(groups) >= 2
            and len(groups) * 2 <= len(cells)
            and all(d == sorted(d) or d == sorted(d, reverse=True) for d in groups.values())
        ):
            return True
    return False


def _logged_measurements(s: adf.DataSummary | None) -> dict | None:
    """带编号的观测记录：登记日期反复且乱序，同单位的两列连续读数可直接逐行比较。
    有日期顺序、有分组、单位配对不唯一或读数像设计水平时，不改时间轴的默认选择。
    """
    if s is None or not s.rows or s.large or s.groups or not s.id_like or error_columns(s):
        return None
    dates = [c for c in s.columns if s.per_column[c].kind == "date"]
    if len(dates) != 1:
        return None
    j = s.columns.index(dates[0])
    days = [row[j].strip() for row in s.rows]
    if not all(adf._ISO_DATE.fullmatch(day) for day in days) or len(set(days)) == len(days):
        return None
    ordered = sorted(days)
    if days == ordered or days == ordered[::-1]:
        return None
    if _followed_objects(s, days, dates[0]):
        return None
    by_unit: dict[str, list[str]] = {}
    for c in s.columns[j + 1 :]:
        if s.per_column[c].kind != "numeric" or c in s.id_like or c in s.row_index:
            continue
        # 仅在比较读数时兼容空格分隔的单位；沿用闭集和复合单位判据，不改原列名。
        unit = _unit_of(c, s)
        if not unit and len(c.split()[-1]) > 1:
            unit = adf.unit_key("_".join(c.split()))
        if unit:
            by_unit.setdefault(unit, []).append(c)
    pairs = [cols for cols in by_unit.values() if len(cols) > 1]
    if len(pairs) != 1 or len(pairs[0]) != 2:
        return None
    x, y = pairs[0]
    if y in s.design or y in s.numcat or single_valued(s, y) or conventions.pair_axis(y):
        return None
    if _unordered_scatter(s, _Roles(ys=(y,), cats=(), x_ord=x, x_numeric=True)):
        return {"x": x, "y": y}
    return None


def _is_sweep(values: adf.DataSummary | None, roles: _Roles, x: str) -> bool:
    """这张表的横轴 `x` 是不是来回扫描的（`sweep_x`，按分组列各看各的）；大表 / 没有行数据 / 日期横轴不判。"""
    if values is None or values.large is not None or not values.rows:
        return False
    if values.per_column[x].kind != "numeric":
        return False
    v = _Values(values)
    # 每行一个名字的表（名字 × 数值的矩阵）：行是一个个对象，不是一次扫描；数值碰巧先升后降也不算
    for c in values.columns:
        if values.per_column[c].kind == "text" and c not in roles.cats:
            names = [n for n in v.cells(c) if n]
            if len(set(names)) == len(names) == len(values.rows):
                return False
    return sweep_x(v.keys([*roles.cats]), v.nums(x))


def _logged_curve(values: adf.DataSummary | None, roles: _Roles, x: str) -> bool:
    """这张表的横轴 `x` 是不是仪器连续记录、取整后连着重复的（`logged_x`，按分组列各看各的）；大表 / 没有行数据 / 日期横轴不判。"""
    if values is None or values.large is not None or not values.rows:
        return False
    if values.per_column[x].kind != "numeric":
        return False
    v = _Values(values)
    return all(logged_x(v.keys([*roles.cats]), v.nums(x), v.nums(y)) for y in roles.ys)


def _geometric_x(
    values: adf.DataSummary | None, roles: _Roles, cells: dict[str, CellRule] | None = None
) -> bool:
    """有序横轴是不是「按倍数取的」几档（0.001、0.01 … 100 µM 这样的剂量）：线性轴上小的几档会挤成一点，趋势图改对数横轴（ADR 0178 修订 2026-12-11）。
    **只看取值、不看列名，全部满足才是**：①要有行数据的小表，横轴是数值（不是日期）；②真会画的点（横轴与任一纵轴都有数）的横坐标全部 > 0——
    含 0 的对照组在对数轴上画不出来，整张保持线性、一个点不丢（准则 G-001）；③不同取值至少 `LOG_X_MIN_LEVELS` 个；④最大 / 最小 ≥ `LOG_X_MIN_RATIO`；
    ⑤相邻两档的对数间距大致相同（变异系数 < `LOG_X_MAX_CV`）——随手量到的、只是跨度大的横轴不算。"""
    if values is None or not values.rows or not roles.x_numeric or roles.x_ord is None:
        return False
    # 按**真会画的值**判（与 `_ranking_shape` 同理）：夹着文字的格子先套上用户定的处理规则
    rules = [cells[c].args() for c in (roles.x_ord, *roles.ys) if c in (cells or {})]
    if rules:
        rows, _notes, _stats = adf.apply_cells(values.columns, values.rows, rules)
        values = replace(values, rows=rows)
    v = _Values(values)
    xs = v.nums(roles.x_ord)
    if any(
        x is not None and x <= 0 for x in xs
    ):  # 与 `validate_recipe` 的 `log_nonpositive` 同一口径
        return False
    drawn = {x for c in roles.ys for x, y in zip(xs, v.nums(c)) if x is not None and y is not None}
    if len(drawn) < LOG_X_MIN_LEVELS or max(drawn) / min(drawn) < LOG_X_MIN_RATIO:
        return False
    logs = [math.log10(x) for x in sorted(drawn)]
    gaps = [b - a for a, b in zip(logs, logs[1:])]
    mean = sum(gaps) / len(gaps)
    return math.sqrt(sum((g - mean) ** 2 for g in gaps) / len(gaps)) / mean < LOG_X_MAX_CV


def _compact_letters(codes: list[str]) -> bool:
    """均值从高到低，字母从 a 开始，相邻行可以共享字母。只识别排版，不反推检验结论。"""
    if not codes or codes[0] != "a":
        return False
    last = "a"
    for code in codes:
        if (
            not code
            or len(code) > len(codes)
            or not re.fullmatch("[a-z]+", code)
            or code < last
            or ord(code[0]) > ord(last[-1]) + 1
            or any(ord(b) != ord(a) + 1 for a, b in zip(code, code[1:]))
        ):
            return False
        last = code
    return True


def _report_axes(s: adf.DataSummary) -> tuple[str, list[str]] | None:
    """每行一个名字的统计报告。首选只展示报告中已有的量，不拿分组字母做第二次均值、也不将统计量互相拟合。"""
    if (
        not _has_rows(s)
        or s.sections
        or not MIN_POINTS <= len(s.rows) <= MAX_RANKING_ITEMS
        or not (layout := conventions.report_header(s.columns))
    ):
        return None
    x, second, *rest = s.columns
    names = _one_row_names(s, x)
    if not names or len(names) != len(s.rows):
        return None
    if layout == "letters":
        nums = _numbers(s, second)
        if (
            adf.summary_name(second)
            or adf.error_kind(second, s.columns)
            or second in s.row_index
            or second in s.id_like
            or len(nums) != len(names)
            or nums != sorted(nums, reverse=True)
            or not _compact_letters([row[2].strip().lower() for row in s.rows])
        ):
            return None
        return x, [second]
    # 不同方法或混杂的检验不能据此合画。缺一个数也不能悄悄略去该行。
    if (
        s.per_column[second].kind != "text"
        or len({row[1].strip() for row in s.rows}) != 1
        or not s.rows[0][1].strip()
    ):
        return None
    values = [_numbers(s, name) for name in rest]
    if any(len(col) != len(names) for col in values):
        return None
    if layout == "model":
        return (x, rest) if all(0 <= a <= b <= 1 for a, b in zip(*values)) else None
    df, _, p = values
    if min(df) > 0 and min(p) >= 0 and max(p) <= 1:
        return x, [rest[-1]]
    return None


def _ranking_shape(
    entry: adf.TableEntry,
    values: adf.DataSummary | None,
    roles: _Roles,
    unit: str | None,
    cells: dict[str, CellRule] | None = None,
) -> dict | None:
    """表是不是「一个类别一个值」的排序形状（`ranking_points` / `ranking_bar`）：调用方保证这张表**没有**配上对的现成误差列（`_summarised_shape` 为 None）。
    **全部满足才是**：①要有行数据的小表、不是大表、不是「把列当分组」、没有个体编号；②恰好一个画的数值列、没有有序横轴；③类别列恰好一个——`cats` 只有一列就是它，
    没有分组列时是点名或唯一的「每行一个名字」的文字列（`_label_columns`）；④每个类别恰好一行（`_one_row_per_cell`，与已汇总的表同一份判据）、画出来的行是
    2–`MAX_RANKING_ITEMS` 个。返回 `{"x": 类别列, "bar": 能不能给柱, "log": 点图用不用对数纵轴}`（柱只在画的每个值 ≥ 0、且不跨 `RANKING_LOG_RATIO` 或为明示精确计数的频数表时给：线性轴、从 0 起），不是 = None。"""
    s = entry.summary
    if (
        values is None
        or not values.rows
        or s.large is not None
        or roles.stack
        or unit is not None
        or not 1
        <= len(roles.ys)
        <= RANK_MULTI_MAX  # 2–3 个：同一行多个颜色的点（`_multi_rank_pick` 留下的，按第一个排序）
        or roles.x_ord is not None
        or len(roles.cats) > 1
    ):
        return None
    y = roles.ys[0]
    if roles.cats:
        x = roles.cats[0]
    else:
        labels = _label_columns(s, values)
        # 两列都是逐行唯一的文字时，点名的那列才是横轴。未点名时仍需唯一。
        if roles.x_text_unplaced is not None:
            labels = [c for c in labels if c == roles.x_text_unplaced]
        if len(labels) != 1:
            return None
        x = labels[0]
    # 量程与「能不能给柱」按**真会画的值**判：用户给夹着文字的格子定了处理规则（`ND` → 0）时先套上，否则会按原始格子选了对数轴、
    # 套规则后又因为出现 0 被判掉，两张排序图都没了
    rules = [cells[c].args() for c in roles.ys if c in (cells or {})]
    if rules:
        rows, _notes, _stats = adf.apply_cells(values.columns, values.rows, rules)
        values = replace(values, rows=rows)
    if not _one_row_per_cell(values, [x], y):
        return None
    v = _Values(values)
    drawn = [(k, yv) for k, yv in zip(v.keys([x]), v.nums(y)) if yv is not None and all(k)]
    if not 2 <= len(drawn) <= MAX_RANKING_ITEMS:
        return None
    # 几个数值列同一行画（按第一列排序）：量程按画出来的所有列的值判；柱不给（画几个量的柱不是排序图的读法）
    ys = [
        yv for c in roles.ys for k, yv in zip(v.keys([x]), v.nums(c)) if yv is not None and all(k)
    ]
    # 全是正数、最大值是最小值的 `RANKING_LOG_RATIO` 倍以上（电导率、浓度这类跨数量级的量）：线性轴上只剩最大的那一个看得见，点图改对数纵轴；
    # 柱从 0 起、不能配对数轴。唯一例外是逐个标上精确计数的分类频数柱，极小数仍可读；保留对数点图。
    wide = min(ys) > 0 and max(ys) / min(ys) >= RANKING_LOG_RATIO
    return {
        "x": x,
        "bar": len(roles.ys) == 1
        and (not wide or values.frequency[:1] == ("counts",))
        and all(yv >= 0 for yv in ys),
        "log": wide,
    }


@dataclass(frozen=True)
class _RankWide:
    """横向排序点图的判定结果（`_rank_wide`）：`x` 名字列、`named` 是不是被点名的横轴（没点名的编号 / 太多一律回到从前的结果，点名的才如实说画不出）、
    `status`：`ok` / `serial`（像编号，`adf.serial_like`）/ `too_many`（超过 `adf.MAX_MANY_LEVELS` 个名字）。"""

    x: str
    named: bool
    status: str
    total: int = 0


def _one_row_names(values: adf.DataSummary, col: str) -> list[str] | None:
    """`col` 列去首尾空白的非空文字格（表里的行序）；有重复 = None（不是「每行一个名字」）。"""
    at = values.columns.index(col)
    names = [r[at].strip() for r in values.rows if adf.parse_cell(r[at])[0] == "text"]
    return names if len(set(names)) == len(names) else None


def _rank_wide(
    entry: adf.TableEntry,
    values: adf.DataSummary | None,
    roles: _Roles,
    picks: dict,
    unit: str | None,
) -> _RankWide | None:
    """**横向排序点图**（`ranking_dots`，ADR 0178 修订 2026-12-05）的形状判定：「每行一个名字」的文字列名字多于竖向排序图放得下的（> `MAX_RANKING_ITEMS`），
    只有一个画的数值列。全部满足才是：①要有行数据的小表、不是大表 / 把列当分组 / 个体编号；②恰好一个画的数值列、没有有序横轴、没有分组列（几个数值列同行画是第二期；名字明说是「单位」的列不算分组）；
    ③名字列——点名的横轴（`picks.x` 是文字列）就是它，没点名时表里恰好一个「每行一个名字、31–200 个」的文字列（`DataSummary.labels`）；④每个非空名字都不同（点名的横轴
    取值有重复 = 每名多行的长表，不是这条路，仍是 `x_not_categorical`）。结论：名字超过 `MAX_MANY_LEVELS` 个 = `too_many`；像编号（`adf.serial_like`，按表里的行序）= `serial`；
    否则 `ok`。没有这回事 = None。**≤ 30 个名字的表不在这里**（竖向的 `_ranking_shape` 管，行为不变）。"""
    s = entry.summary
    if (
        values is None
        or not values.rows
        or s.large is not None
        or roles.stack
        or unit is not None
        or not 1 <= len(roles.ys) <= RANK_MULTI_MAX
        or roles.x_ord is not None
        # 分组列没有；名字明说自己是「单位」的列（`adf.UNIT_COLUMN_NAMES`）不是分组，是各行量纲的说明——放行，缺省画的名字单位不一致时由 `mixed_units` 先请用户选
        or any(
            str(c).strip().strip("_").casefold() not in adf.UNIT_COLUMN_NAMES for c in roles.cats
        )
    ):
        return None
    named = x_text_pick(s, picks.get("x"))
    if named is not None:
        if named not in values.columns or named in roles.ys:
            return None
        col = named
    else:
        if (
            len(roles.ys) > 1 or len(s.labels) != 1
        ):  # 多列纵轴只在点名了文字横轴时才有（`_multi_rank_pick`）
            return None
        col = next(iter(s.labels))
        if col not in values.columns:
            return None
    names = _one_row_names(values, col)
    if names is None or len(names) <= MAX_RANKING_ITEMS:
        return None
    if len(names) > adf.MAX_MANY_LEVELS:
        return _RankWide(col, named is not None, "too_many", len(names))
    if adf.serial_like(names):
        return _RankWide(col, named is not None, "serial", len(names))
    if col not in s.labels:
        return None
    return _RankWide(col, named is not None, "ok", len(names))


def _rank_wide_stats(
    values: adf.DataSummary, rw: _RankWide, ys: tuple[str, ...], cells: dict[str, CellRule]
) -> tuple[list[dict], dict]:
    """横向排序点图每个名字的统计（`adf.level_stats`，按**第一个** y，缺省顺序：数值降序 → 行数 → 名字）与套过处理规则之后的摘要。
    用户给夹着文字的格子定了处理规则（`ND` → 0）时，**每一个被画的数值列**（不只第一列）都先套上：缺省选哪 20 个、对数轴判不判、单位判断、被选名字的行，都按真会画的值——
    与竖向的 `_ranking_shape` 同一口径（Codex P2：只套第一列时，第二列的 `<0` 格子在判刻度时是文字、画出来却是 0，刻度选成对数、校验又因 0 拒掉整个多列备选）。"""
    rules = [cells[c].args() for c in ys if c in cells]
    if rules:
        rows, _notes, _stats = adf.apply_cells(values.columns, values.rows, rules)
        values = replace(values, rows=rows)
    return adf.level_stats(values.columns, values.rows, rw.x, ys[0], adf.MAX_RANK_NAME), values


def _rank_with_error(
    profile: adf.FolderProfile,
    entry: adf.TableEntry,
    dots: FigureRecipe,
    confirmed: Confirmed,
    kept: adf.DataSummary,
) -> FigureRecipe:
    """横向排序点图配上表里现成的误差列（`paired_error`：配得准、只有一个）。对数轴上误差伸到 0 以下、或过不了校验 = 不带误差线的原图。"""
    if len(dots.y) != 1:
        return dots
    y = dots.y[0]
    err = paired_error(entry.summary, y)
    if err is None or err not in kept.columns:
        return dots
    v = _Values(kept)
    pairs = [(a, b) for a, b in zip(v.nums(y), v.nums(err)) if a is not None and b is not None]
    if not pairs or (dots.scale == "log_y" and any(a - b <= 0 for a, b in pairs)):
        return dots
    rec = replace(dots, err=err, err_kind=error_kind_of(entry.summary, err))
    return dots if validate_recipe(profile, rec, confirmed=confirmed, values=kept) else rec


def _summarised_shape(
    entry: adf.TableEntry, values: adf.DataSummary | None, roles: _Roles, unit: str | None
) -> dict | None:
    """表是不是「已汇总」的形状：**只有这两种都满足才是**——①每个测量列（趋势类可以是 2–3 个 y，其余只有一个）各配着一个误差列（`paired_error`，名字规则同
    `adf.error_kind`，配不准 = 不是）；②每个位置恰好一行（`_one_row_per_cell`；有序横轴时是分组 × 分面 × 横轴取值，否则是类别 × 分组；多个 y 各判各的）。返回
    `{"shape": "trend" | "category", "err", "kind", "x", "group", "facet", "bar"}`（给 `line_err` / `points_err` / `bar_err` 用的列角色；`err` / `kind` 单个 y 是字符串、
    多个 y 是等长数组；`bar` = 这一形状能不能给「柱 + 现成误差线」），不是 = None。
    没有有序横轴、也没有分组列时，表里**恰好一个**每格都不同的文字列（一行一个组，`group, mean, sd, n`；列名像编号的 `sample, mean, err` 也算）当类别轴——只用于这里的 `*_err` 备选，规则别处仍把它当标签。
    要带行数据的小表（大表没有行级判据，不支持）；个体编号（`unit`：每行是某个体的一次观测，与「一行就是一个汇总」互斥）、把列当分组、多个 y 的分组比较一概不是。合画的条目
    （`entry.merge`）按合并后的那张表照同一口径判（各份列名相同，文件标签是分组列）。"""
    s = entry.summary
    if (
        values is None
        or not values.rows
        or s.large is not None
        or roles.stack
        or unit is not None
        or not 1 <= len(roles.ys) <= MULTI_Y_MAX
    ):
        return None
    x, cats = roles.x_ord, roles.cats
    if len(roles.ys) > 1 and x is None:  # 多个 y 只有趋势类（每列一条线）
        return None
    pairs = _y_pairs(s, values, roles.ys, (x,) if x else ())
    if pairs is None:
        return None
    one = len(pairs) == 1
    err: str | tuple[str, ...] = pairs[0][1] if one else tuple(e for _y, e in pairs)
    kinds = [error_kind_of(s, e) for _y, e in pairs]
    kind: str | tuple[str, ...] = kinds[0] if one else tuple(kinds)
    group = cats[0] if cats else None
    facet = cats[1] if len(cats) == 2 else None
    if x is not None:
        if not all(
            _one_row_per_cell(values, [c for c in (group, facet) if c], y, x) for y, _e in pairs
        ):
            return None
        return {
            "shape": "trend",
            "err": err,
            "kind": kind,
            "x": x,
            "group": group,
            "facet": facet,
            "bar": False,
        }
    y = pairs[0][0]
    xc: str | None = None
    if cats:  # 类别 × 分组各一行（`cats[0]` 是比较的横轴，恰好两个分组列时另一个做颜色分组）
        if not _one_row_per_cell(values, [c for c in (cats[0], facet) if c], y):
            return None
        xc, grp_col = cats[0], facet
    else:
        labels = _label_columns(s, values, skip=err)
        if len(labels) != 1 or not _one_row_per_cell(values, [labels[0]], y):
            return None
        xc, grp_col = labels[0], None
    return {
        "shape": "category",
        "err": err,
        "kind": kind,
        "x": xc,
        "group": grp_col,
        "facet": None,
        "bar": _bar_ok(values, y, str(err)),
    }


def _bar_ok(values: adf.DataSummary, y: str, err: str) -> bool:
    """「柱 + 现成误差线」的资格：画的每个 y 都 ≥ 0（线性轴、柱从 0 起，G-002），且每个有误差的位置 y − 误差 ≥ 0（否则柱图的 y 轴下限固定在 0 会截掉下面的须）。
    有一个不满足 = 不给柱（宁可不给，不截须）。"""
    v = _Values(values)
    ys, es = v.nums(y), v.nums(err)
    if any(yy is not None and yy < 0 for yy in ys):
        return False
    return not any(yy is not None and e is not None and yy - e < 0 for yy, e in zip(ys, es))


# --------------------------------------------------------------------------- 平面场（两个空间坐标 + 一个数值量）：规则的形状判定
#: 这些词出现在列名里的数值列不当「场的数值」的缺省：它们是时间 / 序号 / 个数 / 误差 / 拟合量，或就是坐标本身的派生（`y_fit`、`x_err`）。用户 / 模型点名的不受影响
FIELD_NOT_VALUE_WORDS = frozenset(
    {
        "x", "y", "id", "index", "idx", "t", "time", "frame", "step", "n", "count", "counts", "num",
        "err", "error", "sd", "sem", "std", "ci", "fit", "pred", "calc", "resid", "residual",
        "xerr", "yerr", "xsd", "ysd", "xsem", "ysem", "xstd", "ystd", "xfit", "yfit", "ypred",
    }
)  # fmt: skip
#: 补全数值列里一个都没有「像数值量」的列时，场图不成立（不拿计数 / 编号当场去画）


def _words(name: str) -> list[str]:
    return [w for w in _AXIS_SPLIT.split(name.casefold()) if w]


def _field_columns(s: adf.DataSummary) -> list[str]:
    """能当坐标 / 数值的列：纯数值列（不夹文字格——场图路径不带单元格处理规则）、不是编号 / 行号 / 现成误差列、不是整列常数。"""
    err = error_columns(s)
    return [
        c
        for c in s.columns
        if s.per_column[c].kind == "numeric"
        and c not in s.id_like
        and c not in s.row_index
        and c not in err
        and not single_valued(s, c)
    ]


def _coordinate_pairs(cols: list[str]) -> list[tuple[str, str]]:
    """列里成对的位置坐标（`axis_pair`：x/y、lon/lat……，其余词相同），按列序、较靠前的当横轴；一列只进一对。同单位的长度量不单独算一对（`length_mm` / `width_mm` 这类形态测量不是位置）。"""
    out: list[tuple[str, str]] = []
    used: set[str] = set()
    for i, a in enumerate(cols):
        for b in cols[i + 1 :]:
            if a in used or b in used:
                continue
            if axis_pair(a, b):
                # 名字里叫 x / lon 的当横轴（`x_A` 在 `y_A` 前或后都一样）
                first = a if any(w in a.casefold() for w in ("x", "lon", "east")) else b
                out.append((first, b if first == a else a))
                used.update((a, b))
    return out


def _first_value(cols: list[str], pair: tuple[str, str]) -> str | None:
    """坐标之外列序最靠前的像「量」的数值列；没有 = None。"""
    return next(
        (c for c in cols if c not in pair and not (set(_words(c)) & FIELD_NOT_VALUE_WORDS)), None
    )


def _picked_pair(cols: list[str], px, py) -> tuple[str, str] | None:
    """点名的横轴 / 纵轴（至少一个）能配成一对位置坐标就回 `(横, 纵)`：没点名的那一个用另一半补上；配不成 = None。"""
    if not isinstance(px, str) and not isinstance(py, str):
        return None
    for a, b in _coordinate_pairs(cols):
        for x, y in ((a, b), (b, a)):
            if px in (None, x) and py in (None, y):
                return (x, y)
    return None


#: `_full_grid`：两个坐标各至少几个不同取值才像一个「面」（几个剂量 × 几个时间点仍按曲线画）
FULL_GRID_MIN_LEVELS = 10


def _full_grid(s: adf.DataSummary, cols: list[str], v: _Values) -> list[tuple[str, str]]:
    """名字配不成对、但整张表就是「两个坐标铺满的网格 + 一个量」（时间 × 频率 × 功率、角度 × 能量 × 强度）→ `[(横轴, 纵轴)]`，否则空。
    只看结构、从紧：恰好三列且都是数值列；其中恰好一对列的每种组合**都出现且只出现一次**，各至少 `FULL_GRID_MIN_LEVELS` 个取值；
    重复号 / 计数列不算坐标。横轴取名字像横轴的那一列（`grid_named`，时间优先），分不出就取靠前的一列。"""
    if len(s.columns) != 3 or len(cols) != 3:
        return []
    nums = {c: v.nums(c) for c in cols}
    if any(x is None for c in cols for x in nums[c]):
        return []
    found = []
    for i, a in enumerate(cols):
        for b in cols[i + 1 :]:
            na, nb = len(set(nums[a])), len(set(nums[b]))
            if (
                min(na, nb) >= FULL_GRID_MIN_LEVELS
                and na * nb == len(nums[a]) == len(set(zip(nums[a], nums[b])))
                and not _counter_col(s, a)
                and not _counter_col(s, b)
            ):
                found.append((a, b))
    if len(found) != 1:
        return []
    a, b = found[0]
    time_b = "time" in _words(b) and "time" not in _words(a)
    return [(b, a) if time_b or (grid_named(b) and not grid_named(a)) else (a, b)]


def field_pick(s: adf.DataSummary, values: adf.DataSummary | None, picks: dict) -> dict | None:
    """这张表该不该画平面分布图；该就回 `{x, y, color, options}`，不该回 None。**保守**：宁可不推荐，也不把普通的两个测量值误判成「位置 + 量」。

    需要行数据（`values`）：位置是否「几乎每个只有一个着色值」只有看行才知道；没有行（只判结构的调用）一律不画场图。大表、夹文字格 / 日期的列不走这条路。三条来路：
    1. 点名了 `x` / `y` / `color` 三列（用户在右栏改的、模型 `finish(plot=…)` 里给的）：三列互不相同、都是数值列、铺得成平面（`field_planar`）就照点名画；
    2. 点名了 `x` 与 `y`、没点 `color`，其中 `x` 与表里另一列是一对位置坐标（`axis_pair`）、`y` 是个量（不是那一对里的列）：这是「空间坐标 对 量」，
       改成 x、那一对的另一列当纵轴、`y` 当颜色（原先的散点加拟合线对空间坐标没有科学意义）；**用户亲手选的（`picks["axes"] == "user"`）不改**，按用户选的画；
    3. 什么都没点（或只点了 `color`）：表里有一对位置坐标（名字成对，或整张表就是铺满的网格 `_full_grid`），另有至少一个像「量」的数值列（`FIELD_NOT_VALUE_WORDS` 之外、列序最靠前的）时，首推场图。

    4. 点名的横轴 / 纵轴（一个或两个）本身就是一对位置坐标（用户把纵轴改成高度、又改回 y 时就是这样）：两个位置互画没有意义，仍画平面分布图，
       颜色取点名的那一列，没点名取 3 的缺省。不看 `axes`——用户选的两个轴原样保留。

    **先让路的两种点名**（四条来路都一样）：纵轴点了不止一列、点名了分组列——场图画不出这两样，不悄悄丢掉。

    不成立：位置里同一个 (x, y) 有不同着色值的冲突占比超过 `FIELD_REPEAT_MAX`、位置不足 `FIELD_MIN_POSITIONS`、坐标有一列整列同值（`field_planar`）。"""
    if values is None or not values.rows or s.large is not None:
        return None
    cols = _field_columns(s)
    if len(cols) < 3:
        return None
    px, py, pc = picks.get("x"), picks.get("y"), picks.get("color")
    if isinstance(py, (list, tuple)) and len(py) == 1:  # 答案里的纵轴可以是只有一列的数组
        py = py[0]
    if isinstance(py, (list, tuple)) and py:
        return None  # 点名了几列一起画：场图只画一个量，不替用户丢掉其余的列
    if picks.get("group") not in (None, "", "none", "unsure"):
        return None  # 点名了分组：场图没有分组这一维，画了等于悄悄去掉（`none` / `unsure` 不是点名，同 `_resolve_roles`）
    named = [c for c in (px, py, pc) if isinstance(c, str)]
    if any(c not in cols for c in named) or len(set(named)) != len(named):
        return None  # 点名的列不是能用的数值列（或同一列担两个角色）：这条路不走，尊重点名
    x = y = color = v = None
    if isinstance(px, str) and isinstance(py, str) and isinstance(pc, str):
        x, y, color = px, py, pc
    elif (pair := _picked_pair(cols, px, py)) is not None:
        x, y = pair
        color = pc if isinstance(pc, str) and pc not in pair else _first_value(cols, pair)
        if color is None:
            return None
    elif isinstance(px, str) and isinstance(py, str):
        if picks.get("axes") == "user":
            return None  # 用户亲手选的横轴 / 纵轴：按用户选的画，不替他改成平面分布图
        partner = next(
            (a if b == px else b for a, b in _coordinate_pairs(cols) if px in (a, b)), None
        )
        if partner is None or partner == py:
            return None
        x, y, color = px, partner, py
    elif not named or named == [pc]:
        pairs = _coordinate_pairs(cols)
        if not pairs:
            v = _Values(values)
            pairs = _full_grid(s, cols, v)
        if not pairs:
            return None
        x, y = pairs[0]
        if pc is not None:  # 只点了颜色列：坐标仍按名字成对认，点名的颜色列不能是坐标
            if pc in (x, y):
                return None
            color = pc
        else:
            color = _first_value(cols, (x, y))
            if color is None:
                return None
    else:
        return None
    v = _Values(values) if v is None else v
    if not field_planar(v.nums(x), v.nums(y), v.nums(color)):
        return None
    return {
        "x": x,
        "y": y,
        "color": color,
        "options": {
            "x": [c for c in cols if c != y],
            "y": [c for c in cols if c != x],
            "color": [c for c in cols if c not in (x, y)],
        },
    }


def _composition_candidates(
    profile: adf.FolderProfile,
    entry: adf.TableEntry,
    found: tuple[str, tuple[str, ...]],
    *,
    confirmed: Confirmed,
    values: adf.DataSummary,
) -> Candidates | None:
    """构成图为主、同一批部分并排的柱为备选；都经 `validate_recipe` + `enforce_order`。一张都不合格 = None（回到原有规则，不出空备选）。"""
    x, parts = found
    roles = {
        "x": x,
        "y": list(parts),
        "group": None,
        "facet": None,
        "unit": None,
        "options": {"x": [x], "y": list(parts), "group": []},
    }
    tries = [
        ("stacked_bar", [("stacked_bar", "none", "main")]),
        ("grouped_bar", [("bar", "none", "main")]),
    ]
    picked: list[FigureRecipe] = []
    by_code: dict[int, str] = {}
    dropped: list[Dropped] = []
    for gi, (code, layers) in enumerate(tries):
        rec = _recipe(entry, code, "composition", layers, list(parts), x=x)
        problems = validate_recipe(profile, rec, confirmed=confirmed, values=values)
        if problems:
            dropped.append(Dropped(gi, tuple(problems)))
            continue
        picked.append(rec)
        by_code[id(rec)] = code
    res = enforce_order(profile, picked, confirmed=confirmed, values=values)
    items = tuple(Candidate(by_code[id(r)], r) for r in res.kept)
    if not items:
        return None
    return Candidates(
        entry.path, entry.sheet, items, tuple(dropped + list(res.dropped)), (), confirmed, roles
    )


def _share_candidates(
    profile: adf.FolderProfile,
    entry: adf.TableEntry,
    found: tuple[str, str, str, str | None],
    *,
    confirmed: Confirmed,
    values: adf.DataSummary,
) -> Candidates | None:
    """占比图（`share_default`）：一张堆叠柱，经 `validate_recipe` + `enforce_order`。不合格 = None（回到原有规则，不出空备选）。"""
    mode, name, col, whole = found
    layers = [("stacked_bar", "none", "main")]
    if mode == "long":
        rec = _recipe(entry, "stacked_bar", "composition", layers, [col], x=name, one_whole=True)
        roles = {"x": name, "y": [col], "group": None}
    else:
        rec = _recipe(entry, "stacked_bar", "composition", layers, [col], x=name, whole=whole)
        roles = {"x": name, "y": [col], "group": None}
    roles.update({"facet": None, "unit": None, "options": {"x": [name], "y": [col], "group": []}})
    problems = validate_recipe(profile, rec, confirmed=confirmed, values=values)
    if problems:
        return None
    res = enforce_order(profile, [rec], confirmed=confirmed, values=values)
    items = tuple(Candidate("stacked_bar", r) for r in res.kept)
    if not items:
        return None
    return Candidates(entry.path, entry.sheet, items, tuple(res.dropped), (), confirmed, roles)


def _panel_candidates(
    profile: adf.FolderProfile,
    entry: adf.TableEntry,
    found: tuple[str, tuple[str, ...], tuple[int, ...]],
    *,
    confirmed: Confirmed,
    values: adf.DataSummary,
    rest: tuple[str, ...],
    cells: dict[str, CellRule] | None = None,
    y_scale: str | None = None,
) -> Candidates | None:
    """上下分格的点 + 折线（与 `line_points` 同一套图元）；经 `validate_recipe` + `enforce_order`。不合格 = None（回到原有规则）。"""
    x, ys, panels = found
    roles = {
        "x": x,
        "y": list(ys),
        "group": None,
        "facet": None,
        "unit": None,
        "options": {"x": [x], "y": list(rest), "group": []},
    }
    rec = replace(
        _recipe(
            entry,
            "trend_facets",
            "trend",
            [("points", "none", "main")]
            if _wind_panels(values) == ys
            else [("points", "none", "main"), ("line", "none", "overlay")],
            list(ys),
            x=x,
        ),
        panels=panels,
    )
    # 纵轴刻度（与 `candidates_for` 趋势类同一口径）：每格各自对数纵轴；画出来的值全部 > 0 才真画，否则线性并报 `y_scale_note`
    if y_scale in Y_SCALE_PICKS:
        positive = _ys_positive(values, ys, cells, entry)
        if y_scale == "log" and positive is True:
            rec = replace(rec, scale="log_y")
            roles["y_scale"] = "log"
        elif y_scale == "log" and positive is False:
            roles["y_scale"], roles["y_scale_note"] = "linear", "nonpositive"
        elif y_scale == "linear" and positive is True:
            roles["y_scale"] = "linear"
    problems = validate_recipe(profile, rec, confirmed=confirmed, values=values)
    if problems:
        return None
    res = enforce_order(profile, [rec], confirmed=confirmed, values=values)
    items = tuple(Candidate("trend_facets", r) for r in res.kept)
    if not items:
        return None
    return Candidates(entry.path, entry.sheet, items, tuple(res.dropped), (), confirmed, roles)


def _field_candidates(
    profile: adf.FolderProfile,
    entry: adf.TableEntry,
    pick: dict,
    *,
    confirmed: Confirmed,
    values: adf.DataSummary,
) -> Candidates:
    """平面分布图为主、该量的分布直方图为备选（只有同一份场数据的这两张最有用）；都经 `validate_recipe` + `enforce_order`。"""
    x, y, color = pick["x"], pick["y"], pick["color"]
    options = {**pick["options"], "group": []}
    roles = {
        "x": x,
        "y": [y],
        "color": color,
        "group": None,
        "facet": None,
        "unit": None,
        "options": options,
        "field": True,
    }
    tries = [
        (
            "field_map",
            _recipe(
                entry,
                "field_map",
                "relationship",
                [("field_map", "none", "main")],
                [y],
                x=x,
                color=color,
            ),
        ),
        (
            "hist",
            _recipe(entry, "hist", "distribution", [("hist", "none", "main")], [color]),
        ),
    ]
    picked: list[FigureRecipe] = []
    by_code: dict[int, str] = {}
    dropped: list[Dropped] = []
    for gi, (code, rec) in enumerate(tries):
        problems = validate_recipe(profile, rec, confirmed=confirmed, values=values)
        if problems:
            dropped.append(Dropped(gi, tuple(problems)))
            continue
        picked.append(rec)
        by_code[id(rec)] = code
    res = enforce_order(profile, picked, confirmed=confirmed, values=values)
    items = tuple(Candidate(by_code[id(r)], r) for r in res.kept)
    dropped += list(res.dropped)
    if not items:
        return Candidates(
            entry.path,
            entry.sheet,
            (),
            tuple(dropped),
            ("all_candidates_rejected",),
            confirmed,
            roles,
        )
    return Candidates(entry.path, entry.sheet, items, tuple(dropped), (), confirmed, roles)


def _binned_error_shape(recipe: FigureRecipe, columns) -> bool:
    """只对单个测量画两个方向的界限，永远不沿箱中心插值。"""
    return bool(
        recipe.family == "trend"
        and isinstance(recipe.err, str)
        and recipe.err in columns[4::2]
        and recipe.scale == "linear"
        and not (
            recipe.cells
            or recipe.group
            or recipe.facet
            or recipe.unit
            or recipe.panels
            or recipe.stack
            or recipe.paired
            or recipe.keep_column
            or recipe.numcat
        )
        and recipe.order == "as_given"
        and recipe.x == columns[0]
        and recipe.y == (columns[3],)
        and recipe.layers == (Layer("points", "none", "main"),)
        and adf.bin_error_columns(columns)
    )


def _qualified_shape(recipe: FigureRecipe, columns) -> bool:
    return bool(
        _horizontal_ok(recipe)
        and recipe.scale == "linear"
        and recipe.order == "as_given"
        and recipe.orient == "h"
        and not (recipe.cells or recipe.keep_column or recipe.panels)
        and recipe.err in columns[3::2]
        and recipe.x == columns[0]
        and recipe.y == (columns[2],)
        and adf.qualified_sources(columns)
    )


def convention_of(recipe: FigureRecipe, values: adf.DataSummary | None) -> str | None:
    """这份配方该按哪条领域惯例画（`ai_data_conventions`）；没有 = None。横轴、纵轴已经定下，这里只看它们的名字与取值。"""
    if values is not None and _qualified_shape(recipe, values.columns):
        try:
            adf.qualified_error_geometry(
                values.columns, values.rows, recipe.x, recipe.y[0], recipe.err
            )
        except ValueError:
            return None
        return "qualified_errors"
    if values is not None and _binned_error_shape(recipe, values.columns):
        try:
            adf.bin_error_geometry(values.columns, values.rows, recipe.x, recipe.y[0], recipe.err)
        except ValueError:
            return None
        return "binned_errors"
    if recipe.convention == "analytes":
        axes = adf.analyte_columns(values)
        if axes and _analyte_axes_ok(recipe, values, axes):
            return "analytes"
        return None
    if values is not None and recipe.family == "interval" and len(recipe.y) == 3:
        v = _Values(values)
        lows = v.nums(recipe.y[1])
        own = [
            conventions.null_column(c, v.nums(c), lows)
            for c in values.columns
            if c not in recipe.y and values.per_column[c].kind == "numeric"
        ]
        return next((k for k in own if k), None) or conventions.null_value(recipe.y[0], lows)
    if values is not None and recipe.family == "comparison" and _is_ranked(recipe):
        nums = [a for c in recipe.y for a in _Values(values).nums(c) if a is not None]
        return (
            "zero_line" if nums and min(nums) < 0 < max(nums) and recipe.scale == "linear" else None
        )
    if recipe.family == "relationship" and recipe.color is None and recipe.x is not None:
        points_only = [layer.mark for layer in recipe.layers] == ["points"]
        said = (*values.columns, values.sheet, values.path_name) if values is not None else ()
        if not (points_only and conventions.phasor(recipe.x, recipe.y[0], said)):
            return None
        # 取值要在 0–1 里（右栏点出来的同名列也一样）：出了这个范围，半圆和它的坐标范围都说不通
        if values is not None and values.large is None:
            v = _Values(values)
            if any(
                a is not None and not 0 <= a <= 1 for c in (recipe.x, *recipe.y) for a in v.nums(c)
            ):
                return None
        return "phasor"
    if (
        recipe.family == "trend" and recipe.stack_xs
    ):  # 每两列是一组 x / y：横轴是合成的，名字仍看得出方向
        return "reversed_x" if conventions.reversed_x(recipe.x, recipe.stack) else None
    if values is None or recipe.family != "trend" or recipe.stack or recipe.x is None:
        return None
    x, ys = recipe.x, recipe.y
    if (
        [layer.mark for layer in recipe.layers] == ["step"]
        and recipe.scale == "linear"
        and not (recipe.group or recipe.facet or recipe.unit or recipe.panels or recipe.err)
        and survival_columns(values) == (x, ys)
    ):
        return "survival"
    if conventions.reversed_x(x, ys):
        return "reversed_x"
    if recipe.scale != "linear" or recipe.panels or values.large is not None or not values.rows:
        return None
    v = _Values(values)
    if conventions.nyquist(x, ys):
        return "nyquist_negated" if conventions.negated_imag(x, ys, v.nums(ys[0])) else "nyquist"
    if conventions.unit_diagonal(x, ys):
        cols = [[a for a in v.nums(c) if a is not None] for c in (x, *ys)]
        if all(c and min(c) >= 0 and max(c) <= 1 for c in cols):
            return "unit_diagonal"
    if conventions.decision_curve(ys):
        return "decision_curve"
    if recipe.err is None:
        if conventions.subjects(ys):
            return "subjects"
        if (
            values.region
            and values.header_layers
            and x == values.columns[0]
            and not (recipe.group or recipe.facet or recipe.unit)
        ):
            if any(ys == cols for _, cols in _subject_profiles(values)):
                return "subjects"
    return None


def _with_conventions(cands: Candidates, values: adf.DataSummary | None) -> Candidates:
    items = []
    for item in cands.items:
        found = convention_of(item.recipe, values)
        items.append(
            replace(item, recipe=replace(item.recipe, convention=found)) if found else item
        )
    return replace(cands, items=tuple(items))


def _respondent_measures(s: adf.DataSummary):
    """一个受试者一行的反应计数，或两个条件下各一行、每行有同一套编号参数。
    表形只决定按哪些列分别出图，是否配对仍要问。各项计数使用原值，不假设总试次数一致。
    """
    if (
        not s.rows
        or s.large is not None
        or s.sections
        or not 5 <= len(s.columns) <= MAX_CANDIDATES + 2
        or s.columns[0] not in s.id_like
        or error_columns(s)
    ):
        return None
    key = s.columns[0]
    ids = {row[0].strip() for row in s.rows}
    if "" in ids:
        return None
    by = coded_group(s)
    if by:
        if (
            by != s.columns[1]
            or len(ids) != len(s.rows)
            or s.per_column[by].numeric != len(s.rows)
            or not conventions.response_counts(s.columns[2:])
        ):
            return None
        ys = s.columns[2:]
        for col in ys:
            if any(n < 0 or not n.is_integer() for n in _numbers(s, col)):
                return None
    else:
        by = s.columns[-1]
        ys = s.columns[1:-1]
        if (
            s.groups.get(by) != 2
            or s.per_column[by].text_count != len(s.rows)
            or len(ids) * 2 != len(s.rows)
            or not conventions.numbered_measures(ys)
            or _pairing_unit(s, by, [key]) != key
        ):
            return None
    if any(c in s.id_like or s.per_column[c].numeric != len(s.rows) for c in ys):
        return None
    return by, ys


def _block_quantity(block) -> str:
    """一块里各列共同的前几层表头 = 指标名；一层都不共同时取第一列组名之前那一段。"""
    levels = [c.split(" · ")[:-1] for c in block]
    same = [names[0] for names in zip(*levels) if len(set(names)) == 1]
    shared = same if all(lv[: len(same)] == same for lv in levels) else []
    return " · ".join(shared) or block[0].rpartition(" · ")[0]


def _curves_with_other_quantity(s, core) -> Candidates | None:
    """同一个量的多条曲线各有误差，另报一个不同的量。分两张图，各自沿用普通趋势图的校验。"""
    if (
        not _has_rows(s)
        or s.layout != "wide"
        or not 6 <= len(s.columns) <= 2 * MULTI_Y_MAX + 2
        or s.sections
        or s.groups
        or s.id_like
        or s.row_index
    ):
        return None
    x, *cols = s.columns
    if not conventions.pair_axis(x) or not _sorted_column(s, x):
        return None
    if any(s.per_column[c].numeric != len(s.rows) for c in s.columns):
        return None
    owners = error_owners(s, (x,))
    ys = [c for c in cols if c in owners.values()]
    rest = [c for c in cols if c not in owners and c not in ys]
    if len(rest) != 1 or len(ys) != len(owners) or not multi_y_ok(s, ys):
        return None
    shared = conventions.shared_quantity(ys)
    other = rest[0]
    if (
        not shared
        or not conventions.different_quantity(shared[0], other)
        or other in sample_size_columns(s)
        or conventions.count_or_p(other)
        or conventions.count_of(other)
        or other in s.constant
        or other in s.design
    ):
        return None
    # 只指定要复核的纵轴，横轴仍须由规则独自认出。误差有歧义、负值或横坐标重复时，第一张不会是 line_err。
    measured = core({"y": ys})
    if not isinstance(measured, Candidates) or not measured.items:
        return None
    curves = measured.items[0]
    if curves.code != "line_err" or curves.recipe.x != x or curves.recipe.y != tuple(ys):
        return None
    second = core({"y": other})
    if not isinstance(second, Candidates) or not second.items:
        return None
    plain = second.items[0]
    if plain.code != "line_points" or plain.recipe.x != x or plain.recipe.y != (other,):
        return None
    return replace(
        measured, items=(replace(curves, quantity=shared[0]), replace(plain, quantity=other))
    )


def _each_quantity(blocks, picks: dict | None, core, *, by=None) -> Candidates | NeedsChoice | None:
    """每个指标各出自己的分组比较，轮流排（第一张是第一个指标）。指定分组列时一个指标占一列，仍保留是否配对的提问。"""
    each = []
    for b in blocks or ():
        roles = {"group": by, "y": b[0]} if by else {"y": list(b)}
        result = core({**(picks or {}), "x": "none", **roles})
        if (
            by
            and not each
            and isinstance(result, NeedsChoice)
            and result.question_code == "pick_pairing"
        ):
            return result
        if not isinstance(result, Candidates) or not result.items:
            return None
        each.append(result)
    if not each:
        return None
    # 各指标的标题码、画法都相同：候选上带指标名，界面才分得开它们。
    named = [
        [replace(c, quantity=b[0] if by else _block_quantity(b)) for c in one.items]
        for b, one in zip(blocks, each)
    ]
    turns = [c for row in zip_longest(*named) for c in row if c is not None]
    out = replace(each[0], items=tuple(turns[:MAX_CANDIDATES]))
    return _with_identified_axes(out) if by else out


def _checked_error(item, profile, out, values, summary):
    """只给原始点叠加已和原表逐组核对过的误差类型，误差棒始终从同组原值重新算。"""
    if item.code != "points_mean":
        return item
    rec = replace(
        item.recipe,
        layers=(
            Layer("jitter"),
            Layer("hline_summary", summary, "overlay"),
            Layer("errorbar", summary, "overlay"),
        ),
    )
    if validate_recipe(profile, rec, confirmed=out.confirmed, values=values):
        return item
    return replace(item, recipe=rec)


def _section_comparisons(profile, entry, confirmed, values, picks):
    """并排面板按面板和组名分开。重复值表的每个量单独给一张点图，不跨量配对。"""
    if (
        not isinstance(entry, adf.TableEntry)
        or getattr(entry, "merge", None) is not None
        or picks.get("replicates") == "off"
        or picks.get("design")
    ):
        return None
    label, *cols = values.columns
    if values.sections == "replicates":
        # 每一条均值短线仅使用同一次实验、同一条件下的测量，绝不跨试验合算误差或样本量。
        vname, cname = stack_names(cols)
        rec = _recipe(
            entry,
            "points_mean",
            "comparison",
            [("jitter", "none", "main"), ("hline_summary", "mean_sd", "overlay")],
            [vname],
            x=cname,
            group=label,
            stack_x=label,
            stack=tuple(cols),
            stack_labels=tuple(cols),
        )
        if enforce_order(profile, [rec], confirmed=confirmed, values=values).kept:
            roles = {
                "x": None,
                "y": cols,
                "group": label,
                "facet": None,
                "options": {"x": cols, "y": cols, "group": [label]},
            }
            return Candidates(
                entry.path,
                entry.sheet,
                (Candidate("points_mean", rec),),
                confirmed=confirmed,
                roles=roles,
            )
        return None
    if values.sections == "panels":
        found = (label, tuple((c, c) for c in cols))
        out = _row_group_candidates(profile, entry, found, confirmed, values, picks)
        if out:
            return replace(
                out,
                items=tuple(
                    _checked_error(item, profile, out, values, "mean_sem") for item in out.items
                ),
            )
        return None
    items = []
    for title in values.section_details:
        prefix = title + adf.LAYER_SEP
        members = tuple(
            (c, c.removeprefix(prefix) if values.sections == "factors" else STACK_VALUE)
            for c in cols
            if c.startswith(prefix)
        )
        out = _row_group_candidates(profile, entry, (label, members), confirmed, values, picks)
        if not out or out.items[0].code != "points_mean":
            return None
        item = out.items[0]
        if values.sections == "rows":
            item = _checked_error(item, profile, out, values, "mean_sem")
        items.append(replace(item, quantity=title))
        if len(items) == 1:
            first = out
    if items:
        return replace(first, items=tuple(items))
    return None


def _signed_measurements(profile, entry, confirmed, s, sources, *, by_category=False):
    """每个来源单独给一张。分箱区间或偏差不能互证时，只展示原始中心点。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    index = 2 if by_category else 3
    x, y = s.columns[0], s.columns[index]
    choices = {"x": list(s.columns), "y": list(s.columns), "group": []}
    roles = {"x": x, "y": [y], "group": None, "facet": None, "options": choices}
    points = [("points", "none", "main")]
    if len(sources) <= MAX_CANDIDATES:
        recipes = [
            _recipe(
                entry,
                "points_err",
                "comparison" if by_category else "trend",
                points,
                [y],
                x=x,
                err=upper,
                err_kind="unknown",
                orient="h" if by_category else "v",
                convention="qualified_errors" if by_category else "binned_errors",
            )
            for upper in s.columns[index + 1 :: 2]
        ]
        checked = enforce_order(profile, recipes, confirmed=confirmed, values=s)
        if len(checked.kept) == len(sources):
            items = tuple(Candidate("points_err", r, quantity=r.err[:-2]) for r in checked.kept)
            return Candidates(entry.path, entry.sheet, items, confirmed=confirmed, roles=roles)
    if by_category:
        return Candidates(
            entry.path, entry.sheet, (), reasons=("all_candidates_rejected",), confirmed=confirmed
        )
    raw = _recipe(entry, "scatter", "relationship", points, [y], x=x)
    checked = enforce_order(profile, [raw], confirmed=confirmed, values=s)
    items = tuple(Candidate("scatter", r) for r in checked.kept)
    return Candidates(
        entry.path,
        entry.sheet,
        items,
        dropped=checked.dropped,
        reasons=() if items else ("all_candidates_rejected",),
        confirmed=confirmed,
        roles=roles,
    )


def _validation_views(profile, entry, confirmed, s, picks):
    """提供明确标注假设的试验误差图，以及完全不分配误差列的对照图。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    x, y, err, group = s.columns
    xs = _Values(s).nums(x)
    wide = min(xs) > 0 and max(xs) / min(xs) >= LOG_X_MIN_RATIO and len(set(xs)) >= LOG_X_MIN_LEVELS
    log = wide and picks.get("x_scale") != "linear"
    roles = {
        "x": x,
        "group": group,
        "facet": None,
        "y": [y],
        "options": {"x": [x, y], "y": [x, y], "group": [group]},
    }
    if wide:
        roles["x_scale"] = "log" if log else "linear"
    options = [("line_err", {"err": err, "err_kind": "unknown"}), ("line_points", {})]
    curves = [
        _recipe(
            entry,
            code,
            "trend",
            [("points", "none", "main"), ("line", "none", "overlay")],
            [y],
            x=x,
            group=group,
            scale="log_x" if log else "linear",
            **extras,
        )
        for code, extras in options
    ]
    order = enforce_order(profile, curves, confirmed=confirmed, values=s)
    if order.kept:
        return Candidates(
            entry.path,
            entry.sheet,
            tuple(Candidate(r.why, r) for r in order.kept),
            confirmed=confirmed,
            roles=roles,
        )
    return None


def _elapsed_distributions(profile, entry, confirmed, s):
    """首图只给观测差值的经验分布，按来源拆开供对照。未用不完整的区间拟合潜在分布。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    source = s.columns[0]
    y = s.columns[-1]
    recs = [
        _recipe(entry, code, "distribution", [("ecdf", "none", "main")], [y], group=group)
        for code, group in (("ecdf", None), ("ecdf_groups", source))
    ]
    order = enforce_order(profile, recs, confirmed=confirmed, values=s)
    if order.kept:
        numeric = s.columns[1:]
        roles = {
            "x": None,
            "group": None,
            "y": [y],
            "facet": None,
            "options": {"x": numeric, "y": numeric, "group": [source]},
        }
        return Candidates(
            entry.path,
            entry.sheet,
            tuple(Candidate(r.why, r) for r in order.kept),
            confirmed=confirmed,
            roles=roles,
        )
    return None


def _analyte_axes_ok(recipe, s, axes):
    """比较图和位置散点图都不能少一个分组维度。每次校验都要用到当前读数。"""
    _subject, x, panel, y, pos = axes
    if (
        recipe.y != (y,)
        or y in error_columns(s)
        or recipe.facet != panel
        or recipe.unit
        or recipe.stack
        or recipe.keep_levels
        or recipe.paired
        or recipe.cells != _analyte_rules(s, y)
        or recipe.numcat
        or recipe.err
    ):
        return False
    if recipe.family == "comparison":
        if recipe.x != x or recipe.group is not None:
            return False
    elif recipe.family == "relationship":
        if not pos or recipe.x != pos or recipe.group != x:
            return False
    else:
        return False
    try:
        adf.check_analytes(
            s.columns, s.rows, axes, MAX_GROUP_LEVELS, MAX_FACETS, bool(recipe.cells)
        )
    except ValueError:
        return False
    return True


def _analyte_rules(s, y):
    return (CellRule(y, "skip"),) if s.per_column[y].kind == "mixed" else ()


def _analyte_views(profile, entry, confirmed, s, axes, cells, layout):
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    _subject, x, panel, y, pos = axes
    names = [list(dict.fromkeys(r[s.columns.index(c)].strip() for r in s.rows)) for c in (panel, x)]
    at = [s.columns.index(c) for c in (x, panel, y)]
    counts = {}
    for r in s.rows:
        if adf.parse_cell(r[at[2]])[0] == "numeric":
            key = r[at[0]].strip(), r[at[1]].strip()
            counts[key] = counts.get(key, 0) + 1
    repeated = any(len({counts.get((g, p)) for p in names[0]}) > 1 for g in names[1])
    if not adf.analyte_grid_fits(*names, *(layout or ()), repeated=repeated):
        return None  # 这个栏宽下任何列数都排不下：仍给原来的首图
    rules = _analyte_rules(s, y)
    if cells and tuple(cells.values()) != rules:
        return None  # 用户明确指定了别的处理，仍按原流程执行。
    items = []
    for code, layers in (
        ("points_mean", [("jitter", "none", "main"), ("hline_summary", "mean_sd", "overlay")]),
        ("box_points", [("box", "none", "main"), ("jitter", "none", "overlay")]),
    ):
        r = _recipe(
            entry,
            code,
            "comparison",
            layers,
            [y],
            x=x,
            facet=panel,
            convention="analytes",
            cells=rules,
        )
        if not validate_recipe(profile, r, confirmed=confirmed, values=s):
            items.append(Candidate(code, r))
    if not items:
        return None
    # 栏宽放不下位置图时只是不给这一张，比较图照给
    if pos and adf.analyte_grid_fits(*names, *(layout or ()), positions=True):
        # 位置可能是有意义的采样坐标。按物质分开保留位置图，既不拟合也不把相邻位置连线。
        scatter = _recipe(
            entry,
            "scatter",
            "relationship",
            [("points", "none", "main")],
            [y],
            x=pos,
            group=x,
            facet=panel,
            convention="analytes",
            cells=rules,
        )
        if validate_recipe(profile, scatter, confirmed=confirmed, values=s):
            return None
        items.append(Candidate("scatter", scatter))
    if rules and not cells:
        # 必须先通过上述校验，确认文字格全是明确缺失，且跳过后每组仍能比较。
        # 使用和其它混合列相同的提问、默认处理和逐行告知。缺失不等于 0。
        question = mixed_cells_question(s, [y], tuple(s.columns))
        return replace(question, identified_axes=True)
    roles = {
        "x": x,
        "y": [y],
        "group": None,
        "facet": panel,
        "unit": None,
        "options": {
            "x": [c for c in s.columns if c in (x, pos, panel)],
            "y": [c for c in s.columns if c in (y, pos)],
            "group": [c for c in s.columns if c in (x, panel)],
        },
    }
    return Candidates(entry.path, entry.sheet, tuple(items), confirmed=confirmed, roles=roles)


def _kinetic_views(profile, entry, confirmed, s):
    """各个线性化图只用自己的一对坐标。每个条件独立拟合，样本数不足则只画点。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    log, ratio, root, qt, *labels = s.section_details
    time = s.columns[0]
    group = "Series" if len(labels) > 1 else None
    items = []
    for x, y in ((time, log), (time, ratio), (root, qt)):
        for code in ("scatter_fit", "scatter"):
            layers = [("points", "none", "main")]
            if code == "scatter_fit":
                layers.append(("fit_line", "none", "overlay"))
            r = _recipe(entry, code, "relationship", layers, [y], x=x, group=group)
            if not validate_recipe(profile, r, confirmed=confirmed, values=s):
                title = y if group else y + adf.LAYER_SEP + labels[0]
                items.append(Candidate(code, r, quantity=title))
                break
    if len(items) == 3:
        roles = {
            "x": time,
            "group": group,
            "facet": None,
            "y": [log],
            "options": {
                "x": [time, root],
                "y": [log, ratio, qt],
                "group": [group] if group else [],
            },
        }
        return Candidates(entry.path, entry.sheet, tuple(items), confirmed=confirmed, roles=roles)
    return None


def _layered_summary_pairs(s):
    """一行一个类别，不同的指标各有一组表头、一列测量和一列误差。同一指标在多组重复时沿用原分组规则。"""
    if s.sections or len(s.columns) not in (5, 7, 9) or not 2 <= len(s.rows) <= MAX_RANKING_ITEMS:
        return ()
    x, *rest = s.columns
    if s.per_column[x].kind != "text" or any(adf.layer_of(c) is None for c in rest):
        return ()
    labels = {r[0].strip() for r in s.rows}
    if not all(labels) or len(labels) != len(s.rows):
        return ()
    owners = error_owners(s, (x,))
    pairs = []
    heads, leaves = set(), set()
    for y, error in zip(rest[::2], rest[1::2]):
        metric = adf.layer_of(y)
        uncertainty = adf.layer_of(error)
        if not metric or not uncertainty or owners.get(error) != y or metric[0] != uncertainty[0]:
            return ()
        heads.add(metric[0])
        leaves.add(metric[1].casefold())
        pairs.append((error, y))
    if len(heads) != len(pairs) or len(leaves) == 1:
        return ()
    if not _y_pairs(s, s, tuple(rest[::2]), (x,)):
        return ()
    return tuple(pairs)


def _mean_profiles(s: adf.DataSummary):
    """选区内若干套「时间、均值、均值标准误」。各自的时钟、量和误差都属于同一表头。"""
    if not s.region or len(s.columns) not in (3, 6, 9, 12) or s.sections or s.large:
        return ()
    if len(s.columns) > 3 and not s.header_layers:
        return ()
    if not all(adf.mean_error_unit(e) for e in s.columns[2::3]):
        return ()
    if len(s.rows) < MIN_X_TREND or any(s.per_column[c].numeric != len(s.rows) for c in s.columns):
        return ()
    owners = error_owners(s)
    seen = set()
    blocks = []
    for x, y, e in zip(s.columns[::3], s.columns[1::3], s.columns[2::3]):
        title, _, leaf = x.rpartition(adf.LAYER_SEP)
        if (
            title in seen
            or y.rpartition(adf.LAYER_SEP)[0] != title
            or owners.get(e) != y
            or not conventions.time_axis(leaf)
            or not _sorted_column(s, x)
            or len(set(_numbers(s, x))) != len(s.rows)
            or min(_numbers(s, e)) < 0
        ):
            return ()
        seen.add(title)
        blocks.append((title, x, y, e))
    return tuple(blocks)


def _mean_profile_views(profile, entry, confirmed, s, blocks):
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    layers = [("points", "none", "main"), ("line", "none", "overlay")]
    recs = [
        _recipe(entry, "line_err", "trend", layers, [y], x=x, err=e, err_kind=error_kind_of(s, e))
        for _, x, y, e in blocks
    ]
    kept = enforce_order(profile, recs, confirmed=confirmed, values=s).kept
    if len(kept) != len(blocks):
        return None
    items = tuple(
        Candidate("line_err", r, quantity=title or None) for (title, *_), r in zip(blocks, kept)
    )
    roles = {
        "x": kept[0].x,
        "y": list(kept[0].y),
        "group": None,
        "facet": None,
        "unit": None,
        "options": {"x": s.columns[::3], "y": s.columns[1::3], "group": []},
    }
    return Candidates(entry.path, entry.sheet, items, confirmed=confirmed, roles=roles)


def _adjacent_measurements(s):
    """编号后有两套同名、同单位的测量和指数，中间有整列间隔。每个指数只配本栏测量。
    单位相同的多个量之间难以取舍，保留在角色选择器里。整列未报的量不借用另一栏的值。
    """
    if (
        not s.header_layers
        or not s.header_layers[2]
        or not s.rows
        or s.sections
        or len(s.columns) % 2 == 0
        or s.columns[0] not in s.id_like
    ):
        return ()
    width = len(s.columns) // 2
    gap = s.header_layers[2]
    if not 3 <= width <= MAX_XY_PAIRS or tuple(gap) != tuple(
        range(1 + width, 1 + width + len(gap))
    ):
        return ()
    left, right = s.columns[1 : 1 + width], s.columns[1 + width :]
    names = [_sheet_copies(pair, s) for pair in zip(left, right)]
    if not all(names) or not conventions.difference_index(names[-1]) or error_columns(s):
        return ()
    units = [adf.column_unit(c) for c in names[:-1]]
    if not all(units):
        return ()
    ids = {row[0].strip() for row in s.rows}
    if "" in ids or len(ids) != len(s.rows):
        return ()
    pairs = []
    for block in (left, right):
        x = block[-1]
        nums = _numbers(s, x)
        if len(nums) != len(s.rows) or len(set(nums)) < 3 or min(nums) < -1 or max(nums) > 1:
            return ()
        same = []
        for y, u in zip(block[:-1], units):
            col = s.per_column[y]
            if col.empty == len(s.rows):
                continue
            if col.numeric != len(s.rows):
                return ()
            if units.count(u) == 1 and len(set(_numbers(s, y))) >= 2:
                same.append((x, y))
        if not same:
            return ()
        pairs.extend(reversed(same))
    return tuple(pairs) if len(pairs) <= MAX_CANDIDATES else ()


def _cycle_measures(s):
    """多次走过同一套时间点。不同刻度的指标各自汇总，不能把 pH 与浓度放在一根轴上。
    只有时间序列里每一轮都有相同坐标才成立。不假定一轮代表一个受试者，也不据此补编号。
    """
    if (
        not s.rows
        or s.sections
        or s.clock_mode
        or s.groups
        or s.id_like
        or not 3 <= len(s.columns) <= MAX_CANDIDATES + 2
    ):
        return ()
    x, *cols = s.columns
    if (
        s.design.get(x) != "block"
        or not conventions.time_axis(x)
        or error_columns(s)
        or any(s.per_column[c].kind != "numeric" for c in cols)
    ):
        return ()
    scales = {c: ("pH" if c == "pH" else _unit_of(c, s)) for c in cols}
    ys = [c for c in cols if scales[c]]
    if (
        len({scales[y] for y in ys}) < 2
        or len(ys) > MAX_CANDIDATES
        or len(cols) - len(ys) > 1
        or cols[: len(ys)] != ys
    ):
        return ()
    xs = _numbers(s, x)
    grid = sorted(set(xs))
    if (
        len(xs) != len(s.rows)
        or len(grid) < adf.DESIGN_BLOCK_MIN_DISTINCT
        or xs != grid * (len(xs) // len(grid))
        or any(_differs_by_cycle(s, c, len(grid)) for c in cols)
    ):
        return ()
    # 没写单位的那一列排得下时也单独出一张：分开画不是把它丢掉（排不下时仍可在选列里取到）
    return tuple((x, y) for y in (cols if len(cols) <= MAX_CANDIDATES else ys))


#: 一轮之内的起伏不到整列起伏的这个比例 = 这一列主要在轮与轮之间变：是设定的条件，不是随时间测出来的量
_CYCLE_STEADY = 0.2


def _differs_by_cycle(s, col, size):
    """这一列是不是记着各轮的条件（温度、剂量……）。是的话各轮不能按时间合起来取均值。"""
    values = _Values(s).nums(col)
    found = [v for v in values if v is not None]
    spread = max(found, default=0) - min(found, default=0)
    within = [
        max(part) - min(part)
        for i in range(0, len(values), size)
        if (part := [v for v in values[i : i + size] if v is not None])
    ]
    return spread > 0 and max(within) <= _CYCLE_STEADY * spread


def _measurement_views(profile, entry, confirmed, s, pairs, *, cycles):
    """每一组坐标独自成图，经原有的列角色、样本数、误差和重复横坐标校验。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    if cycles:
        code, family = "line_band", "trend"
        layers = [
            ("line", "mean_sd", "main"),
            ("band", "mean_sd", "overlay"),
            ("points", "none", "overlay"),
        ]
    else:
        code, family = "scatter", "relationship"
        layers = [("points", "none", "main")]
    recs = [_recipe(entry, code, family, layers, [y], x=x) for x, y in pairs]
    kept = enforce_order(profile, recs, confirmed=confirmed, values=s).kept
    if len(kept) != len(pairs):
        return None
    opts = [c for c in s.columns[1:] if s.per_column[c].numeric]
    roles = {
        "x": kept[0].x,
        "y": list(kept[0].y),
        "group": None,
        "facet": None,
        "unit": None,
        "options": {"x": [kept[0].x] if cycles else opts, "y": opts, "group": []},
    }
    if cycles and len(kept) < len(opts):  # 备选排不下的读数：依据行上照实说还有列没画
        roles["columns_left"] = {"shown": len(kept), "total": len(opts)}
    items = tuple(Candidate(code, r, quantity=r.y[0]) for r in kept)
    return Candidates(entry.path, entry.sheet, items, confirmed=confirmed, roles=roles)


def _reference_views(profile, entry, confirmed, s):
    """让室温、对照状态也占一个位置。各自的误差跟着测量列，按不同方法得到的整组计数也彼此分开。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    x, *cols = s.columns
    points = None
    blocks = []
    if s.reference_axis == "temperature":
        owners = error_owners(s, (x,))
        ys = tuple(c for c in cols if c in owners.values())
        if not 2 <= len(ys) <= MAX_CANDIDATES or not (pairs := _y_pairs(s, s, ys, (x,))):
            return None
        points = _summary_points(
            profile, entry, confirmed, s, pairs=tuple((e, y) for y, e in pairs)
        )
        if not points or len(points.items) != len(ys):
            return None
        # 还报了同一量的其他测量，但没给误差：另附一张只用原值的并排柱，绝不把缺的误差填成零。
        shared = conventions.shared_quantity(ys)
        if shared and len(ys) < MAX_CANDIDATES:
            same = [
                c
                for c in cols
                if c not in owners and c.casefold().endswith(" " + shared[0].casefold())
            ]
            if len(same) > len(ys) and conventions.shared_quantity(same):
                blocks.append(same)
    else:
        blocks = [cols[i : i + 2] for i in range(0, len(cols), 2)]
    if not blocks:
        return points
    bars = [
        _recipe(entry, "grouped_bar", "composition", [("bar", "none", "main")], ys, x=x)
        for ys in blocks
    ]
    kept = enforce_order(profile, bars, confirmed=confirmed, values=s).kept
    if len(kept) != len(bars):
        return points
    items = tuple(Candidate("grouped_bar", r, quantity=" / ".join(r.y)) for r in kept)
    if points:
        return replace(points, items=points.items + items)
    roles = {
        "x": x,
        "y": list(kept[0].y),
        "group": None,
        "facet": None,
        "unit": None,
        "options": {"x": [x], "y": cols, "group": []},
    }
    return Candidates(entry.path, entry.sheet, items, confirmed=confirmed, roles=roles)


def _summary_points(profile, entry, confirmed, s, named=(), *, pairs=()):
    """每种指标各自的点和原表误差。不从汇总行伪造观测、配对或显著性。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    pairs = pairs or s.stated_errors
    profile_data = s.sections == "profiles"
    x = s.columns[1] if profile_data else s.columns[0]
    group = s.columns[-1] if profile_data and len(s.columns) > len(s.section_details) else None
    recs = [
        _recipe(
            entry,
            "points_err",
            "trend" if profile_data else "comparison",
            [("points", "none", "main")],
            [y],
            x=x,
            group=group,
            err=e,
            err_kind=error_kind_of(s, e),
        )
        for e, y in pairs
    ]
    if named:
        recs.sort(key=lambda r: r.y[0] not in named)
    order = enforce_order(profile, recs, confirmed=confirmed, values=s)
    if order.kept:
        roles = {
            "x": x,
            "group": group,
            "facet": None,
            "y": list(order.kept[0].y),
            "options": {
                "x": [x],
                "y": [y for _, y in pairs],
                "group": [group] if group else [],
            },
        }
        return Candidates(
            entry.path,
            entry.sheet,
            tuple(Candidate("points_err", r, quantity=r.y[0]) for r in order.kept),
            confirmed=confirmed,
            roles=roles,
        )
    return None


def _cited_scatter(profile, entry, confirmed, s):
    """两列实测值按文献分色。站点编号、文献年份和地区都不是连续坐标。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    x, y, source, _ = s.columns[-4:]
    r = _recipe(
        entry, "scatter", "relationship", [("points", "none", "main")], [y], x=x, group=source
    )
    order = enforce_order(profile, [r], confirmed=confirmed, values=s)
    if not order.kept:
        return None
    groups = [c for c in s.columns if c in s.groups and s.groups[c] <= MAX_GROUP_LEVELS]
    roles = {
        "x": x,
        "y": [y],
        "group": source,
        "facet": None,
        "options": {"x": [x, y], "y": [x, y], "group": groups},
    }
    return Candidates(
        entry.path,
        entry.sheet,
        (Candidate("scatter", order.kept[0]),),
        confirmed=confirmed,
        roles=roles,
    )


def _station_views(profile, entry, confirmed, s):
    """按取样深度展示原值。不同站位不连线，水深、取样深度不能唯一定位观测时不提供颜色图。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    name, water, depth, y, lat, lon = s.section_details
    group = name if s.groups.get(name, 0) in range(2, MAX_GROUP_LEVELS + 1) else None
    recs = [
        _recipe(
            entry,
            "scatter",
            "relationship",
            [("points", "none", "main")],
            [y],
            x=depth,
            group=group,
        )
    ]
    data = _Values(s)
    places = [
        (d, h) for d, h, v in zip(data.nums(depth), data.nums(water), data.nums(y)) if v is not None
    ]
    if len(set(places)) == len(places) and not field_equal_axes(depth, water):
        recs.append(
            _recipe(
                entry,
                "field_map",
                "relationship",
                [("field_map", "none", "main")],
                [water],
                x=depth,
                color=y,
            )
        )
    order = enforce_order(profile, recs, confirmed=confirmed, values=s)
    if not order.kept or order.kept[0].why != "scatter":
        return None
    options = [depth, water, lat, lon, y]
    roles = {
        "x": depth,
        "y": [y],
        "group": group,
        "facet": None,
        "options": {"x": options, "y": options, "group": [name] if group else []},
    }
    return Candidates(
        entry.path,
        entry.sheet,
        tuple(Candidate(r.why, r) for r in order.kept),
        confirmed=confirmed,
        roles=roles,
    )


def _section_trends(profile, entry, confirmed, s):
    """同一个横轴上按量分图。每次随访的上下界只跟对应中心值，原始分箱频数不再做分布统计。"""
    if not isinstance(entry, adf.TableEntry) or getattr(entry, "merge", None) is not None:
        return None
    x, facet = s.columns[0], None
    recs = []
    quantities = {}
    if s.sections == "depth_profile":
        options = list(s.columns[1:])
        quantities[tuple(options)] = options[0]
        # 两个连续有值的位置之间才画线；每个观测都孤立时只画点。
        measured = [bool(a and b) for a, b in s.rows]
        connected = any(i and j for i, j in zip(measured, measured[1:]))
        layers = [("points", "none", "main")]
        if connected:
            layers.append(("line", "none", "overlay"))
        recs.append(
            _recipe(
                entry,
                "line_points" if connected else "scatter",
                "trend" if connected else "relationship",
                layers,
                options,
                x=x,
            )
        )
    elif s.sections == "interleaved":
        options = list(s.columns[1:])
        for name in s.section_details[:2]:
            ys = tuple(c for c in options if c.startswith(name + adf.LAYER_SEP))
            quantities[ys] = name
            recs.append(_recipe(entry, "scatter", "trend", [("points", "none", "main")], ys, x=x))
    elif s.sections == "sparse_series":
        options = list(s.columns[1:])
        quantities[tuple(options)] = s.section_details[0]
        recs.append(_recipe(entry, "scatter", "trend", [("points", "none", "main")], options, x=x))
    elif s.sections == "followup":
        first, second, diff = s.section_details
        facet = s.columns[1]
        options = list(s.section_details)
        for ys in ((first, second), (diff,)):
            errors = tuple(y + " 95% CI" for y in ys)
            quantities[ys] = " / ".join(ys)
            recs.append(
                _recipe(
                    entry,
                    "line_err",
                    "trend",
                    [("points", "none", "main"), ("line", "none", "overlay")],
                    ys,
                    x=x,
                    facet=facet,
                    err=errors if len(ys) > 1 else errors[0],
                    err_kind=("ci95",) * len(ys) if len(ys) > 1 else "ci95",
                )
            )
    else:
        if s.sections == "bin_counts":
            options = list(s.columns[1:])
            quantities[tuple(options)] = s.section_details[1]
        else:
            options = list(s.columns[2:])
            for title in s.section_details:
                quantities[tuple(c for c in options if c.startswith(title + adf.LAYER_SEP))] = title
        for ys in quantities:
            recs.append(
                _recipe(
                    entry,
                    "line_points",
                    "trend",
                    [("points", "none", "main"), ("line", "none", "overlay")],
                    ys,
                    x=x,
                )
            )
    order = enforce_order(profile, recs, confirmed=confirmed, values=s)
    if order.kept:
        roles = {
            "x": x,
            "y": list(order.kept[0].y),
            "facet": facet,
            "group": None,
            "options": {"x": [x], "y": options, "group": [facet] if facet else []},
        }
        return Candidates(
            entry.path,
            entry.sheet,
            tuple(Candidate(r.why, r, quantity=quantities[r.y]) for r in order.kept),
            confirmed=confirmed,
            roles=roles,
        )
    return None


def _section_views(profile, entry, confirmed, s, picks, hint, named) -> Candidates | None:
    """已核对的各段有各自的画法。仅允许按名称缩小整套指标的范围，不改用户指定的列。"""
    if s.sections == "profiles":
        x = s.columns[1]
        measured = {y for _, y in s.stated_errors}
        if set(named) <= measured | {x} and adf._x_from_phrase(hint or "", s.columns) in (None, x):
            return _summary_points(profile, entry, confirmed, s, named)
        return None
    if named:
        return None
    if s.sections == "cited_pairs":
        return _cited_scatter(profile, entry, confirmed, s)
    if s.sections == "station_profiles":
        return _station_views(profile, entry, confirmed, s)
    if s.sections == "kinetic":
        return _kinetic_views(profile, entry, confirmed, s)
    if s.sections == "validation":
        return _validation_views(profile, entry, confirmed, s, picks)
    if s.sections == "elapsed":
        return _elapsed_distributions(profile, entry, confirmed, s)
    if s.sections in ("treatments", "reported"):
        return _summary_points(profile, entry, confirmed, s)
    if s.sections in (
        "followup",
        "bin_counts",
        "intervals",
        "sparse_series",
        "interleaved",
        "depth_profile",
    ):
        return _section_trends(profile, entry, confirmed, s)
    if s.sections in adf.GROUP_SECTIONS:
        return _section_comparisons(profile, entry, confirmed, s, picks)
    return None


def default_candidates(
    profile: adf.FolderProfile,
    *,
    table: str | None = None,
    sheet: str | None = None,
    confirmed: Confirmed,
    hint: str | None = None,
    values: adf.DataSummary | None = None,
    picks: dict | None = None,
    cells: dict[str, CellRule] | None = None,
    layout: tuple[float, float, float] | None = None,
) -> Candidates | NeedsChoice | MixedCells:
    """见 `_default_candidates_core`；数值矩阵（`heatmap_columns`）在常规备选之后多给一张热图（`_with_heatmap`）。"""
    if values is not None and (ask := _sem_question(values, hint, picks or {})) is not None:
        return ask
    # 用户在右栏点了「数据排布」且形状成立（不成立当没点，与 `_default_candidates_core` 一致）：按名字 / 形状换首选图的几条都让路
    original_picks = dict(picks or {})
    asked = (picks or {}).get("wide")
    laid_out = values is not None and (
        (asked == "groups" and wide_groups(values) is not None)
        or (asked == "xy_pairs" and xy_pairs(values) is not None)
    )
    free_roles = not cells and not any(
        (picks or {}).get(k) not in (None, "unsure") for k in ("x", "y", "group", "unit", "wide")
    )
    named = adf._mentioned(hint or "", values.columns if values is not None else [])
    unasked = free_roles and not named
    if (
        values is not None
        and not cells
        and not named
        and not values.sections
        and values.layout != "matrix"
        and confirmed.design is None
        and confirmed.unit_col is None
        and asked in (None, "unsure", "xy_pairs")
        and all(
            original_picks.get(k) in (None, "unsure")
            for k in ("x", "y", "group", "unit", "facet", "color", "merge", "design", "replicates")
        )
        and indexed_named(values.columns)
        and not _hint_picks(values, hint, {})
    ):
        entry = pick_table(profile, table, sheet, hint)
        if views := _indexed_views(profile, entry, values, confirmed, original_picks):
            return _with_identified_axes(views)
    if (
        unasked
        and values
        and confirmed.design is None
        and confirmed.unit_col is None
        and not any(
            original_picks.get(k) not in (None, "unsure") for k in ("facet", "merge", "y_scale")
        )
    ):
        if (
            _has_rows(values)
            and values.layout != "matrix"
            and not values.sections
            and not _hint_picks(values, hint, {})
            and all(
                original_picks.get(k) in (None, "unsure")
                for k in ("x_scale", "color", "replicates", "design")
            )
        ):
            if blocks := _mean_profiles(values):
                entry = pick_table(profile, table, sheet, hint)
                if means := _mean_profile_views(profile, entry, confirmed, values, blocks):
                    return _with_identified_axes(means)
            if groups := _subject_profiles(values):
                entry = pick_table(profile, table, sheet, hint)
                if profiles := _profile_candidates(profile, entry, values, confirmed, groups):
                    return _with_identified_axes(profiles)
            qualified = adf.qualified_sources(values.columns)
            sources = qualified or adf.bin_error_columns(values.columns)
            if sources:
                entry = pick_table(profile, table, sheet, hint)
                enough = len(values.rows) >= MIN_POINTS
                if (
                    qualified
                    and not enough
                    and original_picks.get("few_points") != "draw"
                    and isinstance(entry, adf.TableEntry)
                ):
                    return Candidates(
                        entry.path,
                        entry.sheet,
                        (),
                        reasons=("too_few_points",),
                        params={"n": len(values.rows)},
                        confirmed=confirmed,
                    )
                if enough or qualified:
                    if parts := _signed_measurements(
                        profile, entry, confirmed, values, sources, by_category=bool(qualified)
                    ):
                        return _with_identified_axes(parts)
        repeated = _cycle_measures(values)
        if measures := repeated or _adjacent_measurements(values):
            entry = pick_table(profile, table, sheet, hint)
            if compared := _measurement_views(
                profile, entry, confirmed, values, measures, cycles=bool(repeated)
            ):
                return _with_identified_axes(compared)
        if values.reference_axis:
            entry = pick_table(profile, table, sheet, hint)
            if compared := _reference_views(profile, entry, confirmed, values):
                return _with_identified_axes(compared)
    if (
        not hint
        and confirmed.design is None
        and confirmed.unit_col is None
        and not any(v not in (None, "unsure") for v in original_picks.values())
        and (axes := adf.analyte_columns(values))
    ):
        entry = pick_table(profile, table, sheet, hint)
        if panels := _analyte_views(profile, entry, confirmed, values, axes, cells, layout):
            if isinstance(panels, MixedCells):
                return panels
            return _with_identified_axes(panels)
    if free_roles and values and values.sections:
        entry = pick_table(profile, table, sheet, hint)
        if compared := _section_views(
            profile, entry, confirmed, values, original_picks, hint, named
        ):
            return _with_identified_axes(compared)
    elif unasked and values and (pairs := _layered_summary_pairs(values)):
        entry = pick_table(profile, table, sheet, hint)
        if compared := _summary_points(profile, entry, confirmed, values, pairs=pairs):
            return _with_identified_axes(compared)
    if unasked and values is not None and values.sections in ("treatment_rows", "one_treatment"):
        picks = {
            **original_picks,
            "x": "none",
            "y": values.section_details[0],
            "group": "none" if values.sections == "one_treatment" else values.columns[0],
        }
    elif unasked and values is not None and values.sections in ("runs", "model", "curves"):
        picks = {
            **(picks or {}),
            "x": values.columns[0],
            "y": values.columns[1 if values.sections == "curves" else 2],
            "group": "none"
            if values.sections == "curves" and len(values.columns) == 3
            else values.columns[-1],
        }
    elif values is not None and values.clock_mode == "cycles":
        picks = _clock_picks(values, dict(picks or {}), unasked, hint)
    elif unasked and values and (curves := _distribution_profiles(values)):
        picks = {**original_picks, "x": curves[0], "y": list(curves[1])}
    elif unasked and named_xy_pairs(values):  # 表头写明每两列是一组 x / y
        picks = {**(picks or {}), "wide": "xy_pairs"}
    elif (
        free_roles
        and values
        and values.sections in ("captioned", "sample_columns", "visits")
        and set(named) == set(values.columns)
        and not _PAIR_WORDS.search(hint or "")
        and not adf._x_from_phrase(hint or "", values.columns)
        and wide_groups(values)
    ):
        # 话里同时点名了面板中的两组，未点横轴。两列各有原值，行数可以不等。
        picks = {**original_picks, "wide": "groups"}
    elif unasked and named_groups(values) is not None:
        # 列名说自己是一个组：等于替用户点了「每列是一组」
        picks = {**(picks or {}), "wide": "groups"}
    elif unasked and (coded := coded_group(values)) is not None:
        picks = {**(picks or {}), "x": "none", "group": coded}
    elif unasked and (comparison := _category_comparison(values)) is not None:
        picks = {**(picks or {}), **comparison}
    elif unasked and (observed := _observed_curves(values)) is not None:
        picks = {**(picks or {}), **observed}
    elif unasked and (observations := _logged_measurements(values)) is not None:
        picks = {**(picks or {}), **observations}
    elif unasked and (summed := _mean_with_error(values)) is not None:
        picks = {**(picks or {}), "x": summed[0], "y": summed[1]}

    records = event_table(values) if not cells else None
    events = records is not None and (unasked or _picks_all(picks or {}, *records))

    def core(p, rules=cells):
        return _default_candidates_core(
            profile,
            table=table,
            sheet=sheet,
            confirmed=confirmed,
            hint=hint,
            values=values,
            picks=p,
            cells=rules,
        )

    automatic = (
        unasked
        and values is not None
        and not (hint or "").strip()
        and confirmed.design is None
        and confirmed.unit_col is None
        and all(v in (None, "unsure") for v in original_picks.values())
    )
    if (
        automatic
        and (picks or {}) == original_picks
        and (curves := _curves_with_other_quantity(values, core))
    ):
        return _with_identified_axes(curves)
    if automatic and (report := _report_axes(values)):
        x, ys = report
        raw = core({"x": x, "y": ys, "group": "none"})
        if isinstance(raw, Candidates):
            points = tuple(
                c
                for c in raw.items
                if c.code == "ranking_points" and c.recipe.x == x and c.recipe.y == tuple(ys)
            )
            if points:
                compared = _with_long_names_sideways(replace(raw, items=points), profile, values)
                return _with_identified_axes(compared)
    if automatic and _measured_pair(values):
        x, y = values.columns
        pair = core({"x": x, "y": y, "x_measure": x})
        if (
            isinstance(pair, Candidates)
            and any(i.code == "scatter" for i in pair.items)
            and all(i.recipe.x == x and i.recipe.y == (y,) for i in pair.items)
        ):
            # 仍走普通关系图的资格及覆盖校验。先看原始点，拟合只作备选。
            items = tuple(sorted(pair.items, key=lambda i: i.code != "scatter"))
            roles = {k: v for k, v in (pair.roles or {}).items() if k != "x_basis"}
            return _with_identified_axes(replace(pair, items=items, roles=roles))
    if (
        unasked
        and values
        and confirmed.design is None
        and original_picks.get("design") in (None, "unsure")
        and not original_picks.get("said_paired")
        and not _PAIR_WORDS.search(hint or "")
        and (measures := _respondent_measures(values))
    ):
        by, ys = measures
        if compared := _each_quantity([(c,) for c in ys], original_picks, core, by=by):
            return compared
    blocks = quantity_blocks(values) if unasked and not (picks or {}).get("wide") else None
    if unasked and not (picks or {}).get("wide") and (lone := agreement_unpaired(values)):
        picks = {**(picks or {}), "x": "none", "y": lone}
    out = _each_quantity(blocks, picks, core) or core(picks)
    if (
        isinstance(out, NeedsChoice)
        and out.question_code == "pick_value"
        and not cells
        and not laid_out
        and confirmed.design not in ("paired", "repeated")
        and isinstance(selected := original_picks.get("y"), list)
        and (grid := heatmap_columns(values))
        and original_picks.get("x") == grid[0]
        and _heatmap_picks_ok(original_picks, *grid)
        and _reported_quantity(values)
    ):
        # 回传了整张指标矩阵。排序图同轴放不下这些列，若自动答「拿不准」会丢掉整套选择。
        # 单指标用用户所选第一列，下面的 _with_heatmap 仍按全部列提供矩阵。
        out = core({**original_picks, "y": selected[0]})
    if (
        unasked
        and values is not None
        and isinstance(out, Candidates)
        and _interval_conflict(values)
    ):
        return replace(out, items=(), dropped=(), reasons=("interval_source_conflict",))
    if unasked and isinstance(out, NeedsChoice) and (curves := survival_columns(values)):
        # 生存率表的时间列与曲线列已经由名字和取值定下，不再问画哪一列
        x, ys = curves
        out = core({**(picks or {}), "x": x, "y": list(ys) if len(ys) > 1 else ys[0]})
    if events:
        x, ys = event_table(values)
        answered = {**(picks or {}), "x": x, "y": list(ys) if len(ys) > 1 else ys[0]}
        if isinstance(out, NeedsChoice):
            out = core(answered)
        if isinstance(out, MixedCells):  # 重复写的表头让数值列夹了文字：其余备选不画那几行
            skip = {c["column"]: CellRule(c["column"], "skip") for c in out.columns}
            out = core(answered, skip)
        return _with_events(
            profile, out, table, sheet, confirmed, values, dict(picks or {}), lead=unasked
        )
    if not cells:
        out = _with_named_rows(out, values, dict(picks or {}), hint, core)
    if not cells and (picks or {}).get("replicates") != "off":
        out = _with_special(profile, out, table, sheet, confirmed, hint, values, dict(picks or {}))
    if isinstance(out, Candidates) and out.items:
        if not cells and not laid_out and out.items[0].recipe.special is None:
            out = _with_forest(profile, out, confirmed, hint, values, dict(picks or {}))
            out = _with_agreement(profile, out, confirmed, values, dict(picks or {}))
            out = _with_grouped_error(profile, out, confirmed, values, dict(picks or {}))
            out = _with_peak_fit(profile, out, confirmed, values, dict(picks or {}))
            out = _with_phasor(profile, out, confirmed, values, dict(picks or {}))
            out = _with_subjects(profile, out, confirmed, values, dict(picks or {}))
            out = _with_total_error(profile, out, confirmed, values, dict(picks or {}))
            out = _with_conditions(profile, out, confirmed, hint, values, original_picks)
            if unasked:  # 用户点过列、话里点了列名：不改首选
                out = _with_survival(profile, out, confirmed, values, dict(picks or {}))
        if not cells and (picks or {}).get("wide") == "groups":
            out = _with_two_factors(profile, out, confirmed, values)
            out = _with_group_names(profile, out, values)
        if not cells:
            out = _with_map_points(profile, out, values)
        out = _with_conventions(out, values)
        if unasked and values and values.sections == "one_treatment":
            # 单个实验条件也保留原始点。沿用普通角色选项，用户仍能点其它列。
            samples = tuple(item for item in out.items if item.code == "box_points_single")
            if samples:
                return _with_identified_axes(replace(out, items=samples))
        if unasked and values and values.sections in ("treatment_rows", "normalized"):
            checked_items = tuple(
                _checked_error(item, profile, out, values, "mean_sd") for item in out.items
            )
            return _with_identified_axes(replace(out, items=checked_items))
        if unasked and values and values.sections == "curves":
            first = out.items[0].recipe
            if first.err and first.group == values.columns[-1]:
                split = replace(first, facet=first.group, group=None, why="trend_facets")
                order = enforce_order(
                    profile,
                    [first, split, *(c.recipe for c in out.items[1:] if c.code == "line_points")],
                    confirmed=out.confirmed,
                    values=values,
                )
                if order.kept:
                    return replace(out, items=tuple(Candidate(r.why, r) for r in order.kept))
        if unasked and values and values.sections == "model":
            first = out.items[0].recipe
            if (
                first.family == "trend"
                and first.y == (values.columns[2],)
                and first.group == values.columns[-1]
            ):
                second = replace(first, y=(values.columns[1],))
                checked = enforce_order(
                    profile, [first, second], confirmed=out.confirmed, values=values
                )
                if checked.kept:
                    items = tuple(Candidate(r.why, r, quantity=r.y[0]) for r in checked.kept)
                    return _with_identified_axes(replace(out, items=items))
        if unasked and values and values.sections == "runs":
            return _run_views(profile, out, values)
        if unasked and values and values.frequency[:1] == ("counts",):
            # 每类记录数是非负计数，首选有零基线的排序柱。点图仍可选。
            out = replace(
                out, items=tuple(sorted(out.items, key=lambda c: c.code != "ranking_bar"))
            )
        if not cells:
            out = _with_long_names_sideways(out, profile, values)
        if (
            unasked
            and values
            and (values.frequency or values.sections in ("captioned", "sample_columns", "visits"))
        ):
            out = _with_identified_axes(out)
    if isinstance(out, Candidates) and out.items and not cells:
        return _with_heatmap(profile, out, confirmed, hint, values, dict(picks or {}))
    if (
        isinstance(out, Candidates)
        and not out.items
        and out.reasons == ("matrix_unsupported",)
        and not cells
    ):
        return _square_heatmap(profile, out, confirmed, values, dict(picks or {}))
    return out


def _special_picks_ok(picks: dict, rec: FigureRecipe) -> bool:
    """右栏的选择与这张专业图不冲突：没点，或正是它报出去的角色。"""
    y = picks.get("y")
    return (
        picks.get("x") in (None, "unsure", rec.x)
        and (y in (None, "unsure") or set([y] if isinstance(y, str) else y) == set(rec.y))
        and picks.get("group") in (None, "unsure", rec.group)
        and not any(
            picks.get(k) not in (None, "unsure", "none") for k in ("facet", "unit", "wide", "merge")
        )
    )


def _special_readings(values: adf.DataSummary | None) -> list[tuple[str, tuple]]:
    """`ai_data_special.readings`，配上本模块的判据（那边不引用本模块）。"""
    return special_mod.readings(
        values, error_columns=error_columns, peak_fit_columns=peak_fit_columns
    )


#: 首选是这几种时，表头或取值已经定下了每一列的用场：矩阵热图、平面场图
EVIDENCE_FIGURES = frozenset({"heatmap", "field_map"})


def _settled_axes(s: adf.DataSummary, top: FigureRecipe) -> bool:
    """只有已经通过校验、实际排在第一张的坐标组合，才不再接受逐列改派。
    「不设横轴，按等级分组」在比较图里会把等级写进 x，不能直接比 picks。
    """
    # 只锁逐行或逐名核得出的几类。按相邻列、成对读数、几个指数里挑第一个得到的默认图，留给「读懂数据」改。
    if (found := _category_comparison(s)) and "group" not in found:
        if top.family == "comparison" and top.x == found["x"] and top.y == (found["y"],):
            return True
    if (pick := _reported_quantity(s)) and pick["x"] != "none":
        if top.x == pick["x"] and top.y == (pick["y"],):
            return True
    if top.family == "trend" and len(top.y) >= 3 and (top.x, top.y) == _distribution_profiles(s):
        return True
    if top.x == s.columns[0]:
        if s.indexed_traces and top.y == tuple(s.columns[1:]):
            return True
        if (clock := _clock_roles(s)) and top.group == clock[1] and top.y == tuple(clock[2]):
            return True
        if top.y == _wind_panels(s) or ((ratio := _normalized_signal(s)) and top.y == (ratio,)):
            return True
    if top.family == "comparison" and top.stack:
        # 比较图已经折成长表。原列名在 stack / stack_x，y 和 group 是转换后的列名。
        if conditions := condition_columns(s):
            cols, by, _ = conditions
            if top.stack == cols and top.stack_x == by:
                return True
        if top.stack == named_groups(s, unnamed=False):
            return (
                conventions.all_conditions(top.stack)
                or conventions.two_conditions(top.stack) is not None
            )
    return False


def _identified_figure(item: Candidate) -> bool:
    """已有确定角色的图。只认真正通过校验的配方，不凭可能的画法挡住选列。"""
    return (
        item.identified_axes
        or item.recipe.special is not None
        or item.code in EVIDENCE_FIGURES
        or item.recipe.err is not None
    )


def reading_axes_fixed(s: adf.DataSummary, item: Candidate) -> bool:
    """是否已有足够依据，不再猜第二套坐标。允许从界面明确改选任何一列。"""
    top = item.recipe
    if _identified_figure(item) or top.stack_xs:
        return True
    if top.stack:
        # 有对象编号的两次测量仍可能有对应关系。不能仅因默认比较两组就取消用户看关系的入口。
        return _group_axes_fixed(s, top)
    if (
        top.x
        and len(top.y) == 1
        and (axis_pair(top.x, top.y[0]) or conventions.map_points(top.x, top.y[0]))
    ):
        return True
    return _settled_axes(s, top)


def named_figure(
    entry: adf.TableEntry, values: adf.DataSummary | None, hint: str | None, picks: dict
) -> bool:
    """这张表此刻的首选是不是「列名写明角色」才认出来的图（专业图、森林图、Bland-Altman、分峰、并排误差、合计误差、每列一个对象、
    两种生存表、已由表内证据确定坐标的图，以及 `EVIDENCE_FIGURES` 和配着现成误差列的图）。
    是 = 每一列派什么用场已经定了，「读懂数据」笼统的横轴 / 纵轴 / 分组不该把它换成普通图（ADR 0178 修订 2026-12-23）。
    只看认得出不够，还得真排在第一：用户选了别的列、话里点名了列、过不了校验时都是 False。"""
    if values is None or values.large is not None or getattr(entry, "merge", None) is not None:
        return False
    # 每种表认出来的（横轴，纵轴的几列）
    want: list[tuple[str, tuple[str, ...]]] = []
    if (f := interval_columns(values)) is not None:
        want.append((f[0], (f[1][0],)))
    if (f := agreement_columns(values)) is not None:
        want.append((f[0], (f[1],)))
    for found in (peak_fit_columns(values), grouped_error_columns(values)):
        if found is not None:
            want.append((found[0], tuple(found[1])))
    if (f := total_error_columns(values)) is not None:
        want.append((f[0], tuple(f[1])))
    if values.layout == "wide" and conventions.subjects(tuple(values.columns[1:])):
        want.append((values.columns[0], tuple(values.columns[1:])))
    records = event_table(values) if event_table_sure(values) else None
    for found in (survival_columns(values), records):  # 生存表：算好的、逐个个体的
        if found is not None:
            want.append((found[0], tuple(found[1])))
    if adf._mentioned(hint or "", values.columns):
        return False
    if any(picks.get(k) not in (None, "unsure") for k in ("x", "y", "group", "wide")):
        return False
    trial = dict(picks)
    for _ in range(6):  # 规则问到的列角色都按「不确定」走，与什么都不点时看到的那张同一口径
        out = default_candidates(
            adf.FolderProfile((entry,), (), False, None),
            table=entry.path,
            sheet=entry.sheet,
            confirmed=Confirmed(),
            hint=hint,
            values=values,
            picks=trial,
        )
        if not isinstance(out, NeedsChoice) or out.unsure is None:
            break
        more = {k: v for k, v in out.unsure.answer.items() if k not in trial}
        if not more:
            break
        trial.update(more)
    if isinstance(out, MixedCells):
        return out.identified_axes
    if not isinstance(out, Candidates) or not out.items:
        return False
    top = out.items[0].recipe
    if _identified_figure(out.items[0]):
        return True
    return _settled_axes(values, top) or any(top.x == x and set(ys) <= set(top.y) for x, ys in want)


def _with_special(
    profile: adf.FolderProfile, out, table, sheet, confirmed: Confirmed, hint, values, picks: dict
):
    """列名写明角色的专业图（`ai_data_special.readings`）排第一；`KEEP_OTHERS` 里的保留其余画法，别的几种（桑基、网络、蜂群……）其余画法是把角色当普通列
    画出来的，不留。饼图只排在最后。常规规则还在问列角色、或画不出时也由它接手。话里点名了列、右栏选了别的列、过不了校验 = 原样返回。"""
    found = _special_readings(values)
    if not found or confirmed.design in ("paired", "repeated"):
        return out
    if isinstance(out, Candidates):
        table, sheet = out.table, out.sheet
    entry = (
        _find(profile, table, sheet)
        if table is not None
        else profile.tables[0]
        if len(profile.tables) == 1
        else None
    )
    if entry is None or adf._mentioned(hint or "", values.columns):
        return out
    first, last = [], []
    for kind, cols in found:
        rec = _special_recipe(entry, kind, cols)
        if _special_picks_ok(picks, rec) and not validate_recipe(
            profile, rec, confirmed=confirmed, values=values
        ):
            (last if kind in special_mod.ALTERNATIVE_ONLY else first).append(Candidate(kind, rec))
    rest = list(out.items) if isinstance(out, Candidates) else []
    if not first:
        if not last or not rest:
            return out
        return replace(out, items=tuple([*rest[: MAX_CANDIDATES - len(last)], *last]))
    top = first[0].recipe
    if top.special not in special_mod.KEEP_OTHERS:
        rest = []
    if not isinstance(out, Candidates):
        out = Candidates(entry.path, entry.sheet, (), confirmed=confirmed)
    s = values
    roles = {
        "facet": None,
        "unit": None,
        "options": {
            "x": list(s.columns),
            "y": [c for c in s.columns if s.per_column[c].kind == "numeric"],
            "group": [c for c in s.columns if c in s.groups],
        },
        **(out.roles or {}),
        "x": top.x,
        "y": list(top.y),
        "group": top.group,
    }
    roles.pop("x_basis", None)
    return replace(
        out,
        items=tuple([*first, *rest, *last][:MAX_CANDIDATES]),
        reasons=(),
        params={},
        roles=roles,
    )


def _with_forest(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    hint: str | None,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """表里已有估计值与置信区间（`interval_columns`）：森林图排第一，其余画法照旧在后。右栏选了或话里点名了别的列、或过不了校验 = 原样返回。"""
    found = interval_columns(values)
    if found is None or confirmed.design in ("paired", "repeated"):
        return cands
    name, cols = found
    said = _hint_picks(values, hint, picks)
    # 话里直接点名的数值列（`_hint_picks` 不一定落成横轴 / 纵轴）：点了森林图画不到的列 = 照他说的画
    named = {
        c
        for c in adf._mentioned(hint or "", values.columns)
        if numeric_like(values.per_column[c]) and not conventions.null_column(c, [0.0], [-1.0])
    }
    if named - set(cols):
        return cands
    y = said.get("y")
    if "y" not in picks and isinstance(y, list) and set(y) <= set(cols):
        said = {**said, "y": None}
    # 话里说「估计值放横轴」正是森林图的画法
    if "x" not in picks and said.get("x") == cols[0] and said.get("y") in (None, cols[0]):
        said = {**said, "x": None}
    picks, y = said, said.get("y")
    if isinstance(y, list) and cols[0] in y and set(y) <= set(cols):
        picks = {**picks, "y": None}
    elif y == cols[0]:
        picks = {**picks, "y": None}
    if not _heatmap_picks_ok(picks, name, cols):
        return cands
    entry = next(
        (
            t
            for t in profile.tables
            if t.path == cands.table
            and t.sheet == cands.sheet
            and getattr(t, "merge", None) is None
        ),
        None,
    )
    if entry is None:
        return cands
    layers = [("errorbar", "none", "main"), ("points", "none", "overlay")]
    rec = _recipe(entry, "forest", "interval", layers, list(cols), x=name)
    if validate_recipe(
        profile,
        replace(rec, convention=convention_of(rec, values)),
        confirmed=confirmed,
        values=values,
    ):
        return cands
    # 没画估计值的备选（拿权重、参考值这些附带的列画的）不留；右栏写的横轴 / 纵轴跟着森林图走
    rest = [c for c in cands.items if cols[0] in c.recipe.y]
    roles = cands.roles and {**cands.roles, "x": name, "y": [cols[0]], "group": None}
    return replace(cands, items=(Candidate("forest", rec), *rest)[:MAX_CANDIDATES], roles=roles)


def _with_agreement(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """Bland-Altman 的表（`agreement_columns`）：只给「差值对均值的散点 + 三条水平线」（线的归属或单位对不上时只有散点）。右栏选了别的列 / 不要横轴 / 别的数据排布、
    或过不了校验 = 原样返回。"""
    found = agreement_columns(values)
    if found is None or confirmed.design in ("paired", "repeated"):
        return cands
    # 「数据排布」成立才算数（不成立当没点，与 `_default_candidates_core` 同一口径）
    wide = picks.get("wide")
    if (wide == "groups" and wide_groups(values)) or (
        wide == "xy_pairs" and (cands.roles or {}).get("wide") == "xy_pairs"
    ):
        return cands
    if picks.get("x") == "none":  # `_heatmap_picks_ok` 把它当不冲突，这里横轴就是均值列
        return cands
    x, y, refs = found
    if picks.get("y") == y:
        picks = {**picks, "y": None}
    # 横轴是数值轴：右栏明确「不要横轴」就不抢排第一（热图那类名字列作横轴的不受限）
    if picks.get("x") == "none" or not _heatmap_picks_ok(picks, x, (y,)):
        return cands
    entry = next(
        (
            t
            for t in profile.tables
            if t.path == cands.table
            and t.sheet == cands.sheet
            and getattr(t, "merge", None) is None
        ),
        None,
    )
    if entry is None:
        return cands
    rec = _recipe(
        entry, "scatter", "relationship", [("points", "none", "main")], [y], x=x, ref_lines=refs
    )
    if validate_recipe(profile, rec, confirmed=confirmed, values=values):
        return cands
    roles = cands.roles and {**cands.roles, "x": x, "y": [y], "group": None}
    return replace(cands, items=(Candidate("scatter", rec),), roles=roles)


def _with_grouped_error(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """类别 × 几个系列、各带误差列（`grouped_error_columns`）：并排的点 + 误差线排第一，全部非负时另给并排的柱。
    右栏点了别的列（例如只看一个系列）、或过不了校验 = 原样返回。"""
    found = grouped_error_columns(values)
    if found is None or confirmed.design in ("paired", "repeated"):
        return cands
    x, ys, errs, kind = found
    if picks.get("error") not in (None, "unsure", kind) or not _heatmap_picks_ok(picks, x, ys):
        return cands
    entry = next(
        (
            t
            for t in profile.tables
            if t.path == cands.table
            and t.sheet == cands.sheet
            and getattr(t, "merge", None) is None
        ),
        None,
    )
    if entry is None:
        return cands
    vname, cname = stack_names(ys)
    items = []
    for code, mark in (("points_err", "points"), ("bar_err", "bar")):
        rec = _recipe(
            entry,
            code,
            "comparison",
            [(mark, "none", "main")],
            [vname],
            x=x,
            group=cname,
            stack=ys,
            stack_labels=ys,
            stack_x=x,
            stack_err=errs,
            err=STACK_ERR,
            err_kind=kind,
        )
        if not validate_recipe(profile, rec, confirmed=confirmed, values=values):
            items.append(Candidate(code, rec))
    if not items:
        return cands
    roles = cands.roles and {**cands.roles, "x": x, "y": list(ys), "group": None}
    return replace(cands, items=tuple(items), roles=roles)


def _with_peak_fit(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """分峰拟合的表（`peak_fit_columns`）：分峰图排第一，其余照旧在后。右栏选了别的列、或过不了校验 = 原样返回。"""
    found = peak_fit_columns(values)
    if found is None or confirmed.design in ("paired", "repeated"):
        return cands
    x, ys, how = found
    # 同 `_with_agreement`：明确「不要横轴」不许被分峰图改回第一列
    if picks.get("x") == "none" or not _heatmap_picks_ok(picks, x, ys):
        return cands
    entry = next(
        (
            t
            for t in profile.tables
            if t.path == cands.table
            and t.sheet == cands.sheet
            and getattr(t, "merge", None) is None
        ),
        None,
    )
    if entry is None:
        return cands
    code = "peak_fit_raised" if how == "relative" else "peak_fit"
    layers = [("points", "none", "main"), ("line", "none", "overlay")]
    rec = _recipe(entry, code, "trend", layers, list(ys), x=x, peak_fit=how)
    if validate_recipe(
        profile,
        replace(rec, convention=convention_of(rec, values)),
        confirmed=confirmed,
        values=values,
    ):
        return cands
    roles = cands.roles and {**cands.roles, "x": x, "y": list(ys), "group": None}
    return replace(cands, items=(Candidate(code, rec), *cands.items)[:MAX_CANDIDATES], roles=roles)


def _with_subjects(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """第一列是访视 / 时间、其余每列是一个对象（`conventions.subjects`）：全部对象各一条同色细线，不只画前 3 列。右栏选了别的列、或过不了校验 = 原样返回。"""
    s = values
    if s is None or s.large is not None or not s.rows or s.layout != "wide":
        return cands
    x, ys = s.columns[0], tuple(s.columns[1:])
    if len(ys) > MAX_TRAJECTORIES or not conventions.subjects(ys):
        return cands
    if any(s.per_column[c].kind != "numeric" for c in s.columns):
        return cands
    xs = _numbers(s, x)
    if len(xs) != len(s.rows) or any(b <= a for a, b in zip(xs, xs[1:])):
        return cands
    if not _heatmap_picks_ok(picks, x, ys):
        return cands
    entry = next(
        (t for t in profile.tables if t.path == cands.table and t.sheet == cands.sheet), None
    )
    if entry is None or getattr(entry, "merge", None) is not None:
        return cands
    layers = [("line", "none", "main"), ("points", "none", "overlay")]
    rec = _recipe(entry, "line_units", "trend", layers, list(ys), x=x)
    if validate_recipe(
        profile, replace(rec, convention="subjects"), confirmed=confirmed, values=values
    ):
        return cands
    roles = cands.roles and {**cands.roles, "x": x, "y": list(ys), "group": None}
    return replace(
        cands, items=(Candidate("line_units", rec), *cands.items)[:MAX_CANDIDATES], roles=roles
    )


#: 生存曲线的起点至少到满值（1 或 100）的这一成
SURVIVAL_START = 0.98


def survival_columns(s: adf.DataSummary | None) -> tuple[str, tuple[str, ...]] | None:
    """已经算好的生存率表 → `(时间列, (每条曲线…))`；不是 = None。
    第一列名字说的是时间；其余每列一条曲线，按时间（同一时刻按行序）只降不升、从 1（或 100）附近开始、全表同一种刻度；
    整张至少三个不同的值（0 / 1 事件列、全是 1 的逐个体记录都不是算好的生存率）；列名 / 工作表名 / 文件名写着生存、存活。"""
    if s is None or s.large is not None or not s.rows or s.groups or len(s.columns) < 2:
        return None
    x, ys = s.columns[0], tuple(s.columns[1:])
    if len(ys) > MULTI_Y_MAX or not conventions.time_axis(x):
        return None
    if any(s.per_column[c].kind != "numeric" for c in s.columns):
        return None
    if error_columns(s) or sample_size_columns(s):
        return None
    curves: list[list[tuple[float, float]]] = [[] for _ in ys]
    for row in s.rows:
        cells = [adf.parse_cell(c) for c in row]
        have = [(j, v) for j, (kind, v) in enumerate(cells[1:]) if kind == "numeric"]
        if not have:
            continue
        if cells[0][0] != "numeric":
            return None
        for j, v in have:
            curves[j].append((cells[0][1], v))
    if any(len(c) < 2 for c in curves):
        return None
    every = [v for c in curves for _t, v in c]
    top = 1.0 if max(every) <= 1 else 100.0
    if min(every) < 0 or max(every) > top or len(set(every)) < 3:
        return None
    for curve in curves:
        vals = [v for _t, v in sorted(curve, key=lambda p: p[0])]  # 稳定排序：同一时刻按行序
        if vals[0] < SURVIVAL_START * top or any(b > a for a, b in zip(vals, vals[1:])):
            return None
    if not conventions.survival_named((*s.columns, s.sheet, s.path_name)):
        return None
    return x, ys


def _with_survival(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """已经算好的生存率表（`survival_columns`）：阶梯线排第一，原来的首选留作备选。要了对数纵轴、或过不了校验 = 原样返回。"""
    found = survival_columns(values)
    if found is None or confirmed.design in ("paired", "repeated") or picks.get("y_scale") == "log":
        return cands
    x, ys = found
    entry = next(
        (
            t
            for t in profile.tables
            if t.path == cands.table
            and t.sheet == cands.sheet
            and getattr(t, "merge", None) is None
        ),
        None,
    )
    if entry is None:
        return cands
    rec = _recipe(entry, "step_line", "trend", [("step", "none", "main")], list(ys), x=x)
    rec = replace(rec, convention="survival")
    if validate_recipe(profile, rec, confirmed=confirmed, values=values):
        return cands
    roles = cands.roles and {
        **{
            k: v
            for k, v in cands.roles.items()
            if not k.startswith(("x_scale", "y_scale", "x_basis"))
        },
        "x": x,
        "y": list(ys),
        "group": None,
    }
    return replace(
        cands, items=(Candidate("step_line", rec), *cands.items)[:MAX_CANDIDATES], roles=roles
    )


#: 逐个个体记录的生存表：至多几组、每组至少几个个体
KM_MAX_GROUPS = 8
KM_MIN_SUBJECTS = 3


def _says_survival(s: adf.DataSummary) -> bool:
    """列名、工作表名、文件名或表头上方的标题行写着生存、存活、寿命。认表与排第一用同一份文字依据。"""
    return conventions.lifetime_named((*s.columns, s.sheet, s.path_name, *s.titles))


def event_table(s: adf.DataSummary | None) -> tuple[str, tuple[str, ...]] | None:
    """逐个个体记录的生存表（GraphPad Prism 的写法）→ `(时间列, (各组…))`；不是 = None。
    第一列名字说的是时间；其余 1–8 列各是一组，一行一个个体（`adf.km_curves` 的读法，不合格的行一行都不许有）；每组至少 3 个个体，
    整张表至少 1 个事件——某一组全部删失是正常的结果（生存率保持 1）。0 / 1 表本身不说明是生存：另要有文字写明（`_says_survival`），
    或时间列名常用于随访（days elapsed、随访）。够不够排第一另看 `event_table_sure`。"""
    if (
        s is None
        or s.large is not None
        or not s.rows
        or not 2 <= len(s.columns) <= KM_MAX_GROUPS + 1
    ):
        return None
    x, ys = s.columns[0], tuple(s.columns[1:])
    if not conventions.time_axis(x) or not (conventions.follow_up_axis(x) or _says_survival(s)):
        return None
    try:
        curves = adf.km_curves(s.columns, s.rows, x, ys)
    except (ValueError, IndexError):
        return None
    if any(n < KM_MIN_SUBJECTS for *_rest, n in curves) or all(
        surv[-1] >= 1 for _t, surv, *_rest in curves
    ):
        return None
    return x, ys


def event_table_sure(s: adf.DataSummary | None) -> bool:
    """`event_table` 认得的表，生存曲线能不能直接排第一：要有文字写明这是生存记录（列名、工作表名、文件名或表头上方的标题行里的生存、存活、寿命）。
    0 / 1 的取值与时间的排法都不算证据——设备逐日的开关状态缺测一天、换两行次序，和逐个个体的记录分不开。没写明 = 生存曲线留在备选里，由用户选（ADR 0178 修订 2026-12-26）。"""
    return event_table(s) is not None and _says_survival(s)


def event_recipe(table: str, sheet: str | None, x: str, ys: tuple[str, ...]) -> FigureRecipe:
    """生存曲线的配方只有这一种写法（`validate_recipe` 按它核对）。"""
    return FigureRecipe(
        table=table,
        sheet=sheet,
        family="trend",
        layers=(Layer("step", "none", "main"),),
        x=x,
        y=ys,
        convention="kaplan_meier",
        why="km_curve",
    )


def _picks_all(picks: dict, x: str, ys: tuple[str, ...]) -> bool:
    """点的列正好是整张表（时间 + 全部组）：不是在挑其中几组，生存曲线仍留在备选里（「读懂数据」的建议就是这样点的）。"""
    y = picks.get("y")
    chosen = (y,) if isinstance(y, str) else tuple(y or ())
    return (
        picks.get("x") in (None, "unsure", x)
        and set(chosen) == set(ys)
        and all(picks.get(k) in (None, "unsure", "none") for k in ("group", "unit", "facet"))
        and not picks.get("wide")
    )


def _with_events(
    profile: adf.FolderProfile,
    cands,
    table: str | None,
    sheet: str | None,
    confirmed: Confirmed,
    values: adf.DataSummary,
    picks: dict,
    *,
    lead: bool,
):
    """逐个个体记录的生存表（`event_table`）：算出的生存曲线排第一，原来的备选留在后面；没有文字写明（`event_table_sure`）或列是点过的（`lead` 为假）时排第二，首选与列角色都不动。
    要了对数纵轴 = 原样返回。"""
    if (
        not isinstance(cands, Candidates)
        or confirmed.design in ("paired", "repeated")
        or picks.get("y_scale") == "log"
    ):
        return cands
    x, ys = event_table(values)
    rec = event_recipe(cands.table, cands.sheet, x, ys)
    if validate_recipe(profile, rec, confirmed=confirmed, values=values):
        return cands
    if cands.items and not (lead and event_table_sure(values)):
        first, *rest = cands.items
        return replace(cands, items=(first, Candidate("km_curve", rec), *rest)[:MAX_CANDIDATES])
    roles = {
        **{
            k: v
            for k, v in (cands.roles or {}).items()
            if not k.startswith(("x_scale", "y_scale", "x_basis"))
        },
        "x": x,
        "y": list(ys),
        "group": None,
        "facet": None,
        "unit": None,
    }
    items = (Candidate("km_curve", rec), *cands.items)[:MAX_CANDIDATES]
    return replace(cands, items=items, reasons=(), roles=roles)


def _measured_change(s: adf.DataSummary, group: str):
    """按表序找有逐行证据的前后两列。变化量只用来核实角色，既不替换原值也不当成第三次测量。"""
    for j, delta in enumerate(s.columns[2:]):
        pair = tuple(s.columns[j : j + 2])
        found = conventions.condition_levels(pair)
        if (
            not found
            or not found[1]
            or not conventions.change_heading(delta, found[1])
            or group in (*pair, delta)
            or not stack_ok(s, pair)
            or s.per_column[delta].kind != "numeric"
        ):
            continue
        before, after, change = (_numbers(s, c) for c in (*pair, delta))
        if all(len(v) == len(s.rows) for v in (before, after, change)) and all(
            math.isfinite(d) and math.isclose(b - a, d, rel_tol=1e-8, abs_tol=1e-10)
            for a, b, d in zip(before, after, change)
        ):
            return pair, group, found[0]
    return None


def condition_columns(
    s: adf.DataSummary | None,
) -> tuple[tuple[str, ...], str, tuple[str, ...]] | None:
    """每行一个对象、同一个量在不同条件下各测一次、另有一列分组（`Subject, Treatment, 前, 后`）→ `(两列, 分组列, 两个条件)`；不是 = None。
    前后变化量逐行对得上，或各条件由名字和相近的量级共同确认。后一种读法里除分组列外的文字列只能是对象的名字 / 编号。"""
    if s is None or s.large is not None or not s.rows:
        return None
    if not s.groups:
        group = coded_group(s)
        if group and conventions.group_heading(group):
            keys = [v.strip() for v in _Values(s).cells(group)]
            if all(keys) and len(set(keys)) == s.numcat[group]:
                return _measured_change(s, group)
        return None
    if len(s.groups) != 1:
        return None
    by = next(iter(s.groups))
    if not 2 <= s.groups[by] <= MAX_GROUP_LEVELS or s.per_column[by].kind != "text":
        return None
    if change := _measured_change(s, by):
        return change
    rest = [c for c in s.columns if c != by]
    cols = tuple(c for c in rest if s.per_column[c].kind == "numeric" and not _only_counts(s, c))
    if not stack_ok(s, cols) or error_columns(s) or sample_size_columns(s):
        return None
    for c in rest:
        if c in cols or _only_counts(s, c):
            continue
        names = [t for t in _Values(s).cells(c) if t]
        if s.per_column[c].kind != "text" or len(set(names)) != len(names):
            return None
    found = (
        conventions.condition_levels(cols) if len(cols) > 2 else conventions.two_conditions(cols)
    )
    if found is None:
        return None
    mags = [statistics.median(map(abs, _numbers(s, c))) for c in cols]
    if min(mags) <= 0 or max(mags) > GROUPS_READING_RATIO * min(mags):
        return None
    return cols, by, found[0]


def _with_conditions(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    hint: str | None,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """`condition_columns` 成立：横轴是各个条件、颜色是组别，排第一；把一个条件当另一个的横轴连成的线不留（散点照旧作备选）。
    对象之间不连线——是不是配对由用户说。用户点过列、话里点了列名、过不了校验 = 原样返回。"""
    found = condition_columns(values)
    if found is None or confirmed.design in ("paired", "repeated"):
        return cands
    if any(picks.get(k) not in (None, "unsure") for k in ("x", "y", "group", "unit", "wide")):
        return cands
    if adf._mentioned(hint or "", values.columns):
        return cands
    entry = next(
        (t for t in profile.tables if t.path == cands.table and t.sheet == cands.sheet), None
    )
    if entry is None or getattr(entry, "merge", None) is not None:
        return cands
    cols, by, conditions = found
    vname, cname = stack_names(cols)
    items = []
    for code, layers in (
        ("points_mean", [("jitter", "none", "main"), ("hline_summary", "mean_sd", "overlay")]),
        ("box_points", [("box", "none", "main"), ("jitter", "none", "overlay")]),
    ):
        rec = _recipe(
            entry,
            code,
            "comparison",
            layers,
            [vname],
            x=STACK_FACTOR,
            group=cname,
            stack=cols,
            stack_x=by,
            stack_labels=cols,
            stack_factors=conditions,
        )
        if not validate_recipe(profile, rec, confirmed=confirmed, values=values):
            items.append(Candidate(code, rec))
    if not items:
        return cands
    if len(cols) == 2 and _measured_change(values, by):
        # 有变化量的前后观测，优先看各次分布，保留所有原始点。样本量不足时只有点图。
        items.sort(key=lambda item: item.code != "box_points")
    done = {i.code for i in items}
    rest = [c for c in cands.items if c.code not in done and c.recipe.family != "trend"]
    roles = cands.roles and {**cands.roles, "x": None, "y": list(cols), "group": by}
    return replace(cands, items=tuple([*items, *rest][:MAX_CANDIDATES]), roles=roles)


def _with_group_names(
    profile: adf.FolderProfile, cands: Candidates, values: adf.DataSummary | None
) -> Candidates:
    """每列是一组、而两层表头的下层都是同一个量：各组只写上层的名字（`WT`），量名写在轴标题上（`_value_label`）。过不了校验的那张原样保留。"""
    items = []
    for item in cands.items:
        rec = item.recipe
        found = conventions.same_leaf(rec.stack) if rec.stack and not rec.stack_labels else None
        if found is not None:
            named = replace(rec, stack_labels=found[1])
            if not validate_recipe(profile, named, confirmed=cands.confirmed, values=values):
                item = replace(item, recipe=named)
        items.append(item)
    return replace(cands, items=tuple(items))


def _with_two_factors(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
) -> Candidates:
    """列名是「条件 | 组别」的观测表：横轴是条件、颜色是组别，排在「每列一组」的几张前面。过不了校验 = 原样返回。"""
    cols = named_groups(values)
    pairs = conventions.two_factors(cols or ())
    if not pairs or confirmed.design in ("paired", "repeated"):
        return cands
    entry = next(
        (t for t in profile.tables if t.path == cands.table and t.sheet == cands.sheet), None
    )
    if entry is None or getattr(entry, "merge", None) is not None:
        return cands
    vname, cname = stack_names(cols)
    items = []
    for code, layers in (
        ("box_points", [("box", "none", "main"), ("jitter", "none", "overlay")]),
        ("points_mean", [("jitter", "none", "main"), ("hline_summary", "mean_sd", "overlay")]),
    ):
        rec = _recipe(
            entry,
            code,
            "comparison",
            layers,
            [vname],
            x=STACK_FACTOR,
            group=cname,
            stack=cols,
            stack_labels=tuple(b for _, b in pairs),
            stack_factors=tuple(a for a, _ in pairs),
        )
        if not validate_recipe(profile, rec, confirmed=confirmed, values=values):
            items.append(Candidate(code, rec))
    if not items:
        return cands
    rest = [c for c in cands.items if c.code not in {i.code for i in items}]
    return replace(cands, items=tuple([*items, *rest][:MAX_CANDIDATES]))


def _with_total_error(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """带合计误差的构成表（`total_error_columns`）：堆叠柱、顶上是合计的误差，并排的柱作备选。各列不能确定可以相加时只给并排的柱，也不画那列误差。
    右栏选了别的列、或过不了校验 = 原样返回。"""
    found = _beside_total_error(values)
    if found is None or confirmed.design in ("paired", "repeated"):
        return cands
    x, parts, err = found
    if not _heatmap_picks_ok(picks, x, parts):
        return cands
    entry = next(
        (t for t in profile.tables if t.path == cands.table and t.sheet == cands.sheet), None
    )
    if entry is None or getattr(entry, "merge", None) is not None:
        return cands
    items = []
    tries: list[tuple[str, str, dict]] = [("grouped_bar", "bar", {})]
    if total_error_columns(values) is not None:
        tries.insert(0, ("stacked_bar", "stacked_bar", {"total_err": err}))
    for code, mark, more in tries:
        rec = _recipe(
            entry, code, "composition", [(mark, "none", "main")], list(parts), x=x, **more
        )
        if not validate_recipe(profile, rec, confirmed=confirmed, values=values):
            items.append(Candidate(code, rec))
    if not items:
        return cands
    roles = cands.roles and {**cands.roles, "x": x, "y": list(parts), "group": None}
    return replace(cands, items=tuple(items), roles=roles)


def _with_phasor(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """相量图（`G`、`S` 两列都在 0–1 里）：散点，不连线。右栏选了别的列、或过不了校验 = 原样返回。"""
    s = values
    if (
        s is None
        or s.large is not None
        or not s.rows
        or "G" not in s.columns
        or "S" not in s.columns
        or not conventions.phasor("G", "S", (*s.columns, s.sheet, s.path_name))
    ):
        return cands
    if any(
        s.per_column[c].kind != "numeric" or not all(0 <= a <= 1 for a in _numbers(s, c))
        for c in "GS"
    ):
        return cands
    groups = [c for c in s.columns if c in s.groups]
    if len(groups) > 1 or len(s.columns) != 2 + len(groups):
        return cands
    group = groups[0] if groups else None
    if (
        picks.get("x") not in (None, "unsure", "G")
        or picks.get("y") not in (None, "unsure", "S", ["S"])
        or picks.get("group") not in (None, "unsure", group)
    ):
        return cands
    entry = next(
        (t for t in profile.tables if t.path == cands.table and t.sheet == cands.sheet), None
    )
    if entry is None or getattr(entry, "merge", None) is not None:
        return cands
    rec = _recipe(
        entry, "scatter", "relationship", [("points", "none", "main")], ["S"], x="G", group=group
    )
    if validate_recipe(profile, rec, confirmed=confirmed, values=values):
        return cands
    roles = cands.roles and {**cands.roles, "x": "G", "y": ["S"], "group": group}
    return replace(cands, items=(Candidate("scatter", rec),), roles=roles)


def _with_map_points(
    profile: adf.FolderProfile, cands: Candidates, values: adf.DataSummary | None
) -> Candidates:
    """横轴是经度、纵轴是纬度：只画位置，不配拟合线、不连线。"""
    items = []
    for item in cands.items:
        rec = item.recipe
        if rec.family == "relationship" and rec.y and conventions.map_points(rec.x, rec.y[0]):
            points = replace(rec, layers=(Layer("points", "none", "main"),), why="scatter")
            if not validate_recipe(profile, points, confirmed=cands.confirmed, values=values):
                item = Candidate("scatter", points)
        if item.recipe not in [i.recipe for i in items]:
            items.append(item)
    return replace(cands, items=tuple(items))


def _square_heatmap(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """方阵（`square_matrix`）唯一能画的就是热图（ADR 0178 修订 2026-12-17）：画得出就给这一张（第一张即推荐），否则原样回「方阵画不了」。"""
    found = square_matrix(values)
    if found is None or confirmed.design in ("paired", "repeated"):
        return cands
    name, cols, kind = found
    if not _heatmap_picks_ok(picks, name, cols):
        return cands
    entry = next(
        (
            t
            for t in profile.tables
            if t.path == cands.table
            and t.sheet == cands.sheet
            and getattr(t, "merge", None) is None
        ),
        None,
    )
    if entry is None:
        return cands
    code = f"heatmap_{kind}"
    rec = _recipe(
        entry, code, "matrix", [("heatmap", "none", "main")], list(cols), x=name, matrix_kind=kind
    )
    if validate_recipe(profile, rec, confirmed=confirmed, values=values):
        return cands
    return replace(cands, items=(Candidate(code, rec),), reasons=())


def _matrix_first(values: adf.DataSummary | None, cols: tuple[str, ...]) -> bool:
    """矩阵读法成立、热图排第一（ADR 0247 P2；维护者 2026-12-21 Desk c-36d7fbfabc 改 2026-12-15「只作备选」）：数值列是读表按合并组名编号的几组重复
    （`numbered_replicates`，语义证据）、行数多于 `ROW_GROUPS_MAX`（当不了「每行一组」）。没有这份证据的名字 × 数值表照旧只把热图当备选。"""
    return values is not None and (
        (len(values.rows) > ROW_GROUPS_MAX and numbered_replicates(values, cols) is not None)
        or _plain_matrix(values, cols)
    )


#: 名字 × 数值列两边都至少这么多：一条线、几个点都读不出来，热图排第一（2026-12-23）
MATRIX_FIRST_MIN = 10


def _plain_matrix(s: adf.DataSummary, cols: tuple[str, ...]) -> bool:
    """名字列之外全是**同一种量**的矩阵：各列量级相近、没有整数编码的列、没有排好序的列；而且两边都够大，或第一个数值列的名字就是一个组
    （`Dataset, Baseline, Proposed…`：它不是横轴）。"""
    # 只有几列取值分档，那几列多半是横轴或条件；每一列都分档，只是数写得短
    leveled = [c for c in cols if c in s.design]
    if any(_coded(s, c) for c in cols) or 0 < len(leveled) < len(cols):
        return False
    mags = [statistics.median(abs(n) for n in _numbers(s, c)) for c in cols]
    if min(mags) <= 0 or max(mags) > GROUPS_READING_RATIO * min(mags):
        return False
    if conventions.group_named(cols[0]):
        return True
    return len(s.rows) >= MATRIX_FIRST_MIN and len(cols) >= MATRIX_FIRST_MIN


def _metric_matrices(values, cols):
    """同一批对象 × 同一批组，各组下列着几种不同量级的指标：各用一条色阶。"""
    if values.header_layers is None:
        return None
    by_metric: dict[str, list[str]] = {}
    for col in cols:
        layer = adf.layer_of(col)
        if layer is None or not layer[1] or layer[1].isdecimal():
            return None
        by_metric.setdefault(layer[1], []).append(col)
    if not 2 <= len(by_metric) <= MAX_CANDIDATES:
        return None
    groups = {tuple(adf.layer_of(c)[0] for c in part) for part in by_metric.values()}
    if len(groups) != 1 or len(next(iter(groups))) < HEATMAP_MIN_COLS:
        return None
    mags = []
    bounded = []
    for name, part in by_metric.items():
        ns = [n for c in part for n in _numbers(values, c)]
        if len(ns) != len(values.rows) * len(part):
            return None
        mags.append(statistics.median(map(abs, ns)))
        if min(ns) >= 0 and max(ns) <= 1:
            bounded.append(name)
    if min(mags) <= 0 or max(mags) <= GROUPS_READING_RATIO * min(mags):
        return None
    # 唯一的 0–1 指标先展示，其他指标按原表顺序。
    return sorted(by_metric.items(), key=lambda item: len(bounded) == 1 and item[0] != bounded[0])


def _with_heatmap(
    profile: adf.FolderProfile,
    cands: Candidates,
    confirmed: Confirmed,
    hint: str | None,
    values: adf.DataSummary | None,
    picks: dict,
) -> Candidates:
    """热图只作备选（ADR 0178 修订 2026-12-15，维护者裁决）：表是数值矩阵、右栏的选择不冲突、还没给过热图时，追加在常规备选之后
    （已满 `MAX_CANDIDATES` 张就顶替最后一张）；话里明说热图 / 矩阵（`said_heatmap`），或矩阵读法有证据地成立（`_matrix_first`，2026-12-21）才排第一。热图过不了校验 = 原样返回。"""
    found = heatmap_columns(values)
    if (
        found is None
        or any(
            c.recipe.family == "interval" for c in cands.items
        )  # 估计值与上下限不是同一种量的样本
        # 只有确认成配对 / 重复测量才不给（那是同一对象的前后，热图读不出配对）；确认「彼此独立」不影响（Codex #2963）
        or confirmed.design in ("paired", "repeated")
        or any(c.recipe.family == "matrix" for c in cands.items)
        or not _heatmap_picks_ok(picks, *found)
    ):
        return cands
    # 各列是不同的报告指标，不是共用色阶的同一量。保留明说的热图和整套矩阵坐标回传。
    requested = said_mod.said_heatmap(hint)
    if not requested and not isinstance(picks.get("y"), list) and _reported_quantity(values):
        return cands
    entry = next(
        (
            t
            for t in profile.tables
            if t.path == cands.table
            and t.sheet == cands.sheet
            and getattr(t, "merge", None) is None
        ),
        None,
    )
    if entry is None:
        return cands
    name, cols = found
    metrics = _metric_matrices(values, cols)
    if metrics:
        if adf._mentioned(hint or "", values.columns) or picks.get("y") not in (None, "unsure"):
            return cands
        maps = []
        for quantity, part in metrics:
            grid = _recipe(entry, "heatmap", "matrix", [("heatmap", "none", "main")], part, x=name)
            if validate_recipe(profile, grid, confirmed=confirmed, values=values):
                return cands
            maps.append(Candidate("heatmap", grid, quantity=quantity))
        # 一组内的不同指标并非已知的横纵轴。列名和数值已确认每套矩阵，不能再把临近两列的
        # 默认拟合、连线混进来。明确点选的坐标和话里点名的列由上面的分支保留。
        return replace(cands, items=tuple(maps))
    rec = _recipe(entry, "heatmap", "matrix", [("heatmap", "none", "main")], list(cols), x=name)
    if validate_recipe(profile, rec, confirmed=confirmed, values=values):
        return cands
    heat = Candidate("heatmap", rec)
    rest = list(cands.items)
    first = _matrix_first(values, cols)
    if (
        first
        and (
            (values.header_layers and numbered_replicates(values, cols))
            or conventions.replicate_blocks(cols)
        )
        and not adf._mentioned(hint or "", values.columns)
    ):
        # 普通宽表默认拿首尾数值列作图。已证实是成组的样本，保留矩阵与原分组的画法，
        # 不能用某个样本作另一个样本的坐标。手动指定数值坐标时 _heatmap_picks_ok 已让路。
        rest = [
            c
            for c in rest
            if not (
                c.recipe.family in ("trend", "relationship")
                and c.recipe.x in cols
                and set(c.recipe.y) <= set(cols)
            )
        ]
    if requested or first:
        items = [heat, *rest][:MAX_CANDIDATES]
    else:
        items = [*rest[: MAX_CANDIDATES - 1], heat]
    return replace(cands, items=tuple(items))


def _default_candidates_core(
    profile: adf.FolderProfile,
    *,
    table: str | None = None,
    sheet: str | None = None,
    confirmed: Confirmed,
    hint: str | None = None,
    values: adf.DataSummary | None = None,
    picks: dict | None = None,
    cells: dict[str, CellRule] | None = None,
) -> Candidates | NeedsChoice | MixedCells:
    """不调模型的备选：对选定的表给 2–4 个现在**有模板能画**（`RENDERABLE`）的配方，全部经 `validate_recipe` + `enforce_order`。

    * 选表、列角色挑选的规则见 `pick_table` / `_resolve_roles`（有歧义 → `NeedsChoice`，不猜）；`hint` 只做「按词点名列 / 文件」的确定性
      匹配；`unit` / `paired` 只来自 `confirmed`（`id_like` / `repeats` 只是线索——编号列存在、编号重复、用户还没表态且能画趋势时问一次
      「同一对象重复测量吗」，`unsure` = 当独立数据画、不带编号；确认「重复测量」且有多个编号列时再问用哪一列）。
    * 每个备选组是「按顺序试、第一个合格的入选」的几个等价画法；组的顺序就是推荐顺序：有序横轴在时趋势 / 关系图在前，随后是分组比较
      （原始点优先）与分布，柱加误差线排最后（`enforce_order` 在此之上再强制一遍）；至多取 4 组。取值类规则（每组 n、非负、重复 x）要 `values`（选中那张表带行数据的摘要）；不给就只判结构。
    * 用到的数值列夹着少量文字（`numeric_like`，非数字占比 ≤ 20%）且 `cells` 里没有该列的处理规则 → 返回 `MixedCells`（先问用户，不出图）；
      有规则就把规则带进每个备选的配方（`FigureRecipe.cells`）。
    * 一个都画不了 → `Candidates(items=())`，带 `reasons`；被护栏剔除的备选在 `dropped`。
    * `roles.ys` 多于一列时，只返回画全这些列的备选（趋势类）；只画第一列的去掉并记进 `dropped`（`roles_invalid` / `multi_y_not_drawn`），一个不剩就退回单列重算。
    """
    picks = dict(picks or {})
    chosen = pick_table(profile, table, sheet, hint)
    if isinstance(chosen, NeedsChoice):
        return chosen
    if isinstance(chosen, str):
        return Candidates(table or "", sheet, (), reasons=(chosen,), confirmed=confirmed)
    entry = chosen
    # 常数列按「套用已确认的处理规则之后实际会画的值」判：后面的列角色挑选 / 资格都读这份摘要（`DataSummary.constant` 被换成套用后的结果）
    entry = replace(
        entry,
        summary=replace(entry.summary, constant=constant_with_cells(entry.summary, values, cells)),
    )
    s = entry.summary
    # 右栏「数据排布」（用户点选，`picks.wide`）：选了就照它画，下面几条按形状自动认的捷径都让路；形状不成立当没点
    wide = picks.get("wide") if picks.get("wide") in WIDE_ANSWERS else None
    if wide is not None and (cells or values is None or getattr(entry, "merge", None) is not None):
        wide = None
    if (
        values is not None
        and (values.trace_pairs or values.numbered_axes or values.header_layers)
        and not cells
        and not getattr(entry, "merge", None)
        and wide in (None, "xy_pairs")
        and not _hint_picks(values, hint, {})
        and not adf._mentioned(hint or "", values.columns)
        and all(
            picks.get(k) in (None, "unsure") for k in ("x", "y", "group", "facet", "unit", "color")
        )
    ):
        if wide is None and confirmed.design is None and picks.get("replicates") != "off":
            if subjects := _subject_candidates(profile, entry, values, confirmed, picks):
                return _with_identified_axes(subjects)
        if values.numbered_axes and wide is None:
            if numbered := _numbered_candidates(profile, entry, values, confirmed):
                return _with_identified_axes(numbered)
        if own_pairs := values.trace_pairs or _fixed_pair_axes(values):
            if channels := _channel_candidates(profile, entry, values, confirmed, own_pairs):
                return _with_identified_axes(channels)
    if wide == "xy_pairs":
        pairs = xy_pairs(values)
        as_pairs = pairs and _xy_pair_candidates(profile, entry, pairs, confirmed, values, picks)
        if as_pairs:
            return as_pairs
        wide = None
    if wide == "groups":
        cols = wide_groups(values)
        if cols:
            picks = {**picks, "x": "none", "y": list(cols), "group": "none"}
        else:
            wide = None
    if wide is None and not cells and getattr(entry, "merge", None) is None:
        paired = pairs_default(values, hint, picks)
        as_pairs = paired and _xy_pair_candidates(profile, entry, paired, confirmed, values, picks)
        if as_pairs:
            return as_pairs
    # 平面场（两个空间坐标 + 一个数值量）：形状成立就首推场图，不再走「空间坐标 对 量」的散点 + 拟合线
    field = field_pick(s, values, picks) if not cells and wide is None else None
    if field is not None:
        return _field_candidates(profile, entry, field, confirmed=confirmed, values=values)
    if (
        confirmed.design is None
        and not cells
        and getattr(entry, "merge", None) is None
        and wide is None
    ):
        found = replicate_default(values, hint, picks)
        as_replicates = found and _replicate_candidates(
            profile, entry, found, confirmed, values, picks
        )
        if as_replicates:
            return as_replicates
        rows_found = row_groups_default(values, hint, picks)
        as_rows = rows_found and _row_group_candidates(
            profile, entry, rows_found, confirmed, values, picks
        )
        if as_rows:
            return as_rows
        share = share_default(values, hint, picks)
        as_share = share and _share_candidates(
            profile, entry, share, confirmed=confirmed, values=values
        )
        if as_share:
            return as_share
        parts = composition_default(values, hint, picks)
        as_parts = parts and _composition_candidates(
            profile, entry, parts, confirmed=confirmed, values=values
        )
        if as_parts:
            return as_parts
        picks = _curves_only(values, hint, picks)
        split = panels_default(values, hint, picks)
        if split and not any(split[2]):  # 同一个量：不分格，但这几列照样全画，不退回「默认前 3 列」
            picks, split = {**picks, "y": list(split[1])}, None
        as_panels = split and _panel_candidates(
            profile,
            entry,
            split,
            confirmed=confirmed,
            values=values,
            rest=tuple(values.columns[1:]),
            cells=cells,
            y_scale=picks.get("y_scale"),
        )
        if as_panels:
            return as_panels
    roles = _resolve_roles(entry, hint, picks)
    if isinstance(roles, str):
        return Candidates(entry.path, entry.sheet, (), reasons=(roles,), confirmed=confirmed)
    # G-068：数据行太少（< `MIN_POINTS`）不直接出图。**判据的主语是选中这张表的数据行数**（`row_count` / `len(rows)`：表头之后、去掉纯空行的行；合画是拼好的那张表的总行数）；
    # 不看某一列去掉缺失后还剩几个（行数够而 y 缺失太多不在这条里），也不看分组。放在「列角色挑不出 / 要不要问」之前：只有一两行的表不该先被问一道题再被告知画不了；
    # 放在「本来就画不了」（上面的原因码）之后：那种表「仍要画」也画不了，不给死路。
    # **已汇总的表让路**：每一行是一个汇总（均值 ± 误差，两组各一行是最常见的图之一），背后是许多观测，不是「只有 N 个数据点」。表被 `_summarised_shape` 认定为已汇总形状
    # （配得上的误差列、每个位置恰好一行）且至少 2 行时，这道门不拦；`_summarised_shape` 本身一个字没动，这里只是它成立时让路。1 行的汇总表仍拦（没有可比的第二组），
    # 2 行但误差列不合法（过不了 `_summarised_shape`）的表也仍拦。
    n_rows = s.row_count if s.row_count is not None else len(s.rows)
    if n_rows < MIN_POINTS and picks.get("few_points") != "draw":
        summarised = (
            n_rows >= 2
            and isinstance(roles, _Roles)
            and _summarised_shape(
                entry,
                values,
                roles,
                confirmed.unit_col if confirmed.design == "repeated" else None,
            )
            is not None
        )
        if not summarised:
            return Candidates(
                entry.path,
                entry.sheet,
                (),
                reasons=("too_few_points",),
                confirmed=confirmed,
                params={"n": n_rows},
            )
    if isinstance(roles, NeedsChoice):
        return roles
    if (
        len(roles.ys) > 1
        and roles.x_ord is None
        and not roles.stack
        and isinstance(
            picks.get("y"), list
        )  # 点名的多列（宽表默认的多列纵轴、`y` 没点名时不是这条路：那里没有「当没给」可退）
        and x_text_pick(s, picks.get("x")) is not None
    ):
        # 同一行多个颜色的点（`_multi_rank_pick` 留下的多列纵轴）：名字得每行一个（≤ 30 个是竖向、31–200 个是横向），不成立就退回从前的做法——当没给 `picks.y`
        if not (
            _ranking_shape(entry, values, roles, None, cells)
            or _rank_wide(entry, values, roles, picks, None)
        ):
            return default_candidates(
                profile,
                table=table,
                sheet=sheet,
                confirmed=confirmed,
                hint=hint,
                values=values,
                picks={k: v for k, v in picks.items() if k != "y"},
                cells=cells,
            )
    # 点名了「水平很多的分组列」：要有行数据才能算默认画哪几个；没有行数据（只判结构的调用）就不拿它分组
    keep: tuple[str, ...] = ()
    keep_stats: list[dict] = []
    keep_mode = "default"
    no_values: dict | None = None
    if roles.subset is not None:
        if values is None or not values.rows or roles.stack:
            roles = replace(
                roles, cats=tuple(c for c in roles.cats if c != roles.subset), subset=None
            )
        else:
            keep_stats = adf.level_stats(values.columns, values.rows, roles.subset, roles.ys[0])
            chosen_keep = picks.get("group_keep")
            known = {d["name"] for d in keep_stats}
            if (
                isinstance(chosen_keep, list)
                and chosen_keep
                and all(isinstance(v, str) and v in known for v in chosen_keep)
            ):
                keep, keep_mode = tuple(chosen_keep), "chosen"
                order = {d["name"]: i for i, d in enumerate(keep_stats)}
                keep = tuple(sorted(dict.fromkeys(keep), key=order.__getitem__))
            else:
                keep = tuple(adf.default_group_keep(keep_stats))
            if (
                not keep
            ):  # 每个水平都没有一个有限的纵轴值：没有东西可画，不拿它分组（响应里如实说明）
                no_values = group_rejection_info(roles.subset, "no_values", len(keep_stats), True)
                roles = replace(
                    roles, cats=tuple(c for c in roles.cats if c != roles.subset), subset=None
                )
    # 重复测量：只有用户确认过才带编号列
    eff = confirmed
    if (
        confirmed.design in ("repeated", "paired")
        and confirmed.unit_col is not None
        and confirmed.unit_col not in s.per_column
    ):
        eff = Confirmed(confirmed.design)  # 回答里的列名不是这张表的列：当没给，走下面的唯一 / 提问
        confirmed = eff
    promoted = [
        c for c in roles.cats if c in s.id_like
    ]  # 被点名当分组的编号样文字列：不再兼作「重复测量的个体编号」
    pair_pick = (
        _pairing_unit(
            values, roles.cats[0], [c for c in s.id_like if c not in promoted], roles.ys[0]
        )
        if confirmed.design == "paired"
        and confirmed.unit_col is None
        and len(roles.cats) == 1
        and values is not None
        else None
    )
    if pair_pick is not None:
        # 配对确认了、没点个体列：形状认得出唯一的配对编号列就用它（几个编号样的列时不会落到下面的「先问」再被懒模式答成不确定）
        eff = Confirmed("paired", pair_pick)
    elif confirmed.design in ("repeated", "paired") and confirmed.unit_col is None:
        ids = [c for c in s.id_like if c not in promoted]
        if len(ids) == 1:
            eff = Confirmed(confirmed.design, ids[0])
        elif picks.get("unit") in ids:
            eff = Confirmed(confirmed.design, picks["unit"])
        elif picks.get("unit") == "unsure" or not ids:
            eff = Confirmed()
        else:
            return NeedsChoice("pick_unit", _col_options("unit", ids, s), _unsure("unit"))
    # G-018：折线只用于有序横轴。读懂数据判过「规则选作横轴的这一列是测量值」（`picks.x_measure` = 那一列的列名）时，这一列与纵轴是两个独立测量，
    # 趋势类不出、关系类（散点）排第一。事实绑在列名上：用户换了横轴（`roles.x_ord` 不是它）就不生效；没带这个键 = 与从前逐字相同。
    # 没有关系图可换（x 不是数值 / 关系图资格不过）或纵轴是多列（散点画不全这几列）就不拿掉趋势类——宁可保留从前的结果，也不出零备选、不丢列
    x_independent = (
        roles.x_ord is not None
        and roles.x_numeric
        and isinstance(picks.get("x_measure"), str)
        and picks["x_measure"] == roles.x_ord
        and not roles.stack
        # 多列纵轴只有趋势类画得全（每列一条线）：拿掉趋势类会把选好的列悄悄丢成一列，所以这时不生效、保持从前的结果
        and len(roles.ys) == 1
    )
    # 横纵两列是同一个量的两次测量：等比例散点 + y = x 排第一，同样不连线
    identity = (
        roles.x_ord is not None
        and roles.x_numeric
        and not roles.stack
        and len(roles.ys) == 1
        and eff.design is None
        and not cells
        and values is not None
        and same_quantity(values, roles.x_ord, roles.ys[0])
        # 表里带着配得上的现成误差列（已汇总的表，`line_err` 用它画误差线）：照旧，不拿掉那张带误差线的图
        and _summarised_shape(entry, values, roles, None) is None
    )
    x_independent = x_independent or identity
    can_trend = roles.x_ord is not None and not x_independent
    repeats = s.repeats and not (promoted and set(s.id_like) <= set(promoted))
    pair_unit = (
        _pairing_unit(
            values, roles.cats[0], [c for c in s.id_like if c not in promoted], roles.ys[0]
        )
        if eff.design is None
        and roles.x_ord is None
        and not roles.stack
        and len(roles.cats) == 1
        and len(roles.ys) == 1
        and values is not None
        and not cells
        else None
    )
    if pair_unit is not None and picks.get("said_paired") is True:
        # 用户亲手打的那句话里说了是同一批对象：当作替用户答了 `pick_pairing`（响应的 `defaults` 如实报出，右栏那一行显示「是」、可改回）
        eff = Confirmed("paired", pair_unit)
    elif pair_unit is not None and picks.get("design") != "unsure":
        return NeedsChoice(
            "pick_pairing",
            (
                Option("design_independent", {}, {"design": "independent"}),
                Option(
                    "design_paired", {"column": pair_unit}, {"design": "paired", "unit": pair_unit}
                ),
            ),
            _unsure("design"),
        )
    if eff.design is None and repeats and can_trend and picks.get("design") != "unsure":
        return NeedsChoice(
            "pick_design",
            (
                Option("design_independent", {}, {"design": "independent"}),
                Option("design_repeated", {}, {"design": "repeated"}),
            ),
            _unsure("design"),
        )
    unit = eff.unit_col if eff.design == "repeated" else None
    y = roles.ys[0]
    role_info = {
        # 点名了文字列当类别横轴（`picks.x`，用户在下拉里选的或模型建议的）时如实报它：下拉显示的是所选那一列，不是「不要横轴」
        "x": roles.x_ord
        if roles.x_ord is not None or roles.stack
        else next((c for c in text_x_options(s) if c == picks.get("x")), None),
        "y": list(roles.ys),
        # 比较类图没有有序横轴时 `group` 历来是 `cats[0]`（类别横轴那一列）。例外：点名的文字类别横轴（`cats[0]`）+ 水平很多的分组列（`roles.subset`，
        # 在 `cats[1]`）——`group` 报分组列、`facet` 空：`group_levels.column` 就是它，前端按 `effectiveGroupOf(answers, roles) === group_levels.column`
        # 判「显示」行该不该出现，两处口径必须一致（类别横轴那一列仍由每个备选的 `x` 给）
        "group": roles.subset
        if roles.subset is not None and roles.cats and roles.cats[0] != roles.subset
        else (roles.cats[0] if roles.cats else None),
        "facet": None
        if roles.subset is not None and roles.cats and roles.cats[0] != roles.subset
        else (roles.cats[1] if len(roles.cats) == 2 else None),
        "unit": unit,
        "options": {k: list(v) for k, v in roles.options.items()},
        # 有序横轴的依据码（`X_BASIS`）；没有有序横轴 / 说不出依据时不出这一项（其余响应逐字不变）
        **({"x_basis": roles.x_basis} if roles.x_ord is not None and roles.x_basis else {}),
        # 「把列当分组」：`y` 就是被当分组的那几列（与每个备选实际画的列一致），没有横轴、没有分组；只有这时才多这一项（其余响应逐字不变）
        **({"stack": True} if roles.stack else {}),
    }
    if no_values is not None:
        role_info["group_levels"] = no_values
    if roles.subset is not None:
        total = s.groups.get(roles.subset) or s.many[roles.subset]
        if (
            keep_mode == "default"
            and values is not None
            and adf.mixed_units(values.columns, values.rows, roles.subset, roles.ys[0], keep)
        ):
            # 缺省要画的几个水平各用各的单位（表里有单位列、这几个水平的行上写着至少两种不同的单位）：混在一张图里没有意义，不默认画「峰值最高的几个」，
            # 先请用户自己选（响应里 `group_levels.mode == "unselected"`、`keep` 为空，右栏的多选行照常出现）；用户选定（`answers.group_keep`）后照常画
            role_info["group_levels"] = group_levels_info(
                roles.subset, keep_stats, (), "unselected", total
            )
            return Candidates(
                entry.path,
                entry.sheet,
                (),
                (),
                ("group_units_differ",),
                eff,
                role_info,
            )
        role_info["group_levels"] = group_levels_info(
            roles.subset, keep_stats, keep, keep_mode, total
        )
    # 「把列当分组」之后，后面的备选 / 资格都按转换后的长表（`stack_view`）来：一个值列加一个类别列，类别列像文字分组列一样做比较的横轴 / 分布的颜色分组
    view_entry, view_values = entry, values
    if roles.stack:
        view_entry = replace(entry, summary=stack_view(s, roles.stack))
        if values is not None and values.rows:
            view_values = stack_view(values, roles.stack)
        vname, cname = stack_names(roles.stack)
        roles = replace(roles, ys=(vname,), cats=(cname,))
        y = vname
    cells = dict(cells or {})
    # 夹着少量文字的数值列：y 列与有序横轴列同一套规则（先问 / 懒模式默认「不画那几行」，规则进配方）
    mixed = (
        []  # 把列当分组：被当分组的列都是纯数值列（`stack_ok`），没有夹着文字的
        if view_entry is not entry
        else mixed_columns(s, (*roles.ys, *([roles.x_ord] if roles.x_ord else [])))
    )
    pending = [c for c in mixed if c not in cells]
    if pending and values is not None and values.rows:
        context = tuple(
            dict.fromkeys([*(roles.cats[:2]), *([roles.x_ord] if roles.x_ord else []), *roles.ys])
        )
        return mixed_cells_question(values, pending, context)
    # 横向排序点图：每行一个名字、名字多于竖向排序图放得下的（31–200 个）、一个数值列。点名的横轴像编号 / 名字太多，如实说画不出（没点名的回到从前的结果）；
    # 画得了就只画数值最高的几个（缺省 20、用户最多选到 30）：名字清单在响应的 `group_levels`（`rank: true`），与「水平很多的分组列」同一个多选控件
    rank_wide = _rank_wide(entry, values, roles, picks, unit) if view_entry is entry else None
    rank_keep: tuple[str, ...] = ()
    rank_values = None
    if rank_wide is not None and rank_wide.named and rank_wide.status != "ok":
        return Candidates(
            entry.path,
            entry.sheet,
            (),
            (),
            ("x_serial_like" if rank_wide.status == "serial" else "rank_too_many_labels",),
            eff,
            role_info,  # `x` 是用户点的那一列：下拉如实显示所选，与「所选横轴……」那句话对得上
            params={"max": adf.MAX_MANY_LEVELS} if rank_wide.status == "too_many" else {},
        )
    if rank_wide is not None and rank_wide.status == "ok":
        rank_stats, rank_values = _rank_wide_stats(values, rank_wide, roles.ys, cells)
        chosen_rank = picks.get("group_keep")
        known = {d["name"]: d for d in rank_stats}
        if (
            isinstance(chosen_rank, list)
            and adf.MIN_RANK_KEEP <= len(chosen_rank) <= adf.MAX_RANK_KEEP
            and len(set(chosen_rank)) == len(chosen_rank)
            and all(isinstance(v, str) and known.get(v, {}).get("selectable") for v in chosen_rank)
        ):
            order = {d["name"]: i for i, d in enumerate(rank_stats)}
            rank_keep, rank_mode = tuple(sorted(chosen_rank, key=order.__getitem__)), "chosen"
        else:
            rank_keep = tuple(adf.default_group_keep(rank_stats, adf.RANK_DEFAULT_SHOWN))
            rank_mode = "default"
        if not rank_keep:  # 每个名字都没有一个有限的数值：没有东西可画，按没有这条路走
            rank_wide, rank_values = None, None
        else:
            if rank_mode == "default" and adf.mixed_units(
                rank_values.columns, rank_values.rows, rank_wide.x, y, rank_keep
            ):
                # 缺省要画的名字各用各的单位（表里有单位列、写着至少两种）：与分组子集同一件事、同一句话——先请用户自己选（`group_levels.mode == "unselected"`）
                role_info["group_levels"] = group_levels_info(
                    rank_wide.x, rank_stats, (), "unselected", rank_wide.total, rank=True
                )
                return Candidates(
                    entry.path, entry.sheet, (), (), ("group_units_differ",), eff, role_info
                )
            role_info["group_levels"] = group_levels_info(
                rank_wide.x, rank_stats, rank_keep, rank_mode, rank_wide.total, rank=True
            )
    el_entry, el_values = view_entry, view_values
    if keep:  # 只画几个水平：资格按「分组列只剩被选水平」的表判（与 `validate_recipe` 同一个视图）
        el_entry = replace(view_entry, summary=subset_view(view_entry.summary, roles.subset, keep))
        if view_values is not None and view_values.rows:
            el_values = levels_kept(view_values, roles.subset, keep)
    ok_families = {
        e.family
        for e in eligible(el_entry, eff, values=el_values, numcat=roles.numcat)
        if e.status in ("ok", "partial") and e.renderable
    }
    x_independent = x_independent and "relationship" in ok_families
    groups: list[list[tuple[str, FigureRecipe]]] = []
    dropped: list[Dropped] = []
    if x_independent and "trend" in ok_families:
        dropped.append(Dropped(0, (Problem("roles_invalid", "x", "x_is_measure"),)))

    def grp(*alts: tuple[str, FigureRecipe]) -> None:
        groups.append(list(alts))

    cats = roles.cats
    # 按倍数取的横轴（剂量、稀释倍数）：趋势类默认对数横轴；用户点了「改用线性刻度」（`picks.x_scale == "linear"`）就照线性画。
    # 响应报 `x_scale` 只在判据成立时有（`log` / `linear`），界面据此写依据与切换；别的表逐字不变
    log_x: dict = {}
    if (
        view_entry is entry
        and "trend" in ok_families
        and not x_independent
        and _geometric_x(values, roles, cells)
    ):
        role_info["x_scale"] = "linear" if picks.get("x_scale") == "linear" else "log"
        if role_info["x_scale"] == "log":
            log_x = {"scale": "log_x"}
    # 纵轴刻度（ADR 0215 修订 2026-12-16）：`picks.y_scale` = 模型在 `finish(plot.y_scale)` 里给的、或用户在依据行上改的（`log` / `linear`）。
    # 趋势类才有；画出来的纵轴值全部 > 0 才真画对数（含 0 / 负数的整张保持线性、一个点不丢，与 `log_x` 同理），并如实报 `y_scale_note: "nonpositive"`
    log_y_on = False
    y_pref = picks.get("y_scale")
    if y_pref in Y_SCALE_PICKS and view_entry is entry and "trend" in ok_families:
        positive = _ys_positive(values, roles.ys, cells, entry, keep, roles.subset)
        if y_pref == "log" and positive is True:
            log_y_on, role_info["y_scale"] = True, "log"
        elif y_pref == "log" and positive is False:
            role_info["y_scale"], role_info["y_scale_note"] = "linear", "nonpositive"
        elif y_pref == "linear" and positive is True:  # 用户改回线性：留着「改用对数刻度」的入口
            role_info["y_scale"] = "linear"
    if log_y_on:
        log_x = {"scale": "log_xy" if log_x else "log_y"}
    # 已汇总的表（每个位置一行 + 现成误差列）：先给「按现成误差列画误差线」的那一张；下面对值再算汇总 / 分布的备选一律不给（G-053）
    summ = _summarised_shape(entry, values, roles, unit) if view_entry is entry else None
    if summ is not None:
        err_roles = {"err": summ["err"], "err_kind": summ["kind"]}
        if summ["shape"] == "category" and not cats:
            # 类别轴取的是「每行一个名字」的那一列（规则别处不当它是分组列）：右栏的「分组」一行要如实显示它，不能写着没有分组而图上按它排开
            opts = role_info["options"]
            role_info["group"] = summ["x"]
            opts["group"] = [summ["x"], *(c for c in opts.get("group", []) if c != summ["x"])]
        if summ["shape"] == "category":
            # 已汇总的分组表没有横轴可选：误差列不是横轴的备选（其它数值列照旧列着）；一列都不剩时右栏不显示「横轴」那一行
            # 文字列也不列：这一张表的类别轴就是右栏「分组」那一行显示的那一列，不在「横轴」里重复一遍（行为与没有文字横轴选项时逐字相同）
            texts = set(text_x_options(s))
            role_info["options"]["x"] = [
                c for c in role_info["options"].get("x", []) if c != summ["err"] and c not in texts
            ]
            if role_info["x"] in texts:
                role_info["x"] = None
        if summ["shape"] == "trend":
            # 横轴是独立测量值（`x_measure`，G-018）时不连线：现成误差列不能把被拿掉的折线带回来，只留下面的散点类
            if "trend" in ok_families and not x_independent:
                grp(
                    (
                        "line_err",
                        _recipe(
                            entry,
                            "line_err",
                            "trend",
                            [("points", "none", "main"), ("line", "none", "overlay")],
                            roles.ys,
                            x=summ["x"],
                            **log_x,
                            **({"group": summ["group"]} if summ["group"] else {}),
                            **({"facet": summ["facet"]} if summ["facet"] else {}),
                            **err_roles,
                        ),
                    )
                )
        else:
            grp(
                (
                    "points_err",
                    _recipe(
                        entry,
                        "points_err",
                        "comparison",
                        [("points", "none", "main")],
                        roles.ys,
                        x=summ["x"],
                        group=summ["group"],
                        **err_roles,
                    ),
                )
            )
            if summ[
                "bar"
            ]:  # 柱 + 现成误差线：排在点之后（G-050：均值柱常有更好的画法）；资格见 `_bar_ok`
                grp(
                    (
                        "bar_err",
                        _recipe(
                            entry,
                            "bar_err",
                            "comparison",
                            [("bar", "none", "main")],
                            roles.ys,
                            x=summ["x"],
                            group=summ["group"],
                            **err_roles,
                        ),
                    )
                )
    # 每个名字一个值、名字很多（31–200 个）：横向排序点图排最前（只画数值最高的几个）；下面的分布类仍留着当备选
    if rank_wide is not None and rank_keep and summ is None and view_entry is entry:
        kept = levels_kept(rank_values, rank_wide.x, rank_keep)
        ys_kept = [yv for c in roles.ys for yv in _Values(kept).nums(c) if yv is not None]
        # 与竖向排序点图同一条：全是正数、最大 / 最小 ≥ `RANKING_LOG_RATIO` 的画出来的值（跨数量级的量）改对数横轴
        wide = (
            bool(ys_kept) and min(ys_kept) > 0 and max(ys_kept) / min(ys_kept) >= RANKING_LOG_RATIO
        )
        dots = _recipe(
            entry,
            "ranking_dots",
            "comparison",
            [("points", "none", "main")],
            roles.ys,
            x=rank_wide.x,
            order="value_desc",
            orient="h",
            keep_column=rank_wide.x,
            keep_levels=rank_keep,
            **({"scale": "log_y"} if wide else {}),
        )
        grp(("ranking_dots", _rank_with_error(profile, entry, dots, eff, kept)))
    # 每个类别一个值、没有现成误差列（问卷计数、成分占比、各城市人口）：排序点图 / 排序柱图排最前，下面的分布类仍留着当备选
    rank = (
        _ranking_shape(entry, values, roles, unit, cells)
        if summ is None and view_entry is entry
        else None
    )
    if rank is not None:
        grp(
            (
                "ranking_points",
                _recipe(
                    entry,
                    "ranking_points",
                    "comparison",
                    [("points", "none", "main")],
                    roles.ys,
                    x=rank["x"],
                    order="value_desc",
                    **({"scale": "log_y"} if rank["log"] else {}),
                ),
            )
        )
        if rank["bar"]:
            grp(
                (
                    "ranking_bar",
                    _recipe(
                        entry,
                        "ranking_bar",
                        "comparison",
                        [("bar", "none", "main")],
                        roles.ys,
                        x=rank["x"],
                        order="value_desc",
                    ),
                )
            )
    # 有序横轴在时：趋势 / 关系图是主图，分组列做颜色分组、恰好两个分组列时另一个做分面；没有横轴时分组列是比较的横轴
    gx = {"group": cats[0], **({"facet": cats[1]} if len(cats) == 2 else {})} if cats else {}
    if roles.x_ord is not None:
        x = roles.x_ord
        before_lines = len(groups)
        sweep = False
        if "trend" in ok_families and not x_independent:
            alts = []
            if unit:
                alts.append(
                    (
                        "line_units",
                        _recipe(
                            entry,
                            "line_units",
                            "trend",
                            [("line", "none", "main"), ("points", "none", "overlay")],
                            roles.ys,
                            x=x,
                            unit=unit,
                            **log_x,
                            **gx,
                        ),
                    )
                )
            # 来回扫描的横轴：按行的先后连线；汇总线会把去程与回程平均掉，不给
            # 阻抗谱同样按行（频率）的先后连：低频段实部会往回走
            sweep = (
                unit is None
                and view_entry is entry
                and (
                    _is_sweep(values, roles, x)
                    or _logged_curve(values, roles, x)
                    or conventions.nyquist(x, roles.ys)
                )
            )
            alts += [
                (
                    "line_points",
                    _recipe(
                        entry,
                        "line_points",
                        "trend",
                        [("points", "none", "main"), ("line", "none", "overlay")],
                        roles.ys,
                        x=x,
                        **log_x,
                        **gx,
                        **({"order": "by_row"} if sweep else {}),
                    ),
                ),
                (
                    "line_band",
                    _recipe(
                        entry,
                        "line_band",
                        "trend",
                        [
                            ("line", "mean_sd", "main"),
                            ("band", "mean_sd", "overlay"),
                            ("points", "none", "overlay"),
                        ],
                        roles.ys,
                        x=x,
                        unit=unit,
                        **log_x,
                        **gx,
                    ),
                ),
            ]
            if sweep:
                alts.pop()
            grp(*alts)
            if unit:  # 个体线之外再给一张跨个体的汇总：先求每个个体的均值，每个个体等权
                grp(alts[-1])
        lines = groups[before_lines:]
        # 阻抗谱的弧线配一条回归直线没有意义：不给
        arc = conventions.nyquist(x, roles.ys)
        if arc and x_independent:
            # 折线已经拿掉（横轴判为测量值）：留一张不带拟合线的散点，不出零备选
            grp(
                (
                    "scatter",
                    _recipe(
                        entry,
                        "scatter",
                        "relationship",
                        [("points", "none", "main")],
                        [y],
                        x=x,
                        **({"group": cats[0]} if cats else {}),
                    ),
                )
            )
        if roles.x_numeric and "relationship" in ok_families and not arc:
            if identity:
                grp(
                    (
                        "scatter_identity",
                        _recipe(
                            entry,
                            "scatter_identity",
                            "relationship",
                            [("points", "none", "main"), ("identity_line", "none", "overlay")],
                            [y],
                            x=x,
                            **({"group": cats[0]} if cats else {}),
                        ),
                    )
                )
            fit = (
                "scatter_fit",
                _recipe(
                    entry,
                    "scatter_fit",
                    "relationship",
                    [("points", "none", "main"), ("fit_line", "none", "overlay")],
                    [y],
                    x=x,
                    **({"group": cats[0]} if cats else {}),
                ),
            )
            points = (
                "scatter",
                _recipe(
                    entry,
                    "scatter",
                    "relationship",
                    [("points", "none", "main")],
                    [y],
                    x=x,
                    **({"group": cats[0]} if cats else {}),
                ),
            )
            method = None
            if unit is None and not sweep and not log_x and not log_y_on:
                method = _unordered_scatter(values, roles)
                if not lines and method != "scatter":
                    method = None  # 横轴已说明是测量值：只有分组或重复取值的散点仍不加拟合线
            if unit and _measured_again(view_values, unit, x, [y]):
                # 同一个体在同一位置测了几次，按行拟合会给测得更多的个体加权。
                grp(points)
            elif (
                values
                and values.sections == "treatment_rows"
                and values.region
                and x == values.columns[0]
                and values.groups.get(x) == 2
            ):
                # 只给了两档浓度。用户点作定量轴时保留原点，不能由两档剂量推出线性关系。
                grp(points)
            elif method == "scatter":
                groups[before_lines:before_lines] = [[points], [fit]]
            elif method == "scatter_fit":
                groups.insert(before_lines, [fit, points])
            else:
                grp(fit, points)
                if x_independent and not identity:
                    # 没有趋势类时多给一张不带拟合线的散点。
                    grp(points)
    if cats and eff.design == "paired" and eff.unit_col is not None and "paired" in ok_families:
        # 用户确认了「同一批对象在两个条件下各测一次」：每个对象一条连线 + 原始点 + 每个条件的均值线，排最前（ADR 0178 修订 2026-12-13）
        grp(
            (
                "paired_lines",
                _recipe(
                    entry,
                    "paired_lines",
                    "paired",
                    [
                        ("paired_lines", "none", "main"),
                        ("points", "none", "overlay"),
                        ("hline_summary", "mean_sd", "overlay"),
                    ],
                    [y],
                    x=cats[0],
                    unit=eff.unit_col,
                    paired=True,
                ),
            )
        )
    if cats and "comparison" in ok_families:
        xc = cats[0]
        g2 = cats[1] if len(cats) == 2 else None
        grp(
            (
                "points_mean",
                _recipe(
                    entry,
                    "points_mean",
                    "comparison",
                    [("jitter", "none", "main"), ("hline_summary", "mean_sd", "overlay")],
                    [y],
                    x=xc,
                    group=g2,
                    unit=unit,
                ),
            )
        )
        grp(
            *(
                (
                    code,
                    _recipe(
                        entry,
                        code,
                        "comparison",
                        [(mark, "none", "main"), ("jitter", "none", "overlay")],
                        [y],
                        x=xc,
                        group=g2,
                        unit=unit,
                    ),
                )
                for code, mark in (("box_points", "box"), ("violin_points", "violin"))
            )
        )
    if cats and "distribution" in ok_families:
        grp(
            (
                "ecdf_groups",
                _recipe(
                    entry,
                    "ecdf_groups",
                    "distribution",
                    [("ecdf", "none", "main")],
                    [y],
                    group=cats[0],
                ),
            )
        )
    if cats and "comparison" in ok_families:
        grp(
            (
                "bar_error",
                _recipe(
                    entry,
                    "bar_error",
                    "comparison",
                    [("bar", "mean_sd", "main"), ("errorbar", "mean_sd", "overlay")],
                    [y],
                    x=cats[0],
                    unit=unit,
                ),
            )
        )
    if not cats and roles.x_ord is None and "distribution" in ok_families:
        for code, layers in (
            ("hist", [("hist", "none", "main")]),
            ("ecdf", [("ecdf", "none", "main")]),
            ("box_points_single", [("box", "none", "main"), ("jitter", "none", "overlay")]),
            ("density", [("density", "none", "main")]),
        ):
            grp((code, _recipe(entry, code, "distribution", layers, [y])))
    if not groups:
        return Candidates(
            entry.path,
            entry.sheet,
            (),
            reasons=("no_renderable_family",),
            confirmed=eff,
            roles=role_info,
        )
    picked: list[tuple[str, FigureRecipe]] = []
    y_filtered = False
    for gi, alts in enumerate(groups):
        if summ is not None:
            # 已汇总的表：均值 ± 误差、箱线、分布、均值线都是对「汇总值」再算一次——一个也不给（连同「按顺序试」里还没轮到的），记下为什么（G-053）
            kept: list[tuple[str, FigureRecipe]] = []
            for code, rec in alts:
                bad = None if rec.err is not None else summarising_mark(rec)
                if bad:
                    dropped.append(Dropped(gi, (Problem("summarised_not_raw", "layers", bad),)))
                else:
                    kept.append((code, rec))
            alts = kept
        for code, rec in alts:
            used_cols = (
                *rec.y,
                *([rec.x] if rec.x and rec.family in ("trend", "relationship") else []),
            )
            rules = tuple(cells[c] for c in used_cols if c in cells and c in mixed)
            if rules:
                rec = replace(rec, cells=rules)
            if roles.stack:  # 把列当分组：每个备选都带这条事实（y / 类别列已是长表里的两列）
                rec = replace(rec, stack=roles.stack)
            if keep and (
                rec.group == roles.subset or (rec.family == "comparison" and rec.x == roles.subset)
            ):
                # 点名的多水平分组列：用到它的配方都只画被选的几个水平（做颜色分组，或做比较的类别横轴）
                rec = replace(rec, keep_column=roles.subset, keep_levels=keep)
            if (
                roles.numcat
            ):  # 点名的整数编码列：配方里这一列带上「按类别用」的事实（只对它真在类别角色里的配方）
                cat_x = (
                    "cat" in FAMILIES[rec.family].x_types
                    and "ord" not in FAMILIES[rec.family].x_types
                )
                used_cat = {rec.group, rec.facet, *([rec.x] if cat_x else [])}
                rec = replace(rec, numcat=tuple(c for c in roles.numcat if c in used_cat))
            problems = validate_recipe(profile, rec, confirmed=eff, values=values)
            if len(rec.y) > 1 and any(p.code == "dual_axis_unsupported" for p in problems):
                # 量纲不同的几列不画同一张图（不做双 y 轴）：退到第一列，不静默丢掉也不报错
                rec = replace(
                    rec,
                    y=rec.y[:1],
                    cells=tuple(r for r in rec.cells if r.column in (rec.y[0], rec.x)),
                )
                problems = validate_recipe(profile, rec, confirmed=eff, values=values)
            if not problems and len(roles.ys) > 1 and tuple(rec.y) != tuple(roles.ys):
                # `roles.y` 报几列，每个备选就得画这几列：只用第一列的（关系图、分组比较、分布）去掉，记进 dropped
                problems = [Problem("roles_invalid", "y", "multi_y_not_drawn")]
                y_filtered = True
            if not problems:
                if x_independent and any(c == code for c, _ in picked):
                    break  # 退路与前一组落到同一个画法：不重复出（不记 dropped）
                picked.append((code, rec))
                break
            dropped.append(Dropped(gi, tuple(problems)))
    if y_filtered and not picked:
        # 没有一个备选能画全这几列（如量纲不同退到第一列）：回到单列的原有行为，不出零备选
        return default_candidates(
            profile,
            table=table,
            sheet=sheet,
            confirmed=confirmed,
            hint=hint,
            values=values,
            picks={**picks, "y": roles.ys[0]},
            cells=cells,
        )
    res = enforce_order(
        profile, [r for _, r in picked][:MAX_CANDIDATES], confirmed=eff, values=values
    )
    by_recipe = {id(r): c for c, r in picked}
    items = tuple(Candidate(by_recipe[id(r)], r) for r in res.kept)
    dropped += list(res.dropped)
    # 点名的横轴（`picks.x`，含模型建议）是编号列 / 整列同一个取值而没被采用：说明是哪一列、为什么（此前静默忽略，图悄悄换了横轴）
    dropped += [
        Dropped(0, (Problem("x_not_usable", "x", f"{why}:{col}"),)) for why, col in roles.x_rejected
    ]
    if not items:
        fallback_x = _large_fallback_x(s, values, roles, picks, tuple(dropped))
        if fallback_x is not None:
            # 大表退路：规则默认出的备选全被「大表不支持」拒掉（分组比较 / 分布没有流式画法）——用一个确定的横轴重算一次，让趋势 / 关系图（大表能画的两类）
            # 顶上。重算走的是同一条流水（同样的 `validate_recipe` + `enforce_order`，`picks.x` 与用户点名同一条路），所以 `roles` 如实反映实际用的横轴；
            # 重算仍没有备选（或要先问文字格）就当没这回事，返回原来的结果
            again = default_candidates(
                profile,
                table=table,
                sheet=sheet,
                confirmed=confirmed,
                hint=hint,
                values=values,
                picks={**picks, "x": fallback_x},
                cells=cells,
            )
            if isinstance(again, Candidates) and again.items:
                return again
        return Candidates(
            entry.path,
            entry.sheet,
            (),
            tuple(dropped),
            ("all_candidates_rejected",),
            eff,
            role_info,
        )
    if (
        roles.x_text_unplaced is not None
        and items
        and not any(
            roles.x_text_unplaced in (c.recipe.x, c.recipe.group, c.recipe.facet) for c in items
        )
    ):
        # 点名的文字横轴当不了类别轴、也没有任何备选用到它：不拿别的横轴顶替，如实说画不出；右栏的下拉仍给，横轴一栏显示用户点的那一列（`role_info["x"]`）
        return Candidates(
            entry.path, entry.sheet, (), tuple(dropped), ("x_not_categorical",), eff, role_info
        )
    return Candidates(entry.path, entry.sheet, items, tuple(dropped), (), eff, role_info)


GROUP_LEVEL_REJECTIONS = (
    "too_many_levels",
    "one_row_per_level",
    "large_table",
    "merged_tables",
    "no_values",
)
GROUP_BASIS_CODES = (
    "group_subset_peak",
    "group_subset_top",  # 横向排序点图缺省：「共 N 个，显示数值最高的 M 个。」
    "group_subset_chosen",
    "group_subset_unselected",
)


def group_levels_info(
    col: str,
    stats: list[dict],
    keep: tuple[str, ...],
    mode: str,
    total: int,
    *,
    rank: bool = False,
) -> dict:
    """响应里的 `group_levels`（子集成立时）：分组列、全部水平（名字 / 行数 / 峰值，按缺省顺序，至多 `MAX_MANY_LEVELS` 个）、此刻画哪几个、一句「依据」的稳定码与参数。
    水平名是用户的数据：只进本机响应，不进日志 / 遥测 / 任务历史。"""
    shown = len(keep)
    return {
        "column": col,
        "status": "subset",
        "mode": mode,
        "total": total,
        "shown": shown,
        "max_shown": adf.MAX_RANK_KEEP if rank else adf.MAX_KEEP_LEVELS,
        # 横向排序点图（每行一个名字的列，不是分组列）：右栏同一个多选控件，列头写「数值」、上限放到 30（见 `ai_data_recipe._rank_wide`）；分组子集没有这一项
        **({"rank": True, "default_shown": adf.RANK_DEFAULT_SHOWN} if rank else {}),
        "truncated": len(stats) > adf.MAX_MANY_LEVELS,
        "keep": list(keep),
        "levels": [dict(d) for d in stats[: adf.MAX_MANY_LEVELS]],
        "basis": {
            "code": {"chosen": "group_subset_chosen", "unselected": "group_subset_unselected"}.get(
                mode, "group_subset_top" if rank else "group_subset_peak"
            ),
            "params": {"total": total, "shown": shown},
        },
    }


def group_rejection(
    s: adf.DataSummary, values: adf.DataSummary | None, col, *, merged: bool = False
) -> dict | None:
    """被点名当分组的列**不能**按分组也不能按子集画时，响应里要如实说（不静默丢）：`{column, status: "rejected", reason, levels, levels_exact, max, basis}`。
    只管文字列且它本来不在 `groups` / `many` / `numcat` 里（也就是原来静默丢掉的那些）：`merged_tables` 合画不支持、`large_table` 大表没有水平清单、
    `too_many_levels` 超过 `MAX_MANY_LEVELS`、`one_row_per_level` 平均每个水平不足两行（标签 / 编号）。没有这样的问题 = None。"""
    if not isinstance(col, str) or col not in s.per_column:
        return None
    if col in s.groups or col in s.numcat or (col in s.many and not merged):
        return None
    c = s.per_column[col]
    if c.kind != "text" or c.nan:
        return None
    levels: int | None = None
    exact = True
    if s.large is not None:
        reason, exact = "large_table", False
        levels = adf.MAX_GROUP_LEVELS + 1
    elif values is None or not values.rows:
        return None
    else:
        at = values.columns.index(col)
        seen = {r[at].strip() for r in values.rows if adf.parse_cell(r[at])[0] == "text"}
        levels = len(seen)
        if levels < 2:
            return None
        reason = (
            "merged_tables"
            if merged
            else "too_many_levels"
            if levels > adf.MAX_MANY_LEVELS
            else "one_row_per_level"
        )
    return group_rejection_info(col, reason, levels, exact)


def group_rejection_info(col: str, reason: str, levels: int | None, exact: bool) -> dict:
    return {
        "column": col,
        "status": "rejected",
        "reason": reason,
        "levels": levels,
        "levels_exact": exact,
        "max": adf.MAX_MANY_LEVELS,
        "basis": {
            "code": f"group_levels_{reason}",
            "params": {"column": col, "levels": levels, "max": adf.MAX_MANY_LEVELS},
        },
    }


def _large_fallback_x(
    s: adf.DataSummary,
    values: adf.DataSummary | None,
    roles: _Roles,
    picks: dict,
    dropped: tuple[Dropped, ...],
) -> str | None:
    """大表退路用哪一列当横轴（None = 不走退路）。**只在同时满足时**：大表；用户 / 模型没有对横轴表过态（`picks` 里没有 `x`——哪怕是 `none` 也尊重）；规则
    默认没有有序横轴、不是「把列当分组」；这次出过备选，而且**每一条**被拒的原因都是「大表不支持」（`mark_not_allowed` 且 `detail` 以 `large` 开头）——
    只要有一条是别的原因（别的规则也拒了它），就不是「大表限制」造成的空手，不动。

    列的挑法（确定性、保守）：不是纵轴 / 分组 / 编号列 / 行号列 / 误差列 / 样本量列；纯日期列优先（有序横轴，折线才有意义），否则纯数值列（`kind == "numeric"`，
    夹着文字的不要）；都排除整列只有一个取值的列（`single_valued`，如 `year` 全是 2013），取最左的。"""
    big = values if values is not None and values.large is not None else s
    if big.large is None or "x" in picks or roles.x_ord is not None or roles.stack:
        return None
    if not dropped or any(
        p.code != "mark_not_allowed" or not p.detail.startswith("large")
        for d in dropped
        for p in d.problems
    ):
        return None
    skip = {
        *roles.ys,
        *roles.cats,
        *s.id_like,
        *s.row_index,
        *(c for c in s.columns if _counter_col(s, c)),  # 重复号列同样不是退路的横轴
        *error_columns(s),
        *sample_size_columns(s),
    }
    stats = big.large.stats
    pool = [c for c in s.columns if c not in skip]
    # 整列只有一个取值的列（`single_valued`，如 `year` 全是 2013）没有信息，日期列同理；没有任何有限数值的列也不要
    dates = [c for c in pool if s.per_column[c].kind == "date" and not single_valued(big, c)]
    nums = [
        c
        for c in pool
        if s.per_column[c].kind == "numeric"
        and c in stats
        and stats[c].lo is not None
        and not single_valued(big, c)
    ]
    return (dates + nums or [None])[0]


__all__ = [
    "ASK_FIRST",
    "CANDIDATE_CODES",
    "Candidate",
    "CellRule",
    "Candidates",
    "MixedCells",
    "NOTHING_REASONS",
    "NeedsChoice",
    "Option",
    "QUESTION_CODES",
    "check_cell_rules",
    "default_candidates",
    "pick_table",
    "COMMON_REJECTIONS",
    "ERROR_CODES",
    "FAMILIES",
    "MARKS",
    "MARK_RULES",
    "REJECTIONS",
    "Confirmed",
    "Eligibility",
    "FigureRecipe",
    "Layer",
    "OrderResult",
    "Problem",
    "RecipeError",
    "eligible",
    "enforce_order",
    "renderable",
    "validate_recipe",
]
