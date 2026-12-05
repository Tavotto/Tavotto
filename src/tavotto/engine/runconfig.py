"""运行配置（T03）：用户手动给的**精确 argv**，与「产物绑定它的原配置」所需的本机登记。

safe 档以前 argv 恒空（ADR 0014 §2），要参数的脚本只能走 `tavotto run --` native。T03 让用户在界面里给
一串**原样 token**：空串、空格、中文、重复、负数、粘连选项、`--`、子命令都按数组原样交给脚本的
`sys.argv[1:]`——Tavotto 不拆、不合并、不重排。本模块只做三件事：

* **校验**（`validate_argv`）：字符串数组、有界、无 NUL；坏的当场拒绝，不截断、不"修好"。
* **登记**（`put` / `select`）：每个 (项目, 脚本, argv) 一个本机不透明引用 `rc_…`。引用进资产 id、
  描述符与回执；**argv 原文只在本机登记里**，不进公开身份、诊断、遥测。登记不可变：用户"编辑"
  参数 = 新的 token 列表 = 新的引用（新修订），在途的执行与已有产物仍指着它们当时的那一条，
  所以编辑不会改变在途 spec，也不会让旧产物冷重放时读到"最新配置"。
* **降级**（异常码）：本机没有这条引用（别的机器保存的文档）、敏感值没落盘（重启后）、登记来自更新
  的版本——一律**显式拒绝**，绝不回落成空 argv 去跑（那会用错参数产出一张看似正常的图）。

存放：`<data_dir>/runconfigs/<项目摘要>.json`，**Tavotto 自己的数据目录**，不写用户项目，所以只读项目
照样能用、也不需要登记保留文件名。`sensitive=True` 的配置只活在进程内存里（文件里只留
"有过一条敏感配置"的占位）：重启后选它会得到 `run_config_secret_missing`，让用户重新提供。

纯标准库；Flask 父进程侧。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import atomicio, config, execspec

LOG = logging.getLogger("tavotto.runconfig")

ID_PREFIX = "rc_"
#: `put` 生成的引用形状（`ID_PREFIX` + 12 位小写十六进制）。登记校验、`get` 与资产 id 后缀解析
#: （`runtimeasset._RUN_CONFIG_TAIL`）共用这一个，不各写一份。
ID_RE = re.compile(re.escape(ID_PREFIX) + r"[0-9a-f]{12}")
FORMAT_VERSION = 1
#: 单个项目最多记多少条配置（超出丢最老的**未被磁盘面板默认引用**的；被丢的引用之后得到 `run_config_missing`，不会静默换成别的）
MAX_CONFIGS = 400

ERROR_INVALID_ARGV = "invalid_argv"
ERROR_MISSING = "run_config_missing"
ERROR_SECRET_MISSING = "run_config_secret_missing"
ERROR_UNSUPPORTED = "run_config_unsupported"
ERROR_UNREADABLE = "run_config_unreadable"
ERROR_CODES = (
    ERROR_INVALID_ARGV,
    ERROR_MISSING,
    ERROR_SECRET_MISSING,
    ERROR_UNSUPPORTED,
    ERROR_UNREADABLE,
)


class RunConfigError(Exception):
    """运行配置不能用。`code` 是稳定码（`ERROR_CODES`），`reason` 是不含参数值的短理由。"""

    code = ERROR_MISSING

    def __init__(self, message: str, *, reason: str = "") -> None:
        super().__init__(message)
        self.reason = reason

    def to_payload(self) -> dict:
        # `reason` 是给程序 / 诊断看的短码（不含参数值），不进文案占位符：界面文案只按 `code` 翻
        out = {"error": str(self), "code": self.code, "params": {}}
        if self.reason:
            out["reason"] = self.reason
        return out


class InvalidArgv(RunConfigError):
    code = ERROR_INVALID_ARGV


class RunConfigMissing(RunConfigError):
    code = ERROR_MISSING


class RunConfigSecretMissing(RunConfigError):
    code = ERROR_SECRET_MISSING


class RunConfigUnsupported(RunConfigError):
    code = ERROR_UNSUPPORTED


class RunConfigUnreadable(RunConfigError):
    """登记文件存在但读不出 / 格式坏（截断、非 JSON、顶层或 configs / defaults 类型不对）。
    **不是"没有登记"**：把它当空会让磁盘面板的默认参数悄悄丢掉、下次按空 argv 重跑出一张错图。"""

    code = ERROR_UNREADABLE


@dataclasses.dataclass(frozen=True)
class RunConfig:
    """一条已登记的运行配置。`argv is None` = 敏感配置在本进程里已经不在了。"""

    id: str
    script: str
    argv: tuple[str, ...] | None
    sensitive: bool
    source: str
    created_at: float

    @property
    def executable(self) -> bool:
        """此刻还能按它运行：敏感配置的秘密值已不在（重启后）= 不能（`selection()` 会抛 `run_config_secret_missing`）。"""
        return self.argv is not None

    def public(self) -> dict:
        """公开投影：**没有参数值**。给前端 / 计划 / 诊断用。"""
        return {
            "id": self.id,
            "script": self.script,
            "argv_count": None if self.argv is None else len(self.argv),
            "sensitive": self.sensitive,
            "source": self.source,
        }


def validate_argv(raw) -> tuple[str, ...]:
    """用户给的 token 列表 → 元组。必须是字符串数组；空数组合法（= 没有参数）。

    不接受一整串 shell 命令（`"--freq 2"`）：那需要猜 token 边界，猜错就静默改了参数。"""
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        raise InvalidArgv("argv 必须是字符串数组（每个 token 一项）", reason="not_a_list")
    if not all(isinstance(a, str) for a in raw):
        raise InvalidArgv("argv 的每一项都必须是字符串", reason="not_a_string")
    if len(raw) > execspec.MAX_ARGV_TOKENS:
        raise InvalidArgv("argv 的 token 太多", reason="too_many_tokens")
    if sum(len(a) for a in raw) > execspec.MAX_ARGV_CHARS:
        raise InvalidArgv("argv 总长度超出上限", reason="too_long")
    if any("\x00" in a for a in raw):
        raise InvalidArgv("argv 的 token 不能含 NUL 字符", reason="nul_character")
    if len(execspec.argv_wire(raw)) > execspec.MAX_ARGV_WIRE_CHARS:
        raise InvalidArgv("argv 序列化后超出载荷长度上限", reason="too_long")
    return tuple(raw)


# ---------------------------------------------------------------------------
# 登记
# ---------------------------------------------------------------------------
_LOCK = threading.RLock()
_STORE_LOCKS = threading.local()
#: 敏感配置的 argv：只在进程内存里。键 (项目, 配置 id)。
_SECRETS: dict[tuple[str, str], tuple[str, ...]] = {}


def project_identity(project_root: str | Path) -> str:
    """项目身份串：与 `app._project_id()` / `pool._norm_dir()` 共用 `config.normalize_path_identity`
    （按**卷**判大小写；macOS APFS 上 `os.path.normcase` 是 no-op，同一项目换个大小写打开会哈希到另一份登记）。"""
    return config.normalize_path_identity(os.path.normpath(os.path.abspath(str(project_root))))


def _norm_project(project_root: str | Path) -> str:
    return project_identity(project_root)


def _digest_path(identity: str) -> Path:
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return config.data_path("runconfigs", f"{digest}.json")


def store_path(project_root: str | Path) -> Path:
    return _digest_path(project_identity(project_root))


@contextmanager
def _store_guard(project_root: str | Path):
    """本版本全部读改写共用：进程内可重入锁 + 每份登记的跨进程锁。

    不把 atomicio 的原子替换冒充 CAS；不遵守此锁的旧进程/外部编辑不在保护内。
    """
    from . import layoutsession

    with _LOCK:
        path = store_path(project_root)
        lock_path = path.parent.resolve() / (path.name + ".lock")
        held = getattr(_STORE_LOCKS, "held", None)
        if held is None:
            held = _STORE_LOCKS.held = set()
        if lock_path in held:
            yield
            return
        try:
            fd = layoutsession.acquire_file_lock(
                lock_path, time.monotonic() + layoutsession.LOCK_TIMEOUT_S
            )
        except OSError as exc:
            raise RunConfigUnreadable(
                "运行参数记录暂时无法安全更新，请稍后重试", reason="store_lock_unavailable"
            ) from exc
        if fd is None:
            raise RunConfigUnreadable(
                "运行参数记录暂时无法安全更新，请稍后重试", reason="store_lock_unavailable"
            )
        held.add(lock_path)
        try:
            yield
        finally:
            held.remove(lock_path)
            layoutsession.release_file_lock(fd)


def _locate(project_root: str | Path) -> tuple[Path, str] | None:
    """找到登记文件并读出原文（只按 `project_identity` 一个身份定位；#812 分支上未发布的旧
    normcase 文件名格式不做迁移）。**不存在 = None**；
    存在却读不了（权限 / 非 UTF-8 / IO 错）= `RunConfigUnreadable`，不当它不存在。"""
    path = store_path(project_root)
    try:
        return path, path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError) as exc:
        raise RunConfigUnreadable(
            "这个项目的运行参数记录读不出来（文件损坏或无法访问）；为避免用错参数出图，已停止运行",
            reason="unreadable_file",
        ) from exc


def _read(project_root: str | Path, *, preserve: bool = False) -> dict:
    """读登记（整份）。**不存在 = 空**；**读不出 / 格式坏 = `RunConfigUnreadable`**（显式失败，
    绝不当空：否则磁盘面板默认参数悄悄丢掉、下次按空 argv 重跑）；**更新版本写的文件拒绝**
    （`RunConfigUnsupported`）。

    读写两条路径同一纪律：写路径（`put` / `set_default`）遇到坏登记也失败关闭，**不改动磁盘文件**
    ——不自动隔离重建（重建会让别的脚本的默认配置凭空消失，下次按空 argv 重跑）。
    恢复由用户显式进行：修复或删除该登记文件后重试。"""
    found = _locate(project_root)
    if found is None:
        if preserve:
            return {"configs": {}}
        return {"configs": {}, "defaults": {}, "launches": {}, "captures": {}}
    return _parse(found[1], preserve=preserve)


def _parse(raw: str, *, preserve: bool = False) -> dict:
    bad = RunConfigUnreadable(
        "这个项目的运行参数记录已损坏（格式不对）；为避免用错参数出图，已停止运行",
        reason="malformed_store",
    )
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise bad from exc
    if not isinstance(data, dict):
        raise bad
    version = data.get("version")
    if isinstance(version, int) and not isinstance(version, bool) and version > FORMAT_VERSION:
        raise RunConfigUnsupported(
            "这份运行配置是更新版本的 Tavotto 写的，当前版本读不懂", reason="newer_format"
        )
    if "version" in data and (
        not isinstance(version, int) or isinstance(version, bool) or version < 1
    ):
        raise bad
    configs, defaults = data.get("configs", {}), data.get("defaults", {})
    if not _schema_ok(configs, defaults):
        raise bad
    # P09：最近一次成功的启动上下文（见 `set_launch_record`）。可选字段，不升 FORMAT_VERSION；
    # 形状不对的整份丢弃为空（它只是「可复用的证据」，坏了 = 没有证据 = 重新核验，不是危险默认）
    launches = data.get("launches", {})
    launches = (
        {k: v for k, v in launches.items() if isinstance(k, str) and _launch_record_ok(v)}
        if isinstance(launches, dict)
        else {}
    )
    # Capture history is listing evidence, never an execution default. Missing or malformed
    # history must retain legacy placeholders, not invent an argument-free absence.
    captures = data.get("captures", {})
    captures = (
        {k: v for k, v in captures.items() if isinstance(k, str) and _capture_history_ok(v)}
        if isinstance(captures, dict)
        else {}
    )
    if preserve:
        # 导入只改 configs，不借旧读取的 best-effort 规范化清理执行证据。
        if launches != data.get("launches", {}) or captures != data.get("captures", {}):
            raise bad
        return {**data, "configs": configs}
    return {"configs": configs, "defaults": defaults, "launches": launches, "captures": captures}


def _capture_history_ok(rec) -> bool:
    if not isinstance(rec, dict) or not isinstance(rec.get("runs"), dict):
        return False
    discovered = rec.get("discovered", [])
    if not isinstance(discovered, list) or not all(isinstance(s, str) for s in discovered):
        return False
    legacy = rec.get("legacy_stems")
    if not isinstance(legacy, list) or not all(isinstance(s, str) for s in legacy):
        return False
    return all(
        isinstance(cid, str)
        and (not cid or ID_RE.fullmatch(cid))
        and isinstance(stems, list)
        and all(isinstance(s, str) for s in stems)
        for cid, stems in rec["runs"].items()
    )


def _is_str(x) -> bool:
    return isinstance(x, str)


def _launch_record_ok(rec) -> bool:
    """启动记录的深校验（形状与 `launchctx.build_record` 一一对应）。只是「可复用的证据」：任何字段类型不对 =
    这一条丢掉（等于没有证据、重新核验），而不是留着让 `verify` 在某个嵌套字段上抛 AttributeError。"""
    if not isinstance(rec, dict):
        return False
    interp, lau, src = rec.get("interpreter"), rec.get("launcher"), rec.get("source")
    if not (isinstance(interp, dict) and isinstance(lau, dict) and isinstance(src, dict)):
        return False
    if not (_is_str(interp.get("path")) and _is_str(interp.get("source"))):
        return False
    if not _is_str(interp.get("generation")):
        return False
    if "project_decided" in interp and not isinstance(interp["project_decided"], bool):
        return False
    if not _is_str(lau.get("kind")):
        return False
    for key in ("conda_exe", "prefix"):
        if key in lau and not _is_str(lau[key]):
            return False
    if not (_is_str(rec.get("env_state")) and _is_str(rec.get("cwd_mode"))):
        return False
    cid = rec.get("run_config")
    if cid is not None and not (_is_str(cid) and ID_RE.fullmatch(cid)):
        return False
    if not isinstance(rec.get("run_sensitive", False), bool):
        return False
    if not _is_str(rec.get("binding_revision", "")):
        return False
    if "recorded_at" in rec and not _is_number(rec["recorded_at"]):
        return False
    if not _is_str(src.get("script_sha1")):
        return False
    basis = src.get("basis")
    if not isinstance(basis, dict):
        return False
    return all(_is_str(k) and (v is None or _is_str(v)) for k, v in basis.items())


def _is_number(x) -> bool:
    return (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and x == x
        and abs(x) != float("inf")
    )


def _schema_ok(configs, defaults) -> bool:
    """整份登记的结构校验——与 `put` 实际写出的格式一一对应。语法合法但内容坏的登记（如
    `"defaults": {"s.py": 123}`）不能靠各读取点各自"碰到再跳过"：那会把坏默认当成没有默认、按空 argv
    重跑。任何一处不符 = 整份不可信 = `RunConfigUnreadable`。
    默认指向**不存在**的配置 id 不在此列（结构合法，由 `get` 报 `run_config_missing`）。"""
    if not isinstance(configs, dict) or not isinstance(defaults, dict):
        return False
    for cid, rec in configs.items():
        if not isinstance(cid, str) or not ID_RE.fullmatch(cid) or not isinstance(rec, dict):
            return False
        if not isinstance(rec.get("script"), str) or not isinstance(rec.get("source"), str):
            return False
        if not isinstance(rec.get("sensitive"), bool) or not _is_number(rec.get("created_at")):
            return False
        argv = rec.get("argv")
        if rec["sensitive"]:
            if argv is not None:  # 敏感配置的 argv 绝不落盘
                return False
        else:
            # 与 put() 同一套边界：复用 validate_argv（不另写规则），且非空（put 不登记空 argv）
            if not isinstance(argv, list) or not argv:
                return False
            try:
                validate_argv(argv)
            except InvalidArgv:
                return False
    for script, cid in defaults.items():
        if not isinstance(script, str) or not isinstance(cid, str) or not ID_RE.fullmatch(cid):
            return False
    return True


def _write(project_root: str | Path, data: dict, *, preserve: bool = False) -> None:
    path = store_path(project_root)
    lock_path = path.parent.resolve() / (path.name + ".lock")
    if lock_path not in getattr(_STORE_LOCKS, "held", ()):
        raise RuntimeError("运行配置读改写必须持有共同 store guard")
    path.parent.mkdir(parents=True, exist_ok=True)
    out = {"version": FORMAT_VERSION, **data}
    if not preserve and not out.get("launches"):
        out.pop("launches", None)  # 没有成功记录时文件字节与 P09 之前一致
    if not preserve and not out.get("captures"):
        out.pop("captures", None)
    atomicio.write_json(path, out)


def forget_configs(project_root: str | Path, script: str, config_ids) -> None:
    """删掉这个脚本名下的这几条配置（只认 `script` 对得上的），指着它们的默认配置一并清掉。给「接回脚本没成、
    撤销这次带过来的参数」用（`scriptrelink`，ADR 0211 第一期 6）；别的配置、别的脚本一条不动。"""
    ids = set(config_ids)
    root = _norm_project(project_root)
    with _store_guard(project_root):
        data = _read(project_root)
        configs = data["configs"]
        gone = {cid for cid in ids if (configs.get(cid) or {}).get("script") == script}
        if not gone:
            return
        for cid in gone:
            configs.pop(cid, None)
            _SECRETS.pop((root, cid), None)
        if data["defaults"].get(script) in gone:
            data["defaults"].pop(script, None)
        _write(project_root, data)


def migrate_store(old_root: str | Path, new_root: str | Path) -> bool:
    """项目整夹挪走（ADR 0211 第一期 5）：旧项目身份下的运行配置登记搬到新身份下。回「这次写了没有」。

    * 搬：配置（argv 原样、引用 id 不变——文档与产物里记着的引用照旧解析得到）、各脚本的默认配置、捕获史；
    * **不搬启动记录**（`launches`）：那是「这台机器上哪个解释器 / 启动器跑成过」的复用证据，属于解释器信任，
      ADR 0021 §7.1 要求项目挪走后重新确认；
    * 新身份下已有登记就不动（幂等，也不盖掉用户在新路径上新存的配置）；旧登记原样留着；
    * 读不出旧登记（损坏 / 更新版本）抛对应错误，调用方记日志、下次重试——不写半份。"""
    with _store_guard(old_root):
        if _locate(old_root) is None:
            return False
        data = _read(old_root)
    with _store_guard(new_root):
        if _locate(new_root) is not None:
            return False
        moved = {k: v for k, v in data.items() if k != "launches"}
        _write(new_root, moved)
        return True


def _load(project_root: str | Path) -> dict[str, dict]:
    return _read(project_root)["configs"]


def _record_to_config(project_root: str | Path, cid: str, rec: dict) -> RunConfig | None:
    if not isinstance(rec, dict) or not isinstance(rec.get("script"), str):
        return None
    sensitive = bool(rec.get("sensitive"))
    if sensitive:
        argv = _SECRETS.get((_norm_project(project_root), cid))
    else:
        raw = rec.get("argv")
        if not isinstance(raw, list) or not all(isinstance(a, str) for a in raw):
            return None
        argv = tuple(raw)
    return RunConfig(
        id=cid,
        script=rec["script"],
        argv=argv,
        sensitive=sensitive,
        source=str(rec.get("source") or "user"),
        created_at=float(rec.get("created_at") or 0.0),
    )


def put(
    project_root: str | Path,
    script: str,
    argv,
    *,
    sensitive: bool = False,
    source: str = "user",
) -> RunConfig | None:
    """登记 (项目, 脚本, argv)，返回它的配置；**空 argv 回 None**（没有配置，旧行为）。

    同一 (脚本, argv, 敏感标记) 复用已有引用——"没改"不生出新修订；改了任何一个 token 就是新引用。"""
    tokens = validate_argv(argv)
    if not tokens:
        return None
    root = _norm_project(project_root)
    with _store_guard(project_root):
        data = _read(project_root)
        configs = data["configs"]
        for cid, rec in configs.items():
            cfg = _record_to_config(project_root, cid, rec)
            if (
                cfg is not None
                and cfg.script == script
                and cfg.sensitive == bool(sensitive)
                and cfg.argv == tokens
            ):
                return cfg
        cid = ID_PREFIX + secrets.token_hex(6)
        while cid in configs:  # pragma: no cover — 48 位随机撞上的概率可以忽略，但别靠概率
            cid = ID_PREFIX + secrets.token_hex(6)
        now = time.time()
        configs[cid] = {
            "script": script,
            "argv": None if sensitive else list(tokens),
            "sensitive": bool(sensitive),
            "source": source,
            "created_at": now,
        }
        if sensitive:
            _SECRETS[(root, cid)] = tokens
        if len(configs) > MAX_CONFIGS:
            # 被磁盘面板默认引用的配置不淘汰（淘汰会连带删掉默认，面板之后静默回落成空 argv 重跑）；
            # 刚登记的这条也不动。全被引用时登记数可超过上限，上界是脚本数（默认按脚本各一条）。
            pinned = {v for v in data["defaults"].values() if isinstance(v, str)} | {cid}
            evictable = [k for k in configs if k not in pinned]
            for old in sorted(evictable, key=lambda k: float(configs[k].get("created_at") or 0))[
                : len(configs) - MAX_CONFIGS
            ]:
                configs.pop(old, None)
                _SECRETS.pop((root, old), None)
        _write(project_root, data)
        return _record_to_config(project_root, cid, configs[cid])


def validate_portable(records) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Validate a complete batch without touching any project or local state."""
    from . import packagemembers

    invalid = RunConfigUnsupported("无法导入这份运行配置", reason="portable_record_invalid")
    if not isinstance(records, (list, tuple)):
        raise invalid
    incoming = {}
    for row in records:
        if (
            not isinstance(row, dict)
            or set(row) != {"id", "script", "argv"}
            or not isinstance(row["id"], str)
            or not ID_RE.fullmatch(row["id"])
            or not isinstance(row["script"], str)
        ):
            raise invalid
        try:
            packagemembers.project_member_key("scripts/" + row["script"])
        except packagemembers.PackageError as exc:
            raise RunConfigUnsupported(
                "运行配置的脚本身份不可携带", reason="portable_script_invalid"
            ) from exc
        tokens = validate_argv(row["argv"])
        if not tokens:
            raise InvalidArgv("空参数不对应运行配置引用", reason="portable_empty_argv")
        value = row["script"], tokens
        if row["id"] in incoming and incoming[row["id"]] != value:
            raise RunConfigUnsupported(
                "同一运行配置引用的内容不一致", reason="portable_id_conflict"
            )
        incoming[row["id"]] = value
    try:
        # 同最终写入的 UTF-8/有限数入口；转义 JSON 也可能携带不可保存的孤立 surrogate。
        atomicio.dumps_json(incoming)
    except (UnicodeError, OSError) as exc:
        raise RunConfigUnsupported(
            "运行配置无法无损保存", reason="portable_record_invalid"
        ) from exc
    return incoming


