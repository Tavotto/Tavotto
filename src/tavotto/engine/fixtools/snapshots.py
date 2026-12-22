"""「改」组的快照与回滚（ADR 0149 §七）。

`listed` / `user_env` / `tavotto` 三档的改动**执行前**自动打一个快照，存 `data_dir()/cache/fix_snapshots/<会话>/<id>.json`：

* **本项目相关设置**：项目设置里的 `execution_policy`（运行方式）、`environment`（项目用哪个环境）、`input_remap`（数据改指表，`link_data_file` 写它）与 `workdir`（工作目录）四个键，原值整段照存（含「没有这个键」）；
* **环境包清单**：目标环境的 `pip freeze` 解析成 `{规范名: 版本}`（只留 `名==版本` 行，URL / 路径行的内容一概不存，免得带进机器路径与凭据），
  外加环境目录顶层的条目名（只存名字）。

回滚（`rollback`）：设置**精确恢复**（原来没有的键清掉）；包按差异——快照后新装的卸掉，被改过版本 / 被卸掉的装回快照里的版本。
装 / 卸走 `FixContext` 上注入的执行器（缺省是应用里现有的 pip 路径，见 `change.py`），所以回滚与正向安装是同一条路、同样的护栏。
快照只认**本会话**的目录；id 形状固定，拒绝任何路径片段。
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from .. import scriptlock
from ..agent_runner.wires import ToolResult
from . import executors
from .base import FixContext, err, ok

#: 快照 id 的形状（也是文件名）；`rollback` 只接受这个形状，不会被拿去拼出路径外的文件
SNAP_ID_RE = re.compile(r"snap_\d{8}T\d{6}_[0-9a-f]{6}")
#: 每个会话最多留多少份（超了丢最老的）
KEEP_PER_SESSION = 30
#: 环境目录清单最多记多少个顶层条目名
LISTING_MAX = 200
#: 回滚时绝不卸的包（卸掉环境就坏了）
PROTECTED = frozenset({"pip", "setuptools", "wheel"})

_FREEZE_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;#@]+)\s*$")
_SESSION_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def settings_keys() -> tuple[str, ...]:
    """快照覆盖运行方式、环境选择、数据改指、工作目录、「跳过的导入文件夹」、运行环境变量与记住的 R 七个项目设置。"""
    from .. import execpolicy, inputremap, pathignore, projectenv, rruntime, runenv, workdir

    return (
        execpolicy.SETTINGS_KEY,
        projectenv.SETTINGS_KEY,
        inputremap.SETTINGS_KEY,
        workdir.SETTINGS_KEY,
        pathignore.SETTINGS_KEY,
        runenv.SETTINGS_KEY,
        # R 修复会话的 `set_r_runtime`（ADR 0221 修订 §十二-2）：按脚本记住的 Rscript / 包库
        rruntime.SETTINGS_KEY,
    )


def snapshot_root(session_id: str) -> Path:
    from ..config import data_dir

    safe = _SESSION_SAFE.sub("_", str(session_id))[:64] or "session"
    return data_dir() / "cache" / "fix_snapshots" / safe


def parse_freeze(text: str) -> dict[str, str]:
    """`pip freeze` 文本 → `{规范名: 版本}`；只认 `名==版本` 行。"""
    from .. import depresolve

    out: dict[str, str] = {}
    for line in str(text or "").splitlines():
        m = _FREEZE_LINE.match(line.strip())
        if m:
            out[depresolve.normalize_distribution(m.group(1))] = m.group(2)
    return out


def default_freezer(python: str) -> str | None:
    """`pip freeze` 文本（已脱敏）。**成功但输出为空（全新空环境）回 `""`，问不出来（退出码非 0 / 起不来）回 `None`**——
    两者必须分开：空环境的快照是有效的「什么都没有」，装了第一个包之后回滚要能把它卸掉（#1371）。"""
    from .. import deprepair

    try:
        rc, out = deprepair._run(
            [str(python), "-m", "pip", "freeze", "--disable-pip-version-check"],
            deprepair.FREEZE_TIMEOUT_S,
        )
    except Exception:  # noqa: BLE001 - 问不出来就是没有清单，不是工具崩
        return None
    return deprepair._sanitize(out) if rc == 0 else None


