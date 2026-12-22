# ADR 0084：探路调用是首开证据——`glob` / `listdir` / `exists` 只在脚本目录找得到时，先问运行目录

日期：2026-09-26 · 状态：**Accepted**
相关：[0047 safe 档的项目级工作目录](0047-safe-profile-project-workdir.md)（「不扩回退」「不自动切换」原样成立）、
[0057 首开的一次确认](0057-first-open-environment-and-workdir.md) §三（本 ADR 给它的证据表加一类、结论表加一档）

## 问题

用户实报（2026-09-26，Tavotto Beta 0.17.0）：打开一个分析脚本，界面只显示脚本自己打印的一句
「当前目录下找不到数据文件」，而脚本同目录下确实有它要找的几个轨迹文件。用户以为「Tavotto 不懂通配符」。
（下文的文件名是保留形状的中性替身：相对 glob、带通配符与字符类，形如 `run-*-*[Ll]ongrun.traj`。）

根因不在通配符：脚本里的 `glob.glob('run-*-*[Ll]ongrun.traj')` 是**相对 cwd** 的，
safe worker 默认的 cwd 是会话沙盒（空目录），glob 回空列表，脚本按自己的逻辑 `exit()`。相对路径只读
回退只包了四个**打开**入口（`builtins.open` / `io.open` / 3.10 的 `Path.open` / numpy `DataSource.open`），
ADR 0047 明确不把它扩到 `exists` / `glob`（救不回 C++ 读取器——这个脚本接下来正是交给 ovito 的
`import_file`）。根治是「在脚本目录里运行」（ADR 0047），首开的确认（ADR 0057 §三）本来就是把用户
带到这个开关前的那一道门——但它的证据只认「像相对数据路径的字符串常量」，**glob 模式被明文排除**
（「动态的一律不算」），于是这个脚本的证据是 `none`，首开不问，沙盒里跑，一张图都不画。

同一家族（在沙盒 cwd 下同样看到空目录、同样没有证据或证据被误判）：

| 调用 | 旧证据 | 沙盒里 |
| --- | --- | --- |
| `glob.glob("x-*.csv")` / `iglob` / `Path("d").glob` / `rglob` | 不算（glob 模式） | 空列表 |
| `os.listdir()` / `os.scandir(".")` / `os.walk("runs")` / `Path().iterdir()` | 不算（没有字面量 / 不像数据路径） | 空或 `FileNotFoundError` |
| `os.path.exists("1/run.traj")` / `isfile` / `isdir` / `getsize` / `Path("x").exists()` | 字面量在脚本目录找得到 → `default_ok`（**误判**：回退救得回 `open`，救不回 `exists`） | `False` |
| `import_file("x.traj")`（ovito，C++ 读取器） | 同上，`default_ok`（误判） | 读不到 |

ADR 0047 背景里那九个 ovito 脚本（`exists` + `glob` + `import_file`）正是后两行——它们在首开时也不会被问。

## 裁决

### 一、探路调用算证据（`databinding.probe_literals`）

静态识别这几类调用、**只认字符串常量**的相对目标（绝对路径、`~`、f-string / `%` 模板、变量、
`Path(__file__)` 起算的一律不算——说不出话）：

* `path`：`exists` / `lexists` / `isfile` / `isdir` / `getsize` / `getmtime` / `stat` / `lstat` / `import_file` 的第一个实参；
  `Path(<常量>)` 上的 `exists()` / `is_file()` / `is_dir()` / `stat()` / `lstat()`；
* `dir`：`listdir` / `scandir` / `walk`（不带实参 = `.`）；`Path(<常量>).iterdir()`；
* `glob`：`glob.glob` / `glob.iglob` / `from glob import glob`（不认别的对象的 `.glob()`）；`Path(<常量>).glob` / `rglob`
  （拼成 `d/*.x` / `d/**/*.x`）；`Path.cwd()` / `Path()` 起算的等价于 `.`。

