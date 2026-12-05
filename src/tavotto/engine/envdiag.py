"""Bounded, project-scoped observations of managed environment jobs.

Only validated distribution names and versions, closed status values, times,
and opaque environment generations are stored. Paths and pip output have no
place in the persisted record. These observations never control a job.
"""

from __future__ import annotations

import builtins
import json
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

from . import atomicio, config, diagnostictext, managedenv

_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?")
_VERSION = re.compile(r"[vV]?[0-9][A-Za-z0-9.+!_-]{0,79}")
_GENERATION = re.compile(r"[0-9a-f]{16}")
_SOURCES = {"pypi", "mirror", "custom", "unknown"}
_OUTCOMES = {"done", "failed", "cancelled", "unknown"}
_lock = threading.RLock()
_write_lock = threading.Lock()
_cache: OrderedDict[str, list[dict]] = OrderedDict()
_pending_writes: set[str] = set()
_loading: dict[str, list[tuple[str, str, float]]] = {}
_MAX_JOBS = 16
_MAX_PACKAGES = 200
_MAX_PROJECTS = 64
_RETENTION_S = 7 * 24 * 3600
_MAX_FILE_BYTES = 2 * 1024 * 1024
_SHARING_RETRY_DELAYS_S = (0, 0.025, 0.075, 0.15, 0.3, 0.5)
_WINDOWS_SHARING_ERRORS = frozenset({5, 32, 33})


def _name(value: object) -> str | None:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        return None
    # An API token is not a distribution name even when it matches the name grammar.
    if re.match(r"(?i)^(?:sk|token|password|secret)[-_]", value) or (
        diagnostictext._SECRET_VALUE.search(value)
    ):
        return None
    return value


def _packages(value: object, *, versions: bool) -> list:
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value[:_MAX_PACKAGES]:
        if versions and isinstance(item, dict):
            name, version = _name(item.get("name")), item.get("version")
            if (
                name
                and isinstance(version, str)
                and _VERSION.fullmatch(version)
                and not diagnostictext._SECRET_VALUE.search(version)
            ):
                out.append({"name": name, "version": version})
        elif not versions:
            name = _name(item)
            if name:
                out.append(name)
    return out


def _number(value: object) -> float | None:
    if isinstance(value, (float, int)) and not isinstance(value, bool) and 0 < value < 1e12:
        return round(float(value), 3)
    return None


def _generation(value: object) -> str | None:
    return value if isinstance(value, str) and _GENERATION.fullmatch(value) else None


#: 自检原文尾部的本机上限（只给本机修复会话的 `read_environment_checks`；诊断包不带，见 `_project`）。
SELFTEST_DETAIL_MAX = 4096