def import_portable(
    project_root: str | Path, records
) -> tuple[tuple[RunConfig, ...], dict[str, int]]:
    """Import validated suggestions in one write, preserving local choices and secrets."""
    incoming = validate_portable(records)
    skipped = {"conflict": 0, "capacity": 0}
    with _store_guard(project_root):
        data = _read(project_root, preserve=True)
        configs = data["configs"]
        imported = []
        changed = False
        for cid, (script, tokens) in incoming.items():
            if cid in configs:
                existing = configs[cid]
                if (
                    existing["sensitive"]
                    or existing["script"] != script
                    or tuple(existing["argv"]) != tokens
                ):
                    skipped["conflict"] += 1
                    continue
            else:
                if len(configs) >= MAX_CONFIGS:
                    skipped["capacity"] += 1
                    continue
                configs[cid] = {
                    "script": script,
                    "argv": list(tokens),
                    "sensitive": False,
                    "source": "portable",
                    "created_at": time.time(),
                }
                changed = True
            imported.append(_record_to_config(project_root, cid, configs[cid]))
        if changed:
            try:
                _write(project_root, data, preserve=True)
            except (OSError, UnicodeError) as exc:
                raise RunConfigUnreadable(
                    "运行配置导入写入失败，请检查登记后重试", reason="portable_write_failed"
                ) from exc
        return tuple(imported), skipped


