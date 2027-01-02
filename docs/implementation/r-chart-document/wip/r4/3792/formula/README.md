# R4 公式读取与文字间距 · 隔离材料

[合用许可](https://github.com/Tavotto/Tavotto/pull/3792#issuecomment-8277495989)仅用于本地研究。[暂停通知](https://github.com/Tavotto/Tavotto/pull/3796#issuecomment-8297844660)之后没有同步、实现或复跑。`reader.patch` 是当时 R4 自己的第 3 版增量，包含 10 份产品文件和 `tests/test_chartdoc_r_math.py`。没有附带共用排版分支源码。正式 #3792 不含这项读取功能。

## 依赖和字节

| 来源 | 对象 |
| --- | --- |
| 当时的轴分支 #3792 | `7e771ae9f01b775374b61e85055c807a9cef9bb5` |
| 当时的共用排版 #3805 | `bc558e754e86a5a680814d7ddecd4c3e53266ab5` |
| 本地合用提交，未发布 | `4612a8dc432acf77af26d00949b8e396e3e15f17` |
| 增量前的合用树 | `7c53b331616d2ef94168cd3ef6e20396108f85b7` |
| 增量后的私有树 | `a83ccf8233fbc27c351271dc6b61b5cf1ba1451d` |

两条分支在 `engine/mixedtext.py` 有三处冲突。当时为了量公式，临时完整采用共用排版分支的该文件，缺少轴分支需要的 `line_align`。多行文字的冲突和旧调用风险见 [#3805 的讨论](https://github.com/Tavotto/Tavotto/pull/3805#issuecomment-8277618199)。本地提交号供追溯，远端未必有对应对象。只有在恢复工作且共用接口明确后，才值得按上面两个输入重建独立环境。请先复核三处冲突和多行旧例，不要直接向冻结头应用。

- 原始 `read-v3/all.patch`，39,595 字节，SHA-256 为 `0382a44ca884dce2febff453d55dcd34f38757da0c18b442f1841394ae4a7825`。
- 存档 `reader.patch`，39,580 字节，SHA-256 为 `02caf1eec6f694a1d0d544db4e48f45baf00ca03f8cda7bd798b42a47b9072df`。只把补丁中 15 个仅含一个空格的上下文行改成空行，以免存档提交带行尾空格。旧补丁没有其他空行。
- 原版和存档版均在提取的合用树前像上经 `git apply --check` 解析，`git apply --numstat` 相同。逐行复原得到原 SHA-256。此检查只核补丁格式和原始字节，没有运行项目。所有独立 R 文件均保留原字节。

若需在副本目录恢复原补丁，可执行下列字节变换。输出文件应在新目录生成。

```python
from hashlib import sha256
from pathlib import Path

lines = Path("reader.patch").read_bytes().splitlines(keepends=True)
assert lines.count(b"\n") == 15
original = b"".join(b" \n" if line == b"\n" else line for line in lines)
assert sha256(original).hexdigest() == "0382a44ca884dce2febff453d55dcd34f38757da0c18b442f1841394ae4a7825"
with Path("original.patch").open("xb") as target:
    target.write(original)
```

## 已验证的范围与拒绝

当时用 R 4.6.2、ggplot2 4.0.5、svglite 2.3.0、Python 3.13.5。Matplotlib 3.11.1 和 3.10.9 各通过 13 项，均无跳过。每套含五项完整往返、五项新增拒绝、三项旧拒绝。五项正例合计 113 笔文字，预览和重开分别与独立 R 重画相比，最大位置差 0.226582 pt。撤去 R4 读取增量、只留共用排版后，五项正例都在打开时失败，四项 `r_formula_text`、一项 `r_formula_ticks`。

适配器拆解未求值的 plotmath 语法，按真实绘制记录字形、脚标尺寸和位移。正例有图题字号翻倍、主副轴和旋转刻度、图例与标题同源、直立希腊、公式中的粗斜体。只能在设备确实画出直立希腊时采用对应字形。`examples/upright-svg.R` 明确以 svglite 和 DejaVu Sans 绘图，副本自带的 SVG 与独立 R 重画逐字节相同。`examples/legend-dj.R` 没有明示设备，原脚本在当时的 `pdf(NULL)` 下也不能加载该字族，不能按成功计。

`examples/spell-*.R` 中化学式、希腊、字串和单位四组画面对齐，命名参数与未知函数拒绝。还保留嵌套脚标、分式、中文、等宽字体、负号、旋转等诊断输入。分式、根式、不能匹配的嵌套及混用字族不能降级为普通文本静默接受。图题字号和其他样式的保存曾验证通过。**公式内容改写未实现**，见[存回问题](https://github.com/Tavotto/Tavotto/pull/3792#issuecomment-8277836081)。

## 同字号改图题的六个反例

[间距讨论](https://github.com/Tavotto/Tavotto/pull/3805#issuecomment-8278186278)还涉及分数对齐时的前进宽度。此处单独保留本人在图题上做的六项测量。原图题为 `x^n`，副题、图注和轴标题也有脚标。下表为“预览减独立 R”的纵向基线差，单位 pt。

| 新图题 | 图题 | 副题 |
| --- | --- | --- |
| 原式不动、改为 `x^g` 或 `x^m` | 三张均通过 | 三张均通过 |
| `x^3` | −1.65 | −1.64 |
| `x[2]` | +4.69 | +1.97 |
| `Plain title` | +2.34 | +2.35 |

当时页面按字号和行数调整，未反映同字号下实际墨迹高度的改变。`measure-bands.py` 用分段墨迹的上伸 A 与下伸 D 计算 ΔA、Δ(A+D)，与设备实测的最大差为 0.0077 pt。这是测量证据，尚未修复。另一个独立问题是 `x^n` 改成 `x$^{3}$` 后仅走旧字符串路径，预判和写副本得到 `r_copy_differs`，没有生成副本，源文件未变。须分别核对布局和内容存回。

## 恢复后如何复用

只在可写副本使用 UTF-8 环境，程序会生成文件。脚本中的 R 片段和输入均为自造固定样本，请勿替换为外部输入。历史程序依赖当时的测试目录命名与渲染器接口。

1. **只看真实 R**。在本目录副本设置 `Q` 为它的绝对路径。执行 `Rscript --vanilla spacing/bands.R`，检查 `$Q/bands` 里六张原图和终端输出的上伸、下伸、标题行高。无需应用补丁。
2. **设备对照**。`controls/` 的八个脚本在 `f1d9dbdeb` 上全部按原码拒绝。图题和轴标题三项 `r_formula_text`，图例两项 `r_legend_formula_text`，刻度三项 `r_formula_ticks`。`Rscript --vanilla metrics/formula-controls.R controls drawings` 再接 `python metrics/check-formula-drawings.py drawings`，核对常规和两倍字号的 16 份真实画面。设备能画不代表编辑器能接收。
3. **逐字测量**。`metrics/math-anchors-v2.R` 和 `metrics/math-anchors.py` 依次接收同一新目录，检查 1,920 个角度、字体和对齐组合。`math-superscripts.R` 与同名 Python 脚本检查九个字族的 2,592 项上标与并列脚标，再把同一目录传给 `check-superscript-pairs.py` 和 `check-superscript-threshold.py` 比较假设。`math-threshold.R` 和 `threshold-decimal.py` 单独对照 612 项，观测到 282 项调整和 330 项不调整。`offset-glyphs.R`、`offset-extension.R`、`offset-reserved.R` 各自使用独立目录，分别交给 `offset-glyphs.py`，最后用 `predict-glyphs-2.py` 读取三个目录。除锚点程序会自建目录，其余先建立空输出目录。
4. **适配器复核**。在确认过的独立合用环境中，历史选择式为 `python -m pytest tests/test_chartdoc_r_math.py tests/test_chartdoc_r.py tests/test_chartdoc_r_labels.py -k 'test_chartdoc_r_math or r_formula_text or r_legend_formula_text'`。若要重现图题基线差，需保留第一例 `test_page_and_axis_titles_keep_script_positions_when_the_title_size_doubles` 的 `plot.R`、`a.json` 和 `a.svg`，让 `$Q/math-round-one.tmp/test_page_and_axis_titles_keep0` 指向该目录。`plot.R` 应与 `spacing/plot.R` 逐字节一致。先生成第 1 步的独立图，再按顺序用 `python spacing/write-control.py write-before`、`python spacing/bands.py`、`python spacing/measure-bands.py`。六图最初依据早期文档比对，原脚本与第 3 版首例相同，重建后的文档未在暂停期间复验。
5. **普通文字不变性**。同一份 `plain-ident/plot.R` 含引号、反斜杠、美元号与形似公式的普通字串。保持 `Q` 不变，在旧 `7e771ae9f` 环境运行 `python identity.py old`，在适配环境运行 `python identity.py v3`，最后 `python identity-check.py`。历史结果为五对 SVG、五对清单与三对文档逐字节一致。副本只排除生成时各自独立的标识后再比较。
