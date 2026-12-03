# 新手引导舞台的示例项目模板

每个子目录是一份示例项目在某一刻的完整状态，新手引导右侧的舞台在精修、助手、导出三站对它的副本跑真引擎：

| 模板 | 哪一刻 |
| --- | --- |
| `line_band` / `scatter_fit` / `points_mean` / `box_points` | 数据路：用这种画法刚建好可编辑图 |
| `script` | 脚本路：示例脚本 `fig1_kinetics.py` 刚跑完、图刚放进画布 |

内容是随包的 `kinetics.csv`、出图脚本、注册表、画布文档与图的快照（`tavottofile/`）。

`POST /api/onboarding-stage/open` 把其中一份复制到 `<data_dir>/onboarding_stage/<模板>-<短 id>/kinetics/` 再打开
（每个引导窗口一份；不设默认项目、不进最近列表）；包内这份只读、从不修改。模板名的闭集与复制规则在
`src/tavotto/engine/onboardingstage.py`。
