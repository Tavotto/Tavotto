"""RuntimeFigureAsset：运行时 Figure 素材的解析、materialized cache 与 stale 判定。

ADR 0013 的引擎侧落地（Compatibility Bridge Session 4）。三件事的唯一出处：

* `resolve()` —— 把一个 `runtime:` fileId 解析回 (script, stem, entry)。
  **绝不反解 id**（id 是不透明标识，脚本名里可以有 `#`）：拿注册表里现登记的
  每一对 (script, stem) 重新算一遍 `figcapture.runtime_asset_id` 与之比对，
  匹配即命中。注册表随图库走（tavotto_registry.json），项目拷贝/搬移后
  这条解析链原样成立。
* `materialize()` / `load_metadata()` / `preview_path()` —— materialized
  cache。cache 落 `config.data_dir()` 下（**绝不写进用户图库**），是
  「显示与占位用的派生物，不是用户原件」：可删除、可重建，删掉只影响
  重开时的首帧占位，文档与 override 一个字节不丢。
* `stale_status()` —— stale 判定。**只是提示，不是完备性证明**：判据是
  脚本内容 sha256 + 注册表 entry + 改指表指纹（ADR 0106），脚本读的 CSV / 本地 import / 环境变量
  都不在里面，文案不得声称"数据未变化"。

## cache 布局与原子性

    <data_dir>/cache/runtime/<slug>/
        preview.svg      最近一次成功 build/渲染的预览（显示占位用；**只是「最近一次」，
                         不是任何特定文档状态的预览**）
        preview-<h>.svg  按 overrides 内容寻址的变体（`<h>` = patch_hash 的十六进制前 24 位），
                         至多 `MAX_VARIANTS` 份，最旧的先淘汰
        metadata.json    schema、asset_id、描述符、脚本 sha256、变体表 `variants`
                         （有序对 [patch_hash, 文件名]，旧→新）、generated_by: "Tavotto"

**显示缓存按状态内容寻址（QA-WIN-21）。** 前端撤销回一个它自己已经画过的变体时不会再发渲染
请求（`useEngineSync`：`lastPatches === want` 就跳过），「最近一次渲染」于是停在撤销前的
状态上；重开文档 / 导出预览读它就看到撤销前的图，而文件里存的、导出的都是撤销后的。
读端因此必须带着 overrides 来问：命中变体才是「这个状态的预览」，没命中就**如实说不是**
（`variant_path` 回 None），由前端标「近似预览」，绝不拿最近一次冒充。

slug = sha256(规范化项目路径 | asset_id) 截断——只用于目录名去字符集，
身份仍是 (项目, asset_id)。**metadata.json 永远最后写**（两个文件都
tmp + os.replace）：预览写到一半失败时磁盘上没有 metadata，整个 cache
按"不存在"处理——绝不留下一份被当作成功的半成品。metadata 里的
`asset_id` / `preview` 读取时逐项校验，对不上当没有。

## 稳定错误码（app 层的 producer，契约同 probe.ERROR_*）

    runtime_asset_unknown                    fileId 解析不到（注册表里没有）
    runtime_asset_has_no_original_artifact   对 runtime 素材请求 artifact 写回
    runtime_source_writeback_unsupported     对 runtime 素材请求改写脚本源码
                                             （v1 无 producer 端点，先落表；
                                             engine 层 writeback_rejection 是
                                             它的唯一裁决出处）
    runtime_cache_missing                    请求预览但 cache 不存在/不完整

纯标准库；Flask 父进程 import（边界同 registry/pool）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from pathlib import Path

from . import (
    config,
    documents,
    figcapture,
    inputremap,
    layoutdir,
    patchspec,
    projectroot,
    runconfig,
)

LOG = logging.getLogger("tavotto.runtimeasset")

RUNTIME_PREFIX = "runtime:"

#: cache 的 schema 版本。布局/字段语义变了才升；读取端只认当前版本，
#: 旧版本目录按"没有 cache"处理（cache 是可重建派生物，迁移 = 重建）。
CACHE_SCHEMA = 1

# ---------------------------------------------------------------------------
# stale 状态（稳定枚举：前后端共用字面量，改语义才改名）
# ---------------------------------------------------------------------------
STALE_FRESH = "fresh"  # 脚本与执行配置自捕获以来未变
STALE_POSSIBLY = "possibly_stale"  # 脚本或 entry 已变化（数据依赖不追踪）
STALE_MISSING_SOURCE = "missing_source"  # 脚本已不在磁盘上
STALE_MISSING_ENVIRONMENT = "missing_environment"  # 找不到可用渲染解释器
STALE_NEEDS_RERUN = "needs_rerun"  # 无 cache 或未登记：先跑一次才有图
STALE_RERUN_FAILED = "rerun_failed"  # 重新运行失败（producer 在前端：
# runtime 面板渲染 error 态映射到它）

# ---------------------------------------------------------------------------
# 稳定错误码（producer 在 app.py；文案 zh/en 两侧 errors.json backend.*）
# ---------------------------------------------------------------------------
ERROR_UNKNOWN = "runtime_asset_unknown"
ERROR_NO_ARTIFACT = "runtime_asset_has_no_original_artifact"
ERROR_SOURCE_WRITEBACK = "runtime_source_writeback_unsupported"
ERROR_CACHE_MISSING = "runtime_cache_missing"


def is_runtime_id(file_id: object) -> bool:
    """这个面板 fileId 是不是 runtime 素材——**只看前缀，不解析内容**。

    前缀与磁盘相对路径在字面上不可能冲突（ADR 0013 §2：相对路径不含 `:`，
    Windows 盘符不会出现在相对路径里），所以它是合法的判别器；`#` 之后的
    结构则是不透明的，任何消费方都不得据此反解 script/stem。
    """
    return isinstance(file_id, str) and file_id.startswith(RUNTIME_PREFIX)


def resolve(asset_id: str, registry) -> dict | None:
    """asset_id → {script, stem, entry, cost}；注册表里没有 → None。

    正向重算而不是反解：对注册表里每对 (script, stem) 算
    `runtime_asset_id` 与目标比对。注册表是 stem↔script 归属的唯一权威
    （Session 3 的冲突守卫保证同一 stem 不会两属），命中即唯一。
    """
    if not is_runtime_id(asset_id):
        return None
    # 一趟收集所有读法：stem 可以合法地形如 `plot~rc_<12 hex>`，其无参数 id 与 stem `plot` 的带参数 id 逐字
    # 相同。同一个 id 有不止一种读法（同脚本同时登记了两者）= 有歧义 = 返回 None，显式失败
    # （调用方回 runtime_asset_unknown），绝不按注册表顺序猜一个——猜错会把无参数面板跑成带参数的图。
    # 只有一种读法（含单独一个后缀形 stem）时行为不变。
    found: list[dict] = []
    for script, info in registry.entries().items():
        for stem in info.get("stems", ()):
            try:
                base = figcapture.runtime_asset_id(script, stem)
            except ValueError:
                continue  # 注册表里的坏条目不该让整个解析炸掉
            if asset_id == base:
                run_config = ""
            elif asset_id.startswith(
                base + figcapture.RUN_CONFIG_SEP
            ) and _RUN_CONFIG_TAIL.fullmatch(asset_id[len(base) + 1 :]):
                # T03：`<base>~rc_…`——同一 (script, stem) 的另一份运行配置。仍是"拿现登记的对重算比对"，
                # 不是反解：后缀只能是 `rc_` + 12 位十六进制，别的形状一律不认。
                run_config = asset_id[len(base) + 1 :]
            else:
                continue
            found.append(
                {
                    "script": script,
                    "stem": stem,
                    "entry": info.get("entry", "main"),
                    "cost": info.get("cost", "medium"),
                    # 没给参数的素材，返回形状与 T03 之前逐键相同（键只在有配置时才出现）
                    **({"run_config": run_config} if run_config else {}),
                }
            )
    return found[0] if len(found) == 1 else None


_RUN_CONFIG_TAIL = runconfig.ID_RE


def run_selection(project_root: str | Path, info: dict):
    """`resolve()` 的结果 → 这张图当初用的运行配置（`RunSelection`；没给过参数 → None）。

    本机没有这条配置 / 敏感值不在了 / 登记来自更新版本 → 抛 `runconfig.RunConfigError` 子类，由 app 层回
    稳定码。**绝不回落成空 argv**：那会拿错误的参数画出一张看起来正常的图。"""
    run_config = (info or {}).get("run_config") or ""
    if not run_config:
        return None
    return runconfig.selection(project_root, run_config, script=info.get("script"))


# ---------------------------------------------------------------------------
# materialized cache
# ---------------------------------------------------------------------------
def _norm_project(project_root: str | Path) -> str:
    return runconfig.project_identity(project_root)


def cache_slug(identity: str, asset_id: str) -> str:
    """(项目身份串, asset) → cache 目录名。纯计算，不碰磁盘；`identity` 是 `_norm_project` 的结果。"""
    return hashlib.sha256(f"{identity}|{asset_id}".encode("utf-8")).hexdigest()[:24]


def cache_dir(project_root: str | Path, asset_id: str) -> Path:
    """该 (项目, asset) 的 cache 目录。slug 只是文件名安全化，不是身份。"""
    return config.data_path("cache", "runtime", cache_slug(_norm_project(project_root), asset_id))


def cached_slugs() -> set[str]:
    """runtime cache 根目录下现存的目录名（一次 `listdir`）；根不存在 / 读不了 → 空集（没有 cache）。
    配合 `cache_slug` 做成员判断：按一批候选 id 问「哪些有 cache」不必逐个探磁盘（#819 r4232302927）。"""
    try:
        return set(os.listdir(config.data_path("cache", "runtime")))
    except OSError:
        return set()


