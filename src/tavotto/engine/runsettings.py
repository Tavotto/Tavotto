"""运行设置的「出方案 → 写入 → 撤销」（ADR 0221 修订 §十三-6；ADR 0248 第 13 期 C）。

运行参数 = `runconfig` 里这个脚本的默认配置，运行环境 = `runenv`（项目设置 `run_environment`），标准输入 = 一段固定胶水的
启动脚本（`launchscript`）。宿主插件与内置助手都从这里走：同一个摘要、同一套敏感拒绝、同一条「写之后又被改过就不撤」。

这里不记账：方案与撤销记录由调用方持有（宿主按进程，内置按任务），项目授权、脚本路径核对、参数路径范围核对也归调用方。
插件的 `bridge.py` 里还有一份冻结的旧实现，只服务没有本模块的旧引擎（两边由 `tests/test_runsettings.py` 对拍）。
"""

from __future__ import annotations

import ast
import hashlib
import json

from . import config, launchscript, pkgentry, runconfig, runenv
from .fixtools import readscope

#: 标准输入（给 `input()` / `sys.stdin` 的答案）的上限
STDIN_MAX_BYTES = 4096
STDIN_MARK = "# tavotto:run-settings stdin v1"
_STDIN_LINE = "_TAVOTTO_STDIN = "


#: 给模型看的值里替掉凭据的占位
MASK = "***"
#: 问「这个占位是不是站在凭据的位置上」用的假值：够长（过 Bearer 的下限），又不会被高熵打码当成凭据
_PROBE = "qz" * 6


def mask_text(text: str) -> str:
    """一段值里像凭据的部分换成 `***`（URL 里的口令、`key=值`、常见令牌形状、长的高熵串），其余原样。
    判据都是 `fixtools.readscope` 的，这里不另写。不做路径 / 邮箱那类通用脱敏：模型要照着改这些值。"""
    text = readscope.scrub_secret_shapes(text)
    return readscope._HIGH_ENTROPY.sub(readscope._mask_entropy, text)  # noqa: SLF001


def mask_env(env: dict) -> dict:
    """环境变量：名字像凭据的整个值遮掉，其余按内容遮。"""
    return {
        k: MASK if readscope.is_credential_name(k) and v else mask_text(v) for k, v in env.items()
    }


def mask_argv(argv: list) -> list:
    """运行参数：`--password x` / `--token=x` 这类口令旗标后面的值整个遮掉，其余按内容遮。"""
    out: list = []
    hide_next = False
    for token in argv:
        flag, eq, value = token.partition("=")
        named = flag.startswith("-") and readscope.is_credential_name(flag.lstrip("-"))
        if hide_next and not token.startswith("-"):
            out.append(MASK)
        elif named and eq:
            out.append(f"{flag}={MASK}" if value else token)
        else:
            out.append(mask_text(token))
        hide_next = named and not eq
    return out


def mask_changes(changes: dict) -> dict:
    """方案对照（`plan` 的 `changes`）给模型看的那一份。摘要与写入用的仍是原值。"""
    masks = {"argv": mask_argv, "env_set": mask_env, "stdin_text": mask_text}
    return {
        key: {side: masks[key](value) for side, value in pair.items()}
        for key, pair in changes.items()
    }


class RunSettingsError(Exception):
    """稳定码 + 给调用方转述的话。`runconfig.RunConfigError` 不包装，原样抛给调用方翻译。"""

    def __init__(self, code: str, message: str, recovery: str = ""):
        super().__init__(message)
        self.code, self.message, self.recovery = code, message, recovery


def _placeholder_refusal() -> RunSettingsError:
    return RunSettingsError(
        "bad_arguments",
        "「***」是遮掉的占位，不是原值：要保留原值就把那一项照原样传回，要改就给完整的新值。",
    )


def _probe(text: str) -> str:
    return text.replace(MASK, _PROBE)


def _left_over(value: str, probed: str, masked: str) -> bool:
    """没有原值可还原的这一项，里面的 `***` 是不是占位：整项就是它，或者换成假值后被遮值判据遮掉（站在凭据位置上）。
    判据仍是上面那几个 mask；别处的 `***`（显著性星号之类）是正常内容。`probed` / `masked` = 换了假值的那份和它遮过的样子。"""
    return value == MASK or (MASK in value and masked.count(_PROBE) < probed.count(_PROBE))


