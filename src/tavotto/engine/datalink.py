"""项目关联的外部数据文件夹（ADR 0178 修订 2026-12-10）：只读、只经用户在界面上选定。

数据出图原本假定数据都在项目文件夹里。脚本入口进来的项目，数据常在别处；这里让项目**关联**一个外部文件夹，
关联之后它在「项目相对路径」这个名字空间里以固定的虚拟前缀 `@data/` 出现——**一个名字空间、一个解析入口**：
所有读数据的地方把用户给的相对路径交给 `resolve()`，前缀是 `@data` 就钉在关联文件夹里，否则钉在项目根里，
两边都走同一个 `projectenv.contained_path`（realpath 之后按前缀判：`..`、符号链接指出去都在这一步现形）。

* **存哪**：项目 `tavottofile/data_link.json`（跟着项目走：随项目备份 / 同步 / 挪动）。记 `path`（绝对）与 `relative`
  （相对项目根，跨盘符时没有）；解析先试绝对再试相对，所以项目与数据一起挪走、或整个换机器目录结构相同都能自己恢复。
  都找不到就是**失效**：数据侧栏给「重新选择 / 断开」，不报错、不卡住。这份文件 Tavotto 自己不发出去（不进诊断包 / 遥测）。
* **只读**：本模块与所有 `@data/` 的消费者只读。Tavotto 不往关联文件夹里写任何东西（脚本、公共模块、缩略图、缓存都在项目里 /
  数据目录里）；`tests/test_data_link.py` 用目录快照前后对比看护。
* **选了项目自己的目录 / 它里面的子目录**不报错：数据本来就在项目里，`link()` 等同断开（不写任何记录）；只有**包住项目**的文件夹才拒绝（`data_link_overlaps_project`）。
* **只由用户触发**：关联只有 `POST /api/ai/data-link`（会话认证之后，路径来自界面的选文件夹对话框）；它不在 MCP / 插件工具里。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import config, projectenv

#: 关联文件夹在项目相对路径名字空间里的虚拟前缀（`@` 开头：不是合法的数据文件夹名习惯写法；真有同名目录时以关联为准）
MOUNT = "@data"
FILE_NAME = "data_link.json"


class LinkError(Exception):
    """关联不成立。`code` 是稳定码（前端 `errors.json`）。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def is_mounted(rel: str | None) -> bool:
    """`rel`（已规范的项目相对 POSIX 路径）是不是落在关联文件夹里（含它自己）。"""
    if not rel:
        return False
    return rel == MOUNT or rel.startswith(MOUNT + "/")


def _file(root: str | Path) -> Path:
    return config.project_store_dir(root) / FILE_NAME


def read(root: str | Path) -> dict | None:
    """记录原样（`{path, relative?}`）；没有 / 坏了 = None（坏记录当没关联，不抛）。"""
    try:
        data = json.loads(_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("path"), str) or not data["path"]:
        return None
    return data


def _candidates(root: str | Path, rec: dict) -> list[str]:
    out = [rec["path"]]
    rel = rec.get("relative")
    if isinstance(rel, str) and rel:
        out.append(os.path.join(os.path.realpath(root), rel))
    return out


def linked_root(root: str | Path) -> Path | None:
    """关联文件夹此刻的真实路径；没关联 / 失效（不在了、不是目录、跑进了项目里）= None。"""
    rec = read(root)
    if rec is None:
        return None
    for cand in _candidates(root, rec):
        try:
            real = os.path.realpath(cand)
            if os.path.isdir(real) and _separate(root, real):
                return Path(real)
        except (OSError, ValueError):
            continue
    return None


def status(root: str | Path) -> dict:
    """`{linked, valid, name, path}`：给数据侧栏的唯一事实。`name` 只是文件夹名（界面展示用）。"""
    rec = read(root)
    if rec is None:
        return {"linked": False, "valid": False, "name": None, "path": None}
    real = linked_root(root)
    shown = str(real) if real is not None else rec["path"]
    return {
        "linked": True,
        "valid": real is not None,
        "name": Path(shown).name or shown,
        "path": shown,
    }


def _relation(root: str | Path, folder: str) -> str:
    """关联文件夹与项目的位置关系：`separate`（互不包含）/ `inside`（就是项目本身或在项目里面）/ `around`（包住了项目）。"""
    r = os.path.realpath(os.fspath(root))
    f = os.path.realpath(folder)
    sep = os.sep
    if f == r or f.startswith(r.rstrip(sep) + sep):
        return "inside"
    if r.startswith(f.rstrip(sep) + sep):
        return "around"
    return "separate"


def _separate(root: str | Path, folder: str) -> bool:
    """关联文件夹与项目互不包含（在项目里的数据本来就看得到；包住项目的会把项目外的东西也放进来）。"""
    return _relation(root, folder) == "separate"


def link(root: str | Path, folder: str) -> dict:
    """把 `folder`（用户在选文件夹对话框里选的绝对路径）关联到项目。只写项目自己的 `tavottofile/data_link.json`。"""
    if not isinstance(folder, str) or not folder or "\x00" in folder or not os.path.isabs(folder):
        raise LinkError("data_link_invalid")
    real = os.path.realpath(folder)
    if not os.path.isdir(real):
        raise LinkError("data_link_not_found")
    relation = _relation(root, real)
    if relation == "around":
        raise LinkError("data_link_overlaps_project")
    if relation == "inside":
        # 项目自己的目录（或它里面的子文件夹）：数据本来就在项目里、清单里已经看得到，不需要再「关联」，也不是错——
        # 用户这一步的意思是「用项目自己的数据」，所以若之前关联过外部文件夹就一并断开（更换 = 以这个为准）；没关联过则什么都不改
        return unlink(root)
    rec: dict = {"path": real}
    try:
        rec["relative"] = os.path.relpath(real, os.path.realpath(root)).replace(os.sep, "/")
    except ValueError:  # Windows 跨盘符
        pass
    target = _file(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return status(root)


def unlink(root: str | Path) -> dict:
    """断开：只删记录，关联文件夹里的东西一概不碰。"""
    try:
        _file(root).unlink()
    except FileNotFoundError:
        pass
    return status(root)


def resolve(root: str | Path, rel: str) -> str | None:
    """规范的项目相对路径 → 已 realpath、已钉在对应根里的绝对路径（`@data/…` 钉在关联文件夹，其它钉在项目根）；出界 / 失效 = None。

    **读数据的唯一入口**（和 `projectenv.contained_path` 同一个契约：调用方拿返回值去 open，不拿原串）。"""
    if is_mounted(rel):
        base = linked_root(root)
        if base is None:
            return None
        return projectenv.contained_path(base, rel[len(MOUNT) :].lstrip("/"))
    return projectenv.contained_path(root, rel)


def split(root: str | Path, rel: str) -> tuple[Path, str] | None:
    """`(根, 相对根的路径)`：`@data/a/b.csv` → `(关联文件夹, 'a/b.csv')`，其它 → `(项目根, rel)`；关联失效 = None。
    给「在某个根下遍历」的调用方（清单、概览）用；写的一侧永远只认项目根，不要用它。"""
    if is_mounted(rel):
        base = linked_root(root)
        return None if base is None else (base, rel[len(MOUNT) :].lstrip("/"))
    return Path(os.path.realpath(root)), rel
