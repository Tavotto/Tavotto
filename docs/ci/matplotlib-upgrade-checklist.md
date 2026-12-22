# 升级 matplotlib 之前要过的闸

**触发条件**：改动 `packaging/runtime-lock.json` 或
`packaging/playground-runtime.json` 里的 matplotlib 版本。

Tavotto 是把 figure 常驻内存、直接 mutate artist 再重画的编辑器，所以它对
matplotlib 的对象模型有**结构性依赖**——比普通调用方深得多。matplotlib 的
小版本从来不承诺内部结构不变，而这些变化几乎不以异常的形式出现，只表现为
「某类元素点不中了」「改了没反应」「撤销回不去」。

对象模型的完整版在
[`docs/architecture/matplotlib-artist-capability-map.md`](../architecture/matplotlib-artist-capability-map.md)。

## 0. 先跑普查，读 diff

```bash
# 用**新**版本的解释器
python scripts/dev/matplotlib_artist_census.py --api --with-seaborn
# 与旧版本对照（把旧的 manifest.py/overrides.py 拿出来指过去）
TAVOTTO_CENSUS_ENGINE=/path/to/old/engine python scripts/dev/matplotlib_artist_census.py --api
```

「漏掉的类」一栏从空变成非空 = 上游换了某个 API 的产物类型。**这一条比下面
所有单项都灵**，因为它是按真实运行结果说话的。

## 1. 继承关系有没有变

```python
from matplotlib.collections import Collection, PolyCollection, PathCollection
from matplotlib.contour import ContourSet
from matplotlib.patches import Patch
assert issubclass(ContourSet, Collection)          # 3.10 起成立；再变就得改登记
assert issubclass(Quiver, PolyCollection)
```

Tavotto 的 family 分派全靠 `isinstance`。某个类**搬出** family（例如
`ContourSet` 哪天不再是 `Collection`）会让它整族的能力一起消失，而且不报错。

## 2. Collection 的能力探针还准不准

`overrides.collection_caps()` 的四条判据全部基于运行时实况，逐条复验：

| 判据 | 复验 |
| --- | --- |
| `get_array() is not None` ⇒ 颜色映射 | 映射中的 collection `set_facecolor` 后 draw，颜色必须**变回去**（这条一旦不再成立，说明上游改了 `update_scalarmappable`，Tavotto 可以放开 facecolor） |
| `len(get_facecolor())` ⇒ 有填充 | `LineCollection` 必须仍是 0 |
| `get_sizes()` ⇒ 有标记大小 | `PolyCollection` / `Quiver` 必须仍是空 |
| `PathCollection` ⇒ 可换 marker | `set_paths` 对散点仍是换 marker |

`tests/test_artist_families.py::test_color_mapped_collections_do_not_advertise_facecolor`
就是第一条的看护。

## 3. Container 家族

```python
import matplotlib.container as c
[n for n in dir(c) if not n.startswith("_")]
```

* 新增的 Container（`PieContainer` 就是 3.11 才有的）要评估是否值得做成语义容器；
* **不要**让实现依赖只在新版存在的 Container——浏览器 playground 落后一到两个小版本。
  pie 的支持建在 `ax.patches` 的 `Wedge` 上，正是为了这个。

## 4. 生命周期（最容易静默破的一档）

| 检查 | 破了的症状 |
| --- | --- |
| 刻度标签仍由 Locator + Formatter 每次 draw 重建 | 单条刻度文字改完自己变回去 |
| `Legend` 重建后仍需 `_legend_box.set_offset(leg._findoffset)` | 导出的 PDF 里图例整块消失 |
| 色条 `_inside` / `_reset_locator_formatter_scale` / `_draw_all` 还在 | 翻转方向 / 开 extend 当场抛异常 |
| `_ColorbarAxesLocator` 仍在 `extend=="neither"` 时不收回 `box_aspect` | 「开了又关」的色条比从没开过的宽 10% |
| `axis3d._get_coord_info` / `_get_axis_line_edge_points` 还在 | 3D 轴箭头落错边 |
| `Path3DCollection._sizes3d` / `_linewidths3d` / `_offset_zordered`、`Poly3DCollection._facecolor3d` / `_edgecolor3d`、`Axes3D.computed_zorder`、集合的 `do_3d_projection()` 还在、语义没变（ADR 0135） | 3D 散点撤销后逐点大小被打乱、曲面 alpha / 边色热态 ≠ 冷启动、zorder 宣称了却被覆盖、隐藏的 3D 图元写回 409 |

