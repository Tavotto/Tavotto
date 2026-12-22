"""Playwright e2e 在 CI 里**跑在哪几条腿上**——以及谁在依赖这个事实。

「收得到 ≠ 跑得过」：`web/e2e/` 收着一整套 spec，但一条按平台跳过的用例，
只有在**存在一条会执行它的腿**时才真的被执行过。腿的拓扑与 `test.skip` 的
平台判据是一对，配不上就是恒真——而恒真的 skip 不会有任何门禁说话
（`.github/AGENTS.md`：空转的门禁比没有门禁更坏）。

这个前提曾经被**写反**：`web/e2e/error-recovery-en.spec.ts` 末尾的注释说
「e2e workflow 目前只有 Ubuntu 腿」，并据此决定不写 Windows 文件占用
（`file_locked`）的界面用例——而当时唯一存在的那条腿恰恰是 Windows。前提反了，
从它推出来的那个「不写」的决定也就跟着错了；同一份文件里两条
`test.skip(win32)` 则相反，它们在唯一的那条腿上恒跳过，从来没有进过断言
（issue #30）。

所以把这件事**做进结构**，别再留在散落的注释里：

* 腿逐条枚举（job → runner），拓扑一变这里当场红；
* **每条按平台跳过的用例都必须点得出一条会执行它的腿**——这是本模块真正的
  不变式，它不随拓扑改变而失效；
* skip 的理由里必须写出那条腿的 job 名，读代码的人当场知道去哪儿看结论。

与 `tests/test_merge_queue_workflows.py` 同一条纪律：**不用 PyYAML**（它不在
`.venv` 里，`importorskip` 会让整个模块静默跳过——那正是空门禁），用只认本仓库
缩进形状的字符串判据，解析不出预期形状时当场抛。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows"
E2E = ROOT / "web" / "e2e"

# 本模块的输入是**仓库级**的两个目录，而 sdist 只带 `tests` / `src/tavotto` /
# `web/src`（`[tool.hatch.build.targets.sdist].include`）。从 sdist 解出来跑时
# 它们根本不存在——那种情况必须**如实跳过并说清是哪一种**：
# 「这个环境里没有这些文件」与「路径变了」是两回事，后者会把人送去找一个
# 不存在的重命名。守卫的前提由 `test_the_skip_premise_still_holds` 钉住：
# 哪天 sdist 带上了 .github，这个 skip 就是多余的，而多余的 skip 会安静地把
# 判据关掉（`tests/test_blame_ignore_revs.py` 的浅克隆 skip 是同一族先例：
# 把盲点写在明处不等于补上了）。
_MISSING = [str(p.relative_to(ROOT)) for p in (WF, E2E) if not p.is_dir()]
if _MISSING:
    pytest.skip(
        f"当前环境里没有 {_MISSING}——本模块的判据是仓库级 CI 拓扑，"
        "只在**源码检出**里有意义（sdist 只带 tests / src/tavotto / web/src）。"
        "这不是「路径变了」，别去找重命名。",
        allow_module_level=True,
    )

#: CI 里执行 `pnpm e2e` 的每一条腿：job id → runner。
#: 加腿 / 删腿 / 换 runner 都必须回到这里，顺便重估下面每一条 skip。
E2E_LEGS = {
    "windows-exe-smoke": "windows-latest",
    "posix-e2e": "ubuntu-24.04",
}

#: runner → 它是不是 win32。判据只关心这一个维度（`process.platform`）。
_IS_WINDOWS = {"windows-latest": True, "ubuntu-24.04": False, "macos-latest": False}

#: 带 `test.skip(process.platform …)` 的 spec 与条数。这是**枚举**不是白名单：
#: 新增一条按平台跳过的用例就必须回到这里，顺便被问一句「哪条腿会执行它」。
PLATFORM_SKIPS = {
    "environment-advice.spec.ts": 1,  # T05：假解释器是 POSIX shell 脚本 → posix-e2e 腿执行
    "error-recovery-en.spec.ts": 3,
    # T02：权限位用例 → posix-e2e 的 chromium 腿执行（ci.yml posix-e2e 含本 spec）
    "project-scan.spec.ts": 1,
    # Import Origin 验收：离线入口 / 夹具世界是 POSIX 的 Python 脚本（tests/ 在 windows-exe-smoke 的产物里不存在）→ posix-e2e 腿执行
    "import-origin.spec.ts": 1,
    # 助手草稿 / 提交可靠性（ADR 0132）：要一个「可用」的改图助手才能发，夹具往 PATH 里放一个假的 `codex`
    # （POSIX shell 脚本）。Windows 上后端找的是 npm 的 `codex.cmd` shim / 桌面版自带 exe，不是 PATH 里的无扩展名脚本，
    # 且 windows-exe-smoke 跑的是 PyInstaller 产物、没有源码形态的夹具世界 → 只在 posix-e2e 腿（ubuntu-24.04，
    # chromium + chromium-en 两个 project）执行；Windows 腿跳过。不让假 CLI 跨平台，是因为那要在 exe 形态下
    # 伪造一份 `codex.cmd` → node 脚本的 shim 解析链，造出来的就不是产品真实走的那条路了
    "ai-draft.spec.ts": 1,
    # 运行中会话恢复（PR4b）：同上，假 `codex` 是 POSIX shell 脚本（等放行文件才退出）→ posix-e2e 腿执行，Windows 腿跳过
    "ai-restore.spec.ts": 1,
    # 执行记录 Waterfall（ADR 0151 PR3）：同上，假 `codex` 是 POSIX shell 脚本（放行后以非零码退出）→ posix-e2e 腿执行
    # （chromium + chromium-en），Windows 腿跳过
    "exec-trace.spec.ts": 1,
    # 大 Trace 性能预算：同一个假 `codex`（挂着不退出），只量前端。不进黄金路径（主配置 testIgnore），经
    # `playwright.perf.config.ts` 在 performance-agent workflow（Linux 的 Browser performance probe）里跑；Windows 上跳过
    "exec-trace-perf.spec.ts": 1,
    # CLI 比模型清单旧（#1715）：同一类假 `codex`（POSIX shell 脚本，报旧版本号、执行时吐 404 的 turn.failed）→ posix-e2e 腿执行
    # （chromium + chromium-en），Windows 腿跳过
    "ai-cli-update.spec.ts": 1,
    # SIWC 默认开的那条路（ADR 0209 §六）：同一类假 `codex`（POSIX shell 脚本，答已登录）当「老用户本机的 Codex」→ posix-e2e 腿的 chromium 执行，Windows 腿跳过
    "siwc-default.spec.ts": 1,
}


def _code(text: str) -> str:
    """剥掉注释行——判据只看会被执行的部分。"""
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _job(text: str, job_id: str) -> str:
    """按缩进切出一个 job 块；切不出来当场抛（安静的空判据比没有更坏）。"""
    m = re.search(rf"(?m)^  {re.escape(job_id)}:\n(.*?)(?=^  [\w-]+:|\Z)", text, re.S)
    assert m, f"ci.yml 里切不出 job `{job_id}`——缩进形状变了？"
    return m.group(0)


def _workflows() -> list[Path]:
    """`.github/workflows` 目录存在（上面的守卫保证了）却一个 yml 都没有。"""
    files = sorted(WF.glob("*.yml"))
    assert files, (
        f"{WF} 存在但一个 *.yml 都没有——workflow 被挪走或改了后缀？"
        "（目录整个不在的情况由模块顶上的 skip 守卫接住，不会走到这里）"
    )
    return files


def test_the_skip_premise_still_holds():
    """守卫的前提：sdist 确实不带这两个目录，而 `tests` 确实带。

    前提一变（比如以后把 `.github` 也打进 sdist），这里当场红——那时守卫就
    多余了，而一个多余的 skip 会在**本该跑得动**的环境里安静地把判据关掉。
    """
    body = re.search(
        r"(?ms)^\[tool\.hatch\.build\.targets\.sdist\]\n(.*?)^\[",
        (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
    )
    assert body, "pyproject 里切不出 [tool.hatch.build.targets.sdist] 段"
    include = body.group(1)
    assert re.search(r'(?m)^\s*"tests",\s*$', include), (
        "sdist 不再带 tests——本模块根本不会被解出来，这个守卫也就没有主语了"
    )
    for shipped in (".github", "web/e2e"):
        assert shipped not in include, (
            f"sdist 现在带上了 {shipped}——模块顶上的 skip 守卫已经多余。"
            "留着它等于在一个本该能跑的环境里安静地关掉整组判据"
        )


def _e2e_invocations() -> list[tuple[str, int]]:
    """全仓 workflow 里会被执行的 `pnpm e2e` 调用点（文件名, 行号）。"""
    hits: list[tuple[str, int]] = []
    for wf in _workflows():
        # 合入后全套检查是 ci.yml 那两条腿的生成镜像（同一 runner、同一命令，
        # tests/test_post_merge_suite.py 逐步对拍），不是新的腿。
        if wf.name == "post-merge-suite.yml":
            continue
        for i, ln in enumerate(_code(wf.read_text(encoding="utf-8")).splitlines(), 1):
            if re.match(r"^\s*pnpm e2e\b", ln):
                hits.append((wf.name, i))
    return hits


class TestLegTopology:
    def test_every_invocation_belongs_to_a_declared_leg(self):
        """多一处 / 少一处都说明拓扑变了——依赖它的每处 skip 都要重估。"""
        hits = _e2e_invocations()
        assert len(hits) == len(E2E_LEGS), (
            f"`pnpm e2e` 的调用点有 {len(hits)} 处，声明的腿有 {len(E2E_LEGS)} 条：{hits}。"
            "腿的拓扑变了，请回去重估 web/e2e 里每一条按平台跳过的用例（issue #30），"
            "再更新 E2E_LEGS。"
        )
        assert {f for f, _ in hits} == {"ci.yml"}, f"`pnpm e2e` 挪出了 ci.yml：{hits}"

    def test_each_declared_leg_exists_and_runs_e2e(self):
        ci = _code((WF / "ci.yml").read_text(encoding="utf-8"))
        for job_id, runner in E2E_LEGS.items():
            block = _job(ci, job_id)
            assert re.search(rf"(?m)^\s+runs-on: {re.escape(runner)}\s*$", block), (
                f"job `{job_id}` 不再跑在 {runner} 上——"
                "web/e2e 里按平台跳过的用例要跟着重估（issue #30）"
            )
            assert re.search(r"(?m)^\s*pnpm e2e\b", block), (
                f"job `{job_id}` 里没有 `pnpm e2e` 了——本模块的前提整个变了"
            )

    def test_both_platform_classes_are_covered(self):
        """两侧各要有一条腿：只钉一侧的门禁，反方向越界时不会响。"""
        classes = {_IS_WINDOWS[r] for r in E2E_LEGS.values()}
        assert classes == {True, False}, (
            f"e2e 的腿只覆盖了 {classes}——另一侧平台上的用例会恒跳过（issue #30）"
        )


class TestPlatformSkipsHaveALegThatRunsThem:
    """按平台跳过的用例，必须点得出一条会执行它的腿。"""

    #: `test.skip(process.platform <op> 'win32', '<理由>')`
    PAT = r"test\.skip\(\s*process\.platform (===|!==) 'win32'\s*,\s*'([^']*)'"

    @classmethod
    def _skips(cls, path: Path) -> list[tuple[str, str]]:
        return re.findall(cls.PAT, path.read_text(encoding="utf-8"))

    @staticmethod
    def _covering_legs(op: str) -> list[str]:
        """`=== 'win32'` 跳过 Windows → 要非 Windows 的腿；`!==` 反之。"""
        want_windows = op == "!=="
        return [j for j, r in E2E_LEGS.items() if _IS_WINDOWS[r] is want_windows]

    def test_the_enumeration_still_matches_the_specs(self):
        """枚举与现实漂开 = 判据看不见新增的那一条。"""
        found = {
            p.name: len(self._skips(p)) for p in sorted(E2E.glob("*.spec.ts")) if self._skips(p)
        }
        assert found == PLATFORM_SKIPS, (
            f"web/e2e 里按平台跳过的用例分布变了：{found} != {PLATFORM_SKIPS}。"
            "确认过「哪条腿会执行它」再更新本枚举。"
        )

    def test_each_skip_has_a_leg_that_runs_it(self):
        for name in PLATFORM_SKIPS:
            skips = self._skips(E2E / name)
            assert skips, f"{name} 里读不出 test.skip(process.platform …) —— 形状变了？"
            for op, reason in skips:
                legs = self._covering_legs(op)
                assert legs, (
                    f"{name} 的 `test.skip(platform {op} 'win32')` 没有任何一条腿会执行它，"
                    f"它在 CI 里恒跳过（issue #30）。现有的腿：{E2E_LEGS}"
                )
                assert any(leg in reason for leg in legs), (
                    f"{name} 的 skip 理由「{reason}」没点出哪条腿会执行它；"
                    f"理由里必须出现 {legs} 之一（issue #30）"
                )


class TestSourceOnlySpecsRunOnTheSourceLeg:
    """`playwright.config.ts` 的 `SOURCE_ONLY`：只在设了 `TAVOTTO_EXE`（打包产物）时不列的 spec（假模型入口只在源码形态里有）。
    这不是 `test.skip`，上面的枚举看不见它——所以单独钉住：列出的 spec 都在、且至少一条 e2e 腿不设 `TAVOTTO_EXE`
    （= 源码形态，会真跑它们；功能登记表核的正是那条腿的报告）。否则名单可以悄悄变成「哪条腿都不跑」。"""

    @staticmethod
    def _listed() -> list[str]:
        cfg = (ROOT / "web" / "playwright.config.ts").read_text(encoding="utf-8")
        m = re.search(r"const SOURCE_ONLY = process\.env\.TAVOTTO_EXE \? \[([^\]]*)\] : \[\]", cfg)
        assert m, "playwright.config.ts 里读不出 SOURCE_ONLY —— 形状变了？"
        return re.findall(r"'([^']+)'", m.group(1))

    def test_listed_specs_exist(self):
        listed = self._listed()
        assert "change-plan.spec.ts" in listed
        for name in listed:
            assert (E2E / name).is_file(), f"SOURCE_ONLY 列了不存在的 {name}"

    def test_a_leg_runs_them_from_source(self):
        ci = _code((WF / "ci.yml").read_text(encoding="utf-8"))
        source_legs = [j for j in E2E_LEGS if "TAVOTTO_EXE" not in _job(ci, j)]
        assert source_legs, f"每条 e2e 腿都设了 TAVOTTO_EXE：{self._listed()} 在 CI 里恒不执行"


# ---------------------------------------------------------------------------
# 真 Tauri 窗口用例（issue #542，`tests/desktop_windows/`）：同一条不变式的另一份主语
# ---------------------------------------------------------------------------

DESKTOP_WINDOW = ROOT / "tests" / "desktop_windows"
#: 真跑那个目录的唯一一条腿：(workflow, job id, 矩阵档)
DESKTOP_WINDOW_LEG = ("nightly.yml", "windows-install", "none")


def _step_blocks(job_block: str) -> list[str]:
    """一个 job 的 steps 逐条切开（剥注释后）；切不出来当场抛。"""
    m = re.search(r"(?m)^    steps:\n", job_block)
    assert m, "job 里没有 steps:"
    parts = re.split(r"(?m)^      - ", job_block[m.end() :])[1:]
    assert parts, "steps: 下一条都切不出来"
    return parts


class TestDesktopWindowLeg:
    """`tests/desktop_windows/` 在别处整目录 skip；**必须点得出一条真执行它的腿**，而且那条腿
    上缺前提是红不是 skip（`TAVOTTO_DESKTOP_WINDOW_REQUIRED=1`）——否则它就是一组永远 skip、
    而 CI 一直绿的用例（issue #30 的同一种形状）。"""

    def _runners(self) -> list[tuple[str, str]]:
        """全仓 workflow 里点名跑 `tests/desktop_windows` 的 step：(文件名, step 块)。"""
        hits = []
        for wf in _workflows():
            code = _code(wf.read_text(encoding="utf-8"))
            start = re.search(r"(?m)^jobs:\n", code)
            assert start, f"{wf.name} 里没有 jobs:"
            for m in re.finditer(r"(?m)^  ([\w-]+):\n", code[start.end() :]):
                block = _job(code, m.group(1))
                if not re.search(r"(?m)^    steps:\n", block):
                    continue  # 调可复用 workflow 的 job（uses:）没有自己的 steps
                for step in _step_blocks(block):
                    if re.search(r"(?m)^\s*python -m pytest tests/desktop_windows\b", step):
                        hits.append((wf.name, m.group(1), step))
        return hits

    def test_exactly_one_leg_runs_the_directory(self):
        wf, job, _tier = DESKTOP_WINDOW_LEG
        hits = [(f, j) for f, j, _ in self._runners()]
        assert hits == [(wf, job)], (
            f"跑 tests/desktop_windows 的 step 应当恰好在 {wf} 的 {job} 里：{hits}"
        )

    def test_that_leg_is_windows_the_none_tier_and_required(self):
        wf, job, tier = DESKTOP_WINDOW_LEG
        ((_, _, step),) = [h for h in self._runners() if h[:2] == (wf, job)]
        block = _job(_code((WF / wf).read_text(encoding="utf-8")), job)
        assert re.search(r"(?m)^\s+runs-on: windows-latest\s*$", block), f"{job} 不在 Windows 上跑"
        assert re.search(rf"(?m)^\s+if: matrix\.python == '{tier}'\s*$", step), (
            f"真窗口用例那一步必须挂在「{tier}」档（刚装好的 NSIS 产物就在那一档）"
        )
        assert re.search(r'(?m)^\s+TAVOTTO_DESKTOP_WINDOW_REQUIRED: "1"\s*$', step), (
            "那条腿没带 TAVOTTO_DESKTOP_WINDOW_REQUIRED=1：缺前提时整目录 skip、而 step 照样绿"
        )
        # skip 不是绿：pytest 退 0 不够，junit 里每一条 skip（xfail 也记成 <skipped>）都要判红、
        # 执行条数要钉住。#715 的两条 xfail 随 #751 去掉后豁免一并收回：再挂 xfail 就是红
        assert re.search(
            r"(?m)^\s*\$skipped = @\(\$cases \| Where-Object \{ \$_\.skipped \}\)\s*$", step
        ), "那一步数 skip 时仍在排除某一类（例如 xfail），或根本没数"
        assert "pytest.xfail" not in step, "那一步还留着给 xfail 的豁免"
        assert re.search(r"(?m)^\s*if \(\$skipped\.Count\) \{ throw ", step), (
            "数出来的 skip 不进控制流"
        )
        assert re.search(r"(?m)^\s*if \(\$cases\.Count -ne \d+\) \{ throw ", step), (
            "那一步没有钉执行条数"
        )

    def test_pinned_case_count_matches_the_directory(self):
        """step 里钉的条数与目录里真有的用例数一致（加一条用例忘了改那里 = 那条永远不被数到）。"""
        ((_, _, step),) = self._runners()
        pinned = int(re.search(r"\$cases\.Count -ne (\d+)", step).group(1))
        count = sum(
            len(re.findall(r"(?m)^def test_\w+\(", p.read_text(encoding="utf-8")))
            for p in sorted(DESKTOP_WINDOW.glob("test_*.py"))
        )
        assert count == pinned, (
            f"tests/desktop_windows 里有 {count} 条用例，nightly 那一步钉的是 {pinned}"
        )

    def test_the_skip_reason_names_that_leg(self):
        wf, job, _ = DESKTOP_WINDOW_LEG
        src = (DESKTOP_WINDOW / "conftest.py").read_text(encoding="utf-8")
        m = re.search(r'(?m)^LEG = "([^"]+)"', src)
        assert m, "tests/desktop_windows/conftest.py 里读不出 LEG"
        assert wf in m.group(1) and job in m.group(1), (
            f"skip 理由里的腿「{m.group(1)}」没点出 {wf} / {job}"
        )


