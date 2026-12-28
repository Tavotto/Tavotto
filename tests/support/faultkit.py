"""写入事务的故障注入夹具（ADR 0244 第二期 F 类：保存 / 写回「写到一半失败」）。

近 60 天 Codex P1 里约六成集中在「写到一半失败」：原文件被毁、内存里却标成保存成功、重开后状态不一致、
部分成功被报成全部成功。这些用例以前各自手写 `monkeypatch.setattr(os, "replace", boom)`，覆盖靠记性。
本模块把「在事务哪一阶段注入失败」与「注入之后一律要成立的五条」各做成一处。

给新入口加覆盖（5 行）::

    @pytest.mark.parametrize("stage", ["tmp_write", "fsync_file", "replace", "fsync_dir"])
    def test_my_save(stage, monkeypatch, tmp_path):
        inj = FaultInjector(monkeypatch)
        run_fault_case(inj, stage=stage, root=tmp_path, attempt=save, retry=save, reopen=load)

其中 `attempt` / `retry` 返回 `Outcome(ok, body)`；`reopen` 在每一轮结束后重新加载、断言状态正确。

阶段（`STAGES`）：

  tmp_write   往临时文件写（open 写模式、名字以 `.tmp` / `.updating` 结尾）
  fsync_file  临时 / 备份文件 fsync（写完、替换前）
  backup_copy 备份拷贝（`shutil.copyfile` / `copy2`，key = 被拷文件名）
  replace     原子替换（`os.replace` 与 `Path.replace`，key = 目标文件名）
  fsync_dir   目录 fsync（POSIX；key = 目录名）。注意：写回里它发生在 replace 之后，不回滚
  export      自定义：`inj.hook("export", worker, "export", key=...)` 挂在任意对象方法上

`run_fault_case` 统一断言（对应任务书的五条）：

  ① 原文件字节完整（`expect="rolled_back"` 时整棵 `root` 与注入前逐字节相同，且无 `.tmp` / `.updating` 残留）；
  ② 注入当次的返回值没有报成功（`outcome.ok is False`）；
  ③ 撤掉故障后再执行一次能正常完成（`retry().ok`）；
  ④ 重新加载（`reopen`）后状态与磁盘一致——失败轮、重试轮各调用一次；
  ⑤ 部分成功如实报告（`report(outcome)`：由入口给出，例如写回的 `updated == []` / `rolled_back`）。

`expect="committed_failed"` / `"committed_ok"` 给「替换已经成功、之后才失败」的阶段（目录 fsync）：不许回滚半边，
不比原件字节；只断言无残留临时文件、重试能完成、重开状态一致，以及入口自己的 `report`
（前者入口报失败，后者合同是照常成功）。`reopen(phase)` 的 phase 为 `"after_fault"` / `"after_retry"`。
"""

from __future__ import annotations

import builtins
import errno
import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STAGES = ("tmp_write", "fsync_file", "backup_copy", "replace", "fsync_dir")

#: rolled_back：失败 + 原件逐字节不变；committed_failed：替换已落盘但入口如实报失败（不比字节）；
#: committed_ok：替换已落盘、事后步骤失败，合同是照常成功 + 记日志。
EXPECTS = ("rolled_back", "committed_failed", "committed_ok")

#: 临时 / 半成品文件的后缀：失败之后一个都不许留在磁盘上。
LEFTOVER_SUFFIXES = (".tmp", ".updating")

#: 项目副本的目录名（`projectreplica.DIRNAME`）。打开项目后有后台线程往里复制同名文件，那不是被测的写入事务：
#: 不排除的话，「第 1 次复制失败」会落在它头上，写回自己的备份反而成功（#3568 合并组红过一次）。
REPLICA_DIR = "project_replicas"


def eio(msg: str = "Input/output error (injected)") -> OSError:
    return OSError(errno.EIO, msg)


def enospc(msg: str = "No space left on device (injected)") -> OSError:
    return OSError(errno.ENOSPC, msg)


@dataclass
class Fault:
    """一次已布置的故障：第 `nth` 次命中 `stage`（且 key 含 `match`）时抛 `exc`。"""

    stage: str
    exc: BaseException
    nth: int = 1
    match: str | None = None
    when: Callable[[], bool] | None = (
        None  # 额外条件（例如「第二个目标已被替换之后」）；为假时不计数
    )
    seen: list[str] = field(default_factory=list)  # 命中过该阶段（含 match 过滤后）的 key，按顺序
    fired: bool = False