def get(project_root: str | Path, config_id: str, *, script: str | None = None) -> RunConfig:
    """按引用取配置。本机没有 / 脚本对不上 → `RunConfigMissing`；敏感值已不在 → `RunConfigSecretMissing`。"""
    if not isinstance(config_id, str) or not config_id.startswith(ID_PREFIX):
        raise RunConfigMissing("没有这条运行配置", reason="malformed_reference")
    with _LOCK:
        rec = _load(project_root).get(config_id)
        cfg = _record_to_config(project_root, config_id, rec) if rec is not None else None
    if cfg is None:
        raise RunConfigMissing(
            "这台机器上没有这张图当初用的运行参数（可能来自另一台机器，或登记已清理）；请重新输入参数后再运行",
            reason="not_on_this_machine",
        )
    if script is not None and cfg.script != script:
        raise RunConfigMissing("这条运行配置不属于这个脚本", reason="script_mismatch")
    if cfg.argv is None:
        raise RunConfigSecretMissing(
            "这次运行含敏感参数，没有保存；请重新输入后再运行", reason="secret_not_kept"
        )
    return cfg


def selection(project_root: str | Path, config_id: str, *, script: str | None = None):
    """`get()` + 转成 pool 吃的 `execspec.RunSelection`。"""
    cfg = get(project_root, config_id, script=script)
    return execspec.RunSelection(config_id=cfg.id, argv=cfg.argv or (), sensitive=cfg.sensitive)