def _freeze_of(ctx: FixContext, python: str) -> str | None:
    """同 `default_freezer` 的约定：`None` = 没拿到清单，`""` = 拿到了、是空的。"""
    try:
        out = (ctx.freezer or default_freezer)(python)
    except Exception:  # noqa: BLE001
        return None
    return out if isinstance(out, str) else None


def _prefix_listing(python: str) -> list[str]:
    """环境目录（`<prefix>/bin/python` → `<prefix>`）的顶层条目名；读不了就是空。"""
    p = Path(os.path.abspath(python)).parent
    prefix = p.parent if p.name.lower() in ("bin", "scripts") else p
    try:
        return sorted(e.name for e in os.scandir(prefix))[:LISTING_MAX]
    except OSError:
        return []


def _current_settings(ctx: FixContext) -> dict:
    from .. import config

    cur = config.project_settings(str(ctx.project_root)) or {}
    return {k: copy.deepcopy(cur.get(k)) for k in settings_keys()}


# --------------------------------------------------------------------------- 恢复用户脚本的原字节（convert_script 用）
def restore_script(path: str | os.PathLike, data: bytes, *, mode: int | None = None) -> bool:
    """把一份用户脚本恢复成给定字节：**只经 `scriptlock`**（持这份脚本的锁、`write_script` 原子写）。成功回 True。
    `mode`：原来的权限位（保留可执行位）。"""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with scriptlock.script_guard(path):
            scriptlock.write_script(path, data, mode=mode)
    except OSError:
        return False
    return True


def _managed_state(ctx: FixContext) -> dict | None:
    """项目受管环境此刻的 active 代（回滚要把它指回来；`change_python` 切代后旧代只靠租约保着）。没有受管环境 = None。"""
    from .. import managedenv

    try:
        python = managedenv.python_of(ctx.project_root)
        gen = managedenv.active_generation(ctx.project_root)
    except Exception:  # noqa: BLE001 - 问不出来 = 快照里没有这一项
        return None
    return {"generation": gen} if (python and gen) else None


def script_rel(ctx: FixContext) -> str | None:
    """会话脚本的项目相对路径（POSIX）；没有 / 在项目外回 None。"""
    if ctx.script_path is None:
        return None
    try:
        return (
            Path(ctx.script_path).resolve().relative_to(Path(ctx.project_root).resolve()).as_posix()
        )
    except (OSError, ValueError):
        return None


def _launcher_state(ctx: FixContext) -> dict | None:
    """会话脚本的启动脚本（ADR 0194）此刻的内容；`code: None` = 没有。回滚据此写回或删除。"""
    from .. import launchscript

    rel = script_rel(ctx)
    if rel is None:
        return None
    return {"script": rel, "code": launchscript.read(ctx.project_root, rel)}


def _restore_launcher(ctx: FixContext, saved: object, lines: list[str]) -> bool:
    from .. import launchscript

    if not isinstance(saved, dict) or not isinstance(saved.get("script"), str):
        return True
    rel, code = saved["script"], saved.get("code")
    try:
        if isinstance(code, str):
            launchscript.write(ctx.project_root, rel, code)
            lines.append("launcher restored to the state of the snapshot")
        elif launchscript.remove(ctx.project_root, rel):
            lines.append("launcher removed (there was none at the snapshot)")
    except (OSError, ValueError):
        lines.append("the launcher could not be restored")
        return False
    return True


#: R 包库清单最多记多少个条目：用户库装几百个包很常见，清单不全就分不清哪些是这次新装的
R_LIBRARY_LISTING_MAX = 5000


def r_library_listing(library: str) -> list[str] | None:
    """R 包库顶层条目名（只存名字）；读不了回 None。"""
    try:
        names = sorted(e.name for e in os.scandir(library))
    except OSError:
        return None
    return names if len(names) <= R_LIBRARY_LISTING_MAX else None


