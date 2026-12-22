"""「用 R 运行」按脚本记住的 Rscript 与 R 包库（ADR 0221 修订 §十二-2 `set_r_runtime`，第 14 期）。

存在项目设置的 `r_runtime` 键里：`{脚本项目相对路径（POSIX）: {"rscript": 绝对路径, "library": 绝对路径 | 无}}`。
只记 Tavotto 自己的设置，不动用户的 R。写的人只有修复 Agent 的 `set_r_runtime`（用户在卡上点了确认）；
读的人是「用 R 运行」对话框的预填（`GET /api/native/ggplot2/runtime`，失效的路径不给）；启动端点**不**替请求补值，
用户清空了就是 R 默认。修复会话结束时界面用状态里的 `r_runtime` 改写那张卡记的启动参数，再重跑。
修复快照把整个键原样存下（`fixtools.snapshots.settings_keys`），回滚精确恢复。
"""

from __future__ import annotations

from pathlib import Path

from . import config

SETTINGS_KEY = "r_runtime"
#: 一个项目最多记多少个脚本（超了丢最早的）：只防配置无界增长
MAX_SCRIPTS = 64


#: `remember` 的缺省：不核对写前的旧值
ANY = object()


class Changed(OSError):
    """这个脚本记着的那一对与调用方看到的不一样了：什么都没写。`current` 是盘上此刻的值（没记过 = None）。"""

    def __init__(self, current: dict | None) -> None:
        super().__init__("remembered R runtime changed")
        self.current = current


def _table(project_root: str | Path) -> dict[str, dict]:
    return _clean(config.project_settings(str(Path(project_root))).get(SETTINGS_KEY))


def _clean(raw: object) -> dict[str, dict]:
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, dict] = {}
    for script, rec in raw.items():
        if not isinstance(script, str) or not isinstance(rec, dict):
            continue
        rscript = rec.get("rscript")
        library = rec.get("library")
        if not isinstance(rscript, str) or not rscript:
            continue
        clean[script] = {
            "rscript": rscript,
            **({"library": library} if isinstance(library, str) and library else {}),
        }
    return clean


def remembered(project_root: str | Path, script: str | None) -> dict | None:
    """这个脚本记住的 `{rscript, library?}`；没记过 / 记坏了回 None。不核对路径还在不在（调用方各自校验）。"""
    if not script:
        return None
    return _table(project_root).get(script)


def remember(
    project_root: str | Path,
    script: str,
    rscript: str,
    library: str | None,
    *,
    expected: object = ANY,
) -> None:
    """记下这个脚本的一对。整张表的读-改-写在配置锁里完成（桌面与插件各是一个进程）。

    给了 `expected`（插件：调用方看到的旧值，None = 没记过）= 严格写：盘上已经不是它 → `Changed`，拿不到跨进程锁或
    落盘前文件被改过 → 不写（`config.ConfigBusy` / `ConfigChanged`）。桌面不给：配置目录在不支持文件锁的磁盘上时照样记得住。"""

    def change(settings: dict) -> dict:
        table = _clean(settings.get(SETTINGS_KEY))
        current = table.get(script)
        if expected is not ANY and current != expected:
            raise Changed(current)
        table.pop(script, None)
        table[script] = {"rscript": rscript, **({"library": library} if library else {})}
        while len(table) > MAX_SCRIPTS:
            table.pop(next(iter(table)))
        return {SETTINGS_KEY: table}

    config.update_project_settings(str(Path(project_root)), change, exclusive=expected is not ANY)