**改变「看哪」的实参要么照做、要么不判**（Codex 评 #673 P2）：`glob(…, root_dir='data')` 的常量相对 `root_dir`
拼进目标（`data/*.csv`），`recursive` / `include_hidden` 的常量开关进匹配语义；`listdir(path=…)` /
`walk(top=…)` / `exists(path=…)` 的关键字形式照认。动态或绝对的 `root_dir`、动态开关、认不出的关键字
（`dir_fd=`、`case_sensitive=`）一律不判——拿另一条路径去判比不判更坏。

`listdir()` / `listdir(".")` / `Path().iterdir()` 列的是 cwd 本身、不指名任何东西，在哪个候选下都「存在」：
它只记在脚本目录那档（产品的默认假设，与只读回退、终端里 `python fig.py` 同一个），否则任何不在项目根上的
脚本 `listdir()` 一下就成了歧义（QA PATH-06 的形状）。其余每个目标在「脚本目录」与「项目根」下各判一次
`found` / `missing` / `outside` / `unjudged`：路径是否存在、目录是否存在、glob 是否至少匹配一个**项目内**的条目。
**项目外不看**：目标（glob 取第一个通配段之前的固定前缀）按 realpath 落到项目根之外时直接记 `outside`，
不列目录、不 stat——与 `_lookup` 同一条纪律（Codex 评 #459 P1）。

glob **不用 stdlib 展开再事后过滤**（Codex 评 #673 P1）：`*/*.dat` 的通配段匹配到一条指向项目外的软链接时，
`glob.iglob` 会先把项目外那个目录列完才吐出匹配，`within` 过滤已经晚了；它的匹配数上限也管不住一个没有匹配的
`**` 走完整棵树。`_glob_hit` 自己走：按 `fnmatch`（与 glob 模块同一套匹配语义），每进一个目录之前按 realpath
判在不在项目里，同一个真实目录只列一次、同一段上只展开一次（软链接环不打转），预算按**看过的目录条目**
计（`MAX_GLOB_SCAN`），一次 `evidence()` 的全部模式、两个候选**合用一份**（按模式各给一份的话，64 个模式 × 2 个
候选又是几十万条）——用完还没答案记 `unjudged`，不说话。

### 二、结论多一档 `script_parent`，首开多一种理由 `script_dir_evidence`

探路目标只在脚本目录找得到 → `script_parent`；只在项目根 → `project_root`；两处都有 → `ambiguous`；
一处都找不到 → **不说话**，结论与没有探路调用时逐字相同。与打开类字面量的结论合并：同指一个目录
（或打开类没说话）听探路的；指向不同目录 → `ambiguous`（机器不挑）。脚本就在项目根（`same_dir`）
时两个候选是同一个目录，结论是 `script_parent`。

`workdir.decision_for` 对 `script_parent` 抛同一个 `workdir_confirmation_required`，`reason =
script_dir_evidence`、`recommended = project`（脚本所在目录）。选项的 `found` 列上探路目标（glob 模式原样），
**沙盒那档不列**——回退救不回它们，列上就是在确认框里说假话。载荷多一个 `probes` 字段（老前端忽略）。
桌面确认框、MCP 的 `recovery`、HTTP 的 `PATCH /api/engine/workdir` 都是既有的同一条路，只多一句文案。

### 三、运行时证据（2026-10-22，#1254）

静态探测只认**写在调用里的字符串常量**。目标是参数时（`def read_parts(pattern): glob.glob(pattern)`）它认不出，首开不问，
脚本在沙盒里 `glob` 回空、继续往下走，最后死在下游（`x and y must have same first dimension`）——错误是对的，
但诊断卡上看不出是输入没找到，也没有把用户带到「在脚本目录里运行」（Guardian CG-07 的 `glob_dir` 写法发现）。

补一条**运行时**的证据，口径与上面逐条一致，且**只诊断、不改结果**：

* 沙盒会话里 worker 记下「沙盒 cwd 下落空的相对探路调用」（`glob` 回空 / `listdir` 目录不存在 / `exists` 为假……），
  只记问了什么，所有返回值原样；cwd 已是脚本目录 / 项目根的会话不装这层；