def _atomic_write(path: Path, data: bytes) -> None:
    """tmp + os.replace：任何时刻磁盘上要么是完整旧版、要么是完整新版。"""
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def script_sha256(project_root: str | Path, script: str) -> str | None:
    """脚本当前内容的 sha256；读不到（不存在/无权限）→ None。"""
    try:
        data = (Path(project_root) / script).read_bytes()
    except OSError:
        return None
    return hashlib.sha256(data).hexdigest()


#: 每个 asset 至多留几份按状态寻址的预览变体（撤销 / 重做在这么多个近期状态之间来回时都命中）。
MAX_VARIANTS = 16


def _variant_name(patch_hash: str) -> str:
    """patch_hash（`sha256:<hex>`）→ 变体文件名。只取十六进制、截断，文件名在 Windows 上合法。"""
    digest = patch_hash.split(":")[-1]
    if not digest or not all(ch in "0123456789abcdef" for ch in digest):
        raise ValueError(f"bad patch hash: {patch_hash!r}")
    return f"preview-{digest[:24]}.svg"


def _variant_table(meta: object) -> list[tuple[str, str]]:
    """metadata 里的变体表（旧→新）：`[[patch_hash, 文件名], …]`。

    存成**有序对列表**而不是字典：metadata 以 `sort_keys=True` 落盘，字典的插入序（= 新旧序）
    会被按键排序洗掉，「最旧的先淘汰」就成了按哈希字典序淘汰。
    """
    table = meta.get("variants") if isinstance(meta, dict) else None
    if not isinstance(table, list):
        return []
    return [
        (str(item[0]), item[1])
        for item in table
        if isinstance(item, list) and len(item) == 2 and isinstance(item[1], str)
    ]