def unmask_argv(wanted: list, current: list) -> list:
    """调用方把遮过的项原样传回来 = 保留原值；占位符永远不落盘。裸的 `***` 要连前面的旗标一起对得上。

    同一个样子的遮值有好几个（`--token=a --token=b`）时按出现次序还原；个数对不上又分不清是哪一个就拒绝，不猜。"""
    shown = mask_argv(current)

    def key(tokens: list, i: int) -> tuple:
        return (tokens[i], tokens[i - 1] if tokens[i] == MASK and i else None)

    originals: dict[tuple, list] = {}
    for j, token in enumerate(current):
        if shown[j] != token:
            originals.setdefault(key(shown, j), []).append(token)
    if not originals:  # 没有可还原的原值：占位不许当新值写进去；现配置里本来就有的那一项照旧
        probed = [_probe(t) for t in wanted]
        kept = {key(current, i) for i in range(len(current))}
        for i, (token, was, now) in enumerate(zip(wanted, probed, mask_argv(probed))):
            if key(wanted, i) not in kept and _left_over(token, was, now):
                raise _placeholder_refusal()
        return list(wanted)
    out = list(wanted)
    places: dict[tuple, list] = {}
    for i, token in enumerate(wanted):
        if MASK in token:
            places.setdefault(key(wanted, i), []).append(i)
    for k, where in places.items():
        values = originals.get(k)
        if not values or (len(values) != len(where) and len(set(values)) > 1):
            raise _placeholder_refusal()
        for n, i in enumerate(where):
            out[i] = values[n] if len(values) == len(where) else values[0]
    return out


def unmask_env(wanted: dict, current: dict) -> dict:
    shown = mask_env(current)
    hidden = {name.upper(): name for name in current if shown[name] != current[name]}
    out = dict(wanted)
    for name, value in wanted.items():
        if MASK not in value:
            continue
        old = hidden.get(name.upper())
        if old is None:
            probed = _probe(value)
            if value in {shown[n] for n in hidden.values()} or (
                value != current.get(name)
                and _left_over(value, probed, mask_env({name: probed})[name])
            ):
                raise _placeholder_refusal()
        elif value == shown[old]:
            out[name] = current[old]
        else:
            raise _placeholder_refusal()
    return out


def sensitive_refusal() -> RunSettingsError:
    return RunSettingsError(
        "run_arguments_sensitive",
        "用户把这个脚本的运行参数标成了敏感（口令 / 令牌），不能经插件改。",
        "请用户在 Tavotto 窗口的「运行参数」框里自己改；不要让用户把口令发给你。",
    )


def _package_glue(project: str, script: str) -> str:
    """包里的脚本用相对导入时的包上下文（ADR 0196）：有启动脚本时 `execspec.safe_spec` 不再按模块运行，包上下文归启动脚本。

    判据唯一出处 `pkgentry.resolve`；胶水按 `__file__` 往上爬回包根（不写死绝对路径，项目挪走仍对），再设 `sys.path[0]` 与
    `__package__`。不是包里的脚本就什么都不加。"""
    try:
        entry = pkgentry.resolve(project, script, "__main__")
    except Exception:  # noqa: BLE001 — 判不出来就不加，不猜
        entry = None
    if entry is None:
        return ""
    parts = str(entry.module).split(".")
    return (
        "import os as _os\n\n"
        "_root = _os.path.abspath(__file__)\n"
        f"for _ in range({len(parts)}):\n    _root = _os.path.dirname(_root)\n"
        "if _root not in _sys.path:\n    _sys.path.insert(0, _root)\n"
        f"__package__ = {'.'.join(parts[:-1])!r}\n\n"
    )


def launcher_code(text: str, package_glue: str = "") -> str:
    return (
        f'{STDIN_MARK} (written by tavotto_run_settings_apply; clear it with stdin_text="")\n'
        "import builtins as _b\nimport io as _io\nimport sys as _sys\n\n"
        f"{_STDIN_LINE}{text!r}\n"
        "_buf = _io.StringIO(_TAVOTTO_STDIN)\n_sys.stdin = _buf\n\n\n"
        'def _tavotto_input(prompt=""):\n'
        "    _sys.stdout.write(str(prompt))\n"
        "    line = _buf.readline()\n"
        "    if not line:\n"
        '        raise EOFError("EOF when reading a line")\n'
        '    return line.rstrip("\\r\\n")\n\n\n'
        "_b.input = _tavotto_input\n"
        f"{package_glue}"
        "run_original()\n"
    )


def stdin_state(project: str, script: str) -> dict:
    """这个脚本现在的启动脚本：`raw` 原文（没有 None）、`text` 是我们写的那份里的答案、`foreign` = 别人写的。"""
    raw = launchscript.read(project, script)
    if raw is None:
        return {"raw": None, "text": "", "foreign": False}
    first, _, _rest = raw.partition("\n")
    if first.startswith(STDIN_MARK):
        for line in raw.splitlines():
            if line.startswith(_STDIN_LINE):
                try:
                    val = ast.literal_eval(line[len(_STDIN_LINE) :])
                except (ValueError, SyntaxError):
                    break
                if isinstance(val, str):
                    return {"raw": raw, "text": val, "foreign": False}
    return {"raw": raw, "text": "", "foreign": True}