* 失败 / 没出图时，父进程用**同一把尺子**（`databinding._probe_hit`）按脚本目录再判，至少一条找得到才出引导；
* 引导挂在错误的 `workdir_hint` 上，载荷与首开确认框同形（`script_dir_evidence`、推荐 `project`）。**它不是 `confirmation`**
  ——后者是「起会话前先答」的门，所有入口见到都会停下；这里脚本已经跑过了，只补一句话。不新增错误码。

C++ 读取器（pyarrow 的 `read_table` 等，打开不经 Python 层）失败时，`extra.enoent` 点名的相对路径同样是一条运行时证据：
在脚本目录里找得到就出同一份引导（#1253 的真实场景：数据就在脚本目录，沙盒 cwd 下读不到）。不放宽 ADR 0110 的 `native_miss`。
前端不论错误码，凡有 `workdir_hint` 都复用既有的 `WorkdirChooseButton`（确认框 = 首开那一个）。

build **成功**但图是空的（沙盒里 glob 回空，`plot([])` 不报错）是这一类里最糟的形态——静默的错误结果。同一份证据随成功的渲染响应与试运行结果
挂 `workdir_hint`（成功路径只认 `glob` 一类，不认 `exists` / `isdir`，避免先判再建的常规脚本被误提示）；界面走通知轨的胶囊。出图结果与状态码不变。

不变：不扩回退、不自动切换；`listdir()` / `iterdir()` 列 cwd 本身不记（脚本目录里恒有东西，说明不了什么）；
`os.scandir` 的迭代器不包（只记目录不存在）；项目外不看。看护 `tests/test_runtime_probe_hint.py`。

## 不做的事

* **不扩回退到 `exists` / `glob` / `listdir`**（ADR 0047 原样）：C++ 读取器照样读不到，只会让脚本「以为」数据在。
* **不自动切到脚本目录**（ADR 0047 / 0057 原样）：那是用户项目里的写入边界，问一次、记一次；用户选「继续沙盒」
  就在沙盒里跑，盲区如实保留（`no_figures_captured` 那条既有路径仍然可见）。
* 不执行脚本、不猜拼出来的路径（`os.path.join("d", "x")`、f-string）——那时仍是 `none` / `unknown`，与今天一样。
* 探路目标**不进数据绑定修订**（`binding_for`，ADR 0070）：glob 匹配到的文件集合变了不会让准备计划作废；
  数据身份仍由执行时的输入观察器按实际打开的文件记（`InputObserver`）。
* 不处理脚本里的 `input()`：这次实报的脚本在 glob 之后还会 `input()` 要用户选文件编号——那是另一个问题
  （worker 没有交互终端），不在本 ADR。

## 代价

「宽」的代价是多问一次：`exists` / `glob` 同名的别的调用（`import_file` 若是别的库的纯 Python 读取器）会让
这个项目首开多一个确认框，选错了也不会画错数据（只是 cwd 不同）。「窄」的代价是本次实报：一张图都画不出来、
界面只有脚本自己的一句「找不到文件」。

## 看护

`tests/test_databinding.py`（探路识别的正反例表、实报形状在中文空格路径下判 `script_parent`、脚本在项目根、
`exists` 不再误判 `default_ok`、glob 匹配位置决定结论与「哪儿都没有就不说话」、与打开类字面量冲突即歧义、
项目外不列目录）；`tests/test_first_open_workdir.py`（`pool.get()` 不起进程就回 `script_dir_evidence` + 推荐
`project`、沙盒档不列探路目标；真 worker：先问 → 选沙盒仍零张图 → 选推荐档出图、savefig 不落盘）；
`tests/test_workdir_mode.py` / `tests/test_zero_capture.py` 的沙盒盲区用例改为「决定了沙盒之后」；
`tests/test_first_open_paths_d1.py` 的 PATH-06（先探路再读）从「沙盒里零张图」改为「先问 → 选沙盒仍零张图 →
选推荐档全序列 = 真值」；`web/src/components/WorkdirConfirmDialog.test.tsx`
（新理由的文案与预选）。

## 修订（2026-12-21，维护者在 Desk 卡 c-65687061b2 批准）：两处 `glob` 命中**不同**的文件时，默认脚本目录、不问

### 起因

