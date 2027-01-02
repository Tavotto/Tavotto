# R 图表适配的隔离验证材料

按 [2027-01-02 的暂停安排](https://github.com/Tavotto/Tavotto/pull/3796#issuecomment-8297844660) 保存当时用的自造输入、编辑步骤和复现程序。正式 PR 保持原头。这里没有创建新的产品版本。恢复时从当时的正式分支逐项复核，不要把存档分支整体合入。

## 从哪一笔取代码

| 存档分支 | 正式基点 | 取用位置 |
| --- | --- | --- |
| `codex/r-wip-bars` | #3773 的 `6247aed1c` | [9437a3dccbb1](https://github.com/Tavotto/Tavotto/commit/9437a3dccbb1) 只含缺失行干扰单根柱写回的候选及用例。未决定是否采用 |
| `codex/r-wip-statistics` | #3788 的 `0a68864b7` | `678348803653` 为图例底本。[ec2a7fe85587](https://github.com/Tavotto/Tavotto/commit/ec2a7fe85587) 为第 1–7 项和退化矩形，[46d30d19858f](https://github.com/Tavotto/Tavotto/commit/46d30d19858f) 为透明度，[bac61aac0a73](https://github.com/Tavotto/Tavotto/commit/bac61aac0a73) 为合键填色与契约 |
| `codex/r-wip-shared-keys` | #3790 复核时的 `2d53f4505` | `088a04ab0f30` 为当时的图例底本。[30088a84c3e4](https://github.com/Tavotto/Tavotto/commit/30088a84c3e4) 为成员键及第 7 项。正式头较晚的连续写回和 UTF-8 修正见下行 |
| `codex/r-wip-joint` | `feat/r-chart-next` 的 `331d4d919` | [8e6af4ce0949](https://github.com/Tavotto/Tavotto/commit/8e6af4ce0949) 是最后通过实测的完整源码，末两笔只归回测试文件。分支头 [eb697b210625](https://github.com/Tavotto/Tavotto/commit/eb697b210625) |
| `codex/r-wip-samples` | `331d4d919` | 本目录。用例依赖不同阶段的实现，不能直接拿这个分支的产品代码运行所有旧脚本 |

## 综合分支的定位方法

快照都是单父提交。下表中的数字来自暂停前各轮 Linux 隔离实测。不同轮次有重复用例。各组真 R 均无跳过。归档时只核对内容、语法和校验值，没有为中间快照重跑测试。

| 定位 | 已有结果与反例 |
| --- | --- |
| `5c254d138064` | 依次试用 #3807、#3773、#3794 后的图例联调起点。保留 `bar_key_opacity` 在 `offpage_paths` 前。旧版 SVG 回放 10/10，逆序 8/10 |
| `a521f0625e08` → `818fa08483d6` | 初版真 R 36 项通过，另 6 个探针中 3 个误拒。保留面板文字升降量，其余按全图实际绘制顺序取文字。复核 99 个字项和 30 个损坏对照 |
| `d512a08f238c` | #3788 与图例合用，保留 1671 个向量。前一版真 R 24 项通过，文字顺序修正后另核底图例往返 |
| `948e860a143e` | #3790 的 `9fe2720c3`、共享键、显著性线与 `PanelSpan`。面板和图例夹具分别复制，避免变异用例互相改值。真 R 43 项、模型 2473 项、网页 1801 项。两轮网页一度超时，降低并发负载后按原 5 秒通过 |
| `d192e2db51f5` | #3792 的轴和多色块偏移。真 R 353 项，模型 1968 项，网页 1870 项，含一次超时后的原时限重跑。清单及三个 UTF-8 读取早已在正式 `f4d564ef4` |
| `9378c0806abe` → `ac5dd11586b3` | 第三批统计图、注释与字形。前一笔是按来源分拆的中间状态，没有单测这一棵树。后一笔只改纸外箭翼和实心填色，仍可复现隐藏后的文字误计 |
| `8e6af4ce0949` | 按实际拆出的文字数取度量。真 R 本批 42 项和交叉 40 项，另有隐藏 3 项、单例 1 项、箭翼 5 项。1810 个向量，模型及旧档等 2634 项，网页 1911 项，定向 TypeScript 检查通过。四份护栏 389 过，4 项缺预建桌面包跳过。未跑 Windows |
| `c7caa2ef1d50`、`eb697b210625` | 分别收录已执行的同名注释回归、箭翼和无箭头线对照。只撤回 `8e6af4ce0949` 中的计数一行，新增回归会在预检失败 |

## 材料目录

- [R1](lines-bars/3771/README.md) 和 [R3](lines-bars/3773/README.md) 分别收录 54 份和 59 份手测输入，含旧失败与历史依赖。`earlier` 另收录 R0、R0b 和 R2 自造案例的生成器与手测程序，对应 #3758、#3763、#3762。
- [R4 图例](r4/3787/README.md)、[轴和主题](r4/3792/README.md)、[公式读取试验](r4/3792/formula/README.md)。公式增量只适用于旧轴与 #3805 的隔离底本。公式内容写回、同字号图题的间距及多行接口冲突仍未解决。
- [R6 三批手测](r6/README.md) 共 62 份，含 51 次往返、8 份预期拒绝和 3 份当时未过的原稿。默认设备缺中文字体、翻转反向矩形和对数无穷边的原结果与替代样本分列。补充并排图在 [figures](r6/figures)。
- `studies` 按 21 组保留 404 份交叉输入及 `spec.json`。其中有重复对照。每份 `sha` 指向同目录的 `figure.R`，`expected` 是当时的预期，不能当作实际通过记录。相对路径 CSV 随 `r3/fixed-3` 收录。
- `probes/bars` 含同类缺失行、交错点和翻转。用 `Rscript --vanilla` 运行 `rows49.R` 可看构建行和实际绘制行。`grid50.R`、`places50.R` 各取旧版和候选的 `src/tavotto/resources/chart_r` 两个目录。两个旧档程序还需要用当时的反证生成 `j49baseline` 和 `j49gaps`，路径绑定的旧文档没有上传。
- `probes/boxes` 有 3 份纵向、3 份横向及短须与零长分离对照。零长平头线的 CSS 初值已在 #3792 修正。极短非零须在 0.05 pt 两侧的舍入问题仍见 [#3790](https://github.com/Tavotto/Tavotto/pull/3790#issuecomment-8277564793)。
- `probes/multi` 有四图、七轮独立设备复查。`legendSequence.R` 保留旧失败，`legendWide.R` 只改两项观测以分离统计样式问题。`probes/arrows` 保留填色与边界测量程序。`probes/picking` 是 #3793 的普通点选对照，未改点选。
- `probes/paper` 收录 2 份由 `331d4d919` 生成的可编辑 SVG 及旧档回放程序。对应 `A` 变量指向此子目录。
- `probes/text` 保留图例、题注和隐藏注释的 7 组测量材料。前 6 组来自原始真 R 图，另一组来自隐藏第二条注释后的副本。只保存自造输入、独立的事实值、SVG 和校验用的顺序数据。`test_hidden53.py` 用来重现旧误拒，`test_hidden53green.py` 验证分别隐藏第一个、第二个或全部再恢复。

## 核对与复用

在本目录用 `sha256sum -c SHA256SUMS` 校验所有材料。每一批 R6 的校验表在对应子目录核对。`originals.json` 保留整理时去掉行尾空格或多余末尾空行的原文，含原字节摘要以及对应的一份旧编辑描述。要取某一条的历史字节，用该相对路径在表中取 `source` 字段再按 UTF-8 编码。公式补丁的 15 个空上下文行另在其说明中记载。

以下是复用入口。先用独立检出准备好对应代码、字体、Python 与真 R 依赖。旧程序会在工作目录或样本旁生成副本和设备输出，须在单独的空白目录中使用材料副本。旧版脚本中的目录变量和给定的历史版本是当轮运行条件，整理后未重新执行这些命令。不要把所有诊断程序当作一组常规 pytest 用例。

例如，核对文字测量时，在综合分支的代码根目录执行下列命令，`$KIT` 指向材料副本的 `wip` 目录。

```sh
export A="$KIT/probes/text"
export W="$A"
export PYTHONPATH="$PWD:$PWD/src:$KIT"
export TAVOTTO_NO_TELEMETRY=1
export TAVOTTO_WORKER_PYTHON="$(command -v python)"
export folder="$(mktemp -d)"
python "$A/readback53.py"
python -m pytest -q "$A/test_hidden53green.py"
```

也可在 `eb697b210625` 直接选取这三个测试文件。最后一份只选择新增方法即可。

```sh
python -m pytest -q tests/test_wingtip30.py tests/test_bare_lines31.py
python -m pytest -q tests/test_chartdoc_r_statistical_visibility.py -k test_hidden_annotation_does_not_consume_the_first_legend_word
```

恢复时依维护者的最新安排。先收尾 #3807、#3773、#3794，随后由维护者更新 `feat/r-chart-next`。下一层原顺序为 #3787、#3788、#3790、#3792、#3796。当前没有同步通知生效。