def _execution_of(target: Path) -> str | None:
    """现有 metadata 记下的「变体是哪次执行画的」指纹；没有（旧 cache / 读不出）→ None。"""
    try:
        meta = json.loads((target / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = meta.get("variants_execution") if isinstance(meta, dict) else None
    return value if isinstance(value, str) else None


def _read_variants(target: Path) -> dict[str, str]:
    """现有 metadata 里仍在磁盘上的变体（patch_hash → 文件名，旧→新）；读不出 / 坏了 → 空（变体是可重建的派生物）。"""
    try:
        meta = json.loads((target / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {
        h: name
        for h, name in _variant_table(meta)
        if name.startswith("preview-") and (target / name).is_file()
    }


def materialize(
    project_root: str | Path,
    descriptor: dict,
    svg_source: Path,
    *,
    patch_hash: str | None = None,
    fresh_execution: bool = False,
) -> Path | None:
    """把一张捕获 Figure 的预览物化进 cache；返回 cache 目录（失败 None）。

    `fresh_execution`：这份 SVG 来自一次全新的执行（显式运行 / probe / native 交接，不是对热会话的
    再渲染）——已有变体全部作废，哪怕脚本哈希等指纹没变（输入数据可能变了）。

    `patch_hash`：这份 SVG 是按哪组 overrides 画的（`patchspec.patch_hash`）。给了就**另存一份
    按它寻址的变体**并记进变体表——`preview.svg` 仍是「最近一次」；不给 = 调用方说不清这份 SVG
    属于哪个状态（变体表原样保留，不凭空添一条）。

    `descriptor` 是 CapturedFigureDescriptor 的 payload（worker/probe 响应
    原样）；`svg_source` 是 worker out 目录里该 stem 的预览 SVG。写入顺序
    是硬约束：**先 preview 后 metadata**——metadata 落盘即整个 cache 生效，
    它绝不能指向一个还没写完的文件。物化失败只记日志（cache 是派生物，
    失败不该阻断 probe / 渲染本身）。
    """
    asset_id = descriptor.get("asset_id")
    script = descriptor.get("script")
    if not asset_id or not script:
        return None
    try:
        if not svg_source.is_file():
            return None
        # Document replays and native/render captures can bypass probe registration.
        # Persist their identity outside the disposable preview cache as well.
        if descriptor.get("stem"):
            runconfig.record_captures(
                project_root, script, [descriptor["stem"]], str(descriptor.get("run_config") or "")
            )
        target = cache_dir(project_root, asset_id)
        projectroot.mkdirs(target)
        data = svg_source.read_bytes()
        _atomic_write(target / "preview.svg", data)
        # 变体的身份 = (overrides 内容, 生成它的那次执行)。执行指纹覆盖决定图内容的全部 metadata 字段
        # （脚本哈希、改指表指纹、描述符）；它变了、或调用方说这是一次全新执行（显式运行 / probe /
        # native 交接：同脚本同输入文件路径但数据可能已变），旧执行画的变体一律作废——否则用旧
        # overrides 重开会以 exact 拿到过时数据的图（Codex #1547 P1）。
        execution = hashlib.sha256(
            json.dumps(
                [
                    script_sha256(project_root, script),
                    inputremap.fingerprint(project_root),
                    dict(descriptor),
                ],
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ).encode("utf-8")
        ).hexdigest()
        variants = _read_variants(target)
        if fresh_execution or _execution_of(target) != execution:
            for dead in variants.values():
                (target / dead).unlink(missing_ok=True)
            variants = {}
        if patch_hash:
            name = _variant_name(patch_hash)
            _atomic_write(target / name, data)
            variants.pop(patch_hash, None)  # 重新插到队尾 = 最新
            variants[patch_hash] = name
            for old in list(variants)[: max(0, len(variants) - MAX_VARIANTS)]:
                dead = variants.pop(old)
                if dead not in variants.values():
                    (target / dead).unlink(missing_ok=True)
        meta = {
            "schema": CACHE_SCHEMA,
            # 这是 Tavotto 生成的派生物，不是用户原件——检视工具与人都
            # 该一眼认出来（cache 硬要求：不冒充 original artifact）
            "generated_by": "Tavotto",
            "asset_id": asset_id,
            "project": _norm_project(project_root),
            "descriptor": dict(descriptor),
            "script_sha256": script_sha256(project_root, script),
            # 物化那一刻的改指表（ADR 0106）：之后增 / 换 / 删规则，这张图读的可能是旧位置的数据
            "input_remap": inputremap.fingerprint(project_root),
            "preview": "preview.svg",
            "variants": [[h, name] for h, name in variants.items()],
            "variants_execution": execution,
        }
        _atomic_write(
            target / "metadata.json",
            json.dumps(meta, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8"),
        )
        return target
    except OSError:
        LOG.warning("runtime cache 物化失败: %s", asset_id, exc_info=True)
        return None


def load_metadata(project_root: str | Path, asset_id: str) -> dict | None:
    """读取并校验 cache metadata；任何不一致（schema / id / 预览文件缺失 /
    JSON 坏掉）都按"没有 cache"处理——半成品绝不当成功。"""
    target = cache_dir(project_root, asset_id)
    try:
        meta = json.loads((target / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or meta.get("schema") != CACHE_SCHEMA:
        return None
    if meta.get("asset_id") != asset_id:
        return None
    preview = meta.get("preview")
    if not isinstance(preview, str) or not (target / preview).is_file():
        return None
    return meta


def preview_path(project_root: str | Path, asset_id: str) -> Path | None:
    """cache 里可用的预览文件；没有（或 metadata 不完整）→ None。"""
    meta = load_metadata(project_root, asset_id)
    if meta is None:
        return None
    return cache_dir(project_root, asset_id) / meta["preview"]


def variant_path(project_root: str | Path, asset_id: str, patch_hash: str) -> Path | None:
    """按 overrides 内容寻址的预览变体；没有这个状态的预览（从没画过 / 已淘汰 / 旧 cache）→ None。

    这是「这个文档状态的预览」的**唯一**判据：`preview_path`（最近一次）不回答这个问题。
    """
    meta = load_metadata(project_root, asset_id)
    if meta is None:
        return None
    name = dict(_variant_table(meta)).get(patch_hash)
    if name != _variant_name(patch_hash):
        return None
    path = cache_dir(project_root, asset_id) / name
    return path if path.is_file() else None


def preview_for_state(
    project_root: str | Path, asset_id: str, patch_hash: str
) -> tuple[Path | None, bool]:
    """(预览文件, 它是不是这个状态的预览)。cache 不存在 → `(None, False)`。

    命中变体 = `(变体, True)`。没命中 = 退到「最近一次」并**如实报 False**，调用方必须标近似。
    唯一的信任例外：**没有变体表的旧 cache**（本机制之前物化的）+ 请求的是脚本原样（空 overrides）——
    旧 cache 的 `preview.svg` 绝大多数就是首次运行的原样，也是升级前这条路一直在显示的东西；
    旧 cache + 有 overrides 说不清它是哪个状态，不信。
    """
    meta = load_metadata(project_root, asset_id)
    if meta is None:
        return None, False
    hit = variant_path(project_root, asset_id, patch_hash)
    if hit is not None:
        return hit, True
    latest = cache_dir(project_root, asset_id) / meta["preview"]
    legacy = "variants" not in meta
    return latest, legacy and patch_hash == patchspec.patch_hash([])


def drop_cache(project_root: str | Path, asset_id: str) -> None:
    """删掉该 asset 的 cache（测试与显式清理用）；不存在就什么都不做。"""
    shutil.rmtree(cache_dir(project_root, asset_id), ignore_errors=True)


def drop_stem_caches(project_root: str | Path, script: str, stem: str) -> None:
    """删掉 (script, stem) 这张图的全部物化 cache：无参数那份 + 运行配置（T03）变体各一份。

    只删 `data_dir()/cache/runtime/` 下 Tavotto 自己的派生物，绝不碰用户文件；"从素材中移除"用。
    """
    drop_cache(project_root, figcapture.runtime_asset_id(script, stem))
    try:
        configs = runconfig.configs_of(project_root, script)
    except runconfig.RunConfigError:
        return  # 登记读不出：变体 cache 是派生物，留给 prune_cache 收，不因此让移除失败
    for cfg in configs:
        drop_cache(project_root, figcapture.runtime_asset_id(script, stem, cfg.id))


def uses_stem(used_ids: object, registry, script: str, stem: str) -> bool:
    """`used_ids`（当前画布 / 排版里的面板 fileId）里有没有这张图（含它的运行配置变体）。

    逐个 id 走 `resolve()` 正向重算比对 (script, stem)，不反解 id；解析不到的 id 与它无关。
    """
    if not isinstance(used_ids, (list, tuple, set, frozenset)):
        return False
    for fid in used_ids:
        if not is_runtime_id(fid):
            continue
        hit = resolve(fid, registry)
        if hit is not None and hit["script"] == script and hit["stem"] == stem:
            return True
    return False


def _strings_of(value: object):
    """递归产出一份 JSON 值里的全部字符串（含字典的键以外的所有值）。显式栈，深文档不会撞递归上限。"""
    stack = [value]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            yield cur
        elif isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def saved_layouts_use_stem(layout_dirs, registry, script: str, stem: str) -> bool:
    """磁盘上已保存的排版（`layout_dirs` 下的用户文档 `*.json`）有没有引用这张图（含运行配置变体）。

    脚本没了以后 cache 预览是这张图唯一剩下的像素，删掉它会让引用它的排版再也找不回这张图，所以
    未打开的已存排版也算在用。只读用户文档（`documents.is_user_document_stem` 剔掉 Tavotto 自己的文件），
    不进 `_autosave/` 与 versions（不在 `layout_dirs` 的直接子文件里）；读不了 / 坏掉的文档跳过。
    """
    for d in layout_dirs:
        # 经 `layoutdir`：目录形态的排版（`<名>.tavotto/layout.json`）也要看；占位文件不是排版。
        # 宁多留不误删：`*.json` 里的真排版（含因撞名等原因没被 `list_layouts` 认出的）也一并扫
        try:
            candidates = [loc.read_path for loc in layoutdir.list_layouts(Path(d))]
            candidates += sorted(Path(d).glob("*.json"))
        except OSError:
            continue
        seen: set[Path] = set()
        for path in candidates:
            if path is None or path in seen or not documents.is_user_document_stem(path.stem):
                continue
            seen.add(path)
            if layoutdir.is_placeholder(path):
                continue
            try:
                doc = documents.loads_document(path.read_bytes())
            except (OSError, ValueError):
                continue
            if uses_stem(list(_strings_of(doc)), registry, script, stem):
                return True
    return False


#: cache 总预算：与引擎会话缓存同一治理思路（超预算按最后使用时间从旧到新删）。
RUNTIME_CACHE_MAX_BYTES = 256 * 1024 * 1024
RUNTIME_CACHE_KEEP = 200


def prune_cache(max_bytes: int = RUNTIME_CACHE_MAX_BYTES, keep: int = RUNTIME_CACHE_KEEP) -> int:
    """runtime cache 按预算清理，返回删除的目录数。

    删除永远安全：文档持有的是描述符不是 cache 路径，被删的 asset 下一次
    lazy build / 重新运行时原地重建（`test_runtime_asset.py` 的重建用例）。
    """
    root = config.data_path("cache", "runtime")
    try:
        entries = [p for p in root.iterdir() if p.is_dir()]
    except OSError:
        return 0
    items = []
    for p in entries:
        try:
            size = sum(f.stat().st_size for f in p.iterdir() if f.is_file())
            items.append((p.stat().st_mtime, p, size))
        except OSError:
            continue
    items.sort(key=lambda it: it[0])
    total = sum(size for _, _, size in items)
    count = len(items)
    removed = 0
    for _mtime, path, size in items:
        if total <= max_bytes and count <= keep:
            break
        shutil.rmtree(path, ignore_errors=True)
        total -= size
        count -= 1
        removed += 1
    if removed:
        LOG.info("runtime cache 清理: 删除 %d 个目录", removed)
    return removed


# ---------------------------------------------------------------------------
# stale 判定
# ---------------------------------------------------------------------------
def _probe_worker_python(worker_python: object) -> object:
    """`worker_python` 参数的统一归一化：callable 就调用它探测（失败 = 没有）。"""
    if callable(worker_python):
        try:
            return worker_python()
        except Exception:  # 探测失败 = 没有可用环境
            return None
    return worker_python


def _status_ladder(
    project_root: str | Path,
    info: dict,
    *,
    registered: bool,
    meta: dict | None,
    worker_python: object,
) -> str:
    """六档 stale 阶梯的唯一实现（`stale_status` 与 `list_assets` 共用）。

    `worker_python` 在这里是**已探测过的值**（None = 没有可用环境）——
    列表场景对每个条目重探测一遍解释器纯属浪费。
    """
    if not (Path(project_root) / info["script"]).is_file():
        return STALE_MISSING_SOURCE
    if worker_python is None:
        return STALE_MISSING_ENVIRONMENT
    if not registered or meta is None:
        # 未登记（注册表条目被删/项目重建）或没有物化过：都要先跑一次
        return STALE_NEEDS_RERUN
    current = script_sha256(project_root, info["script"])
    cached_desc = meta.get("descriptor") or {}
    if (
        current is None
        or current != meta.get("script_sha256")
        or cached_desc.get("entry") != info["entry"]
        # 改指表变过（ADR 0106）：没有规则时两侧都是 ""，旧 cache 不受影响
        or (meta.get("input_remap") or "") != inputremap.fingerprint(project_root)
    ):
        return STALE_POSSIBLY
    return STALE_FRESH


def stale_status(
    project_root: str | Path,
    asset_id: str,
    registry,
    *,
    source: dict | None = None,
    worker_python: object = None,
) -> dict:
    """一个 runtime 素材当前的 stale 状态（诚实边界见模块头）。

    `source` 是文档里持久化的描述块（{script, stem, ...}），注册表解析不到
    时用它兜底——但 **fail closed**：重算出的 asset_id 必须与请求的一致，
    对不上就是 `unknown`（绝不把 override 套到猜出来的脚本上，ADR 0013）。
    `worker_python` 可注入（测试用）；传 callable 时调用它探测。

    返回 {status, script, stem, entry, registered, cached}。
    `script` 一列可能为 None（连描述块都没有的坏请求由 app 层先挡）。
    """
    info = resolve(asset_id, registry)
    registered = info is not None
    if info is None and isinstance(source, dict):
        script = source.get("script")
        stem = source.get("stem")
        try:
            if (
                isinstance(script, str)
                and isinstance(stem, str)
                and figcapture.runtime_asset_id(script, stem, source.get("run_config") or "")
                == asset_id
            ):
                info = {
                    "script": script,
                    "stem": stem,
                    "entry": None,
                    "cost": "medium",
                    **({"run_config": source["run_config"]} if source.get("run_config") else {}),
                }
        except ValueError:
            info = None
    if info is None:
        return {
            "status": None,
            "script": None,
            "stem": None,
            "entry": None,
            "registered": False,
            "cached": False,
        }

    meta = load_metadata(project_root, asset_id)
    return {
        "script": info["script"],
        "stem": info["stem"],
        "entry": info["entry"],
        "registered": registered,
        "cached": meta is not None,
        "status": _status_ladder(
            project_root,
            info,
            registered=registered,
            meta=meta,
            worker_python=_probe_worker_python(worker_python),
        ),
    }


# ---------------------------------------------------------------------------
# 素材库清单（Session 5：普通入口的「图 → RuntimeFigureAsset」数据源）
# ---------------------------------------------------------------------------
def is_pyplot_capture(descriptor: object) -> bool:
    """这份（物化 cache 里的）描述符是不是 pyplot 兜底捕获。

    pyplot 捕获**从来没有过原始产物**（`capture_source` 与
    `original_artifact: None` 是 figcapture 派生的显式事实）：磁盘上同名的
    文件只可能是旧样本或无关文件，**不是**这张图的原件——按文件名巧合把
    runtime 素材让位给它，用户编辑的就是陈旧文件（Codex 评审 P1）。
    """
    return isinstance(descriptor, dict) and descriptor.get("capture_source") == "pyplot"


def has_disk_original(project_root: str | Path, info: dict, stem: str) -> bool:
    """磁盘上有没有这张图（脚本条目 `info` 里的 `stem`）自己的原件。

    注册表登记了「哪个文件是这张图写的」（`artifacts`，#1251）就按它判：同脚本里 `panel.png`（甲）与
    `panel.pdf`（乙，`panel-2`）时，乙的原件是 `panel.pdf`，不是按名字找 `panel-2.*`（找不到会让乙在素材库里
    既是磁盘素材又是 runtime 素材，违反「同一张图绝不双列」）；甲也不会被乙的 `panel.pdf` 冒充成有原件。
    这张图没有任何映射条目（老注册表 / 静态起草）= 旧判据，按文件名 stem 找。
    """
    mine = [a for a, s in (info.get("artifacts") or {}).items() if s == stem]
    if mine:
        return any(os.path.isfile(os.path.join(str(project_root), a)) for a in mine)
    return figcapture.find_original_artifact(str(project_root), stem) is not None


def list_assets(project_root: str | Path, registry, *, worker_python: object = None) -> list[dict]:
    """当前项目全部 RuntimeFigureAsset 的清单——**只读，绝不执行脚本**。

    条目 = 注册表里每对 (script, stem) 中**磁盘上没有这张图自己的原始
    产物**的那些：有产物的归 FileAsset（scan_panels 列出），同一张图绝不
    双列。「是不是它自己的产物」按**捕获来源**判，不按文件名巧合：物化
    描述符说 `capture_source: "pyplot"` 的（结构上没有原件），同名磁盘
    文件是旧样本，不得把 runtime 素材顶掉（`is_pyplot_capture`）。
    注册表是归属的唯一权威（决策 1，Session 4）：cache 里有、注册表里没有
    的目录**不列**——解析不到就渲染不了，列出来只是一个点不动的幽灵。

    每条：{id, script, stem, entry, status, cached, size_mm, capture_source,
    descriptor}，分开登记的图另带 `display_name`（原图名，ADR 0162）。`descriptor` 是物化 cache 里那份 CapturedFigureDescriptor
    payload（没有 cache 时为 None——先跑一次才有尺寸与描述符，前端的
    「添加到画布」只对有描述符的开放）。
    """
    py = None
    root = str(project_root)
    out: list[dict] = []
    for script, info in sorted(registry.entries().items()):
        entry = info.get("entry", "main")
        # 分开登记的图（ADR 0162）：界面显示脚本保存时的原图名，身份仍是登记图名
        shown = {dst: src for src, dst in (info.get("stem_aliases") or {}).items()}
        configured_only = runconfig.configured_only_stems(project_root, script)
        for stem in info.get("stems", ()):
            try:
                asset_id = figcapture.runtime_asset_id(script, stem)
            except ValueError:
                continue  # 坏条目不该炸掉整张清单
            base_meta = load_metadata(project_root, asset_id)
            variants = []
            # T03：同一脚本用不同参数跑出的同名图各是一张素材。只列**真跑过、cache 里有**的配置变体
            # （登记里的配置不等于跑过）；参数值不进清单，只带不透明引用。
            for cfg in runconfig.configs_of(project_root, script):
                variant_id = figcapture.runtime_asset_id(script, stem, cfg.id)
                if load_metadata(project_root, variant_id) is not None:
                    variants.append((cfg.id, variant_id))
            # Cache absence cannot erase a real argument-free identity. Suppress only
            # stems whose durable history proves configured-only origins; legacy records
            # without that evidence retain their placeholder even beside a cached variant.
            if base_meta is not None or stem not in configured_only:
                variants.insert(0, ("", asset_id))
            elif stem in shown and not variants:
                # 刚分开登记、带参数跑出来的图（ADR 0162）：那次执行不物化，缓存还没有——按记录过它的配置列占位，
                # 不让它在素材栏里凭空消失；第一次打开时按登记图名、按那份配置重跑
                for cid in runconfig.configs_capturing(project_root, script, stem):
                    variants.append((cid, figcapture.runtime_asset_id(script, stem, cid)))
            for run_config, variant_id in variants:
                meta = load_metadata(project_root, variant_id)
                desc = (meta or {}).get("descriptor") or None
                if (
                    not run_config
                    and has_disk_original(root, info, stem)
                    and not is_pyplot_capture(desc)
                ):
                    continue  # 磁盘有原件 → FileAsset 的地盘
                # 只在真有 runtime 条目时探测。None 也是本次清单可复用的结论。
                if not out:
                    py = _probe_worker_python(worker_python)
                size = desc.get("size_mm") if isinstance(desc, dict) else None
                row = {
                    "id": variant_id,
                    "script": script,
                    "stem": stem,
                    "entry": entry,
                    "status": _status_ladder(
                        project_root,
                        {"script": script, "stem": stem, "entry": entry},
                        registered=True,
                        meta=meta,
                        worker_python=py,
                    ),
                    "cached": meta is not None,
                    "size_mm": size,
                    "capture_source": (
                        desc.get("capture_source") if isinstance(desc, dict) else None
                    ),
                    "descriptor": desc,
                }
                if run_config:
                    row["run_config"] = run_config
                if stem in shown:
                    row["display_name"] = shown[stem]  # 有别名才带：其余条目逐键不变
                out.append(row)
    return out


# ---------------------------------------------------------------------------
# writeback 裁决（唯一出处；app 层按它回稳定错误码）
# ---------------------------------------------------------------------------
def writeback_rejection(kind: str) -> str:
    """runtime 素材的 writeback 请求 → 该回哪个稳定错误码。

    v1 全拒：artifact 写回没有目标（pyplot 捕获压根没有原件；savefig 捕获
    且原件在磁盘上的那些，写回走它的 FileAsset 身份——那条路的事务防线一条
    不少），source 写回（改写用户脚本）整个不做（ADR 0013 §7 / Pylustrator
    研究"保存即改源码：不吸收"）。后端**硬拒绝**，不是藏按钮。
    """
    if kind == "source":
        return ERROR_SOURCE_WRITEBACK
    return ERROR_NO_ARTIFACT