def selection_for(
    project_root: str | Path, script: str, argv, *, sensitive: bool = False, source: str = "user"
):
    """用户这次给的 token → `RunSelection`（空 argv → None，旧行为）。登记 + 校验一次做完。

    `source` 只记「这份配置最初从哪个入口来」（`user` = 界面、`mcp` = Agent 经插件提交）：同一 (脚本, argv) 两个入口
    得到**同一个**引用（T10：GUI 与 MCP 同一份执行意图），它不进身份、不进池键。"""
    cfg = put(project_root, script, argv, sensitive=sensitive, source=source)
    return (
        None
        if cfg is None
        else execspec.RunSelection(config_id=cfg.id, argv=cfg.argv or (), sensitive=cfg.sensitive)
    )


def configs_of(project_root: str | Path, script: str) -> list[RunConfig]:
    """这个脚本登记过的配置（新→旧）；单条读不出的记录跳过。给素材清单列"同一脚本的几份配置"用。
    登记整份读不出 / 更新版本写的 → `RunConfigError` 原样抛出（不当空列表：否则素材清单静默漏掉所有带参数变体）。"""
    with _LOCK:
        configs = _load(project_root)
    out = []
    for cid, rec in configs.items():
        cfg = _record_to_config(project_root, cid, rec)
        if cfg is not None and cfg.script == script:
            out.append(cfg)
    return sorted(out, key=lambda c: -c.created_at)