def _write_stdin(project: str, script: str, text: str) -> None:
    if text:
        launchscript.write(project, script, launcher_code(text, _package_glue(project, script)))
    else:
        launchscript.remove(project, script)


def _restore_launcher(project: str, script: str, raw: str | None) -> None:
    if raw is None:
        launchscript.remove(project, script)
    else:
        launchscript.write(project, script, raw)


def state(project: str, script: str) -> dict:
    cfg = runconfig.default_config(project, script)
    return {
        "config_id": cfg.id if cfg else None,
        "argv": list(cfg.argv) if cfg and cfg.argv is not None else [],
        "sensitive": bool(cfg and cfg.sensitive),
        "env": runenv.for_project(project),
        "stdin": stdin_state(project, script),
    }


def digest(project: str, script: str, current: dict, proposed: dict) -> str:
    body = json.dumps(
        {
            "project": config.normalize_path_identity(project),
            "script": script,
            "current": {k: current[k] for k in ("config_id", "argv", "env")},
            "launcher": (current.get("stdin") or {}).get("raw"),
            "proposed": proposed,
        },
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]


def plan(
    project: str,
    script: str,
    *,
    argv: object = None,
    env_set: object = None,
    env_clear: object = None,
    stdin_text: object = None,
    check_argv=None,
) -> tuple[dict, dict]:
    """只算不写。回 `(view, proposed)`：`view` = `{script, changed, changes, echo_digest}`（值是原样的，给模型前由调用方遮），
    `proposed` 交 `apply` 用。`check_argv(tokens)` 是调用方对参数里路径的范围核对。"""
    if argv is None and env_set is None and env_clear is None and stdin_text is None:
        raise RunSettingsError(
            "bad_arguments", "至少给 argv、env_set、env_clear、stdin_text 之一。"
        )
    cur = state(project, script)
    proposed: dict = {}
    if argv is not None:
        tokens = list(runconfig.validate_argv(argv))
        if cur["sensitive"]:
            raise sensitive_refusal()
        tokens = unmask_argv(tokens, cur["argv"])
        if check_argv is not None:
            check_argv(tokens)
        proposed["argv"] = tokens
    if env_set is not None or env_clear is not None:
        clear = [] if env_clear is None else env_clear
        if not isinstance(clear, list) or not all(isinstance(n, str) and n for n in clear):
            raise RunSettingsError("bad_arguments", "env_clear 必须是变量名数组。")
        try:
            wanted = runenv.clean(set_vars=env_set)
            set_names = {n.upper() for n in wanted.get("set", {})}
            if {n.upper() for n in clear} & set_names:
                raise RunSettingsError("bad_arguments", "同一个变量不能既设置又清除。")
            gone = {n.upper() for n in clear} | set_names
            merged = {k: v for k, v in cur["env"]["set"].items() if k.upper() not in gone}
            merged.update(unmask_env(wanted.get("set", {}), cur["env"]["set"]))
            runenv.clean(set_vars=merged)  # 合并后整体再核一遍（个数上限、重名）
        except runenv.RunEnvError as exc:
            raise RunSettingsError(exc.code, str(exc)) from exc
        proposed["env_set"] = merged
    if stdin_text is not None:
        if not isinstance(stdin_text, str):
            raise RunSettingsError("bad_arguments", 'stdin_text 必须是字符串（"" = 清除）。')
        if "\x00" in stdin_text:
            raise RunSettingsError("bad_arguments", "stdin_text 不能含 NUL 字符。")
        if len(stdin_text.encode("utf-8")) > STDIN_MAX_BYTES:
            raise RunSettingsError(
                "bad_arguments",
                f"stdin_text 超过 {STDIN_MAX_BYTES // 1024} KB；标准输入只放脚本要的几行答案。",
            )
        if cur["sensitive"]:
            raise sensitive_refusal()
        if cur["stdin"]["foreign"]:
            raise RunSettingsError(
                "launcher_foreign",
                "这个脚本已经有一份别人写的启动脚本（修复工具或用户的），不能在它上面改标准输入。",
            )
        old_text = cur["stdin"]["text"]
        if MASK in stdin_text and mask_text(old_text) != old_text:
            if stdin_text != mask_text(old_text):
                raise _placeholder_refusal()
            stdin_text = old_text
        elif MASK in stdin_text and stdin_text != old_text:
            probed = _probe(stdin_text)
            if MASK in stdin_text.splitlines() or _left_over(stdin_text, probed, mask_text(probed)):
                raise _placeholder_refusal()
        proposed["stdin_text"] = stdin_text
    changes: dict = {}
    if "argv" in proposed and proposed["argv"] != cur["argv"]:
        changes["argv"] = {"current": cur["argv"], "proposed": proposed["argv"]}
    if "env_set" in proposed and proposed["env_set"] != cur["env"]["set"]:
        changes["env_set"] = {"current": cur["env"]["set"], "proposed": proposed["env_set"]}
    if "stdin_text" in proposed and proposed["stdin_text"] != cur["stdin"]["text"]:
        changes["stdin_text"] = {
            "current": cur["stdin"]["text"],
            "proposed": proposed["stdin_text"],
        }
    view = {"script": script, "changed": bool(changes), "changes": changes, "echo_digest": None}
    if changes:
        view["echo_digest"] = digest(project, script, cur, proposed)
    return view, proposed