def take(
    ctx: FixContext,
    tool: str,
    env_ids: list[str] | None = None,
    *,
    r_library: str | None = None,
) -> str | None:
    """打一个快照，回快照 id；写不出来回 None（调用方据此拒绝这次改动：没有退路就不改）。

    `r_library`：`install_r_packages` 要装进的 R 包库。记下它此刻的条目名，回滚卸掉之后多出来的包（含依赖）；
    库还不存在（R 会新建）记空清单。"""
    r_doc = None
    if r_library is not None:
        listing = r_library_listing(r_library) if os.path.isdir(r_library) else []
        if listing is None:
            return None
        r_doc = {"path": r_library, "entries": listing}
    snap_id = f"snap_{time.strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:6]}"
    envs: dict[str, dict] = {}
    for eid in env_ids or []:
        python = ctx.python_of(eid)
        if python is None:
            continue
        text = _freeze_of(ctx, python)
        envs[eid] = {
            "packages": parse_freeze(text or ""),
            "freeze_available": text is not None,  # 按「拿没拿到」判，不按输出是否为空
            "listing": _prefix_listing(python),
            # 本会话里经用户同意源码构建装上的包名（闭集，规范名）：回滚装回它们时沿用那次同意（见 `_restore_packages`）
            "source_built": sorted(ctx.source_built.get(eid) or ()),
        }
    try:
        doc = {
            "id": snap_id,
            "ts": round(time.time(), 3),
            "tool": tool,
            "project": os.path.normcase(os.path.abspath(str(ctx.project_root))),
            "settings": _current_settings(ctx),
            "envs": envs,
            "managed": _managed_state(ctx),
            "launcher": _launcher_state(ctx),
            **({"r_library": r_doc} if r_doc is not None else {}),
            # `set_run_arguments`：这一刻验证运行用的参数（None = 不带参数）；回滚据此换回去。
            # 敏感参数（用户标的）的值绝不落盘：不记这个键（AI 也改不了它，回滚无事可做）
            **(
                {}
                if ctx.run_arguments_sensitive
                else {"run_arguments": list(ctx.run_arguments) if ctx.run_arguments else None}
            ),
        }
        root = snapshot_root(ctx.session_id)
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f"{snap_id}.json.tmp"
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, root / f"{snap_id}.json")
        for stale in sorted(root.glob("snap_*.json"))[:-KEEP_PER_SESSION]:
            stale.unlink(missing_ok=True)
    except (OSError, ValueError):
        return None
    ctx.call_meta["snapshot"] = snap_id
    return snap_id


def note_r_added(
    ctx: FixContext, snap_id: str, added: list[str], unclaimed: list[str] | None = None
) -> None:
    """装完把**这次**新进包库的条目名记进那份快照：回滚只删这些（用户其间在 RStudio 里装的不碰）。

    `unclaimed`：安装被打断、来历说不清的新条目——回滚不删，但要如实说。"""
    doc = load(ctx, snap_id)
    if doc is None or not isinstance(doc.get("r_library"), dict):
        return
    doc["r_library"]["added"] = sorted(set(added))
    if unclaimed:
        doc["r_library"]["unclaimed"] = sorted(set(unclaimed))
    root = snapshot_root(ctx.session_id)
    try:
        tmp = root / f"{snap_id}.json.tmp"
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, root / f"{snap_id}.json")
    except OSError:
        pass