新手夜跑 data-elsewhere 任务（12-15 / 17 / 18 / 20 四晚都出现）：脚本在 `analysis/plot_growth.py`，里面
`glob.glob("*.csv")` 读旁边的生长曲线数据；项目根下另有一份无关的 csv。按本 ADR §二，探路目标在脚本目录与项目根下
**都**找得到 → `ambiguous`，首开弹「在哪个目录运行？」，两个选项都写「找得到 `*.csv`」，新用户无从判断。实际上两处命中的
是**不同的文件**：只有脚本目录里那一份是脚本要的，选项目根只会读到一份无关的表。

### 改了什么

§二里「两处都有 → `ambiguous`」拆成两种：

* 两处命中**同一份文件**（同相对名、同内容），或有任何一个两处都找得到的目标**不是 glob**（`exists` / `listdir` 这类），
  或命中的集合判不出（预算用完、单处命中超过 `databinding.MAX_TIE_FILES` = 64 条）→ **不变**，仍是 `ambiguous`，照旧问。
* 两处都找得到的**每一个**目标都是 glob，且每个 glob 在两处命中的文件集合（相对名 + 内容）都不同，同时打开类字面量没有
  冲突（没有 `conflicts`、打开类结论是 `none` / `unknown` / `default_ok`）→ 新结论
  `script_parent_preferred`：**默认用脚本所在目录，不问**。

`workdir.decision_for` 对这个结论回 `needs_confirmation = False`、`mode = project`、`auto_choice = probe_tiebreak`，仍然
**只读**；`workdir.resolve_mode`（起会话前的那道门）把它记成项目级派生默认（`workdir_runtime_evidence` 记录带
`reason = probe_tiebreak`），此后 `mode_for` 是脚本目录、`decided` 仍为假、`grant_for.implied_by = "probe_tiebreak"`。
这是 `workdir.IMPLIED_BY` 的第三个成员，与运行时证据（ADR 0047 2026-11-11 修订）同一种记账，准备计划按
`implied_grant_absorbable` 就地吸收，用户不用再点一次。载荷、`candidates`、诊断包里「两处都找得到」的事实**原样保留**。

### 为什么

* **与 ADR 0107 §二同口径**：那里已经裁定「用户自己的 Python」在没决定过时默认在脚本目录里跑——脚本旁边的数据归脚本，
  和终端里 `cd 脚本目录 && python fig.py` 一致；本修订只是把同一个默认用在「两处命中的是不同文件」这一个形状上。
* **产品原则**：新用户不该被问一个他无法判断的问题；两个选项的说明一字不差，问了也不是在要信息，而是在把责任推给用户。
* **风险档不变**：守卫、savefig 捕获不落盘、写回事务一字不动，变的只是 cwd（与 ADR 0107 §二、ADR 0047 运行时证据同档）。
  可撤销：渲染环境里选沙盒 = 一次决定（`decided`），从此不再自动。

### 不变的边界

* 「机器不替用户裁决」仍然成立的地方照旧问：两处同名**同内容**以外的任何歧义——字面量同名不同值（`conflicts`）、
  脚本目录与项目根各有一半打开类数据、`exists` / `listdir` 两处都在、glob 集合判不出。
* 只有项目根命中 → `project_root`、只有脚本目录命中 → `script_parent`（用户自己的 Python 时不问，其余照旧问）——都不变。
* 用户决定过（含沙盒）一律照他的，不触发。
* 记录是**项目级**的（与运行时证据一致）：之后同项目里别的脚本在未决定时也是脚本目录（每个脚本各用自己的目录）。

### 看护

`tests/test_databinding.py`（夜跑 data-elsewhere 形状判 `script_parent_preferred`；同名不同内容算不同集合；同一份文件、
一个目标说不清、非 glob 目标、字面量冲突、命中过多各自仍是 `ambiguous`）；`tests/test_first_open_workdir.py`
（`decision_for` 不问且只读、`resolve_mode` 记 `probe_tiebreak` 派生默认、选过沙盒不触发、同一份文件仍问、只在项目根仍推荐项目根、
准备计划可吸收这份授权变化）。