class TestSpecsThatNeedAReferencePython:
    """e2e 用例自己 `expect(process.env.TAVOTTO_PYTHON)` 的，**每一条会跑它的腿**都得在跑 `pnpm e2e` 的那一步里定义它。

    `TAVOTTO_PYTHON` 在 posix 腿是 job 级 step env（也是启动应用的解释器），在 Windows 腿原本根本不存在
    （那条腿用 `TAVOTTO_EXE` 启动产物）——于是 first-run-qualification 在 Windows 分片上第一行断言就红（#819 P1）。
    """

    @staticmethod
    def _needing_specs() -> list[str]:
        return sorted(
            p.name
            for p in E2E.glob("*.spec.ts")
            if re.search(r"expect\(\s*python\b[^)]*TAVOTTO_PYTHON", p.read_text(encoding="utf-8"))
        )

    @staticmethod
    def _e2e_step(block: str) -> str:
        """含 `pnpm e2e` 的那个 step（按 `      - name:` 切）。"""
        steps = re.split(r"(?m)^      - (?=name:)", block)
        hits = [s for s in steps if re.search(r"(?m)^\s*pnpm e2e\b", s)]
        assert len(hits) == 1, f"含 `pnpm e2e` 的 step 应当恰好一个，实际 {len(hits)}"
        return hits[0]

    def test_the_enumeration_is_not_empty(self):
        assert "first-run-qualification.spec.ts" in self._needing_specs()

    def test_every_leg_defines_it_where_e2e_runs(self):
        ci = _code((WF / "ci.yml").read_text(encoding="utf-8"))
        for job_id in E2E_LEGS:
            step = self._e2e_step(_job(ci, job_id))
            assert re.search(r"(?m)^\s*(\$env:)?TAVOTTO_PYTHON\s*[:=]\s*\S", step), (
                f"job `{job_id}` 跑 `pnpm e2e` 的 step 没定义 TAVOTTO_PYTHON，"
                f"但 {self._needing_specs()} 会在 `expect(process.env.TAVOTTO_PYTHON)` 上先红（#819 P1）"
            )