def _use_config(project: str, script: str, config_id: str | None, launch: dict | None) -> None:
    """换默认运行配置，同一次写入里把「上次成功的启动记录」换成 `launch`（换参数时是 None = 清掉）：旧记录留着，
    重新打开会沿用旧参数（`launchctx.reusable_run_config`）。"""
    runconfig.commit_success(
        project, script, launch, default_config_id=config_id, update_default=True
    )


def apply(project: str, script: str, proposed: dict, echo_digest: str, *, source: str) -> dict:
    """照方案写入（整体成或整体不动）。回撤销记录；出方案之后设置被改过就什么都不写。"""
    cur = state(project, script)
    if digest(project, script, cur, proposed) != echo_digest:
        raise RunSettingsError(
            "run_settings_changed",
            "出方案之后这个项目的运行设置被改过了（桌面或别人）；没有写入。重新出一份方案再对照。",
        )
    if ("argv" in proposed or "stdin_text" in proposed) and cur["sensitive"]:
        raise sensitive_refusal()
    undo_record: dict = {"project": project, "script": script}
    try:
        launch = None
        if "argv" in proposed:
            launch = runconfig.launch_record(project, script)
            cfg = runconfig.put(project, script, proposed["argv"], source=source)
            new_id = cfg.id if cfg else None
            _use_config(project, script, new_id, None)
            undo_record["argv"] = {"before": cur["config_id"], "after": new_id}
        try:
            if "env_set" in proposed:
                before = cur["env"]
                runenv.write(project, {**before, "set": proposed["env_set"]})
                undo_record["env"] = {"before": before, "after": runenv.for_project(project)}
            if "stdin_text" in proposed and proposed["stdin_text"] != cur["stdin"]["text"]:
                _write_stdin(project, script, proposed["stdin_text"])
                undo_record["stdin"] = {
                    "before": cur["stdin"]["raw"],
                    "after": stdin_state(project, script)["raw"],
                }
        except Exception:
            # 整体提交或整体不动：前面已写的一项退回去
            if "env" in undo_record:
                runenv.write(project, undo_record["env"]["before"])
            if "argv" in undo_record:
                _use_config(project, script, cur["config_id"], launch)
            raise
    except runconfig.RunConfigError:
        raise
    except (OSError, ValueError) as exc:
        raise RunSettingsError("run_settings_not_saved", "运行设置没能保存。") from exc
    return undo_record


def _redo(project: str, script: str, record: dict, done: list[str]) -> None:
    """撤销中途失败：把已经恢复的几项再写回 apply 之后的样子（尽力而为，再失败也不盖掉原来的错误）。"""
    try:
        if "stdin" in done:
            _restore_launcher(project, script, record["stdin"]["after"])
        if "env" in done:
            runenv.write(project, record["env"]["after"])
    except Exception:  # noqa: BLE001
        pass


def undo(record: dict) -> list[str]:
    """按撤销记录恢复，回恢复了哪几项。那次写入之后又被改过就不动（不替用户覆盖）。"""
    project, script = record["project"], record["script"]
    cur = state(project, script)
    if (
        ("argv" in record and cur["config_id"] != record["argv"]["after"])
        or ("env" in record and cur["env"] != record["env"]["after"])
        or ("stdin" in record and cur["stdin"]["raw"] != record["stdin"]["after"])
    ):
        raise RunSettingsError(
            "run_settings_changed", "那次写入之后运行设置又被改过，没有撤销（不替用户覆盖）。"
        )
    done: list[str] = []
    try:
        if "stdin" in record:
            _restore_launcher(project, script, record["stdin"]["before"])
            done.append("stdin")
        if "env" in record:
            runenv.write(project, record["env"]["before"])
            done.append("env")
        if "argv" in record:
            _use_config(project, script, record["argv"]["before"], None)
    except runconfig.RunConfigError:
        _redo(project, script, record, done)
        raise
    except (OSError, ValueError) as exc:
        # 几项要么一起恢复、要么都留在 apply 之后：否则同一个 token 再试会被判「又被改过」
        _redo(project, script, record, done)
        raise RunSettingsError("run_settings_not_saved", "运行设置没能恢复。") from exc
    return [k for k in ("argv", "env", "stdin") if k in record]