@dataclass
class Outcome:
    """一次入口调用的结果，夹具只认这两个字段。"""

    ok: bool
    body: Any = None


class FaultInjector:
    """在写入事务的各阶段注入失败。一个实例对应一个用例（挂在 `monkeypatch` 上，用例结束自动还原）。"""

    def __init__(self, monkeypatch) -> None:
        self._mp = monkeypatch
        self._faults: list[Fault] = []
        self._installed: set[str] = set()
        self.trace: list[
            tuple[str, str]
        ] = []  # 全部阶段命中记录 (stage, key)，断言「走到了哪一步」用

    # ------------------------------------------------------------------ 布置
    def arm(
        self,
        stage: str,
        exc: BaseException | None = None,
        *,
        nth: int = 1,
        match: str | None = None,
        when: Callable[[], bool] | None = None,
    ) -> Fault:
        """布置一次故障并返回它（`.fired` / `.seen` 供断言前提：失败真的落在想要的那一步）。"""
        if stage not in STAGES and stage not in self._installed:
            raise ValueError(f"未知阶段 {stage!r}；内置 {STAGES}，自定义先 hook()")
        self._install_builtin(stage)
        fault = Fault(stage, exc if exc is not None else eio(), nth=nth, match=match, when=when)
        self._faults.append(fault)
        return fault

    def disarm(self) -> None:
        """撤掉全部故障（钩子留着、转为透传）：用于「再执行一次」。"""
        self._faults.clear()

    def hook(
        self,
        stage: str,
        obj: Any,
        attr: str,
        key: Callable[..., str] | None = None,
    ) -> None:
        """把 `obj.attr` 登记为自定义阶段 `stage`；`key(*args, **kwargs)` 给出命中键（默认空串）。"""
        real = getattr(obj, attr)

        def wrapper(*a, **k):
            self._hit(stage, key(*a, **k) if key is not None else "")
            return real(*a, **k)

        self._mp.setattr(obj, attr, wrapper)
        self._installed.add(stage)

    # ------------------------------------------------------------------ 内部
    def _hit(self, stage: str, key: str) -> None:
        self.trace.append((stage, key))
        for fault in self._faults:
            if fault.stage != stage or fault.fired:
                continue
            if fault.match is not None and fault.match not in key:
                continue
            if fault.when is not None and not fault.when():
                continue
            fault.seen.append(key)
            if len(fault.seen) == fault.nth:
                fault.fired = True
                raise fault.exc

    def _install_builtin(self, stage: str) -> None:
        if stage in self._installed or stage not in STAGES:
            return
        self._installed.add(stage)
        mp = self._mp
        hit = self._hit
        if stage == "tmp_write":
            real_open = builtins.open

            def guarded_open(file, mode="r", *a, **k):
                name = os.fspath(file) if isinstance(file, (str, bytes, os.PathLike)) else ""
                if (
                    isinstance(name, str)
                    and any(c in str(mode) for c in "wa+x")
                    and name.endswith(LEFTOVER_SUFFIXES)
                    and not _in_replica(name)
                ):
                    hit("tmp_write", Path(name).name)
                return real_open(file, mode, *a, **k)

            mp.setattr(builtins, "open", guarded_open)
        elif stage in ("fsync_file", "fsync_dir"):
            # 两个阶段共用同一个 os.fsync 补丁：先装一次，按 fd 类型分发
            if "_fsync" not in self._installed:
                self._installed.add("_fsync")
                real_fsync = os.fsync

                def guarded_fsync(fd):
                    mode, path = os.fstat(fd).st_mode, _fd_path(fd)
                    if _in_replica(path):
                        pass
                    elif stat.S_ISDIR(mode):
                        hit("fsync_dir", path.name)
                    elif stat.S_ISREG(mode):
                        hit("fsync_file", path.name)
                    return real_fsync(fd)

                mp.setattr(os, "fsync", guarded_fsync)
        elif stage == "backup_copy":
            for name in ("copyfile", "copy2"):
                real = getattr(shutil, name)

                def make(real_fn):
                    def guarded(src, dst, *a, **k):
                        if not _in_replica(dst):
                            hit("backup_copy", Path(src).name)
                        return real_fn(src, dst, *a, **k)

                    return guarded

                mp.setattr(shutil, name, make(real))
        elif stage == "replace":
            real_os_replace = os.replace
            real_path_replace = Path.replace

            def guarded_os_replace(src, dst, *a, **k):
                if not _in_replica(dst):
                    hit("replace", Path(dst).name)
                return real_os_replace(src, dst, *a, **k)

            def guarded_path_replace(self, target):
                if not _in_replica(target):
                    hit("replace", Path(target).name)
                return real_path_replace(self, target)

            mp.setattr(os, "replace", guarded_os_replace)
            mp.setattr(Path, "replace", guarded_path_replace)


