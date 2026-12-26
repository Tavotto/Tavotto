"""预览复杂度分析器：**在那 66 万个 `<path>` 生出来之前**就问出该怎么画。

## 这个模块回答一个问题

> 光看 Matplotlib 的 artist 图（不 savefig、不碰数据），这张图的编辑预览
> 要不要走 hybrid？如果要，**哪几个 artist** 该在预览里临时 rasterize？

Session 01 那道闸量的是 `stat().st_size`——它只能在 `savefig(svg)` **跑完
之后**回答。issue #181 的实测里那一步是 **11 789 ms**（热态的 98%），而用户
自己的 `pcolormesh` 只花了 74.6 ms。安全闸让那份产物不进内存与 DOM，**没有
让它不产生**。这里是把判定挪到那一步之前的那一半（ADR 0022 §5 的 Session 02）。

## 边界：这里只算账，一个字节都不改

**不 savefig、不改 artist、不建大数组、不读 SVG。** 分析器进 render 热路径，
它必须比它要省下的那件事便宜好几个数量级——否则每张普通图都替 #181 那张
买单。开销实测记在 `docs/perf-baseline.md` 的「复杂度分析器开销」一节。

尤其是**不设 `set_rasterized`**：产出的 `PreviewPlan.rasterized_artists` 只是
一份名单，真正在 `savefig` 前后设/还原它是 Session 03 的事。分析器改了 artist
就等于把「预览的表示法」写进了常驻 Figure，而常驻 Figure 是导出读的那一份
——ADR 0022 不变量 2 就是这么破的。

## 判据按 **artist family**，不按 pyplot API

```text
matplotlib API  →  artist 图  →  artist family  →  Tavotto policy
```

`pcolormesh` / `hist2d` / `sns.heatmap` 产出的都是 `QuadMesh`；`scatter` 与
`hexbin` 都是「一个 marker 定义 + 一堆实例」。判据问「有多少 primitive」，
不问「你是谁」（ADR 0022 §6）——所以用户自己继承出来的 `class MyMesh(QuadMesh)`
不用我们改一行代码就落进 mesh 族。family 的继承关系见
`docs/architecture/matplotlib-artist-capability-map.md` §1。

## 成本模型来自 SVG 后端自己的那两行，不是「数据点数 == SVG path 数」

`RendererBase._iter_collection` 里画的次数是 `N = max(len(paths), len(offsets))`
——**这是与 family 无关的那一条**，也是 DOM 节点数的来源。而 `<path>` 内联
还是 `<defs>` + `<use>`，由 `RendererSVG.draw_path_collection` 开头那个取舍式
决定（`_shares_geometry` 抄的就是它）。两者合起来解释了为什么

* `scatter(x, y, s=6)` 十二万个点 → **1** 个 marker path 进 defs + 12 万个
  `<use>`；而同一个 `PathCollection` 换成 `s=<数组>` 就掉出 `Collection.draw`
  的单形状快路，**12 万个 marker 各自内联**（500 点的对拍上顶点数 26 → 13 000）。
  同一个 API、同一个类，成本差三个数量级——这就是为什么定价要问 artist 的实况；
* `pcolormesh` 22 万个 cell → **22 万个各带几何的 `<path>`**（`uses_per_path`
  恒为 1，取舍式恒不成立）。

把它们都写成「数据点数 == SVG path 数」会同时高估前者的字节数、低估后者的
危险性。所以本模块出**两个**维度，判据也分两条：

| 维度 | 是什么 | 谁在保护 |
|---|---|---|
| `primitive_count` | 这个 artist 会摊成多少个 DOM 节点 | 浏览器 DOM（#181 的 663 533 个节点） |
| `vertex_count` | 会被序列化进 SVG 文本的坐标对数 | 字节数与解析耗时（contour 只有 41 个节点、23 万个顶点） |

`primitive_count` **不依赖**那个取舍式（内联的 `<path>` 与共享的 `<use>` 都
是一个节点），所以它是判据里更硬的那一半；`vertex_count` 是估算，取舍式将来
在 matplotlib 里改了它会失准，而失准的后果是估值偏差，不是漏保护。

## 认不出来的怎么办

ADR 0022 不变量 5 说「不认识时按贵的算」，Session 02 的 prompt 说「不要在
analyzer 里随意把 unknown 判成 raster」。两句话不矛盾，因为它们说的是两件事：

* **不假装它便宜**：认不出来的 artist 进 `PreviewPlan.unknown`，诊断看得见，
  绝不静默计成 0 就当图很小（那才是「按普通的算」）。
* **也不替它做 hybrid**：hybrid 的动作是「对这个 artist 设 rasterized」，
  而我们不知道一个不认识的 artist 被 rasterize 之后长什么样。名单里不敢放
  的东西，兜底的是 Session 01 那道按字节数的硬闸——**它不需要认识任何人**。

## 已知盲区（都是**有意**留的，且都有兜底）

兜底一律是 Session 01 那道按字节数的硬闸——**它不需要认识任何人**，所以每一条
盲区最坏的后果是「本该 hybrid 的图走了 raster」，不是崩。

| 盲区 | 后果 | 为什么先不做 |
|---|---|---|
| `ax.patches` / `ax.texts` 不计入 | 一个顶点数极多的 `Polygon` 不出现在账上 | 一个 patch 是一个 DOM 节点，撑不爆 DOM；而遍历它们要付 `get_path()` 的重算 |
| `Line2D` 计入但**不可 rasterize** | 一条百万点的曲线留在矢量层 | 那是策略：hybrid 承诺普通曲线保持矢量（#181 fixture 第四格） |
| `_single_shape_blit` 没算「marker 包围盒 < 整张图」那半句 | marker 大到跟整张图一样时**低估** | 算它要先有 `_prepare_points()` 的变换，热路径上不该付；这是退化情形 |
| gouraud `TriMesh` 按 path 数定价 | 低估——SVG 后端给每个三角形写渐变，比一条普通 path 贵 | `draw_gouraud_triangles` 的 SVG 成本还没实测，没有数据不写进模型 |
| `Collection._paths` 是私有名 | 改名后整族退成「量不出来」，不再推荐 hybrid | 失效方向是少一层保护，不是崩；见 `_materialised_paths` |
| contour 顶点估值偏低约 9% | 估值位数，不影响裁决 | 见 `_vertices_in_paths` 的实测表 |

成本模型在 **3.10.8（playground）与 3.11.1（桌面 runtime）上各对拍过一次，
九格数字逐个相同**——它抄的是 matplotlib 的绘制路径，会不会随版本漂这件事
必须量，不能只在一个版本上跑完就宣称它稳。

纯标准库之外只依赖 matplotlib；与 `worker.py` 同一条 sys.path 纪律，平铺 import。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from matplotlib.collections import Collection, LineCollection, PathCollection, PolyCollection
from matplotlib.contour import ContourSet
from matplotlib.image import AxesImage
from matplotlib.lines import Line2D

import previewbudget
from axestraversal import ordered_axes

__all__ = [
    "FAMILIES",
    "FAMILY_COLLECTION",
    "FAMILY_CONTOUR",
    "FAMILY_IMAGE",
    "FAMILY_LINE",
    "FAMILY_LINECOLL",
    "FAMILY_MESH",
    "FAMILY_POLY",
    "FAMILY_RASTERIZED",
    "FAMILY_SCATTER",
    "FAMILY_UNKNOWN",
    "FAMILY_UNMEASURED",
    "ArtistPreviewCost",
    "PreviewPlan",
    "analyze_preview_complexity",
    "escalate_plan",
    "plan_for_state",
]

# --------------------------------- family ---------------------------------
#: `QuadMesh`（pcolormesh / hist2d / heatmap）与 `PolyQuadMesh`（pcolor）：
#: 由 (M+1, N+1, 2) 的角点网格定义，**每个 cell 各带几何**。
FAMILY_MESH = "mesh"
#: `PathCollection`（scatter）：一个 marker 定义 + 一堆偏移实例。
FAMILY_SCATTER = "scatter"
#: `ContourSet` / `QuadContourSet`：3.10 起它自己就是一个 Collection，
#: 一层等值线一个 path——节点极少、顶点极多，两个维度在这里分得最开。
FAMILY_CONTOUR = "contour"
#: `PolyCollection` 及其子类（hexbin / fill_between / stackplot / violin /
#: quiver / barbs）。`FillBetweenPolyCollection` 与 `Quiver` 都在这一族里
#: ——按类名分派会把它们各算一次，按 family 就是同一条账。
FAMILY_POLY = "poly"
#: `LineCollection` 及 `EventCollection`（stem / errorbar / streamplot / eventplot）。
FAMILY_LINECOLL = "linecoll"
#: 其它 `Collection` 子类：族认得出、专用捷径没有，走通用 path/offset 模型。
FAMILY_COLLECTION = "collection"
#: `Line2D`：一条曲线在 SVG 里是**一个** `<path>`，不进 rasterize 名单
#: （hybrid 的契约是普通曲线保持矢量）。
FAMILY_LINE = "line"
#: `AxesImage`（imshow）：本来就是一张嵌入位图，一个 `<image>` 节点。
FAMILY_IMAGE = "image"
#: 认得出是 Collection、却便宜地量不出来（path 还没建、也没有角点网格）。
#: `TriMesh` 是现成的例子：`get_paths()` 会当场建出 8 万个 Path（实测 75 ms），
#: 而它的 draw 走 `draw_gouraud_triangles`，**根本不经过 paths**——替它建一次
#: 就是给 render 热路径凭空加一笔它本来不必付的钱。
FAMILY_UNMEASURED = "collection_unmeasured"
#: 完全不认识：第三方库的、matplotlib 新版本的、用户自己继承出来的。
FAMILY_UNKNOWN = "unknown"
#: 这一版**已经是位图**（`rasterized=True`）：在 SVG 里是一个 `<image>`。
#: 色条色带天生如此；Session 03 给 mesh 层设上之后它们也会落到这一族。
FAMILY_RASTERIZED = "rasterized"

FAMILIES = (
    FAMILY_MESH,
    FAMILY_SCATTER,
    FAMILY_CONTOUR,
    FAMILY_POLY,
    FAMILY_LINECOLL,
    FAMILY_COLLECTION,
    FAMILY_LINE,
    FAMILY_IMAGE,
    FAMILY_UNMEASURED,
    FAMILY_UNKNOWN,
    FAMILY_RASTERIZED,
)

#: hybrid 允许把哪些 family 临时 rasterize。**这是策略，不是能力**：
#: `set_rasterized` 在任何 Artist 上都设得进去，但 hybrid 的契约是
#: 「大型 mesh / collection 数据层临时 rasterize，文字、坐标轴、图例、标注、
#: 普通曲线保持 vector」（ADR 0022 §2 / #181 fixture 的第四格）。所以
#: `line` 不在这里；`image` 不在这里是另一个理由——它本来就是位图，
#: rasterize 它一分钱都省不下来。
RASTERIZABLE_FAMILIES = frozenset(
    {FAMILY_MESH, FAMILY_SCATTER, FAMILY_CONTOUR, FAMILY_POLY, FAMILY_LINECOLL, FAMILY_COLLECTION}
)

#: 一个 primitive 在 SVG 里摊出几个**元素**（≈ DOM 节点）。默认 1；只有
#: `Line2D` 不是——matplotlib 给每条曲线额外包一个 `<g>`，实测 2.01 个元素/条
#: （4 万条：40 031 个 `<path>` + 40 234 个 `<g>`；2 500 条时 2.17，大 n 收敛到
#: 2.0）。取整数 2 是**偏高**的那一侧，与不变量 5 的方向一致。
#:
#: **为什么必须有这张表**：`primitive_count` 的校准锚点是字节（190 B 一个），
#: 而浏览器的代价按节点走。两者在 mesh 上重合（一个 cell 一个 `<path>`，
#: 没有额外的 `<g>`），在 line 上差一倍——4 万条 `plot()` 的 primitive 数
#: （40 000）在图级预算之内、字节数（9.33 MB）在硬闸之下，**三条闸一条都不
#: 响**，DOM 里却是 201 977 个节点。系数由
#: `test_node_model_matches_what_the_svg_backend_actually_emits` 与后端对拍。
NODES_PER_PRIMITIVE = {FAMILY_LINE: 2}

#: 逐条数顶点最多数这么多个 path，再往上按均值等比放大。
#:
#: 为什么可以这样：`primitive_count` 才是判据里更硬的那一半，而顶点数在超过
#: 这个量级之后**只影响估值的位数、不影响裁决**（4096 个 path 的图早就在
#: 别的判据上出局了）。为什么必须这样：60 000 条线段逐条 `len(p.vertices)`
#: 实测 1.9 ms，22 万个就是 7 ms——那是热路径上白付的钱。
#:
#: 抽样**跨全序列等距取**，不取前 N 个：前缀抽样在**异构** collection 上会
#: 系统性偏低——重几何排在后面的那一半（`PolyCollection` 里先小后大是常见
#: 形态：等值面、分箱统计、地理边界）整个看不见，于是一个真有几十万顶点的层
#: 被估成便宜的、停在 vector，而那正是这个分析器存在的理由。实测 4206 条 path
#: 的异构 collection：真值 33 006，前缀抽样报 21 030（63.7%），等距抽样报
#: 31 278（94.8%）。等距同样是**确定性**的（同一张图两次分析出同一个数），
#: 代价是零：取样条数一个不多。
#:
#: 它仍然只是**估值**，不是上界——极端对抗形状（顶点全挤在没被取到的那些
#: path 上）照样骗得过它。那一层由软闸兜底：产物真的超过 8 MiB 时字节这把
#: 尺子会看见（ADR 0022 Session 03 的升档）。
_VERTEX_SAMPLE_PATHS = 4096

#: 非共享集合把几何逐个内联为 `<path d="..." clip-path="..." style="..."/>` 时的
#: 字节估算系数：每个 `<path>` 标签/样式/clip-path 外壳约 80 字节，每个坐标对约
#: 22 字节。
#:
#: 对拍实测（3.10.9 与 3.11.2 逐位一致）：
#:
#: * `pcolormesh`（5 顶点/cell）：`80 + 22 × 5 = 190` 字节，与 #181 实测的
#:   126 132 735 / 662 773 = 190.3 字节重合；
#: * `scatter(s=<数组>, marker='o')`（26 顶点）：`80 + 22 × 26 = 652` 字节
#:   （实测 652–661 字节，比值 0.99–1.00）；
#: * `scatter(s=<数组>, marker='s')`（5 顶点）：`190` 字节（实测 185–189 字节）；
#: * `scatter(s=<数组>, marker='*')`（11 顶点）：`322` 字节（实测 331–335 字节）；
#: * `contourf`（几十条长 `<path>`）：约 23.3 字节/顶点（比值 0.94–0.95）。
#:
#: 共享几何的散点（`shares=True`，`<defs>` + `<use>`）与 `Line2D`（受 `path.simplify`
#: 压缩且按契约不可 rasterize）**不计入** `inline_bytes`，避免误收共享散点或普通曲线。
_INLINE_PATH_TAG_BYTES = 80
_INLINE_PATH_VERTEX_BYTES = 22


@dataclass
class ArtistPreviewCost:
    """一个 artist 在**矢量预览**里要付的账。

    `artist` 是 worker 进程内的对象引用，**不发给前端**——协议里出去的只有
    `PreviewMetadata` 那几个数（ADR 0022 §2）。
    """

    artist: object
    family: str
    #: 会摊成多少个 DOM 节点（内联 `<path>` 与共享的 `<use>` 都算一个）。
    primitive_count: int
    #: 会被序列化进 SVG 文本的坐标对数。
    vertex_count: int
    #: 顶点数是逐条数出来的（True）还是按等距取的 `_VERTEX_SAMPLE_PATHS` 条放大的。
    vertex_count_exact: bool = True
    #: hybrid **允许**对它 rasterize 吗（见 `RASTERIZABLE_FAMILIES`：这是策略）。
    rasterizable: bool = False
    #: 这一版预览里该不该真的 rasterize 它。`analyze_preview_complexity` 填。
    should_rasterize: bool = False
    #: 会摊成多少个 **SVG 元素**（≈ DOM 节点）。负数 = 没显式给，按
    #: `NODES_PER_PRIMITIVE` 的族系数算。**这不是 `primitive_count` 的同义词**，
    #: 见那张表的说明。
    node_count: int = -1
    #: 非共享集合逐个内联为 `<path>` 时的估算 SVG 字节数；共享几何、普通曲线、
    #: 位图与未知 artist 一律为 0。
    inline_bytes: int = 0

    def __post_init__(self):
        if self.node_count < 0:
            self.node_count = self.primitive_count * NODES_PER_PRIMITIVE.get(self.family, 1)


@dataclass
class PreviewPlan:
    """一次分析的结论。**`reason` 直接是协议里那个枚举**，没有第二套词表。"""

    mode: str
    reason: str
    #: 纯矢量画法下整张图的开销（= 所有认得出的 artist 之和）。
    estimated_primitives: int
    estimated_vertices: int
    #: 纯矢量画法下整张图摊出的 SVG 元素数（≈ DOM 节点）。
    estimated_nodes: int
    #: 按这份 plan 画完之后**还留在矢量层**的开销。hybrid 下它才是浏览器要吃的量。
    vector_primitives: int
    vector_vertices: int
    #: 收完之后**还要交给 DOM** 的元素数——`TOTAL_VECTOR_NODE_BUDGET` 判的就是它。
    vector_nodes: int
    #: 要在预览里临时 rasterize 的 artist（worker 内部引用，不发前端）。
    rasterized_artists: list = field(default_factory=list)
    #: 全部逐条账目，含没被选中的。诊断（Session 05）与用例读它。
    costs: list = field(default_factory=list)
    #: 一句人话，进 warnings / 诊断包，不进协议枚举。
    detail: str = ""
    #: 纯矢量画法下整张图非共享集合的内联 SVG 估算字节数。
    estimated_inline_bytes: int = 0
    #: 收完之后**还留在矢量层**的非共享集合内联 SVG 估算字节数——
    #: `TOTAL_VECTOR_INLINE_BYTES_BUDGET` 判的就是它。
    vector_inline_bytes: int = 0

    @property
    def rasterized_artist_count(self) -> int:
        return len(self.rasterized_artists)

    def costs_by_family(self, family: str) -> list:
        return [c for c in self.costs if c.family == family]

    @property
    def unknown(self) -> list:
        """认不出来、或认得出却便宜地量不出来的那些。**不静默当成 0**。"""
        return [c for c in self.costs if c.family in (FAMILY_UNKNOWN, FAMILY_UNMEASURED)]


# ------------------------------ 便宜的读数 ---------------------------------
def _len0(x) -> int:
    """长度，量不出来就当 0。`get_offsets()` 之流回的可能是 masked array。"""
    try:
        return len(x)
    except Exception:  # noqa: BLE001
        return 0


def _already_rasterized(artist) -> bool:
    """这个 artist 这一版**本来就是位图**了吗。

    `rasterized=True` 的 artist 在 SVG 里是**一个 `<image>`**，不是 N 个
    `<path>`（实测：24×24 的 `pcolormesh` 从 576 个 `<path>` / 2880 个顶点
    变成 1 个 `<image>` / 0 个顶点）。按它的 family 定价就是给 DOM 记一笔
    根本不存在的账。

    这不是边角情形：**色条的色带（`cb.solids`）就是 matplotlib 自己设成
    `rasterized=True` 的 `QuadMesh`**——不认这一条，每张带色条的图都会凭空
    多背 256 个 primitive（#181 的 fixture 上模型算 662 959、后端实际
    662 773 + 1 个 `<image>`，差的就是它）。

    Session 03 给 mesh 层设上 `rasterized` 之后，再分析一次同一张图会走到
    这里——**那正是 hybrid 落地之后该看到的账**，不用另写一套。
    """
    try:
        return bool(artist.get_rasterized())
    except Exception:  # noqa: BLE001
        return False


def _mesh_cells(coll) -> int | None:
    """网格的 cell 数——**只读 `.shape`，一个元素都不碰**。

    `get_coordinates()` 是 `_MeshData` 给 `QuadMesh` / `PolyQuadMesh` 的公开
    getter（回的就是内部那份数组，不复制），形状 `(M+1, N+1, 2)` → M×N 个 cell。
    走这条而不是 `get_paths()` 是**硬要求**：`QuadMesh.get_paths()` 会当场把
    网格摊成 M×N 个 `Path` 对象（实测 40 000 个 cell 要 37.8 ms），而 QuadMesh
    的 draw 走 `draw_quad_mesh`、**从来不调它**——分析器替它建一次，就是在
    热路径上凭空加一笔 render 本来不付的钱。
    """
    get_coordinates = getattr(coll, "get_coordinates", None)
    if get_coordinates is None:
        return None
    try:
        shape = get_coordinates().shape
    except Exception:  # noqa: BLE001
        return None
    if len(shape) != 3 or shape[2] != 2:
        return None
    rows, cols = int(shape[0]) - 1, int(shape[1]) - 1
    if rows < 1 or cols < 1:
        return None
    return rows * cols


def _materialised_paths(coll):
    """已经建好的 path 列表；**还没建出来就回 None，绝不替它建**。

    这是本模块唯一一处 matplotlib 私有契约（`Collection._paths`），记在
    capability map §6 的表里。用**状态**而不是类名判，是因为「按需从网格现算
    paths」这件事在 `QuadMesh` 与 `TriMesh` 上都成立，将来还会有别的——而
    `_paths is None` 对它们全都成立，对 `PathCollection` / `PolyCollection` /
    `LineCollection` / `ContourSet` 则全都不成立（构造时就填好了，实测）。

    哪天 matplotlib 把这个属性改名，`getattr` 回 None → 我们走「量不出来」
    那一支 → 分析器不再推荐 hybrid，兜底回到 Session 01 那道按字节的硬闸。
    **失效的方向是少一层保护，不是多算一笔热路径开销、也不是崩**，这是刻意
    选的方向。`test_preview_complexity.py::test_quadmesh_paths_are_never_built`
    看着它。
    """
    if getattr(coll, "_paths", None) is None:
        return None
    try:
        return coll.get_paths()
    except Exception:  # noqa: BLE001
        return None


def _collection_may_simplify(coll) -> bool:
    """`RendererSVG.draw_path` 里的简化前置：`rgbFace is None and gc.get_hatch_path() is None`。

    无填充且无 hatch 的集合（默认 `LineCollection`、含 `array` 边色的 `LineCollection`、
    `facecolor='none'` 的 `PolyCollection`）在 SVG 后端会对 `path.should_simplify` 为真的长
    路径做简化（实测 6 × 60 000 点折线实际仅 0.04–0.81 MiB，按原始顶点算却高达 7.55 MiB）。
    有填充（含透明 `facecolor=(1,0,0,0)` 或 `PolyCollection(array=...)`）或带 hatch 时后端
    跳过简化（实测 1.45–1.52 MiB/条），此时返回 `False` 照常按原始顶点计内联字节。
    """
    try:
        return _len0(coll.get_facecolor()) == 0 and coll.get_hatch() is None
    except Exception:  # noqa: BLE001
        return False


def _inspect_paths(paths, *, skip_simplifiable: bool) -> tuple[int, bool, bool, int, int]:
    """单遍抽样扫描 `paths`，返回 `(total_verts, exact, uniform_verts, unsimp_paths, unsimp_verts)`。

    * `uniform_verts`：仅当逐条数完（`exact=True`）且全部 path 顶点数完全一致时为 `True`
      （单 path 散点与等长线段/多边形均成立；抽样或任一条顶点数不同时为 `False`）。
      带 mask/NaN 偏移的异构集合（如 1 条 500 000 顶点多边形存活 + 99 条 5 顶点被 mask）
      不能按 `n_drawn / n_paths` 均价缩减，必须保守保留全量（PR #3580）。
    * `unsimp_paths` / `unsimp_verts`：当 `skip_simplifiable=True` 时剔除
      `path.should_simplify` 为真的可简化长路径；短线段（如 2 顶点）`should_simplify`
      本身为 `False`，仍按全价计内联字节。
    """
    n = len(paths)
    if n == 0:
        return 0, True, True, 0, 0
    exact = n <= _VERTEX_SAMPLE_PATHS
    if exact:
        sample = paths
    else:
        # **等距跨全序列**，不是前缀（见 `_VERTEX_SAMPLE_PATHS`）。用浮点步长
        # 取整而不是 `paths[::step]`：整数步长在 n 不是整倍数时取样条数会飘，
        # 而条数一飘，下面那个 `total / len(sample) * n` 的放大系数就跟着飘。
        step = n / _VERTEX_SAMPLE_PATHS
        sample = [paths[min(n - 1, int(i * step))] for i in range(_VERTEX_SAMPLE_PATHS)]
    total = 0
    first_v: int | None = None
    uniform = exact
    unsimp_paths = 0
    unsimp_verts = 0
    for p in sample:
        try:
            v = len(p.vertices)
        except Exception:  # noqa: BLE001
            uniform = False
            continue
        total += v
        if first_v is None:
            first_v = v
        elif v != first_v:
            uniform = False
        if skip_simplifiable and bool(getattr(p, "should_simplify", False)):
            continue
        unsimp_paths += 1
        unsimp_verts += v
    if exact:
        return total, True, uniform, unsimp_paths, unsimp_verts
    scale = n / len(sample)
    return (
        round(total * scale),
        False,
        False,
        round(unsimp_paths * scale),
        round(unsimp_verts * scale),
    )


def _vertices_in_paths(paths) -> tuple[int, bool]:
    """(这些 path 的顶点总数, 是不是逐条数出来的)。见 `_VERTEX_SAMPLE_PATHS`。

    取 `len(p.vertices)`。对拍实测（把后端写出来的 `M`/`L`/`C`/`Q`/`z` 按各自
    吃掉的顶点数折算回去）：

    | 族 | 模型 | 后端实际 | 比 |
    |---|---|---|---|
    | mesh（24×24 pcolormesh） | 2880 | 2880 | 1.000 |
    | scatter（500 点） | 26 | 26 | 1.000 |
    | poly（300 个四边形） | 1500 | 1500 | 1.000 |
    | linecoll（400 段） | 800 | 800 | 1.000 |
    | contour（40×40 / 8 层） | 4845 | 5289 | **0.916** |

    **所以它不是「上界」，是「±10% 以内的估值」**——最后一行是唯一偏离的：
    被裁剪的等值线上，后端给每个 `CLOSEPOLY` 额外写一条回到起点的 `L`
    （实测多出来的 444 与 `CLOSEPOLY` 计数**逐个相等**）。这点偏差在一个
    10 万顶点的预算面前不影响任何裁决（普通图是几千），但**它偏低**，所以
    不能把它说成保守估计。`test_preview_complexity.py::
    test_vertex_model_tracks_what_the_backend_writes` 钉着那条实测带宽。

    **空 path 不过滤。** 直觉上「没有等值线的那一层画不出东西」，实测不是：
    8 层的 `contour` 有 10 个 path、其中 2 个空，而 SVG 里 **10 个 `<path>` 都
    在**——空的那两个照样是 DOM 节点。第一版按「非空」算，对拍当场把它抓成
    模型比后端**少** 2 个，那是错的那个方向。
    """
    total, exact, _, _, _ = _inspect_paths(paths, skip_simplifiable=False)
    return total, exact


def _single_shape_blit(coll, paths) -> bool:
    """`Collection.draw` 的**单形状快路**：一条几何写一遍、blit 很多次。

    抄的是 `Collection.draw` 里 `do_single_path_optimization` 那串条件（公开
    getter 逐条对应，一个私有名都没用）。命中时它走 `renderer.draw_markers`，
    SVG 后端把 marker 收进 `<defs>`、每个 offset 出一个 `<use>`——**与
    `draw_path_collection` 的成本取舍式无关，根本不走那条路**。

    这条比取舍式重要得多：**`scatter(x, y, s=<数组>)` 一落到逐点大小上就掉出
    这条快路**（`get_transforms()` 变成每点一个），于是 500 个 marker 各自内联
    ——实测顶点数 26 → **13 000，五百倍**。只按取舍式建模会把这两种散点算成
    同一个成本（第一版就是这么错的，对拍加了那三格散点才抓出来）。

    唯一没抄的是最后那半句「marker 的包围盒要小于整张图」：算它要先有
    `_prepare_points()` 的变换，而那是热路径上不该付的钱。marker 大到跟整张图
    一样是退化情形，真出现时我们会**低估**——记在模块头的已知盲区表里。
    """
    if len(paths) != 1:
        return False
    try:
        return (
            len(coll.get_transforms()) <= 1
            and len(coll.get_facecolor()) == 1
            and len(coll.get_edgecolor()) == 1
            and len(coll.get_linewidth()) == 1
            and all(ls[1] is None for ls in coll.get_linestyle())
            and len(coll.get_antialiased()) == 1
            and len(coll.get_urls()) == 1
            and coll.get_hatch() is None
        )
    except Exception:  # noqa: BLE001
        return False


def _shares_geometry(coll, paths, n_path_ids: int, n_instances: int, verts_first: int) -> bool:
    """SVG 后端会不会把几何只写一遍、每个实例只出一个 `<use>`。

    两条路，**顺序与 matplotlib 自己的一致**：

    1. `Collection.draw` 的单形状快路（`_single_shape_blit`）→ `draw_markers`
       → 恒共享；
    2. 否则 `RendererSVG.draw_path_collection` 开头那个成本取舍式（3.10.8 /
       3.11.1 逐字相同）：

           uses_per_path = ceil(N / Npath_ids)
           len_path + 9 * uses_per_path + 3 < (len_path + 5) * uses_per_path

       以及 `_iter_collection_uses_per_path` 的前置——**面色与边色都空时它回 0**，
       取舍式当场不成立。

    实测三种散点各落在不同的分支上，对拍用例里那三格就是它们：
    `s=标量` 走 1；`c=数组`（面色 500 个）掉出 1、在 2 里仍然共享；
    `s=数组` 掉出 1、在 2 里 `uses` 被压成 1，于是**逐个内联**。

    这条只决定 `vertex_count`。`primitive_count` 两边一样（内联的 `<path>` 与
    共享的 `<use>` 都是一个 DOM 节点），所以万一将来 matplotlib 改了这套取舍，
    失准的是估值、不是保护。
    """
    if _single_shape_blit(coll, paths):
        return True
    if n_path_ids <= 0 or n_instances <= 0:
        return False
    try:
        if not (_len0(coll.get_facecolor()) or _len0(coll.get_edgecolor())):
            return False
    except Exception:  # noqa: BLE001
        return False
    uses = -(-n_instances // n_path_ids)  # ceil
    return verts_first + 9 * uses + 3 < (verts_first + 5) * uses


# ------------------------------ 逐族定价 -----------------------------------
#: 一个 mesh cell 在 SVG 里写出来的坐标对数。**5 不是 4**：
#: `QuadMesh._convert_mesh_to_paths()` 给每个 cell 一条 5 个顶点的路径
#: （四个角 + 回到起点，`codes` 是 None 所以没有 `z` 可省），后端逐个写成
#: `M L L L L`。对拍实测：24×24 的网格 = 576 个 `<path>` / **2880** 个 `M`/`L`
#: 命令 = 576 × 5。按 4 算会让每张网格图的顶点估值系统性低 20%——而低估是
#: 错的那个方向。
_MESH_VERTICES_PER_CELL = 5


def _inline_path_bytes(primitive_count: int, vertex_count: int) -> int:
    """非共享集合逐个内联 `<path>` 时的估算 SVG 字节数。"""
    if primitive_count <= 0:
        return 0
    return primitive_count * _INLINE_PATH_TAG_BYTES + vertex_count * _INLINE_PATH_VERTEX_BYTES


def _drawn_instances(offsets, n_raw_instances: int, *, single_shape_blit: bool) -> int:
    """按 Matplotlib 后端实际绘制口径，扣掉 masked / 非有限 offset 后的实例数。

    `Axes.scatter` 会通过 `cbook._combine_masks` 把 `x`/`y`/`s`/`c`/颜色/线宽的
    mask 与非有限值一并合进 `offsets`；`Collection._prepare_points()` 再把
    `MaskedArray` 的 masked 项填成 `NaN`。随后：

    * `RendererBase._iter_collection` 跳过 `not (np.isfinite(xo) and np.isfinite(yo))`；
    * `RendererSVG.draw_markers` 的 `Path.iter_segments` 同样跳过非有限点，且在
      `len(offsets) == 0` 时直接返回。

    如果不扣掉这些被后端跳过的点，90% 被 mask 或 `NaN` 掉的 6 × 3 000 变大小散点
    （实际 SVG 仅 ~1.2 MB）会被当成 18 000 个内联 `<path>`（~12 MB）而误判成
    hybrid。这里只读 `np.ma.getdata` 与 `np.ma.getmask`（不调 `filled()`、不复制
    数据、不触发非仿射变换）；遇到非数值 dtype 或非常规形状时保守退回
    `n_raw_instances`（绝不崩、绝不低估）。
    """
    if n_raw_instances <= 0:
        return 0
    n_offsets = _len0(offsets)
    if n_offsets == 0:
        # `draw_markers` 开头 `if not len(path.vertices): return`（如 `ax.scatter([], [])`）。
        # 非快路下 `_iter_collection` 用 `repeat((0, 0))` 照常循环 `n_raw_instances` 次。
        return 0 if single_shape_blit else n_raw_instances
    try:
        import numpy as np

        arr = np.ma.getdata(offsets)
        if not isinstance(arr, np.ndarray):
            arr = np.asarray(arr)
        if arr.ndim != 2 or arr.shape[0] != n_offsets or arr.shape[1] < 2:
            return n_raw_instances
        if arr.dtype.kind in ("f", "c"):
            finite = np.isfinite(arr[:, 0]) & np.isfinite(arr[:, 1])
        elif arr.dtype.kind in ("i", "u", "b"):
            finite = None
        else:
            return n_raw_instances

        mask = np.ma.getmask(offsets)
        if mask is np.ma.nomask or mask is False:
            valid = finite
        elif mask is True:
            return 0
        else:
            m = np.asarray(mask, dtype=bool)
            if m.ndim == 0:
                if bool(m):
                    return 0
                valid = finite
            elif m.ndim == 2 and m.shape[0] == n_offsets and m.shape[1] >= 2:
                unmasked = ~(m[:, 0] | m[:, 1])
                valid = unmasked if finite is None else (unmasked & finite)
            elif m.ndim == 1 and m.shape[0] == n_offsets:
                unmasked = ~m
                valid = unmasked if finite is None else (unmasked & finite)
            else:
                return n_raw_instances

        if valid is None:
            return n_raw_instances
        valid_count = int(np.count_nonzero(valid))
        if valid_count == n_offsets:
            return n_raw_instances
        if valid_count == 0:
            return 0
        if n_raw_instances == n_offsets:
            return valid_count
        # `_iter_collection` 用 `itertools.cycle(offsets)` 遍历 `n_raw_instances` 次
        full, rem = divmod(n_raw_instances, n_offsets)
        extra = int(np.count_nonzero(valid[:rem])) if rem else 0
        return full * valid_count + extra
    except Exception:  # noqa: BLE001
        return n_raw_instances


def _cost_mesh(coll, cells: int) -> ArtistPreviewCost:
    """网格：**一个 cell 一个内联 `<path>`**。

    为什么恒内联：`draw_quad_mesh` 把网格摊成 M×N 个**互不相同**的 path、
    offsets 是空的，于是 `uses_per_path = 1`，取舍式变成
    `len_path + 12 < len_path + 5` ——永远不成立。#181 的 662 773 个 `<path>`
    就是这么来的（3 × 470² + 73）。
    """
    vertices = cells * _MESH_VERTICES_PER_CELL
    return ArtistPreviewCost(
        artist=coll,
        family=FAMILY_MESH,
        primitive_count=cells,
        vertex_count=vertices,
        rasterizable=True,
        inline_bytes=_inline_path_bytes(cells, vertices),
    )


def _is_colormapped(coll) -> bool:
    """每个实例的样式各不相同吗——**决定它在 DOM 里是一个节点还是两个**。

    `c=<数组>` 的散点后端要给每个实例单独写一次 style，于是每个 `<use>` 外面
    再包一个 `<g>`：对拍实测 500 个点 = 500 个 `<use>` + 501 个 `<g>`，节点数
    是实例数的**两倍**，而 `s=<数组>` / 纯色散点只有 1–2 个容器 `<g>`。

    判据用 `get_array()` 而不是 `get_facecolors()`：后者在 draw 之前回的是
    长度 1 的数组（颜色还没从 cmap 解析出来），拿它判会把 mapped 判成 uniform。
    """
    try:
        arr = coll.get_array()
    except Exception:  # noqa: BLE001
        return False
    return arr is not None and _len0(arr) > 1


def _cost_collection(coll, family: str, paths) -> ArtistPreviewCost:
    """通用 Collection：`N = max(len(paths), len(offsets))` —— 与 family 无关的那条。

    `_iter_collection` 就是按这个 N 循环的，但会跳过 masked / 非有限的 offset；
    顶点数分两支：共享几何时 defs 里每个 path 只出现一次，内联时每个真会画出的
    实例各摊一遍，并同步累计内联 SVG 字节估算。
    """
    n_paths = len(paths)
    try:
        offsets = coll.get_offsets()
    except Exception:  # noqa: BLE001
        offsets = ()
    n_offsets = _len0(offsets)
    try:
        n_transforms = _len0(coll.get_transforms())
    except Exception:  # noqa: BLE001
        n_transforms = 0
    may_simplify = _collection_may_simplify(coll)
    verts_in_paths, exact, uniform_verts, unsimp_paths, unsimp_verts = _inspect_paths(
        paths, skip_simplifiable=may_simplify
    )
    # `RendererBase._iter_collection` 循环的次数：
    #     Npath_ids = max(len(paths), len(all_transforms))
    #     N         = max(Npath_ids, len(offsets))
    # **`all_transforms` 这一项不能省**：`scatter(x, y, s=<数组>)` 只有一条
    # marker path，却有每点一个的变换——漏掉它，一个逐点大小的散点会被算成
    # 「一个 primitive」。
    # `RendererSVG.draw_path_collection` 的取舍式（`_iter_collection_uses_per_path`）
    # 按原始 `len(offsets)` 算 `uses_per_path`，因此 `_shares_geometry` 吃 `n_raw_instances`；
    # 真正摊进 SVG 的实例数再扣掉 masked / 非有限 offset。
    n_path_ids = max(n_paths, n_transforms)
    n_raw_instances = max(n_path_ids, n_offsets)
    verts_first = 0
    if n_paths:
        try:
            verts_first = len(paths[0].vertices)
        except Exception:  # noqa: BLE001
            verts_first = 0
    single_blit = _single_shape_blit(coll, paths)
    shares = single_blit or _shares_geometry(coll, paths, n_path_ids, n_raw_instances, verts_first)
    if n_paths == 0:
        n_drawn = 0
    else:
        n_drawn = _drawn_instances(offsets, n_raw_instances, single_shape_blit=single_blit)
    if shares:
        # 几何进 defs：`scatter` 十二万个点在 SVG 文本里只有一份 marker 几何。
        # 空 scatter（`n_offsets == 0` 且走 `draw_markers`）直接返回，不写 defs。
        vertices = 0 if (single_blit and n_offsets == 0) else verts_in_paths
        inline_bytes = 0
    elif n_paths and n_drawn:
        scaled_verts = round(verts_in_paths / n_paths * n_drawn)
        # 逐个内联：仅当全部 path 顶点数一致（如单 marker 散点或等长线段）或没有偏移被
        # mask 掉时，按 `n_drawn / n_paths` 缩放才准确；异构集合带 mask 时存活的可能是
        # 那条 500 000 顶点的巨型多边形，必须保守保留全量（PR #3580）。
        if uniform_verts or n_drawn == n_raw_instances:
            vertices = scaled_verts
        else:
            vertices = max(verts_in_paths, scaled_verts)
        if unsimp_paths <= 0:
            # 全部路径均无填充、无 hatch 且 `path.should_simplify` 为真（如长平滑
            # `LineCollection`）：SVG 后端会显著简化，按 `Line2D` 同口径不计内联字节。
            inline_bytes = 0
        else:
            uniform_inline = uniform_verts and unsimp_paths == n_paths
            if uniform_inline or n_drawn == n_raw_instances:
                inline_prims = (
                    n_drawn if unsimp_paths == n_paths else round(unsimp_paths / n_paths * n_drawn)
                )
                inline_verts = (
                    vertices if unsimp_paths == n_paths else round(unsimp_verts / n_paths * n_drawn)
                )
            else:
                inline_prims = max(
                    min(unsimp_paths, n_drawn), round(unsimp_paths / n_paths * n_drawn)
                )
                inline_verts = max(unsimp_verts, round(unsimp_verts / n_paths * n_drawn))
            inline_bytes = _inline_path_bytes(inline_prims, inline_verts)
    else:
        vertices = 0
        inline_bytes = 0
    return ArtistPreviewCost(
        artist=coll,
        family=family,
        primitive_count=n_drawn,
        vertex_count=vertices,
        vertex_count_exact=exact,
        rasterizable=family in RASTERIZABLE_FAMILIES,
        # 逐实例着色**且几何共享**的那种，每个实例外面还包一个 `<g>`——DOM
        # 节点数是实例数的两倍，而字节数几乎不变（`<g>` 很短）。又一处
        # 「primitive 数不等于节点数」，对拍抓出来的。
        # **`shares` 这一半不能省**：contour 也有 `get_array()`，但它每层本来
        # 就是独立的 `<path>`、自己带 style，不需要外面那个 `<g>`。少了这个
        # 条件，contour 整族的节点数凭空翻倍（对拍当场从 1.00 变成 1.82）。
        node_count=n_drawn * 2 if (shares and _is_colormapped(coll)) else n_drawn,
        inline_bytes=inline_bytes,
    )


def _collection_family(coll) -> str:
    """按 **family 继承关系**分派，顺序是被继承关系逼出来的、不是风格问题。

    `PolyQuadMesh` 同时是 `PolyCollection`，`FillBetweenPolyCollection` /
    `Quiver` / `Barbs` 也是；`EventCollection` 是 `LineCollection`；
    `QuadContourSet` 是 `ContourSet` 又是 `Collection`。网格那一支在
    `_classify` 里靠 `get_coordinates()` 先挑走（那是 duck typing，不是类名），
    所以到这儿的 `PolyCollection` 一定不是 `PolyQuadMesh`。
    """
    if isinstance(coll, ContourSet):
        return FAMILY_CONTOUR
    if isinstance(coll, PathCollection):
        return FAMILY_SCATTER
    if isinstance(coll, LineCollection):
        return FAMILY_LINECOLL
    if isinstance(coll, PolyCollection):
        return FAMILY_POLY
    return FAMILY_COLLECTION


def _classify(artist) -> ArtistPreviewCost:
    """一个 artist → 一笔账。**不认识也要回一笔**（family=unknown，不是丢掉）。"""
    if _already_rasterized(artist):
        return ArtistPreviewCost(
            artist=artist,
            family=FAMILY_RASTERIZED,
            primitive_count=1,
            vertex_count=0,
        )
    if isinstance(artist, Collection):
        cells = _mesh_cells(artist)
        if cells is not None:
            return _cost_mesh(artist, cells)
        paths = _materialised_paths(artist)
        if paths is None:
            # 认得出是 Collection、便宜地量不出来。**不当成 0**：进 unknown 清单，
            # 诊断看得见；也不进 rasterize 名单——量不出来就不知道该不该动它。
            return ArtistPreviewCost(
                artist=artist,
                family=FAMILY_UNMEASURED,
                primitive_count=0,
                vertex_count=0,
                vertex_count_exact=False,
            )
        return _cost_collection(artist, _collection_family(artist), paths)
    if isinstance(artist, Line2D):
        # 一条曲线 = 一个 `<path>`，但在 DOM 里是 **2 个元素**——matplotlib 还给
        # 它包一个 `<g>`（`NODES_PER_PRIMITIVE` 里那条系数，与后端对拍过）。
        # 「一个 path」与「一个节点」在这一族上不是同一句话，#181 的残余缺口
        # 就藏在这个差别里。顶点数走 `get_xdata()`（回的是内部数组的引用，
        # 不复制），`get_path()` 会触发 recache——热路径上不必付。
        return ArtistPreviewCost(
            artist=artist,
            family=FAMILY_LINE,
            primitive_count=1,
            vertex_count=_len0(artist.get_xdata()),
        )
    if isinstance(artist, AxesImage):
        return ArtistPreviewCost(
            artist=artist, family=FAMILY_IMAGE, primitive_count=1, vertex_count=0
        )
    return ArtistPreviewCost(
        artist=artist, family=FAMILY_UNKNOWN, primitive_count=0, vertex_count=0
    )


def _visible(artist) -> bool:
    """这个 artist 会被画出来吗。**问不出来就当会**。

    方向是选过的：`visible=False` 的 artist 后端一个字节都不写，把它当成会画
    只是**高估**（多一次不必要的 rasterize，画质降级）；反过来把一个真会画的
    大 mesh 当成不画，就是漏判，那正是这个分析器要防的事。所以未知 → 会画。
    """
    try:
        return bool(artist.get_visible())
    except Exception:  # noqa: BLE001
        return True


def _iter_artists(fig, skip_axes):
    """要算账的 artist，**确定性树序**，且**只算后端真会画的那些**。

    遍历的 axes 集合借 `axestraversal.ordered_axes`：`ax.inset_axes()` 与
    `secondary_[xy]axis()` 建出来的子 axes **不在 `fig.axes` 里**，插图里的
    大 mesh 漏掉了就是「分析器说这张图很小」。哪些 axes 存在只有一个答案，
    这里不另立一份。

    **`visible=False` 的整段跳过**（axes 隐了，它的孩子一起不画）。成本模型抄
    的是「SVG 后端会写出什么」，而后端对不可见的 artist 一个节点都不写——按全价
    记进账的话，一块藏起来的大 mesh 就能凭空逼出一次 hybrid，用户看到的是
    「明明没显示那层图，画面却糊了」。这不是保守，是量错了对象。

    `ax.patches` / `ax.texts` 有意不算：一个 patch 是一个节点，它们撑不爆
    DOM；漏掉的那点顶点由 Session 01 按字节的硬闸兜底（见模块头「已知盲区」）。
    """
    for ax in ordered_axes(fig)[0]:
        if ax in skip_axes or not _visible(ax):
            continue
        for artist in (*ax.collections, *ax.images, *ax.lines, *ax.artists):
            if _visible(artist):
                yield artist
    for artist in fig.artists:
        if _visible(artist):
            yield artist


# ------------------------------ 裁决 ---------------------------------------
def _over_own_budget(cost: ArtistPreviewCost) -> bool:
    """这一个 artist 自己就超预算了吗。

    逐族的 primitive 预算只给 mesh 与 scatter：那两族的「一个 primitive」是
    有明确物理含义的东西（一个 cell、一个 marker 实例），数得准也调得动。
    其余族共用**顶点**预算 + 下面那条图级 primitive 预算——contour 只有几十
    个节点却有二十几万个顶点，只看节点数会整族漏掉。
    """
    if cost.family == FAMILY_MESH:
        if cost.primitive_count > previewbudget.MESH_CELL_BUDGET:
            return True
    elif cost.family == FAMILY_SCATTER:
        if cost.primitive_count > previewbudget.SCATTER_INSTANCE_BUDGET:
            return True
    return cost.vertex_count > previewbudget.COLLECTION_VERTEX_BUDGET


def analyze_preview_complexity(fig, *, skip_axes=frozenset()) -> PreviewPlan:
    """Figure → `PreviewPlan`。**只读**：不 savefig、不改 artist、不建数组。

    两轮裁决：

    1. **逐个**超出本族预算的 → 进名单（一个 22 万 cell 的 mesh 自己就该走
       位图，与图上还有什么无关）；
    2. 剩下的**加起来**仍然超图级预算（primitive 那条或 node 那条）→ 继续收，
       直到两条都装得下。少了这一轮，「二十个各 4 万 cell 的面板」每个都在族
       预算之内、合起来 80 万个节点照样把 DOM 打死。**每收一层重挑一次下一
       层**，排序键只看此刻还在超的那条（见 `_rasterize_priority`）。

    收不动的（认不出来、或按契约不该 rasterize 的普通曲线）**留在矢量层**，
    由 Session 01 那道按字节的硬闸兜底——它不需要认识任何人。
    """
    costs = [_classify(a) for a in _iter_artists(fig, skip_axes)]
    for cost in costs:
        if cost.rasterizable and _over_own_budget(cost):
            cost.should_rasterize = True

    # **三条图级预算一起收敛**：primitive 那条按网格单价校准、node 那条按浏览器
    # 校准、inline_bytes 那条按非共享内联 `<path>` 的估算字节校准。其中内联字节
    # 用**双阈值滞回**（`TOTAL_VECTOR_INLINE_BYTES_TRIGGER` = 7 MiB 触发，收拢到
    # `TOTAL_VECTOR_INLINE_BYTES_BUDGET` = 5 MiB 停手）：原本能一遍画完、不撞 8 MiB
    # 软闸的中等图（如 3 × 3 000 变大小散点，估算 5.60 MiB、实际 5.65–6.17 MiB）
    # 保持纯矢量，不白丢矢量细节；而 4 × 3 000 带样式（7.46 → 8.26 MiB）与
    # 6 × 3 000 变大小散点（11.2 → ~12 MiB）超过触发线后，直接收到 5 MiB 以内，
    # 给样式属性与色条留出余量、第一遍即过软闸（issue #3517）。
    residual = sum(c.primitive_count for c in costs if not c.should_rasterize)
    residual_nodes = sum(c.node_count for c in costs if not c.should_rasterize) + sum(
        1 for c in costs if c.should_rasterize
    )
    residual_bytes = sum(c.inline_bytes for c in costs if not c.should_rasterize)
    inline_bytes_active = residual_bytes > previewbudget.TOTAL_VECTOR_INLINE_BYTES_TRIGGER
    # 候选每轮重挑，**不排一个静态序**。
    #
    # 上一版按 `(primitive, vertex, 树序)` 排好就照着走，于是「只有节点预算
    # 超标」时它按一把量错了的尺子挑：13 000 点的逐实例着色散点是 26 000 个
    # 节点 / 13 000 个 primitive，19 000 格的 mesh 是 19 000 / 19 000——两个
    # 都在各自族预算之内，合起来只超节点那条。按 primitive 排先收 mesh，收完
    # 还差 2 001 个节点，于是散点也收；而**只收散点**就够了，mesh 本可以留在
    # 矢量层。多收的那一层是白丢的可编辑细节。
    candidates = [i for i, c in enumerate(costs) if c.rasterizable and not c.should_rasterize]
    while candidates:
        over_p = residual - previewbudget.TOTAL_VECTOR_PRIMITIVE_BUDGET
        over_n = residual_nodes - previewbudget.TOTAL_VECTOR_NODE_BUDGET
        over_b = (
            residual_bytes - previewbudget.TOTAL_VECTOR_INLINE_BYTES_BUDGET
            if inline_bytes_active
            else 0
        )
        if over_p <= 0 and over_n <= 0 and over_b <= 0:
            break
        i = max(candidates, key=lambda i: _rasterize_priority(costs[i], over_p, over_n, over_b, i))
        if _rasterize_priority(costs[i], over_p, over_n, over_b, i)[0] <= 0.0:
            # 剩下的候选对当前还在超的预算一条都削不动（例如：只超 inline_bytes，
            # 剩下的全是共享几何散点；或只超 node，剩下的全是 0 点/全 mask 层）。
            # 停手，绝不把毫不相干的层白白糊成位图。
            break
        candidates.remove(i)
        cost = costs[i]
        cost.should_rasterize = True
        residual -= cost.primitive_count
        # 收走的那一层塌成一个 `<image>`——是一，不是零。
        #
        # **这个 `- 1` 的变异是绿的，而且它该是绿的**：18 个 case 上裁决逐字段
        # 相同。它影响的量是「已收层数」（个位数），而每个 case 的收敛点离预算
        # 边界都远得多；误差方向也安全（residual 偏小 ⇒ 少收一层 ⇒ 最终那条
        # `vector_nodes` 判据照样把它降 raster）。为它造一条卡在边界上的用例
        # 只会得到一条阈值一动就失效的脆用例——判据的分辨率就是层数级，如实
        # 写在这里比假装钉住了它诚实。
        residual_nodes -= cost.node_count - 1
        residual_bytes -= cost.inline_bytes

    return _plan_from_costs(costs)


def _rasterize_priority(cost: ArtistPreviewCost, over_p: int, over_n: int, over_b: int, index: int):
    """这一层现在该排多前面。数字大的先收。

    **只按此刻还没满足的那条预算算**——那是这个函数存在的全部理由。一条预算
    已经达标之后，它对「还该收谁」不该再有发言权，否则就是拿一把量错了对象
    的尺子在挑。

    多条同时超时按**各自的超额归一化再相加**：`primitive_count`、`node_count` 与
    `inline_bytes` 是三个量纲，直接相加等于把几把尺子互相相除（ADR 0022 §9 记着
    这条纪律）。归一化之后每一项都是「这一层把还差的那一段削掉了几成」，截到 1
    ——削过头不比刚好削平更值钱，否则一个巨大的层会仅凭体量压过两个正好够用的。

    `(vertex_count, -index)` 是确定性尾巴：同一张图两次分析出同一份名单。
    """
    score = 0.0
    if over_p > 0 and cost.primitive_count > 0:
        score += min(cost.primitive_count, over_p) / over_p
    if over_n > 0 and cost.node_count > 1:
        # 与 `residual_nodes` 的记账口径一致：收走之后它还留一个 `<image>`
        score += min(cost.node_count - 1, over_n) / over_n
    if over_b > 0 and cost.inline_bytes > 0:
        score += min(cost.inline_bytes, over_b) / over_b
    return (score, cost.vertex_count, -index)


def _plan_from_costs(costs, *, trigger: str = "复杂度预算") -> PreviewPlan:
    """一组已经标好 `should_rasterize` 的账目 → `PreviewPlan`。

    `analyze_preview_complexity` 与 `escalate_plan` 共用它：两条路只在**怎么
    选名单**上不同，「选完之后这一版叫什么、报多少」必须只有一份实现。
    """
    picked = [c for c in costs if c.should_rasterize]
    total_primitives = sum(c.primitive_count for c in costs)
    total_vertices = sum(c.vertex_count for c in costs)
    total_nodes = sum(c.node_count for c in costs)
    total_inline_bytes = sum(c.inline_bytes for c in costs)
    vector_primitives = total_primitives - sum(c.primitive_count for c in picked)
    vector_vertices = total_vertices - sum(c.vertex_count for c in picked)
    # 被 rasterize 的那几层各自塌成一个 `<image>`——不是零，是一
    vector_nodes = total_nodes - sum(c.node_count - 1 for c in picked)
    vector_inline_bytes = total_inline_bytes - sum(c.inline_bytes for c in picked)

    if picked:
        mode = previewbudget.MODE_HYBRID
        reason = previewbudget.REASON_COMPLEXITY_BUDGET
        families = sorted({c.family for c in picked})
        detail = (
            f"{len(picked)} 个 artist（{', '.join(families)}）超出预览{trigger}，"
            f"预览中临时 rasterize：矢量层 {total_primitives} → {vector_primitives} 个 primitive"
        )
    else:
        mode = previewbudget.MODE_VECTOR
        reason = previewbudget.REASON_NORMAL
        detail = f"{total_primitives} 个 primitive / {total_vertices} 个顶点，在预览复杂度预算之内"
        if vector_primitives > previewbudget.TOTAL_VECTOR_PRIMITIVE_BUDGET:
            # 超了预算却一个都收不动：全是认不出来的、或按契约不该 rasterize 的。
            # **不谎报 hybrid**——报一个我们做不到的 mode 比暂时不报更坏（前端会
            # 去等一份永远不来的混合产物）。下面那条节点预算会把它降到 raster。
            blocked = sum(1 for c in costs if not c.rasterizable)
            detail = (
                f"{total_primitives} 个 primitive 超出矢量预算，但没有可安全 rasterize 的层"
                f"（{blocked} 个不可 rasterize）"
            )

    # **节点预算是最后一道，且不管前面判成了什么。** hybrid 收完之后矢量层仍然
    # 可能是几万个节点（一张图上 mesh 与 4 万条曲线同时存在），vector 档更是
    # ——而字节那两条闸在这种图上不响（4 万条 `plot()` 只有 9.33 MB）。
    # 降到 raster 不等于停止编辑：命中层与 exact manifest 照常在（不变量 4），
    # 这正是不变量 5 说的「最坏降到低内存 raster preview，不得 freeze」。
    if vector_nodes > previewbudget.TOTAL_VECTOR_NODE_BUDGET:
        mode = previewbudget.MODE_RASTER
        reason = previewbudget.REASON_COMPLEXITY_BUDGET
        detail = (
            f"矢量层收完仍有 {vector_nodes} 个 SVG 元素（预算 "
            f"{previewbudget.TOTAL_VECTOR_NODE_BUDGET}）——降到 raster；"
            f"命中层与 exact manifest 不受影响。{detail}"
        )
    return PreviewPlan(
        mode=mode,
        reason=reason,
        estimated_primitives=total_primitives,
        estimated_vertices=total_vertices,
        estimated_nodes=total_nodes,
        vector_primitives=vector_primitives,
        vector_vertices=vector_vertices,
        vector_nodes=vector_nodes,
        rasterized_artists=[c.artist for c in picked],
        costs=costs,
        detail=detail,
        estimated_inline_bytes=total_inline_bytes,
        vector_inline_bytes=vector_inline_bytes,
    )


def escalate_plan(plan: PreviewPlan) -> PreviewPlan | None:
    """把**还留在矢量层**的可 rasterize 数据层全部收进来；无可收时返回 `None`。

    什么时候用它：`savefig` 出来的字节数越过了软闸，而这一版的名单还没收满。
    那说明估价偏低——**字节是另一把尺子**，它量的是产物，与分析器量的原料
    相互独立（这正是留着这条判据的理由：估算漏了的时候只有它看得见）。

    收法是「全收」而不是「再按开销排一次序」：既然这一版的估价已经被证伪，
    拿同一个模型去挑「收哪几个够」只会再错一次。文字 / 坐标轴 / 图例 /
    标注 / 普通曲线**照旧不在可收之列**（`RASTERIZABLE_FAMILIES` 是策略，
    不随升档放宽）——hybrid 的契约在这一步也不打折。

    返回的是**新 plan**，原 plan 的 `costs` 一个字段都不改：调用方手里那一份
    是「第一遍是怎么判的」的证据，升档不该把它改写成事后诸葛。
    """
    if not any(c.rasterizable and not c.should_rasterize for c in plan.costs):
        return None
    costs = [
        replace(c, should_rasterize=True) if c.rasterizable else replace(c) for c in plan.costs
    ]
    return _plan_from_costs(costs, trigger="字节预算（软闸）")


def plan_for_state(state) -> PreviewPlan:
    """`FigState` → `PreviewPlan`：**色条轴上的内部件不算用户的数据层**。

    `cb.solids` 是一个 `QuadMesh`、`cb.dividers` 是一个 `LineCollection`，两者
    每次 `_draw_all()` 都被删掉重建（capability map §4 的 `ephemeral`）。它们
    小到永远碰不到任何预算，但**名单里不该出现随时换身份的对象**——哪些轴是
    色条轴由 `manifest.instrument` 算过一次，这里读它，不另算一遍。
    """
    return analyze_preview_complexity(state.fig, skip_axes=state.colorbar_axes)