def executable_configs_of(project_root: str | Path, script: str) -> list[RunConfig]:
    """`configs_of` 里**此刻真能运行**的那些：敏感值已不在的占位被滤掉（打开只会得到 `run_config_secret_missing`）。

    给「这个脚本的 cache 算不算可直接编辑的证据」用（`probe.captured_stems`）。整份登记读不出 / 来自新版本时
    `RunConfigError` **原样抛出**，不当空列表：素材清单（`configs_of`）此时整个报 `run_config_unreadable`，连无参数变体也打不开，
    把「读不出」说成「没有配置」会让 cache 被当成可编辑证据（#819 r4232390785）。调用方必须区分这两种情形。"""
    return [cfg for cfg in configs_of(project_root, script) if cfg.executable]


def forget_secrets() -> None:
    """测试与"清除敏感值"用：模拟进程重启后敏感配置不在了。"""
    with _LOCK:
        _SECRETS.clear()


# ---------------------------------------------------------------------------
# Durable capture provenance (independent of preview cache eviction)
# ---------------------------------------------------------------------------
def record_discovered(project_root: str | Path, discoveries: dict[str, set[str]]) -> None:
    """Remember newly published static candidates locally, never in the project registry."""
    if not any(discoveries.values()):
        return
    try:
        with _store_guard(project_root):
            data = _read(project_root)
            changed = False
            for script, stems in discoveries.items():
                if not stems:
                    continue
                old = data["captures"].get(script, {"runs": {}, "legacy_stems": []})
                known = set().union(*old["runs"].values(), old["legacy_stems"])
                discovered = set(old.get("discovered", [])) | (set(stems) - known)
                if discovered and discovered != set(old.get("discovered", [])):
                    data["captures"][script] = {**old, "discovered": sorted(discovered)}
                    changed = True
            if changed:
                _write(project_root, data)
    except (OSError, RunConfigError):
        LOG.warning("discovery history could not be recorded", exc_info=True)


