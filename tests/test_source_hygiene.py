"""源码卫生：文本源文件里不许出现字面 NUL 字节。

为什么值得一条用例看着：git 判定二进制的依据就是「前 8000 字节里有没有
NUL」。一个字面 NUL 混进 .ts 里，编译器与测试全都照常绿灯（它在语法上
就是一个合法的字符串字符），唯一的症状是 `git diff` / `git log -p` / PR
页面从此对这个文件**只显示 `Binary files … differ`**——文件还在版本控制
里，却再也没人能审查它的改动，而且并发修改会撞出无法自动合并的冲突。

真实事故：`web/src/store/documentStore.ts` 里 `p.path.join('\\u0000')` 的
分隔符被写成了字面 NUL 而不是转义，于是这个承载撤销防线与自动保存的文件
在历次 PR 里一次都没能以 diff 形式被人看过。需要 NUL 当分隔符是完全正当
的，写成转义即可，运行时逐位相同。
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

#: 按扩展名认「文本源文件」。二进制资产（图标 / 字体 / 测试用的 PDF）不在此列。
TEXT_SUFFIXES = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".cjs",
    ".rs",
    ".json",
    ".jsonc",
    ".md",
    ".css",
    ".html",
    ".yml",
    ".yaml",
    ".toml",
    ".sh",
    ".nsi",
    ".spec",
}


def _tracked_text_files() -> list[Path]:
    """git 记录在案的文本源文件。用 git ls-files 而不是 rglob——

    后者会把 node_modules / .venv / target / dist 这些体量巨大的产物一起扫进来，
    既慢又会因为别人的依赖里有二进制而误报。
    """
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    ).stdout
    return [
        ROOT / name
        for name in out.split("\0")
        if name and Path(name).suffix.lower() in TEXT_SUFFIXES
    ]


def test_no_literal_nul_in_text_sources() -> None:
    offenders = []
    for path in _tracked_text_files():
        try:
            data = path.read_bytes()
        except OSError:  # 文件已被删除但索引还没更新
            continue
        if b"\0" in data:
            at = data.index(b"\0")
            line = data[:at].count(b"\n") + 1
            offenders.append(f"{path.relative_to(ROOT)}:{line}")
    assert not offenders, (
        "这些文本源文件里有字面 NUL 字节，git 会把它们当二进制、"
        "从此无法 diff 审查（需要 NUL 当值时请写成 '\\u0000' 转义）：\n  " + "\n  ".join(offenders)
    )


def test_no_venv_or_self_referential_symlink_is_tracked() -> None:
    """版本库里不许有 `.venv`，也不许有**指向仓库内部的绝对路径符号链接**。

    真实事故（2026-08-19 ~ 20，两天内两次）：`.venv` 被误提交成一个 mode 120000
    的符号链接，内容是它自己的绝对路径。`.gitignore` 当时写的是 `.venv/`
    ——**带斜杠只匹配目录**，挡不住这个符号链接文件。

    后果不是「仓库里多个没用的文件」，而是 git 会在 `stash pop`、`checkout`、
    目录改名这些**普通操作**里忠实地把它恢复回来，**当场顶掉开发者真正的
    venv**，然后 `.venv/bin/python` 报 "too many levels of symbolic links"。
    第一次是 stash pop 触发的，第二次是把检出目录改名触发的。

    绝对路径的符号链接进版本库一律是错的：它在别人机器上必然指向不存在的地方，
    而在原作者机器上则可能自引用。
    """
    out = subprocess.run(
        ["git", "ls-files", "-s"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    ).stdout

    offenders = []
    for line in out.splitlines():
        meta, _, name = line.partition("\t")
        mode = meta.split()[0]
        if name in (".venv", "venv") or name.endswith("/.venv"):
            offenders.append(f"{name}（虚拟环境不该进版本库）")
            continue
        if mode != "120000":  # 只有符号链接需要再查内容
            continue
        try:
            target = (ROOT / name).readlink()
        except OSError:
            continue
        if target.is_absolute():
            offenders.append(f"{name} → {target}（绝对路径符号链接）")

    assert not offenders, (
        "这些条目会在别人机器上（或改名/stash 之后）指向错误的位置：\n  " + "\n  ".join(offenders)
    )


def test_no_launcher_leaves_a_child_pipe_undrained():
    """开了 `stdout=PIPE` 就必须读它，否则应用会在 64 KiB 之后整个卡死。

    2026-08-22 实测（soak 第一次真正跑起来时发现）：`soak.py` 用
    `stdout=PIPE` 起应用却一次都不读，日志写满管道缓冲之后，应用**下一次
    写日志永久阻塞**——而 `logging` 的 handler 锁在它手里，于是每个请求线程
    都堵在 `acquire` 上，`/api/version` 都不再应答。

    症状极具误导性：看上去像**产品死锁**（8 个线程 futex_wait + 1 个
    pipe_write），我一度就是这么判断的。py-spy 的栈才指到 `logging.emit`。
    两次独立运行都确定性地停在第 160 轮——正是日志量填满缓冲的那一刻。

    判据要求二选一：**要么不开 PIPE**（落文件或 DEVNULL），**要么真的读**。
    这四个脚本的诊断本来就走数据目录里的 `app.log`，所以一律落文件——比
    DEVNULL 还多留一份启动期 traceback（那些进不了 app.log）。
    """
    # 没有例外。U02 spike 的 render child 客户端曾是唯一的一个（行协议、专门读线程排空）；U07 把它收编进
    # `src/tavotto/rendercore/renderhost.py`（`src/` 不在本判据范围内，它的「真的在并发排空」由
    # `tests/test_rendercore_renderchild.py::test_reader_drains_more_than_a_pipe_buffer_while_the_child_runs`
    # 动态证），scripts/ 里再出现 `stdout=PIPE` 就是新的启动器写错了，不该再有第二个例外。
    offenders = []
    for path in sorted((ROOT / "scripts").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        src = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        # **不再接受「文件里某处读过 proc.stdout」当作排空。** Codex 在 #58 上
        # 指出：`smoke_app.py` 读它是在 `proc.wait()` **之后**，而那正是同一个
        # 死锁——应用写满缓冲 → 阻塞在写日志 → `/api/shutdown` 不应答 →
        # `wait()` 超时 → terminate/kill → 冒烟报「强制停止」，症状指向
        # 「关不干净」，与真实原因毫不相干。
        #
        # 「排空是不是与子进程并发」静态证不了，所以判据换成更简单也更硬的一条：
        # 这些启动器**根本不需要**流式读子进程输出（诊断走 app.log 与落盘的
        # server-stdout.log），那就不许开这个管道。
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "Popen"):
                continue
            kws = {k.arg: ast.unparse(k.value) for k in node.keywords if k.arg}
            # **两个流都要看。** 子进程有 stdout 和 stderr 两条出路，任一条是
            # 没人读的 PIPE 都会以同样的方式把它堵死——`stdout=<文件>,
            # stderr=PIPE` 照样死锁。上一版只检查 stdout，Codex 在 #58 上指出
            # 的正是这个：判据只钉了一条腿。
            # `stderr=STDOUT` 是合并进 stdout，不额外开管道，所以不算。
            for stream in ("stdout", "stderr"):
                val = kws.get(stream, "")
                if "PIPE" not in val:
                    continue  # 落文件 / DEVNULL / STDOUT / 继承，都不会填满缓冲
                offenders.append(
                    f"{path.relative_to(ROOT)}:{node.lineno} {stream}=PIPE"
                    "——启动器一律落文件或 DEVNULL；「稍后再读」不算排空"
                )
    assert not offenders, (
        "这些子进程的输出管道开了却没人读，写满 64 KiB 之后应用会卡死在写日志上：\n  "
        + "\n  ".join(offenders)
    )


def test_windows_bound_subprocesses_pin_their_decoding():
    """跑在 Windows CI 上的 subprocess 必须显式指定 encoding。

    不指定的话 `text=True` 用系统默认（Windows 上是 cp1252 / 中文机器是
    cp936）解码子进程输出。我们的 CLI 与脚本大量输出中文，于是读线程当场
    `UnicodeDecodeError` 并死掉——而 `returncode` 不经解码，照样拿得到，
    **用例继续绿**。代价是 `out.stdout` / `out.stderr` 变成空的：那条断言
    一旦真的失败，它的报错信息也是空的。**一个恰好在你需要它时失灵的诊断。**

    2026-08-22 实测：main 上 Windows 腿每次都打这段 traceback
    （`charmap codec can't decode byte 0x8d`），来自
    `test_ci_tooling.py` 跑 `lab_preflight.py --help`（帮助文本是中文）。
    而**同一个仓库的 `test_ci_qualification.py` 对同一个脚本早就写对了**
    ——修了一处没扫其余，所以这条判据按范围扫，不逐个盯。

    范围只收「会在 Windows 上跑」的：`tests/`（backend 的 windows 腿）与两个
    冒烟脚本（windows-exe-smoke）。`scripts/ci/` 的实验室脚本只跑 Linux，
    那里 `text=True` 没有这个问题，硬要求它们也写等于给噪音加噪音。
    """
    scope = sorted(ROOT.joinpath("tests").rglob("*.py")) + [
        ROOT / "scripts" / "smoke_app.py",
        ROOT / "scripts" / "smoke_desktop.py",
    ]
    offenders = []
    for path in scope:
        if "__pycache__" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "attr", getattr(node.func, "id", "")) or ""
            if name not in ("run", "Popen", "check_output"):
                continue
            kw = {k.arg for k in node.keywords}
            # `**cfg` 展开（keyword.arg is None）静态判不出里面有没有 encoding。
            # `test_compat_runner` 就是这么传的（`**self._DECODE`），而它本来
            # 就是对的——把它判成违规，是判据问错了问题：要问的不是「有没有
            # `encoding=` 这个字面关键字」，是「这个调用最终有没有设上编码」。
            # 判不出就**不判**，并把这个盲点写在明处，别假装覆盖到了。
            if any(k.arg is None for k in node.keywords):
                continue
            # **文本模式由 Python 的真实触发条件决定，不由关键字有无或函数名。**
            # 实测（3.13）：只给 encoding → str，只给 errors → str，
            # 裸 check_output → bytes。所以
            #   * `run(..., encoding="cp1252")` 没有 text=True 也是文本模式，
            #     照样复现那个 bug——上一版判据直接跳过它；
            #   * 裸 `check_output()` 回的是 bytes，不该被判。
            # Codex 在 #57 上指出的正是这两头。
            texty = bool({"text", "universal_newlines", "encoding", "errors"} & kw)
            if not texty:
                continue
            enc = next((k.value for k in node.keywords if k.arg == "encoding"), None)
            if enc is None:
                offenders.append(
                    f"{path.relative_to(ROOT)}:{node.lineno} {name}(...) 没给 encoding"
                )
                continue
            # **光有这个关键字不够**：`encoding=None` 就是「按系统默认」，
            # `encoding="cp1252"` 更是直接复现那个 bug。判据要问的是「解码用的
            # 是不是 UTF-8」，不是「有没有写过 encoding 这个词」——Codex 在 #57
            # 上指出的正是这个缺口。判不出的（变量、表达式）不放行，指名道姓。
            if (
                isinstance(enc, ast.Constant)
                and isinstance(enc.value, str)
                and enc.value.lower().replace("-", "") == "utf8"
            ):
                continue
            # **唯一的豁免：复现这个 bug 本身。** 那条用例必须用旧代码页才能
            # 证明「不给 utf-8 会丢掉诊断」。豁免要求同一行有 `# 复现用` 标记
            # ——不是按文件名放行，否则那个文件里往后写的每一处都跟着白拿。
            block = "\n".join(text.splitlines()[node.lineno - 1 : node.lineno + 3])
            if "复现用" in block:
                continue
            offenders.append(
                f"{path.relative_to(ROOT)}:{node.lineno} {name}(...) "
                f"encoding={ast.unparse(enc)}——必须是 utf-8 字面量"
                "（复现这个 bug 的用例请在调用处标 `# 复现用`）"
            )
    assert not offenders, (
        "这些 subprocess 在 Windows 上会用系统默认编码解码子进程输出，"
        "中文一出现就静默丢掉 stdout/stderr：\n  " + "\n  ".join(offenders)
    )


# ── 版本号：七处必须一致 ────────────────────────────────────────────

# `__version__` 是唯一权威，其余六处跟着它。列在这里的每一条都是**发布
# 产物会把版本号印出去的地方**：wheel 报一个版本、桌面壳的关于窗口报另一个，
# 用户拿不到任何提示，而排障时两边日志都「正确」。
#
# 为什么要单独一条：0.9.2 之前只有插件清单被比对过（test_codex_plugin），
# tauri.conf.json 与两个 Cargo.toml/lock 一个都没人看着。漏掉一处的表现是
# 「装完显示的版本和发布页对不上」——没有任何一步会失败。
#
# **锚点必须带包名**：`src-tauri/Cargo.lock` 里 `memoffset` 恰好也是 0.9.1，
# 按裸 `version = "..."` 找会同时命中一个第三方依赖。
_VERSION_SITES = [
    ("workerd/Cargo.toml", r'^version = "([^"]+)"'),
    ("src-tauri/Cargo.toml", r'^version = "([^"]+)"'),
    ("src-tauri/tauri.conf.json", r'"version":\s*"([^"]+)"'),
    ("codex-plugin/.codex-plugin/plugin.json", r'"version":\s*"([^"]+)"'),
    ("codex-plugin/.claude-plugin/plugin.json", r'"version":\s*"([^"]+)"'),
    ("codex-plugin/package.json", r'"version":\s*"([^"]+)"'),
    ("workerd/Cargo.lock", r'name = "tavotto-workerd"\nversion = "([^"]+)"'),
    ("src-tauri/Cargo.lock", r'name = "tavotto-desktop"\nversion = "([^"]+)"'),
    # MCP Registry 的清单：顶层一条、PyPI 包一条，两条都要跟 wheel 同一版（Registry 按它去 PyPI 验包）
    ("server.json", r'^  "version":\s*"([^"]+)"'),
    ("server.json", r'"identifier": "tavotto",\s*"version":\s*"([^"]+)"'),
]


def _product_version() -> str:
    m = re.search(
        r'__version__\s*=\s*"([^"]+)"',
        (ROOT / "src" / "tavotto" / "__init__.py").read_text(encoding="utf-8"),
    )
    assert m, "读不出 src/tavotto/__init__.py 的 __version__"
    return m.group(1)


@pytest.mark.parametrize("rel,pattern", _VERSION_SITES, ids=[r for r, _ in _VERSION_SITES])
def test_every_shipped_version_string_matches_the_product(rel, pattern):
    """**每一处会被发布产物印出来的版本号都要等于 `__version__`。**

    判据是「那个文件里那条版本号的值」，不是「文件里出现过这个字符串」。
    """
    want = _product_version()
    f = ROOT / rel
    assert f.is_file(), f"{rel} 不存在"
    m = re.search(pattern, f.read_text(encoding="utf-8"), re.M)
    assert m, f"{rel}: 按 {pattern!r} 读不出版本号——锚点过时了"
    assert m.group(1) == want, (
        f"{rel} 是 {m.group(1)}，而 __version__ 是 {want}。\n"
        "发版时漏改一处的表现是「装完显示的版本和发布页对不上」，"
        "没有任何一步会失败。"
    )


# ---------------------------------------------------------------------------
# 每个 job 都要有时间上限
# ---------------------------------------------------------------------------
def _jobs_without_timeout(text: str) -> list[str]:
    """一个 workflow 文本里「有 runs-on 却没有 timeout-minutes」的 job 名。

    不引 YAML 解析器：这份判据要能在任何环境里跑（`test_source_hygiene` 全文
    都是这个纪律），而 job 块的形状在本仓库是稳定的两空格缩进。
    """
    lines = text.splitlines()
    heads = [
        (i, m.group(1))
        for i, line in enumerate(lines)
        if (m := re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line))
    ]
    bad = []
    for n, (i, name) in enumerate(heads):
        end = heads[n + 1][0] if n + 1 < len(heads) else len(lines)
        body = "\n".join(lines[i:end])
        if "runs-on:" in body and "timeout-minutes:" not in body:
            bad.append(name)
    return bad


#: `.github/workflows/` 里的**每一个文件**，不是「每个 .yml」。
#:
#: 上一版写的是 `glob("*.yml")`，而 GitHub 同样认 `.yaml`——于是一个将来新增的
#: `foo.yaml` 里可以躺着没有上限的 job，而这条判据**照样绿**。评审（#195 P2）
#: 抓到的正是这一点，而它出现在一条**本身就是为了"别再漏掉新加的 job"而写**的
#: 守卫上：我用枚举代替了白名单，却把枚举的范围又写成了一个白名单。
#:
#: 现在扫整个目录。这比「枚举 .yml 和 .yaml 两个扩展名」更彻底——它不依赖
#: 我们对 GitHub 认哪些后缀的记忆，那份记忆正是上一版错的地方。
_WORKFLOW_DIR = ROOT / ".github" / "workflows"
_WORKFLOWS = sorted(p.name for p in _WORKFLOW_DIR.iterdir() if p.is_file())


def test_the_timeout_guard_actually_sees_some_workflows():
    """**先证明观测有效，再解释零值。**

    上面那条是参数化的：如果目录搬了家、或者 glob 一个都没匹配上，pytest 会
    生成**零个**用例，而"零个用例"在报告里和"全部通过"长得一模一样——
    一条什么都没扫的判据会安静地绿到天荒地老。
    """
    assert _WORKFLOW_DIR.is_dir(), f"{_WORKFLOW_DIR} 不在了——上面那条判据在扫空气"
    assert _WORKFLOWS, "workflows 目录是空的？那条上限判据一个文件都没扫到"


@pytest.mark.parametrize("wf", _WORKFLOWS)
def test_every_ci_job_has_a_time_limit(wf):
    """**每个 job 都必须有 `timeout-minutes`。**

    没有上限的 job 不是「跑得久一点」，是**能把合并队列堵死**：队列在等它
    应答，而它永远不应答，于是**所有** PR 都落不了地，且日志取不到
    （in_progress 的 job 没有 blob，只能整个取消，什么都不剩）。

    2026-08-28 实际发生过一次：`backend-platforms (windows-latest)` 的 pytest
    步骤挂了 **8 小时 20 分**（同一个 job 上一轮 27:57 跑完），四个 PR 全程
    卡在队列里。当时 `windows-exe-smoke` / `invariants` 这些都有上限，
    偏偏跑全套测试的那两个 backend job 没有。

    判据写成**枚举**（扫目录里每个文件的每个 job）而不是白名单，是因为
    白名单挡不住「下一个人新加一个 job」——而这个洞正是这么留下的。
    上限的值各 job 自己按实测定，这里只管「有没有」。
    """
    text = (_WORKFLOW_DIR / wf).read_text(encoding="utf-8")
    bad = _jobs_without_timeout(text)
    assert bad == [], (
        f"{wf} 里这些 job 没有 timeout-minutes: {bad}\n"
        "没有上限的 job 挂死时会堵住合并队列，而且取不到日志。"
    )


def _pnpm_action_versions(text: str) -> list[tuple[int, str]]:
    """每一处 `pnpm/action-setup` 跟的 version 值，带行号。

    两种写法都要认：同一个仓库里 `with: { version: X }` 和块式的
    `with:` / `  version: X` 并存。只认第一种就会漏掉另一种——而"漏掉的那一半"
    正是这类判据的经典失效方式。

    `(?<![-\\w])` 是必需的：紧邻的 `actions/setup-node` 带着 `node-version:`，
    不排掉它就会把 node 的版本号当成 pnpm 的读出来（量错对象）。
    """
    out: list[tuple[int, str]] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "pnpm/action-setup" not in line:
            continue
        for offset, probe in enumerate(lines[i : i + 6]):
            m = re.search(r"(?<![-\w])version:\s*['\"]?([^'\"}\s]+)", probe)
            if m:
                out.append((i + offset + 1, m.group(1)))
                break
        else:
            # 找不到 version 也要记一笔：让判据去红，而不是安静地跳过
            out.append((i + 1, ""))
    return out


_PNPM_USES = [
    (wf, ln, ver)
    for wf in _WORKFLOWS
    for ln, ver in _pnpm_action_versions((_WORKFLOW_DIR / wf).read_text(encoding="utf-8"))
]


def test_the_pnpm_pin_guard_sees_some_uses():
    """**先证明观测有效，再解释零值。**

    下面那条判据遍历的是 `_PNPM_USES`。如果哪天 action 换了名字、或者提取
    逻辑失配，这个列表会变成**空的**，而"零个用例全过"在报告里和"全部合规"
    一模一样——一条什么都没扫的判据会安静地绿下去。
    """
    assert _PNPM_USES, (
        "一处 pnpm/action-setup 都没扫到？要么 action 换了名字，要么 "
        "_pnpm_action_versions 的提取逻辑失配了——先修判据，别改期望值。"
    )


def test_pnpm_action_setup_is_pinned_to_an_exact_version():
    """**pnpm 必须钉到补丁版本，不能只写大版本。**

    `version: 11` 的意思是"给我 11 的任意版本"，GitHub 每次跑都去 npm 现查一次
    最新补丁版。于是**同一个提交，今天和明天用的工具链可能不一样**——没有人
    改过一行代码，CI 却开始红，而 diff 里什么都看不到。

    2026-09-23 官网仓库（Tavotto_website）就是这么炸的：这一行从 11.27.0 漂到
    11.27.1，`webServer` 起的进程树（`pnpm preview` → `sh` → `node astro.js`）
    不再随父进程一起死，Playwright 等它退出就永远等下去。**229 条用例其实 4 分钟
    就全跑完了**，卡的是跑完之后进程不退出，连 `142 passed` 汇总行都没打出来。
    四个 run 分别跑了 20 / 20.2 / 47.5 / 64.7 分钟，全靠手动取消才停。
    单变量实验：其他一律不动，只把 pnpm 钉回 11.27.0 → 6.1 分钟 success。

    产品仓库当时没被咬到，是因为 `web/playwright.config.ts` 不共用 webServer、
    每个用例自起后端——**那是运气，不是设计**。写法上的暴露面完全相同。

    这里只管"钉没钉死"和"是不是同一个值"，不管钉的是哪个版本：版本由人按
    实测选，判据只负责挡住"又写回大版本"和"只改了一半"。
    """
    loose = [
        f"{wf}:{ln} → {ver or '(没找到 version)'}"
        for wf, ln, ver in _PNPM_USES
        if not re.fullmatch(r"\d+\.\d+\.\d+", ver)
    ]
    assert loose == [], (
        "这些 pnpm/action-setup 没有钉到确切的补丁版本:\n  "
        + "\n  ".join(loose)
        + "\n只写大版本 = 工具链每天都可能变，而 diff 里看不出来。"
    )


def test_every_pnpm_pin_is_the_same_version():
    """**十处要一起动。**

    钉死解决了"工具链自己会变"，但换来一个新问题：升级时要改十处。只改一半
    比全旧更糟——两个 job 用不同的 pnpm，撞出来的毛病只在其中一条腿上发作，
    而两边的 diff 看起来都"改对了"。
    """
    versions = {ver for _, _, ver in _PNPM_USES}
    assert len(versions) == 1, f"仓库里同时存在多个 pnpm 版本: {sorted(versions)}\n" + "\n".join(
        f"  {wf}:{ln} → {ver}" for wf, ln, ver in _PNPM_USES
    )


# ---------------------------------------------------------------------------
# 文本方式读写文件必须写明 encoding（错题本 L-010，#2528）
# ---------------------------------------------------------------------------
# 不写就按系统默认编码走：macOS / Linux 是 UTF-8，永远绿；托管的 Windows runner 是
# cp1252，读写中文当场抛 UnicodeDecodeError / UnicodeEncodeError，要到合并组才红。
#
# 不用 ruff 的 PLW1514：它是 preview 规则（开 `--preview` 会连带改变现有规则族的行为，
# ruff 版本又是区间而非钉死），而且只认推得出类型的接收者，`x.path.read_text()`
# 这类会放过。这里按方法名与实参形状判；判不出的（`**kwargs`、模式是变量）就不判。

_ENCODING_SCOPE = ("src", "scripts", "tests")
#: CompatBench 语料模拟用户自己的脚本，写法是题目内容（同 ruff 的排版豁免），不按我们的规矩要求。
_ENCODING_USER_SCRIPTS = "tests/compat/cases/"

#: 同一调用里写这个注释并给出理由，才能保留系统默认编码。
_ENCODING_EXEMPT = re.compile(r"#\s*encoding-guard:\s*\S")

#: 存量登记：文件 → 处数。只拦新增，旧写法不要求回头改。由本文件的 `--write` 生成，不手写。
_ENCODING_BASELINE = ROOT / "tests" / "encoding_baseline.json"

#: 名字 → (mode 的位置, encoding 的位置, 缺省模式是不是二进制)
_OPENERS = {
    "open": (1, 3, False),
    "fdopen": (1, 3, False),
    "NamedTemporaryFile": (0, 2, True),
    "TemporaryFile": (0, 2, True),
    "SpooledTemporaryFile": (1, 3, True),
}
#: 名字 → encoding 的位置。这些一定是文本。
_ALWAYS_TEXT = {
    "TextIOWrapper": 1,
    "FileHandler": 2,
    "RotatingFileHandler": 4,
    "TimedRotatingFileHandler": 4,
}
#: `模块.open` 里语义等同内置 open 的；压缩模块缺省二进制。其余 `模块.open`
#: （os / zipfile / webbrowser / Image …）靠「第一个实参不像模式串」排除。
_BUILTIN_LIKE_MODULES = {"io", "builtins", "codecs"}
_COMPRESSION_MODULES = {"gzip", "bz2", "lzma"}
#: 这些 `模块.open` 第一个实参可以省（`pymupdf.open()` 是新建 PDF），不能当成 `Path.open()`。
_NON_PATH_OPEN_MODULES = {"os", "zipfile", "webbrowser", "Image", "pymupdf", "fitz"}
_PATH_OPEN_KEYWORDS = {"mode", "buffering", "encoding", "errors", "newline"}
_MODE = re.compile(r"(?=.*[rwxa])[rwxabt+]{1,4}")


def _text_call_missing_encoding(node: ast.Call) -> str | None:
    """这次调用是「文本方式读写且没写 encoding」就返回它的名字，否则 None。"""
    func = node.func
    if isinstance(func, ast.Name):
        name, owner = func.id, None
    elif isinstance(func, ast.Attribute):
        name = func.attr
        owner = func.value.id if isinstance(func.value, ast.Name) else ""
    else:
        return None

    args = node.args
    kwargs = {k.arg: k.value for k in node.keywords}
    if None in kwargs or any(isinstance(a, ast.Starred) for a in args):
        return None
    encoding = kwargs.get("encoding")

    def missing(position: int) -> str | None:
        value = encoding
        if value is None and len(args) > position:
            value = args[position]
        if value is None or (isinstance(value, ast.Constant) and value.value is None):
            return name
        return None

    def mode_at(position: int) -> ast.expr | None:
        return args[position] if len(args) > position else kwargs.get("mode")

    def is_text(mode: ast.expr | None, default_binary: bool) -> bool:
        if mode is None:
            return not default_binary
        if not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)):
            return False  # 模式是变量或表达式：静态判不出
        return "b" not in mode.value

    if owner is not None and name in ("read_text", "write_text"):
        position = 0 if name == "read_text" else 1
        return missing(position + (owner == "Path"))  # `Path.read_text(p)` 多一个实参

    if name in _ALWAYS_TEXT:
        return missing(_ALWAYS_TEXT[name])

    if name == "open" and owner is not None:
        if owner in _COMPRESSION_MODULES:
            mode = mode_at(1)
            textual = isinstance(mode, ast.Constant) and "t" in str(mode.value)
            return missing(3) if textual else None
        if owner in _NON_PATH_OPEN_MODULES:
            return None
        if owner not in _BUILTIN_LIKE_MODULES:
            # `Path.open(mode, buffering, encoding, ...)`
            shift = 1 if owner == "Path" else 0
            if set(kwargs) - _PATH_OPEN_KEYWORDS:
                return None
            mode = mode_at(shift)
            if len(args) > shift and not (
                isinstance(mode, ast.Constant)
                and isinstance(mode.value, str)
                and _MODE.fullmatch(mode.value)
            ):
                return None  # 第一个实参是路径 / 成员名 / URL，不是 `Path.open`
            return missing(2 + shift) if is_text(mode, False) else None

    if name in _OPENERS:
        mode_position, encoding_position, default_binary = _OPENERS[name]
        if is_text(mode_at(mode_position), default_binary):
            return missing(encoding_position)
    return None


def _missing_encodings(source: str) -> list[tuple[int, str]]:
    lines = source.split("\n")
    tree = ast.parse(source)
    # pymupdf 的 `TextWriter.write_text(page)` 与 `Path.write_text` 同名，往 PDF 页上排字、不碰文件
    writers = {
        target.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Call)
        and getattr(node.value.func, "attr", "") == "TextWriter"
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _text_call_missing_encoding(node)
        if name is None:
            continue
        if name == "write_text" and getattr(node.func.value, "id", None) in writers:
            continue
        if _ENCODING_EXEMPT.search("\n".join(lines[node.lineno - 1 : node.end_lineno])):
            continue
        found.append((node.lineno, name))
    return sorted(found)


def _scan_encodings() -> dict[str, list[tuple[int, str]]]:
    """范围内每个有违例的文件 → [(行号, 调用名)]。"""
    scanned = 0
    found = {}
    for top in _ENCODING_SCOPE:
        for path in sorted((ROOT / top).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if {"__pycache__", "node_modules"} & set(path.parts):
                continue
            if rel.startswith(_ENCODING_USER_SCRIPTS):
                continue
            scanned += 1
            hits = _missing_encodings(path.read_text(encoding="utf-8-sig"))
            if hits:
                found[rel] = hits
    assert scanned, "一个 .py 都没扫到——目录搬家了？"
    return found


def _over_baseline(found: dict[str, list[tuple[int, str]]], baseline: dict[str, int]) -> list[str]:
    """处数超过登记数的文件，列出它的全部违例（静态分不出哪一处是新加的）。

    只比「超过」：处数变少、文件删掉都不红，改这些文件的 PR 不必动登记文件。
    """
    return [
        f"{rel}:{line} {name}(...)（本文件 {len(hits)} 处，登记 {baseline.get(rel, 0)} 处）"
        for rel, hits in sorted(found.items())
        if len(hits) > baseline.get(rel, 0)
        for line, name in hits
    ]


def _write_encoding_baseline() -> None:
    doc = {
        "_comment": [
            "tests/test_source_hygiene.py 读它（错题本 L-010）：每个 .py 里「文本方式读写但没写 encoding」的现存处数。",
            "处数超过这里 = 红，不在这里的文件视为 0；处数变少不要求改这里。旧债，不是许可。",
            "生成：python tests/test_source_hygiene.py --write（不手写）。",
        ],
        "files": {rel: len(hits) for rel, hits in sorted(_scan_encodings().items())},
    }
    _ENCODING_BASELINE.write_text(
        json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


def test_text_file_io_names_its_encoding():
    baseline = json.loads(_ENCODING_BASELINE.read_text(encoding="utf-8"))["files"]
    offenders = _over_baseline(_scan_encodings(), baseline)
    assert not offenders, (
        "这些文件里「按系统默认编码读写文本」的地方比登记的多，Windows（cp1252）上遇到中文会直接抛错。\n"
        '改法：新写的调用加 `encoding="utf-8"`，或改用 `read_bytes` / `write_bytes` / 二进制模式。\n'
        "确实要系统默认编码的，在调用处写 `# encoding-guard: <理由>`。改名 / 挪动的文件按新文件算。\n"
        "下面是超出文件里的全部违例：\n  " + "\n  ".join(offenders)
    )


@pytest.mark.parametrize(
    "hits,registered,red",
    [(1, 0, True), (3, 2, True), (2, 2, False), (1, 2, False), (0, 2, False)],
)
def test_the_encoding_ratchet_only_stops_growth(hits, registered, red):
    found = {"a.py": [(n + 1, "open") for n in range(hits)]} if hits else {}
    baseline = {"a.py": registered} if registered else {}
    assert len(_over_baseline(found, baseline)) == (hits if red else 0)


@pytest.mark.parametrize(
    "source",
    [
        "p.read_text()",
        "a.b.read_text(errors='replace')",
        "(d / 'x').write_text('中')",
        "p.write_text(data=s)",
        "p.read_text(encoding=None)",
        "Path.read_text(p)",
        "open(p)",
        "open(p, 'w')",
        "open(p, mode='a+', newline='')",
        "io.open(p, 'rt')",
        "p.open()",
        "p.open('w', newline='')",
        "p.open(mode='r')",
        "gzip.open(p, 'wt')",
        "os.fdopen(fd, 'w')",
        "tempfile.NamedTemporaryFile('w', delete=False)",
        "NamedTemporaryFile(mode='w+')",
        "io.TextIOWrapper(raw)",
        "logging.FileHandler(p)",
    ],
)
def test_the_encoding_guard_flags(source):
    assert _missing_encodings(source), source


@pytest.mark.parametrize(
    "source",
    [
        "p.read_text(encoding='utf-8')",
        "p.read_text('utf-8')",
        "p.write_text(s, 'utf-8')",
        "p.read_bytes()",
        "open(p, 'rb')",
        "open(p, mode='wb')",
        "open(p, 'w', encoding='utf-8')",
        "open(p, 'r', -1, 'utf-8')",
        "open(p, mode)",
        "open(p, **options)",
        "p.open('ab')",
        "p.open(encoding=codec)",
        "pymupdf.open()",
        "tw = pymupdf.TextWriter(rect)\ntw.write_text(page)",
        "p.read_text(encoding='locale')",
        "zf.open(name)",
        "zf.open('a.json', 'w')",
        "zf.open(name, mode='w')",
        "webbrowser.open(url)",
        "Image.open(path)",
        "os.open(path, os.O_RDONLY)",
        "tarfile.open(fileobj=buf, mode='r')",
        "gzip.open(p)",
        "gzip.open(p, 'wb')",
        "os.fdopen(fd, 'rb')",
        "tempfile.NamedTemporaryFile(delete=False)",
        "s = 'open(p).read_text()'",
        "open(p)  # encoding-guard: 复现系统默认编码",
    ],
)
def test_the_encoding_guard_leaves_alone(source):
    assert _missing_encodings(source) == [], source


if __name__ == "__main__":  # pragma: no cover
    if sys.argv[1:] != ["--write"]:
        sys.exit("用法：python tests/test_source_hygiene.py --write")
    _write_encoding_baseline()