## 5. 私有 API 清单

能力地图第 6 节列了全部有意依赖的私有契约与各自的看护用例。逐条跑那些用例。

## 6. 必跑的测试

```bash
.venv/bin/python -m pytest tests/test_artist_families.py \
    tests/test_worker_roundtrip.py tests/test_engine_variants.py \
    tests/test_manifest_geometry.py tests/test_colorbar_orientation.py \
    tests/test_axes_ticks_scale.py tests/test_legend_text.py \
    tests/test_equivalence_matrix.py tests/test_write_back.py \
    tests/test_browser_session.py
```

`test_equivalence_matrix.py` 是最终验收物：**热态 == 清空重放 == 全新 worker ==
写回后重开**。matplotlib 换版本后这四路仍要收敛到同一个几何。

## 7. 两个 runtime 都要过

* 桌面：`packaging/runtime-lock.json`，三个 target 的闭包**刻意逐字相同**
  （`test_all_targets_pin_the_same_versions` 看护）；
* 浏览器：`packaging/playground-runtime.json` + Pyodide 的可用版本——
  Pyodide 只带它自己编好的那几个版本，**不是想钉哪个就钉哪个**。

两边版本必然会有落差。落差本身没问题，**落差跨过一次对象模型变更才有问题**——
所以升级任一侧之后，能力地图第 7 节那张差异表都要重新核一遍。

## 8. 产物重建

引擎四模块（`manifest.py` / `overrides.py` / `pathgeom.py` / `patchspec.py`）
任一改动之后：

```bash
python scripts/build_browser_playground.py     # web/dist-playground/
python scripts/build_mcp_widget.py --check     # 只有动过 web/src 才需要重建
```

然后到网站仓库 `pnpm sync-playground`。

## 9. PDF / SVG 单次绘制（`engine/teedraw`，ADR 0150）

升级 matplotlib 后先跑 `tests/test_teedraw.py`（含自检）。它依赖两处内部：`backend_pdf` 模块里的 `MixedModeRenderer` 名字，
以及 renderer 协议（`draw_*` 集合、`flipy`、`start/stop_rasterizing`、`copy_properties` 方向）。新增了 `draw_*` 方法时要补进
`teedraw._DRAW_CALLS`。自检不过不会导出错文件（自动退回二次绘制 + 回调阻断），但会让带用户回调的图重新导不出 SVG——要尽快修。

[PDF 原稿的文字度量](../adr/0098-savefig-frame-is-the-figure.md) 依赖
`FigureCanvasBase.print_figure` 在最终绘制前将活跃布局换成空布局或
`PlaceHolderLayoutEngine`，并依赖 `MixedModeRenderer.figure`、
`_vector_renderer`、`cbook._setattr_cm` 和 `RendererPdf` 的文字测量接口。
分别在 minimum、browser、bundled 目标运行下列用例，覆盖同图前后两次显示、
自动布局与最终绘制、出错恢复、延迟回调、栅格化和混排段间距离。
browser 目标是 CPython 版本对照。真实 Pyodide 还要运行 `web/e2e/playground.spec.ts`。

```bash
TAVOTTO_WORKER_PYTHON="$(python -c 'import sys; print(sys.executable)')" \
  python -m pytest -q tests/test_preview_layout_geometry.py tests/test_mixed_math_cjk_runs.py \
    tests/bridge/test_bridge_svg_pair.py tests/test_axes_layout_collections_drag.py \
    tests/test_worker_svg_pair.py -k 'pdf_math or late_pdf or layout_image'
```