def discovered_stems(project_root: str | Path, script: str) -> set[str]:
    """Uncaptured static candidates with explicit local evidence; missing/bad history is unknown."""
    try:
        with _LOCK:
            history = _read(project_root)["captures"].get(script, {})
        return set(history.get("discovered", []))
    except RunConfigError:
        return set()


def record_captures(
    project_root: str | Path,
    script: str,
    stems,
    config_id: str = "",
    *,
    registered_stems=None,
) -> None:
    """Union actual outputs by configuration; the empty reference means no argv.

    Registration supplies prior stems whose origins are unknown, excluding explicitly
    static-only discoveries. An unknown old stem stays legacy after a configured run.
    Materialization also records captures (including document replays); without a
    registration snapshot, previously untracked stems remain legacy. No argv is copied here.
    """
    observed = set(stems)
    if not observed:
        return
    try:
        with _store_guard(project_root):
            data = _read(project_root)
            histories = data["captures"]
            old = histories.get(script, {"runs": {}, "legacy_stems": []})
            runs = {cid: set(values) for cid, values in old["runs"].items()}
            known = set().union(*runs.values())
            legacy = set(old["legacy_stems"])
            discovered = set(old.get("discovered", []))
            unknown = observed - known - discovered
            legacy.update(
                unknown if registered_stems is None else unknown.intersection(registered_stems)
            )
            runs.setdefault(config_id, set()).update(observed)
            updated = {
                "runs": {cid: sorted(values) for cid, values in runs.items()},
                "legacy_stems": sorted(legacy),
            }
            if remaining := discovered - observed:
                updated["discovered"] = sorted(remaining)
            if updated != old:
                histories[script] = updated
                _write(project_root, data)
    except (OSError, RunConfigError):
        # Match preview materialization: unavailable evidence does not undo a successful
        # run or overwrite an unreadable store. Listing without history fails open.
        LOG.warning("capture history could not be recorded", exc_info=True)