def _detail(value: object) -> str | None:
    """自检原文尾部：再过一遍诊断包同一套文本脱敏，取尾 `SELFTEST_DETAIL_MAX` 个字符。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        text = diagnostictext.redact_text(value[-SELFTEST_DETAIL_MAX * 2 :])
    except Exception:  # noqa: BLE001 - 脱敏失败就不存
        return None
    return text[-SELFTEST_DETAIL_MAX:] or None


def _project(record: dict, *, keep_detail: bool = False) -> dict:
    """Re-project even locally loaded records; never copy unrecognised fields.

    `selftest_detail`（自检原文尾部）只在 `keep_detail=True` 时保留：进程内缓存与本机文件、
    `recent_checks` 用；`recent()` 与诊断包导出走默认，键根本不出现——诊断包里不许有原文。"""
    source, outcome = record.get("source"), record.get("outcome")
    out = {
        "requested": _packages(record.get("requested"), versions=False)
        if isinstance(record.get("requested"), list)
        else None,
        "installed": (
            _packages(record.get("installed"), versions=True)
            if isinstance(record.get("installed"), list)
            else None
        ),
        "failed": _packages(record.get("failed"), versions=False)
        if isinstance(record.get("failed"), list)
        else None,
        "outcome": outcome if isinstance(outcome, str) and outcome in _OUTCOMES else "unknown",
        "source": source if isinstance(source, str) and source in _SOURCES else "unknown",
        "started_at": _number(record.get("started_at")),
        "finished_at": _number(record.get("finished_at")),
        "activated_at": _number(record.get("activated_at")),
        "adopted_at": _number(record.get("adopted_at")),
        "committed": record.get("committed") is True,
        "generation": _generation(record.get("generation")),
        "error_code": record.get("error_code")
        if isinstance(record.get("error_code"), str) and record.get("error_code") in _ERROR_CODES
        else None,
        "pip_error_type": record.get("pip_error_type")
        if isinstance(record.get("pip_error_type"), str)
        and record.get("pip_error_type") in _PIP_ERRORS
        else None,
        "packages_truncated": record.get("packages_truncated") is True
        or any(
            isinstance(record.get(field), list) and len(record[field]) > _MAX_PACKAGES
            for field in ("requested", "installed", "failed")
        ),
        "render": _render(record.get("render")),
        "selftest": _selftest(record.get("selftest")),
        # 自检没过、但修复会话里用户看过「用他的脚本在里面跑出了图」点头采用了（ADR 0221 §四，bundle schema 19）：只有真假
        "adopted_over_selftest": record.get("adopted_over_selftest") is True,
    }
    if keep_detail:
        detail = _detail(record.get("selftest_detail"))
        if detail is not None:
            out["selftest_detail"] = detail
    return out


_ERROR_CODES = {
    "dependency_network_unavailable",
    "dependency_not_found",
    "dependency_conflict",
    "dependency_install_failed",
    "dependency_install_cancelled",
    "dependency_install_timeout",
    "dependency_hash_mismatch",
    "dependency_consistency_failed",
    "managed_env_create_failed",
    "managed_env_unavailable",
    "managed_env_broken",
    "managed_env_write_failed",
    "dependency_requires_build",
    "dependency_import_still_failed",
    "dependency_worker_selftest_failed",
    "dependency_install_busy",
    "pip_unavailable",
}
_PIP_ERRORS = {
    "dependency_network_unavailable",
    "dependency_not_found",
    "dependency_conflict",
    "dependency_install_failed",
    "dependency_install_timeout",
    "dependency_hash_mismatch",
    "dependency_requires_build",
}


#: 自检失败的阶段闭集——与 `deprepair.SELFTEST_STAGES` 同一张表（父进程侧不 import deprepair，测试钉住相等）。
_SELFTEST_STAGES = frozenset(
    {"spawn_failed", "launcher_unavailable", "timeout", "error_reply", "no_reply"}
)
_WORKER_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_ENGINE_FRAME = re.compile(r"[a-z_][a-z0-9_]{0,40}\.py:[0-9]{1,6}")
#: `[structure]` 摘要行的形状：异常名 / 占位 + 可选 `module=` + 可选 `frames=N (分类=个数, …)`。
_STRUCTURE = re.compile(
    r"\[structure\] (?P<name>[A-Za-z_][A-Za-z0-9_-]{0,63})"
    r"(?: module=(?:(?:[A-Za-z_][A-Za-z0-9_.]{0,63}\.)?mod:[0-9a-f]{6,16}|[A-Za-z_][A-Za-z0-9_.]{0,63}))?"
    r"(?: frames=[0-9]{1,5} \((?:user|engine|runtime|site:[A-Za-z0-9_.-]{1,64})=[0-9]{1,5}"
    r"(?:, (?:user|engine|runtime|site:[A-Za-z0-9_.-]{1,64})=[0-9]{1,5}){0,15}\))?"
)
_STRUCTURE_NAMES = frozenset(
    {"no-exception-line", "omitted-exception"}
    | {n for n, o in vars(builtins).items() if isinstance(o, type) and issubclass(o, BaseException)}
)


#: 守卫账本的闭集——与 `figcapture.BlockedFileOps` 的 `OPS` / 五个 `KIND_*` / `LEVELS` / `SIGNAL_VIAS` 同一张表
#: （父进程侧不 import figcapture，`tests/test_selftest_failure_shape.py` 钉住相等）。
_LEDGER_OPS = frozenset(
    {
        "Path.unlink",
        "Path.write_text",
        "os.remove",
        "os.unlink",
        "os.rmdir",
        "os.rename",
        "os.replace",
        "shutil.rmtree",
        "shutil.move",
        "savefig",
    }
)
_LEDGER_KINDS = frozenset({"rename", "delete", "delete_dir", "write", "savefig"})
_LEDGER_LEVELS = frozenset({"deviated", "suspect", "none_observed"})
_LEDGER_VIAS = frozenset({"stat", "probe_failed", "listing", "move_failed", "rename_src"})
_LEDGER_MAX_ROWS = 16
_LEDGER_MAX_COUNT = 9999


def _ledger_count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return min(value, _LEDGER_MAX_COUNT)
    return None


def _ledger_rows(value: object, first: tuple[str, frozenset], second: tuple[str, frozenset]):
    """`[{<first>, <second>, count}]` 逐行重投影：两个字段都在闭集里、count 是非负整数才留；不认识的行整行丢。"""
    rows = []
    for row in value if isinstance(value, list) else []:
        if not isinstance(row, dict):
            continue
        a, b, n = row.get(first[0]), row.get(second[0]), _ledger_count(row.get("count"))
        if a in first[1] and b in second[1] and n is not None:
            rows.append({first[0]: a, second[0]: b, "count": n})
        if len(rows) >= _LEDGER_MAX_ROWS:
            break
    return rows


def _selftest_fidelity(value: object) -> dict | None:
    if not isinstance(value, dict) or value.get("level") not in _LEDGER_LEVELS:
        return None
    op_kind = (("op", _LEDGER_OPS), ("kind", _LEDGER_KINDS))
    return {
        "level": value["level"],
        "blocked": _ledger_rows(value.get("blocked"), *op_kind),
        "intercepted": _ledger_rows(value.get("intercepted"), *op_kind),
        "signals": _ledger_rows(
            value.get("signals"), ("kind", _LEDGER_KINDS), ("via", _LEDGER_VIAS)
        ),
    }


def _selftest(value: object) -> dict | None:
    """worker 自检没过的闭集形状（TVD-JXMR）。读回的本地记录同样逐字段重投影，不认识的一律丢。"""
    if not isinstance(value, dict) or value.get("stage") not in _SELFTEST_STAGES:
        return None
    code = value.get("exit_code")
    worker_code = value.get("worker_code")
    frame = value.get("engine_frame")
    raw = value.get("structure")
    structure = []
    for line in raw if isinstance(raw, list) else []:
        m = _STRUCTURE.fullmatch(line) if isinstance(line, str) else None
        if m and m.group("name") in _STRUCTURE_NAMES:
            structure.append(line)
    return {
        "stage": value["stage"],
        "exit_code": code
        if isinstance(code, int) and not isinstance(code, bool) and -(2**31) <= code < 2**32
        else None,
        "worker_code": worker_code
        if isinstance(worker_code, str) and _WORKER_CODE.fullmatch(worker_code)
        else None,
        "structure": structure[:3],
        "engine_frame": frame
        if isinstance(frame, str) and _ENGINE_FRAME.fullmatch(frame)
        else None,
        # 守卫拦下了哪类操作、账本三档摘要（schema 18，TVD-FTH9）：只有闭集枚举与计数，没有路径
        "operations": _ledger_rows(
            value.get("operations"), ("op", _LEDGER_OPS), ("kind", _LEDGER_KINDS)
        ),
        "fidelity": _selftest_fidelity(value.get("fidelity")),
    }


def _render(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    source = value.get("source")
    return {
        "at": _number(value.get("at")),
        "source": source
        if isinstance(source, str)
        and source
        in {
            "managed_project_env",
            "bundled",
            "project_venv",
            "configured",
            "system",
            "current_process",
            "managed_venv",
            "env_override",
        }
        else "unknown",
        "generation": _generation(value.get("generation")),
    }


def _key(project: str | Path) -> str:
    return managedenv.project_fingerprint(project)


def _path(key: str) -> Path:
    return config.data_path("cache", "environment-diagnostics", key + ".json")


def _load(key: str, path: Path | None = None) -> list[dict]:
    if key not in _cache:
        try:
            path = path or _path(key)
            stat = path.stat()
            if path.is_symlink() or stat.st_size > _MAX_FILE_BYTES:
                raise ValueError("expired or invalid diagnostic cache")
            raw = json.loads(path.read_text(encoding="utf-8"))
            rows = raw if isinstance(raw, list) else []
        except (OSError, ValueError):
            rows = []
        _cache[key] = [
            _project(r, keep_detail=True) for r in rows[-_MAX_JOBS:] if isinstance(r, dict)
        ]
        while len(_cache) > _MAX_PROJECTS:
            evicted, _ = _cache.popitem(last=False)
            _pending_writes.discard(evicted)
    _cache.move_to_end(key)
    rows = _cache[key]
    cutoff = time.time() - _RETENTION_S
    retained = [
        row for row in rows if row.get("finished_at") is not None and row["finished_at"] >= cutoff
    ]
    pruned = len(retained) != len(rows)
    if pruned:
        rows[:] = retained
        # A newer record may have refreshed the file mtime: erase individual
        # expired rows from disk as well as from the long-lived process cache.
    if pruned or key in _pending_writes:
        _pending_writes.discard(key)
        threading.Thread(target=_save, args=(key, path or _path(key)), daemon=True).start()
    return rows


def _save(key: str, path: Path) -> None:
    for delay in _SHARING_RETRY_DELAYS_S:
        if delay:
            # Do not block unrelated projects while Windows releases a reader.
            time.sleep(delay)
        try:
            # Each attempt snapshots after acquiring the writer lock: another
            # observation may have arrived while a sharing conflict cleared.
            with _write_lock:
                with _lock:
                    if key not in _cache:
                        return
                    data = json.dumps(_cache[key], ensure_ascii=True).encode()
                atomicio.write_bytes(path, data, mode=0o600)
                _prune(path.parent, keep=key)
                with _lock:
                    if (
                        key not in _cache
                        or json.dumps(_cache[key], ensure_ascii=True).encode() == data
                    ):
                        _pending_writes.discard(key)
            return
        except atomicio.AtomicWriteError as exc:
            cause = exc.__cause__
            if (
                exc.code != "replace_failed"
                or getattr(cause, "winerror", None) not in _WINDOWS_SHARING_ERRORS
            ):
                return
        except Exception:  # noqa: BLE001 - observations must not change a job's outcome
            return
    # A reader can hold the file longer than the bounded retries. A later
    # access should try the cleanup again instead of trusting the memory cache.
    with _lock:
        if key in _cache:
            _pending_writes.add(key)


def _prune(directory: Path, *, keep: str) -> None:
    entries = []
    for path in directory.glob("*.json"):
        if not _GENERATION.fullmatch(path.stem) or path.is_symlink():
            continue
        try:
            entries.append((path.stat().st_mtime, path))
        except OSError:
            continue
    entries.sort(key=lambda entry: entry[0], reverse=True)
    now = time.time()
    for index, (modified, path) in enumerate(entries):
        if path.stem != keep and (index >= _MAX_PROJECTS or now - modified > _RETENTION_S):
            try:
                path.unlink()
            except OSError:
                pass


def record_job(project: str | Path, record: dict) -> None:
    try:
        key = _key(project)
        path = _path(key)
        with _lock:
            rows = _load(key, path)
            rows.append(_project(record, keep_detail=True))
            del rows[:-_MAX_JOBS]
        threading.Thread(target=_save, args=(key, path), daemon=True).start()
    except Exception:  # noqa: BLE001
        pass


def record_render(project: str | Path, source: str, generation: str) -> None:
    """Attach the first subsequent actual worker observation to the latest job."""
    try:
        key = _key(project)
        path = _path(key)
        at = time.time()
        with _lock:
            if key in _loading:
                # Preserve ordering while a previous process's records load.
                # The first subsequent observation is the one that matters.
                if len(_loading[key]) < 16:
                    _loading[key].append((source, generation, at))
                return
            if key not in _cache:
                _loading[key] = [(source, generation, at)]
                threading.Thread(target=_record_cold_render, args=(key, path), daemon=True).start()
                return
            _observe_render(key, path, source, generation, at)
    except Exception:  # noqa: BLE001
        pass


def _observe_render(key: str, path: Path, source: str, generation: str, at: float) -> None:
    with _lock:
        rows = _load(key, path)
        pending = [
            row
            for row in rows
            if row.get("render") is None
            and row.get("finished_at") is not None
            and row["finished_at"] <= at
        ]
        if not pending:
            return
        observed = _render({"at": at, "source": source, "generation": generation})
        for row in pending:
            row["render"] = observed
    threading.Thread(target=_save, args=(key, path), daemon=True).start()


def _record_cold_render(key: str, path: Path) -> None:
    try:
        with _lock:
            _load(key, path)
            for source, generation, at in _loading.get(key, []):
                _observe_render(key, path, source, generation, at)
    finally:
        with _lock:
            _loading.pop(key, None)


def recent(project: str | Path) -> list[dict]:
    try:
        with _lock:
            return [_project(row) for row in reversed(_load(_key(project)))]
    except Exception:  # noqa: BLE001
        return []


def recent_checks(project: str | Path) -> list[dict]:
    """与 `recent` 同一份记录（新的在前），但带本机才有的 `selftest_detail`。

    只给修复会话的 `read_environment_checks`；诊断包 / 状态接口一律走 `recent`。"""
    try:
        with _lock:
            return [_project(row, keep_detail=True) for row in reversed(_load(_key(project)))]
    except Exception:  # noqa: BLE001
        return []
