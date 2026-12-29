# 一键排版格子版的宿主侧

> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。决策与理由见
> [ADR 0199](../../adr/0199-quick-layout.md) 2026-12-29 修订。
> 看护用例：`tests/test_quicklayout_grid.py`。

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 350
改到: `engine/quicklayoutgrid.py`、`/api/pro/quick-layout/grid*`、清单的 `layout_shape`、`figcapture.install_aspect_capture`
主题: 一键排版格子版 → `quick-layout-grid.md`
必守要点: 组件没声明 `layout_grid` 时发给它的请求一个字节不变；不过核验的候选不给前端
-->

- **两条路互不渗漏**：旧路径（`/api/pro/quick-layout/plan`）的请求与回包不因格子版改变；位图参排、重画不了的图固定不动
  只发生在 `/grid`。清单多出的字段不得进旧路径发给组件的载荷。
- **如实报，不自己排版**：版式归组件。没把握当锁定比例，拆不开当整块（图级文字与图例、跨轴色条、极坐标与三维、断轴、
  靠相对位置才读得懂的共享坐标、手摆的嵌入轴）。整块报 `tiles` / `inner` / `natural`；单个投影轴的 plot 带 `projected`。拆不拆按脚本原图判（规范修正会把断轴藏掉的边框画回来，那几条边框补丁也要去掉）。
- **一个主绘图区带几个轴**（`region_members`：插图、两半断轴、单个三维轴）按普通单图报一条 plot，`margins` 从主区
  实测；回来的 `axes.position` 是主区的目标框，组里各轴按同一仿射走。三维的主区 = 画出内容的外框（`_content`），缩放后按实测再对几次。
- **端点刻度相撞**：同图两根轴的刻度字挤在一起时去掉靠缝的那个（只剩两个时换成中点），落成 `major_mode` / `major_values` 覆盖；验收报 `tick_clash`。
- **色条长向按绘图区算边距**；规范修正因图例比图宽整张回退时，图例横排后再修一次。
- **退回原排法也要看得清**：格子版给不出时前端退回 `/plan`，请求带 `grid: true`；字相压（原图本来就压的不算）、
  字被裁、绘图区高不到 18 mm 就回 `not_converged`（`why: unreadable`，面板走空状态）。不带 `grid` 的请求一切照旧。
- **整组共用一根色条可以折行**：色条唯一、管全部主图、在整组右侧或下方、各格同大时拆成单图报，另带
  `shared_bars: [{ref, at, gap_mm, size_mm, text_mm}]`，组件在整组外沿给色条留位并回它的 `axes.position`；
  没回这一条整版作废（`invalid_plan`）。其余形状照旧整块。
- **整块撞字只调那一张**：在它的 plot 上带 `crowded` 1、2 重问组件（列数不变、取第一个候选）；问不出版面才让该候选失败。
- **名称要和实际一致**：边距重问带 `options.keep = candidate.layout`，行列分配变了或回空 = 该候选作废（重问次数用尽则照常验收，放不下的过不了）；撞字重问可换列，回给前端的 name_code / columns / rows 取最终版式；同一排法只给一次；全单图时空格只许在末行行尾。
- **比例是不是脚本写明的**：记录器只观察，观察失败脚本照常跑，产出与不装时逐字节一致。`_ASPECT_EXPLICIT_ATTR`
  在 `manifest.py` 与 `figcapture.py` 各一份（worker 侧平铺导入的约定），测试钉相等。
- **排版放开的比例记在画布对象名下**（`layout_aspects`）：只撤「记过且值仍是 `auto`」的那条。
- **单图标题里的序号**用 `quicklayout._batch_titles`，不另写一份。
- **任务只在内存**：同一张图同一份覆盖只渲染一次；每次请求结束 worker 回到请求时的覆盖。
- **整块搬动的图**：位图与 `rigid`（画布上旋转 / 翻转 / 裁剪过）按看得见的外框参排，只移动与等比缩放，覆盖原样带回。
- **宽图例**：轴外右侧 / 上方的图例挪到标题之上横排：原间距下在绘图区宽内取最多列，排不进两行才收紧条目间距、放宽到轴名那么宽（用户设过的间距不动）；仍伸出轴名宽度才报 `above.w`。上方有图例的绘图区报 `label_blocked`，那一行的序号放行顶。尺寸定下后按最终绘图区再排，锚点按最终轴高对准。
- **序号与标题同行**：有标题且放得下报 `label_inline`，否则 `label_blocked`；验收里序号对自己那张图逐个图元比，对别的图按整框；相邻图的字至少隔 2 mm（`gap_mm` 更小时以它为准）。