def configured_only_stems(project_root: str | Path, script: str) -> set[str]:
    """Stems known to have only configured captures; untracked legacy stems are unknown."""
    with _LOCK:
        history = _read(project_root)["captures"].get(script)
    if history is None:
        return set()
    runs = history["runs"]
    return (
        {stem for cid, stems in runs.items() if cid for stem in stems}
        - set(runs.get("", []))
        - set(history["legacy_stems"])
    )


def configs_capturing(project_root: str | Path, script: str, stem: str) -> list[str]:
    """记录里捕获过这个 stem 的运行配置引用（不含无参数的 `""`，按记录顺序）；没有记录 = 空。"""
    with _LOCK:
        history = _read(project_root)["captures"].get(script)
    if history is None:
        return []
    return [cid for cid, stems in history["runs"].items() if cid and stem in stems]


# ---------------------------------------------------------------------------
# 磁盘面板的默认配置
# ---------------------------------------------------------------------------
def set_default(project_root: str | Path, script: str, config_id: str | None) -> None:
    """记下"这个脚本最近一次**用户明确运行**用的是哪份配置"（`None` = 无参数运行，清掉）。

    只服务**磁盘面板**（用户脚本自己写出来的 `fig.pdf` 的素材）：它们没有 Tavotto 的执行产物可绑，重跑时
    只能按脚本找配置。`runtime:` 素材**从不**读它——那些产物的资产 id 里自带冻结的配置引用。
    热会话 / 写回重放用的是会话自己冻结的 `worker.run`，与这里之后的变化无关。"""
    try:
        with _store_guard(project_root):
            data = _read(project_root)
            if config_id is None:
                if script not in data["defaults"]:
                    return
                data["defaults"].pop(script)
            else:
                if data["defaults"].get(script) == config_id:
                    return
                data["defaults"][script] = config_id
            _write(project_root, data)
    except RunConfigError:
        if config_id is None:
            # 无参数运行不依赖登记：坏登记/不可取得的锁不阻断它，也不去动文件。
            return
        raise