def _in_replica(path) -> bool:
    return REPLICA_DIR in Path(path).parts


def _fd_path(fd: int) -> Path:
    """fd 对应的路径（取不到就空路径）：`/dev/fd` 与 `/proc` 在 macOS / Linux 上有，Windows 上没有，只做 best-effort。"""
    for probe in (f"/proc/self/fd/{fd}",):
        try:
            return Path(os.readlink(probe))
        except OSError:
            continue
    try:
        import fcntl

        if hasattr(fcntl, "F_GETPATH"):
            return Path(os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)).rstrip("\0"))
    except (ImportError, OSError):
        pass
    return Path()


# --------------------------------------------------------------------- 快照与断言
def snapshot(root: Path, *, exclude: tuple[str, ...] = ()) -> dict[str, bytes]:
    """`root` 下全部文件的 {相对路径: 字节}；`exclude` 里的名字（目录或文件）整棵跳过。"""
    out: dict[str, bytes] = {}
    root = Path(root)
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in exclude for part in rel.parts) or not p.is_file():
            continue
        out[rel.as_posix()] = p.read_bytes()
    return out


def leftovers(root: Path) -> list[str]:
    """`root` 下残留的临时 / 半成品文件（相对路径）。"""
    return sorted(
        p.relative_to(root).as_posix()
        for p in Path(root).rglob("*")
        if p.is_file() and p.name.endswith(LEFTOVER_SUFFIXES)
    )


def run_fault_case(
    inj: FaultInjector,
    *,
    stage: str,
    root: Path,
    attempt: Callable[[], Outcome],
    retry: Callable[[], Outcome] | None = None,
    reopen: Callable[[str], None] | None = None,
    report: Callable[[Outcome], None] | None = None,
    exc: BaseException | None = None,
    nth: int = 1,
    match: str | None = None,
    when: Callable[[], bool] | None = None,
    expect: str = "rolled_back",  # 见 EXPECTS
    exclude: tuple[str, ...] = (),
) -> Fault:
    """布置故障 → 执行 `attempt` → 断言五条 → 撤故障 → 执行 `retry` → 再断言（见模块文档）。

    `exclude`：快照时跳过的目录名（例如写回会在 `original_backups` 留下备份，那是产物不是原件）。
    """
    before = snapshot(root, exclude=exclude)
    fault = inj.arm(stage, exc, nth=nth, match=match, when=when)

    try:
        outcome = attempt()
    except Exception as raised:  # noqa: BLE001 — 入口把异常直接抛给调用方（未处理的 500）：同样算「没报成功」
        outcome = Outcome(ok=False, body=raised)
    assert fault.fired, f"前提：故障没有命中 {stage}（命中过 {fault.seen}，trace={inj.trace}）"

    assert expect in EXPECTS, expect
    # ② 没有报成功（`committed_ok`：替换已成功、仅事后的目录落盘失败，产品合同就是报成功 + 记日志）
    if expect == "committed_ok":
        assert outcome.ok is True, f"注入 {stage} 后应照常成功：{outcome.body!r}"
    else:
        assert outcome.ok is False, f"注入 {stage} 失败后入口仍报成功：{outcome.body!r}"
    # ① 原件字节完整 / 无残留
    assert leftovers(root) == [], f"注入 {stage} 后残留临时文件：{leftovers(root)}"
    if expect == "rolled_back":
        assert snapshot(root, exclude=exclude) == before, f"注入 {stage} 后原文件被改动"
    # ⑤ 部分成功如实报告
    if report is not None:
        report(outcome)
    # ④ 重开状态正确（失败轮）
    if reopen is not None:
        reopen("after_fault")

    # ③ 撤掉故障再执行一次
    inj.disarm()
    if retry is not None:
        again = retry()
        assert again.ok is True, f"撤掉 {stage} 故障后重试仍失败：{again.body!r}"
        assert leftovers(root) == [], f"重试后残留临时文件：{leftovers(root)}"
        if reopen is not None:
            reopen("after_retry")
    return fault