def load(ctx: FixContext, snap_id: object) -> dict | None:
    if not isinstance(snap_id, str) or not SNAP_ID_RE.fullmatch(snap_id):
        return None
    try:
        doc = json.loads((snapshot_root(ctx.session_id) / f"{snap_id}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("id") != snap_id:
        return None
    here = os.path.normcase(os.path.abspath(str(ctx.project_root)))
    return doc if doc.get("project") == here else None  # 别的项目的快照不在这个项目上回滚


def list_ids(ctx: FixContext) -> list[str]:
    try:
        return [p.stem for p in sorted(snapshot_root(ctx.session_id).glob("snap_*.json"))]
    except OSError:
        return []


# --------------------------------------------------------------------------- 回滚
def _restore_settings(ctx: FixContext, saved: dict) -> bool:
    from .. import config, inputremap, pathignore, projectenv, runenv, workdir

    # None = 清掉这个键；快照里没有的键（旧格式）不动
    patch = {
        k: copy.deepcopy(saved.get(k))
        for k in settings_keys()
        if k in saved and k != inputremap.SETTINGS_KEY
    }
    previous_workdir = workdir.mode_for(str(ctx.project_root))
    previous_ignored = pathignore.paths_for(ctx.project_root)
    previous_run_env = runenv.for_project(ctx.project_root)
    try:
        config.set_project_settings(str(ctx.project_root), patch)
    except OSError:
        return False
    if (
        pathignore.paths_for(ctx.project_root) != previous_ignored
        and ctx.on_ignored_paths_changed is not None
    ):
        try:
            ctx.on_ignored_paths_changed()  # 名单是 spawn 时交给 worker 的：回滚了，旧会话要收掉
        except Exception:  # noqa: BLE001 - 通知失败不影响已恢复的设置
            pass
    if (
        runenv.for_project(ctx.project_root) != previous_run_env
        and ctx.on_run_environment_changed is not None
    ):
        try:
            ctx.on_run_environment_changed()  # 运行环境是 spawn 时叠的：回滚了，旧会话要收掉
        except Exception:  # noqa: BLE001 - 通知失败不影响已恢复的设置
            pass
    projectenv.reset_cache(ctx.project_root)  # 进程内缓存的「项目用哪个环境」也要跟着回去
    ctx.verification = None
    if (
        workdir.mode_for(str(ctx.project_root)) != previous_workdir
        and ctx.on_workdir_changed is not None
    ):
        ctx.on_workdir_changed()
    return _restore_input_remap(ctx, saved)


def _restore_input_remap(ctx: FixContext, saved: dict) -> bool:
    """数据改指表走自己的恢复（`inputremap.restore_raw`：项目锁 + 换代）。只在它真的变了才动——回滚别的改动不该让
    改指表换代、把项目的会话收掉。"""
    from .. import inputremap

    if inputremap.SETTINGS_KEY not in saved:
        return True
    root = str(ctx.project_root)
    wanted = saved.get(inputremap.SETTINGS_KEY)
    if inputremap.raw_setting(root) == wanted:
        return True
    try:
        state = inputremap.restore_raw(root, copy.deepcopy(wanted))
    except OSError:
        return False
    if ctx.on_input_remap_changed is not None:
        try:
            ctx.on_input_remap_changed(state, "restored")
        except Exception:  # noqa: BLE001 - 通知窗口失败不影响已恢复的设置
            pass
    return True


def _restore_packages(ctx: FixContext, eid: str, saved: dict, lines: list[str]) -> bool:
    """按差异恢复一个环境的包。回是否全部成功；每一步都写进 `lines`。"""
    from .. import depresolve

    python = ctx.python_of(eid)
    if python is None:
        lines.append(f"environment {eid}: no longer known in this session, skipped")
        return False
    if not saved.get("freeze_available"):
        lines.append(
            f"environment {eid}: the snapshot has no package list, packages left as they are"
        )
        return False
    before = {k: str(v) for k, v in (saved.get("packages") or {}).items()}
    current_text = _freeze_of(ctx, python)
    current = parse_freeze(current_text or "")
    if current_text is None:
        lines.append(f"environment {eid}: could not read the installed packages, nothing changed")
        return False
    remove = sorted(n for n in current if n not in before and n not in PROTECTED)
    reinstall = []
    for name, version in sorted(before.items()):
        if current.get(name) != version:
            req = f"{name}=={version}"
            if depresolve.parse_requirement(req) is None:
                lines.append(
                    f"environment {eid}: skipped {name} (its old version has an unusual form)"
                )
                continue
            reinstall.append(req)
    good = True
    # 用户已为这些包同意过源码构建（快照记下的闭集，只在本会话快照里）；回滚是撤回到他同意过的状态，不再弹卡。
    # 不在名单里的包照旧只装 wheel——回滚不会替用户新开源码构建的口子
    allowed = {depresolve.normalize_distribution(str(n)) for n in saved.get("source_built") or ()}
    rebuild = sorted(
        {
            depresolve.normalize_distribution(r.split("==", 1)[0])
            for r in reinstall
            if depresolve.normalize_distribution(r.split("==", 1)[0]) in allowed
        }
    )
    if remove:
        res = executors.run_uninstaller(ctx, python, remove)
        good &= bool(res.get("ok"))
        lines.append(
            f"environment {eid}: removed {', '.join(remove)}"
            if res.get("ok")
            else f"environment {eid}: could not remove {', '.join(remove)} ({res.get('code') or 'failed'})"
        )
    if reinstall:
        res = (
            executors.run_installer(ctx, python, reinstall, rebuild)
            if rebuild
            else executors.run_installer(ctx, python, reinstall)
        )
        good &= bool(res.get("ok"))
        lines.append(
            f"environment {eid}: restored {', '.join(reinstall)}"
            if res.get("ok")
            else f"environment {eid}: could not restore {', '.join(reinstall)} ({res.get('code') or 'failed'})"
        )
    if not remove and not reinstall:
        lines.append(f"environment {eid}: packages already match the snapshot")
    return good


def _gone(what: str) -> ToolResult:
    return err(
        "rollback_target_gone",
        f"{what} no longer exists on this computer (it was cleaned up), so the project cannot be pointed back at it. "
        "Create a new environment (change_python) or choose another one instead.",
    )


def _managed_target_gone(ctx: FixContext, managed: object) -> ToolResult | None:
    """快照里记的受管环境那一代还在不在（解释器文件真的在）。不在就**一个字都不改**，如实报错，不报成功。"""
    if not isinstance(managed, dict) or not managed.get("generation"):
        return None
    from .. import managedenv

    gen = str(managed["generation"])
    try:
        known = gen in managedenv.generations(ctx.project_root)
        python = managedenv.generation_python(ctx.project_root, gen)
        present = known and python.is_file()
    except Exception:  # noqa: BLE001
        present = False
    return None if present else _gone("The project's previous Tavotto environment")


def _restore_managed(ctx: FixContext, managed: object, lines: list[str]) -> bool:
    """把受管环境的 active 指回快照时的那一代（`managedenv.activate`，manifest 的既有提交点），并让池 / 缓存放弃新一代。"""
    if not isinstance(managed, dict) or not managed.get("generation"):
        return True
    from .. import managedenv, pool, projectenv

    gen = str(managed["generation"])
    if managedenv.active_generation(ctx.project_root) != gen:
        try:
            managedenv.activate(ctx.project_root, gen)
        except (OSError, ValueError):
            lines.append("the previous Tavotto environment could not be made active again")
            return False
        pool.reset_worker_python()
        pool.invalidate_project(str(ctx.project_root))
        projectenv.reset_cache(ctx.project_root)
        lines.append("the project uses its previous Tavotto environment again")
    return True


def _remembered_target_gone(ctx: FixContext) -> ToolResult | None:
    """恢复设置之后核对：项目设置里记着的解释器真的在（显式选择失效要说出来，不静默当成功）。"""
    from .. import projectenv

    try:
        rec = projectenv.remembered_record(ctx.project_root)
    except Exception:  # noqa: BLE001
        return None
    if rec and rec.get("path") and rec.get("exists") is False:
        return _gone("The environment the project was set to use")
    return None


def apply_run_arguments(ctx: FixContext, tokens: tuple) -> None:
    """把验证运行换到带 `tokens` 的准备会话上，并记进上下文（`set_run_arguments` 与回滚共用）。"""
    assert ctx.on_run_arguments_changed is not None
    ctx.on_run_arguments_changed(tokens)
    ctx.run_arguments = tokens or None
    ctx.run_arguments_changed = True


def _restore_run_arguments(ctx: FixContext, doc: dict, lines: list[str]) -> bool:
    if "run_arguments" not in doc or ctx.on_run_arguments_changed is None:
        return True
    saved = doc.get("run_arguments")
    want = tuple(saved) if isinstance(saved, list) else ()
    if tuple(ctx.run_arguments or ()) == want:
        return True
    try:
        apply_run_arguments(ctx, want)
    except Exception:  # noqa: BLE001
        lines.append("run arguments could not be restored")
        return False
    lines.append("run arguments restored to the state of the snapshot")
    return True


def _restore_r_runtime_in_session(ctx: FixContext) -> None:
    """设置回到快照之后，会话里用的 Rscript / 包库也跟着回去（之后的自检、装包用回滚后的那一对）。

    快照时这个脚本记着一对 → 用它；没记 → 回到会话开始时的那一对（`set_r_runtime` 第一次改时存进 `original`）。"""
    from .. import rruntime

    runtime = ctx.r_runtime
    assert runtime is not None
    runtime.pop("seen", None)  # 设置回到了快照：写前核对的旧值从盘上重新看
    saved = rruntime.remembered(ctx.project_root, script_rel(ctx))
    original = runtime.get("original")
    pair = saved or (original if isinstance(original, dict) else None)
    if pair is None:
        return
    runtime["rscript"] = pair.get("rscript")
    runtime["library"] = pair.get("library")
    if saved:
        runtime["changed"] = True
    else:
        runtime.pop("changed", None)


def _r_installs_since(ctx: FixContext, snap_id: str) -> list[dict]:
    """本会话里从这份快照起（含）每次 `install_r_packages` 记下的 `{path, entries, added}`：回到这份快照要把它们都撤掉。"""
    start = load(ctx, snap_id)
    since = start.get("ts") if start else None
    if not isinstance(since, (int, float)):
        return []
    out = []
    # 按快照里记的时刻比，不按 id：同一秒里的两份快照 id 只差随机后缀，字典序说明不了先后
    for sid in list_ids(ctx):
        doc = load(ctx, sid)
        ts = doc.get("ts") if doc else None
        if (
            doc is not None
            and isinstance(ts, (int, float))
            and (sid == snap_id or ts >= since)
            and isinstance(doc.get("r_library"), dict)
        ):
            out.append(doc["r_library"])
    return out


def _restore_r_library(installs: list[dict], lines: list[str]) -> bool:
    """卸掉这些安装**自己记下的**新包（`added`）：仍要「快照里没有、是真目录（不跟符号链接）、带 DESCRIPTION、名字合 CRAN 规则」。

    用户其间在别处装进同一个库的包不在 `added` 里，不碰。被升级的已有包回不到旧版本（CRAN 默认装不到旧版），如实说。"""
    if not installs:
        return True

    removed: list[str] = []
    good = True
    for saved in installs:
        library = saved.get("path")
        before = saved.get("entries")
        added = saved.get("added")
        if not isinstance(library, str) or not isinstance(before, list):
            continue
        if not isinstance(added, list):
            lines.append(
                "an R install was interrupted before its new packages were recorded; none removed"
            )
            good = False
            continue
        good &= _remove_r_packages(library, set(added) - set(before), removed, lines)
        unclaimed = saved.get("unclaimed")
        if isinstance(unclaimed, list) and unclaimed:
            lines.append(
                "an R install was interrupted; these new entries could not be attributed to it and were left "
                f"in place: {', '.join(str(n) for n in unclaimed[:20])}"
            )
    lines.append(
        f"removed R packages installed after the snapshot: {', '.join(removed)}"
        if removed
        else "no R packages had been added after the snapshot"
    )
    lines.append(
        "R packages that were upgraded keep their new version (CRAN does not offer the old one)"
    )
    return good


def _remove_r_packages(library: str, names: set[str], removed: list[str], lines: list[str]) -> bool:
    from .. import nativeggplot_setup

    good = True
    for name in sorted(names):
        path = Path(library) / name
        if (
            not nativeggplot_setup.PACKAGE_NAME.fullmatch(name)
            or path.is_symlink()
            or not path.is_dir()
            or not (path / "DESCRIPTION").is_file()
        ):
            continue
        try:
            shutil.rmtree(path)
            removed.append(name)
        except OSError:
            good = False
            lines.append(f"R package {name} could not be removed")
    return good


def rollback(ctx: FixContext, args: dict) -> ToolResult:
    snap_id = args.get("snapshot")
    doc = load(ctx, snap_id)
    if doc is None:
        known = list_ids(ctx)
        return err(
            "snapshot_unknown",
            "No such snapshot in this session."
            + (
                f" Available: {', '.join(known[-8:])}."
                if known
                else " No snapshots were taken yet."
            ),
        )
    gone = _managed_target_gone(ctx, doc.get("managed"))
    if gone is not None:
        return gone
    lines: list[str] = []
    good = _restore_settings(ctx, doc.get("settings") or {})
    if good:
        good = _restore_managed(ctx, doc.get("managed"), lines)
    lines.append(
        "project settings restored to the state of the snapshot"
        if good
        else "project settings could not be written back"
    )
    for eid, saved in (doc.get("envs") or {}).items():
        if isinstance(saved, dict):
            good &= _restore_packages(ctx, str(eid), saved, lines)
    good &= _restore_launcher(ctx, doc.get("launcher"), lines)
    good &= _restore_r_library(_r_installs_since(ctx, str(snap_id)), lines)
    if ctx.r_runtime is not None:
        _restore_r_runtime_in_session(ctx)
    good &= _restore_run_arguments(ctx, doc, lines)
    ctx.installed_here.clear()  # 环境回到装之前：之后的导入失败不再算「刚装的包」
    text = "\n".join(lines)
    gone = _remembered_target_gone(ctx)
    if gone is not None:
        return gone
    if not good:
        return err("rollback_incomplete", "The rollback did not fully succeed:\n" + text)
    res = ok(f"Rolled back to {snap_id}:\n{text}", "rolled back")
    res.mutated = True
    return res