def default_config(project_root: str | Path, script: str) -> RunConfig | None:
    """这个脚本此刻的默认配置（只读、不抛敏感值丢失：敏感配置的 `argv` 可能是 None；没有默认 = None）。
    给要**看**默认是什么的调用方（MCP 运行设置的「现在」一栏）；要**运行**用 `default_selection`。"""
    with _LOCK:
        data = _read(project_root)
        cid = data["defaults"].get(script)
        rec = data["configs"].get(cid) if isinstance(cid, str) else None
        return _record_to_config(project_root, cid, rec) if rec is not None else None


def default_selection(project_root: str | Path, script: str):
    """磁盘面板重跑该用的配置（`RunSelection`；没有默认 = None，旧行为）。敏感值丢了 → `RunConfigSecretMissing`。"""
    with _LOCK:
        cid = _read(project_root)["defaults"].get(script)
    if not isinstance(cid, str):
        return None
    return selection(project_root, cid, script=script)


# ---------------------------------------------------------------------------
# 最近一次成功的启动上下文（P09）
# ---------------------------------------------------------------------------
def set_launch_record(project_root: str | Path, script: str, record: dict | None) -> None:
    """记下「这个脚本最近一次**成功**用的启动上下文」（`launchctx.build_record` 的产物；`None` = 清掉）。

    与 `set_default` 同一份登记、同一把锁、同一套坏登记失败关闭的纪律——不另建成功数据库。记录里只有
    结构化引用与摘要（解释器身份、启动方式引用、cwd 模式、运行配置**引用**、源码 / helper 摘要），
    **没有 argv 值、没有环境变量、没有答案原文**。调用方只在一次执行真的成功之后调。"""
    with _store_guard(project_root):
        data = _read(project_root)
        launches = data["launches"]
        if record is None:
            if script not in launches:
                return
            launches.pop(script)
        else:
            if launches.get(script) == record:
                return
            launches[script] = record
        _write(project_root, data)


def amend_launch_records(project_root: str | Path, amend) -> bool:
    """在同一把锁里逐条改写启动记录：`amend(记录) -> 新记录 | None`（None = 这条不动）。回「有没有写」。

    给「成功之后才补齐依据」的那一类（#1047：native 在 `show()` 屏障上成功收口，脚本跑完才有输入观察）：读改写在
    锁内完成，期间另一次成功写进来的记录不会被旧值盖掉。坏登记照常抛 `RunConfigError`、文件不改。"""
    with _store_guard(project_root):
        data = _read(project_root)
        launches = data["launches"]
        changed = False
        for script, rec in list(launches.items()):
            if not isinstance(rec, dict):
                continue
            new = amend(dict(rec))
            if new is not None and new != rec:
                launches[script] = new
                changed = True
        if changed:
            _write(project_root, data)
    return changed


def commit_success(
    project_root: str | Path,
    script: str,
    record: dict | None,
    *,
    default_config_id: str | None = None,
    update_default: bool = False,
) -> None:
    """一次成功执行的登记**事务**：磁盘面板默认配置（`set_default` 的语义）与启动上下文记录在**同一把锁、同一次写入**里落地。

    分两次各自加锁会让两个不同 argv 的会话并发收尾时交错——默认指向 B、启动记录却是 A，下次不带 argv 打开就会按
    A 的记录核验、按 B 的配置运行（或反过来）。`record=None` = 这次成功没有可核验的启动依据：**清掉**该脚本旧的启动记录
    （旧记录 A 留着会让下次不带 argv 的打开悄悄跑 A，而不是最近成功的 B）。耗时的依据哈希由调用方在进事务之前算好。

    坏登记的纪律同 `set_default`：无参数运行（`default_config_id is None`）不被坏登记阻断、也不动文件；带配置的运行
    失败关闭（抛 `RunConfigError`，文件不改）。"""
    try:
        with _store_guard(project_root):
            data = _read(project_root)
            changed = False
            if update_default:
                defaults = data["defaults"]
                if default_config_id is None:
                    changed |= defaults.pop(script, None) is not None
                elif defaults.get(script) != default_config_id:
                    defaults[script] = default_config_id
                    changed = True
            launches = data["launches"]
            if record is None:
                changed |= launches.pop(script, None) is not None
            elif launches.get(script) != record:
                launches[script] = record
                changed = True
            if changed:
                _write(project_root, data)
    except RunConfigError:
        if default_config_id is None:
            return
        raise


def launch_record(project_root: str | Path, script: str) -> dict | None:
    """`set_launch_record` 记下的那份；没有 = None。登记读不出 / 来自新版本 → `RunConfigError` 原样抛
    （调用方按「没有证据、重新核验」处理，但不改动文件）。"""
    with _LOCK:
        rec = _read(project_root)["launches"].get(script)
    return dict(rec) if isinstance(rec, dict) else None
