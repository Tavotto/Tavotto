"""项目包（`.tavotto`）的装包链：桌面 `POST /api/package` 与宿主插件 `tavotto_project`（`mode = package`，
ADR 0248 第 10 期）同一份。装什么、写成什么格式只在这里定一次；ZIP 写入、预算与核验仍是 `documentpackage` /
`chartpackage` / `packagebudget`（ADR 0225）。

两条格式路照旧按正文 schema 分：2 / 3 走旧清单包（`legacy_*`），4（含「只打包选中画布」）走便携包（`chart_*`）。

两端的差别只在 `Hooks`：桌面有 Flask 的项目上下文、worker 与执行收据；插件是只读的磁盘视图（`headless_hooks`）——
不起 worker、不补冻结排版里没有记下的图内编辑归档。

插件两步走：`preview` 只读项目、什么都不写；`export` 带着 `preview` 给的 `digest` 重新清点，一致才写，
写到调用方给的目录、独占发布（不覆盖）、失败不留半个文件。**只写本地文件，不联网。**
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import logging
import os
import secrets
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import (
    atomicio,
    bakedbaseline,
    brand,
    config as engine_config,
    documents,
    exportreq,
    figcapture,
    patchspec,
    projectenv,
    projecthistory,
    projectroot,
    runtimeasset,
)

__all__ = [
    "Hooks",
    "PackageFailed",
    "bundle_snapshots",
    "export",
    "package_filename",
    "preview",
    "select_canvases",
]

LOG = logging.getLogger("tavotto")

#: 预览里逐个列出名字的上限（超出只记总数）
NAMES_MAX = 30


class PackageFailed(Exception):
    """装不出包；`reason` 是引擎稳定码，`detail` 不含绝对路径。"""

    code = "package_failed"

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason, self.detail = reason, detail


@dataclass(frozen=True)
class Hooks:
    """装包链里唯一随调用方变的部分。"""

    #: runtime 素材 id → 注册表信息（`script` / `stem` / `run_config`），认不得为 None
    runtime_info: Callable[[str], dict | None]
    #: 项目相对的磁盘素材 → 注册表信息
    panel_info: Callable[[str], dict | None]
    registry: Callable[[], object]
    #: `(doc, root, archive, *, temporary_root, strict_references) -> 归档数`
    bundle_snapshots: Callable[..., int]
    #: 旧格式包装快照之前冻结图内编辑归档；返回补不上的素材 id
    freeze: Callable[[dict], list]
    #: 旧清单里记的素材指纹
    sha1_of: Callable[[Path], str] = bakedbaseline.sha1_of


def package_filename(stem: str, *, token: Callable[[int], str] = secrets.token_hex) -> str:
    suffix = f"{time.strftime('%m%d_%H%M%S')}_{token(4)}{brand.PACKAGE_EXT}"
    return f"{exportreq.legacy_stem(stem)}_{suffix}"


def select_canvases(doc: object, canvas_ids: object) -> dict:
    """按画布装包：裁出所选画布，一律走便携（schema 4）格式。"""
    if (
        not isinstance(canvas_ids, list)
        or not canvas_ids
        or any(not isinstance(cid, str) or not cid for cid in canvas_ids)
        or not isinstance(doc, dict)
        or doc.get("schema") not in (documents.SCHEMA_PROJECT, documents.SCHEMA_CHART_PROJECT)
        or not isinstance(doc.get("canvases"), list)
    ):
        raise documents.DocumentError("invalid_document", "无效的项目包画布")
    requested = set(canvas_ids)
    selected = [
        canvas
        for canvas in doc["canvases"]
        if isinstance(canvas, dict)
        and isinstance(canvas.get("id"), str)
        and canvas["id"] in requested
    ]
    selected_ids = {canvas["id"] for canvas in selected}
    if (
        len(canvas_ids) != len(requested)
        or len(selected) != len(requested)
        or selected_ids != requested
    ):
        raise documents.DocumentError("invalid_document", "项目包画布必须存在且唯一")
    active = doc.get("activeCanvasId")
    if not isinstance(active, str) or active not in selected_ids:
        active = selected[0]["id"]
    # A selection is installable even when the sender uses schema 3.
    # Collect files and execution dependencies only from the export copy.
    return {
        **doc,
        "schema": documents.SCHEMA_CHART_PROJECT,
        "canvases": selected,
        "activeCanvasId": active,
    }


class FilePlan:
    """Keep approved sources alive; let ZipFile normalize its original archive names."""

    def __init__(self) -> None:
        self.members: dict[str, bytes | Path] = {}

    def write(self, filename: Path, arcname: str) -> None:
        source = Path(filename)
        name = zipfile.ZipInfo.from_file(source, arcname).filename
        if name in self.members and self.members[name] != source:
            raise ValueError("Conflicting package members")
        self.members[name] = source


def storage_root(project_root) -> Path:
    """Export-grade project assets follow the existing project store convention."""
    from . import svgstore

    root = Path(project_root).resolve()
    store = engine_config.project_store_dir(root)
    target = store / svgstore.STORE_DIRNAME
    if store.is_symlink() or target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError("unsafe project Figure snapshot directory")
    return target


def snapshot_matches_redraw(record, *, explicit=False, png_redraw=None):
    if record is None:
        return False
    saved = record.get("png_redraw")
    # 旧文档的显式引用本身指定了唯一画面。没有明确引用时，绝不凭同名文件和
    # 同一组 patches 把普通脚本的快照与核对过的 PNG 重画互换。
    if explicit and (saved is None or png_redraw is None):
        return True
    return saved == png_redraw


def bundle_snapshots(
    doc,
    root,
    archive,
    *,
    temporary_root: Path | None = None,
    strict_references: bool = False,
    storage: Callable,
    snapshot_current: Callable,
    resolve_file: Callable,
) -> int:
    """Bundle only referenced, verified project snapshots; never execute a script."""
    from . import inputremap, svgstore

    snapshots, seen = set(), set()
    references = {}
    if temporary_root is None:
        engine_config.data_dir().mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(
            prefix="tavotto-svg-package-", dir=engine_config.data_dir()
        )
    else:
        temporary = contextlib.nullcontext(temporary_root)
    with temporary as directory:
        staging = Path(directory) / svgstore.STORE_DIRNAME
        for obj in projecthistory.doc_objects(doc):
            if obj.get("type") != "panel" or not obj.get("fileId"):
                continue
            if strict_references and obj.get("chart") is not None:
                continue
            try:
                selections = svgstore.panel_snapshot_inputs(obj)
            except (ValueError, TypeError, RecursionError) as exc:
                if strict_references:
                    raise documents.DocumentError(
                        "figure_snapshot_unavailable", "项目包所引用的图表编辑来源不可核验", 422
                    ) from exc
                continue
            # An origin-only panel has no current output. Never borrow a
            # same-name current execution to manufacture one during packing.
            if not selections:
                selections = [("figureSnapshot", None, obj.get("overrides") or [])]
            for role, reference, patches in selections:
                destination = obj["figureOrigin"] if role == "figureOrigin" else obj
                field_name = "snapshot" if role == "figureOrigin" else "figureSnapshot"
                source_id = obj["fileId"]
                if reference is None and "sourceBackedFigure" in obj:
                    # 该面板要么显示磁盘原像素，要么在上一步没找到已核对的配对。
                    continue
                static_hash = None
                if reference is None and not patches and not runtimeasset.is_runtime_id(source_id):
                    try:
                        static_hash = figcapture.hash_file(resolve_file(source_id))[0]
                    except Exception:
                        continue
                patch_hash = patchspec.patch_hash(patches)
                # Cache only the complete explicit selection. A second row with the
                # same snapshotId but a different receipt/owner must still fail its
                # own validation instead of inheriting the first row's good ref.
                reference_key = (
                    json.dumps(reference, sort_keys=True, separators=(",", ":"))
                    if reference is not None
                    else None
                )
                key = (role, source_id, patch_hash, static_hash, reference_key)
                if key in seen:
                    if strict_references and key in references:
                        destination[field_name] = copy.deepcopy(references[key])
                    continue
                seen.add(key)
                kwargs = dict(
                    static_sha256=static_hash,
                    remap_fingerprint=inputremap.fingerprint(root),
                    storage_root=storage(root),
                )
                if reference is not None:
                    record = svgstore.load_document_snapshot(
                        root,
                        reference,
                        source_id=source_id,
                        patch_hash=patch_hash,
                        remap_fingerprint=kwargs["remap_fingerprint"],
                        storage_root=kwargs["storage_root"],
                        include_identity=True,
                    )
                    if record is not None:
                        static_hash = record["snapshot_identity"]["static_sha256"]
                else:
                    record = svgstore.load(root, source_id, patch_hash, **kwargs)
                    if not snapshot_matches_redraw(record):
                        continue
                if record is None or (
                    role != "figureOrigin"
                    and not snapshot_current(
                        root,
                        source_id,
                        record,
                        explicit=reference is not None,
                        static=static_hash is not None,
                    )
                ):
                    if strict_references and reference is not None:
                        raise documents.DocumentError(
                            "figure_snapshot_unavailable", "项目包所引用的 Figure 配对不可核验", 422
                        )
                    continue
                attachment = record.get("captured_input_archive")
                saved = svgstore.save(
                    root,
                    source_id,
                    patch_hash,
                    pdf=record["pdf"],
                    svg=record["svg"],
                    artifact=record["pdf_artifact"],
                    receipt=record["receipt"],
                    execution_owner=record.get("execution_owner"),
                    static_sha256=static_hash,
                    **({"png_redraw": record["png_redraw"]} if "png_redraw" in record else {}),
                    remap_fingerprint=inputremap.fingerprint(root),
                    storage_root=staging,
                    **({"archive_only": True} if role == "figureOrigin" else {"activate": True}),
                    **({} if attachment is None else {"captured_input_archive": attachment}),
                )
                if strict_references:
                    destination[field_name] = saved["snapshot_ref"]
                    references[key] = saved["snapshot_ref"]
                snapshots.add(saved["snapshot_ref"]["snapshotId"])
        if snapshots:
            relative = storage(root).relative_to(root).as_posix()
            for file in sorted(staging.rglob("*")):
                if file.is_file():
                    archive.write(file, f"assets/{relative}/{file.relative_to(staging).as_posix()}")
    return len(snapshots)


# ------------------------------- 旧清单包（schema 2 / 3） ---------------------------------


@dataclass
class Legacy:
    plan: FilePlan
    assets: list
    missing: list
    scripts: list


def _panel_ids(doc: dict) -> list[str]:
    return sorted(
        {
            o.get("fileId")
            for o in projecthistory.doc_objects(doc)
            if o.get("type") == "panel" and o.get("fileId")
        }
    )


@contextlib.contextmanager
def legacy_plan(doc: dict, root: Path, settings: dict, hooks: Hooks):
    """包里带布局 + 引用素材 + 源脚本 + 清单。清单记每个素材的 sha1，换机器打开时据此发现缺失 / 内容漂移。"""
    from . import documentpackage

    assets, missing, scripts, runtime_assets = [], [], {}, []
    asset_paths = {}
    for rel_id in _panel_ids(doc):
        # runtime 素材（ADR 0013）：包里带**描述符 + 源脚本**，不带 cache
        # 副本——cache 是本机派生物不是原件，接收方跑一次脚本即可重建。
        # 它没有磁盘文件这件事是设计而非缺失，绝不进 missing 清单。
        if runtimeasset.is_runtime_id(rel_id):
            info = hooks.runtime_info(rel_id)
            entry = {"id": rel_id, "kind": "runtime"}
            if info is not None:
                entry.update(script=info["script"], stem=info["stem"])
                scripts[info["script"]] = root / info["script"]
            runtime_assets.append(entry)
            continue
        inside = projectenv.contained_path(root, rel_id)
        p = None if inside is None else Path(inside)
        entry = {"id": rel_id}
        if p is not None and p.is_file():
            stat = p.stat()
            entry.update(sha1=hooks.sha1_of(p), mtime=int(stat.st_mtime), bytes=stat.st_size)
            info = hooks.panel_info(rel_id.replace("\\", "/"))
            if info is not None:
                entry["script"] = info["script"]
                scripts[info["script"]] = root / info["script"]
            assets.append(entry)
            asset_paths[rel_id] = p
        else:
            missing.append(rel_id)

    manifest = {
        "kind": brand.PACKAGE_KIND,
        "version": 1,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "figures_dir": str(root),
        "page": doc.get("page"),
        "export_settings": settings,
        "assets": assets,
        "missing_at_pack_time": missing,
        "scripts": sorted(scripts),
        # 旧读取端不认识这个键会原样忽略（package/open 本来就不校验 kind）
        "runtime_assets": runtime_assets,
    }
    warnings = hooks.freeze(doc)
    if warnings:
        manifest["svg_snapshot_warnings"] = warnings
    engine_config.data_dir().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="package-", dir=engine_config.data_dir()) as temporary:
        plan = FilePlan()
        snapshot_plan = FilePlan()
        try:
            manifest["figure_snapshots"] = hooks.bundle_snapshots(
                doc, root, snapshot_plan, temporary_root=Path(temporary)
            )
        except Exception:
            LOG.info("Project package could not include SVG snapshots", exc_info=True)
            manifest["figure_snapshots"] = 0
            manifest["svg_snapshot_warning"] = True
        else:
            plan.members.update(snapshot_plan.members)
        plan.members[documentpackage.LAYOUT_MEMBER] = json.dumps(
            doc, ensure_ascii=False, indent=1
        ).encode("utf-8")
        plan.members[documentpackage.MANIFEST_MEMBER] = json.dumps(
            manifest, ensure_ascii=False, indent=1
        ).encode("utf-8")
        for entry in assets:
            plan.write(asset_paths[entry["id"]], f"assets/{entry['id']}")
        for rel, path in scripts.items():
            canonical = path.resolve()
            if canonical.is_relative_to(root.resolve()) and canonical.is_file():
                plan.write(canonical, f"scripts/{rel}")
        yield Legacy(plan, assets, missing, sorted(scripts))


def _member_sizes(members: dict) -> dict:
    return {
        name: len(source) if isinstance(source, bytes) else source.stat().st_size
        for name, source in members.items()
    }


def write_legacy(out: Path, members: dict) -> None:
    from . import documentpackage, packagebudget

    budget = packagebudget.output_budget(_member_sizes(members))
    with documentpackage.staged_package(
        out, budget=budget, overwrite=False, legacy_names=True
    ) as archive:
        for member, source in members.items():
            if isinstance(source, bytes):
                archive.writestr(member, source)
            else:
                archive.write(source, member)


# ------------------------------- 便携包（schema 4 / 选画布） ---------------------------------


@dataclass
class Chart:
    resources: list
    metadata: dict
    missing: list
    asset_count: int
    execution_coverage: dict | None
    #: 计算输入里除面板素材外的项目文件（数据文件等）
    data_files: list = field(default_factory=list)


@contextlib.contextmanager
def chart_plan(doc: dict, root: Path, settings: dict, hooks: Hooks):
    """完整计算 INPUT 与已核项目资源；不执行用户脚本。"""
    from . import (
        chartpackage,
        packageexecution,
        packageexecution_export,
        svgstore,
        svgstore_inputs,
    )

    # 只封存正文指定的修订。接收方安装时再对计算图表进行验证。
    objects = projecthistory.doc_objects(doc)
    ordinary_ids = {
        obj["fileId"] for obj in objects if obj.get("type") == "panel" and obj.get("chart") is None
    }
    panel_ids = sorted({obj["fileId"] for obj in objects if obj.get("type") == "panel"})
    resources, missing, scripts, runtime_assets = [], set(), set(), []
    resolved_sources = {}
    asset_count = 0

    def resource(kind: str, source_id: str):
        approved = projectenv.contained_path(root, source_id)
        if approved is None:
            raise documents.DocumentError(
                "package_source_outside_project", "项目包资源越出项目", 403
            )
        source = Path(approved)
        if not source.is_file():
            return None
        sha256, size = figcapture.hash_file(source)
        prefix = "scripts/" if kind == "script" else "assets/"
        return chartpackage.ResourceFile(
            {
                "kind": kind,
                "id": source_id,
                "path": prefix + source_id,
                "sha256": sha256,
                "bytes": size,
            },
            source,
        )

    for source_id in panel_ids:
        if runtimeasset.is_runtime_id(source_id):
            info = runtimeasset.resolve(source_id, hooks.registry())
            descriptor = {"id": source_id, "kind": "runtime"}
            if info is not None and Path(info["script"]).suffix.lower() != ".r":
                descriptor.update(script=info["script"], stem=info["stem"])
                scripts.add(info["script"])
                resolved_sources[source_id] = {
                    "script": info["script"],
                    "run_config": info.get("run_config"),
                    "run_config_known": True,
                }
            runtime_assets.append(descriptor)
            continue
        info = hooks.registry().for_artifact(source_id)
        if info is not None:
            scripts.add(info["script"])
            resolved_sources[source_id] = {
                "script": info["script"],
                "run_config": None,
                "run_config_known": False,
            }
        item = resource("file", source_id)
        if item is None:
            # 内容寻址INPUT本身就是计算面板的完整来源，原SVG可以已删除。
            if source_id in ordinary_ids:
                missing.add(source_id)
            continue
        resources.append(item)
        asset_count += 1

    panel_files = set(panel_ids)
    engine_config.data_dir().mkdir(parents=True, exist_ok=True)
    execution_coverage = None
    with tempfile.TemporaryDirectory(
        prefix="chart-package-export-", dir=engine_config.data_dir()
    ) as temporary:
        snapshots = FilePlan()
        snapshot_count = hooks.bundle_snapshots(
            doc, root, snapshots, temporary_root=Path(temporary), strict_references=True
        )
        capture_facts = None
        captured_ids = set()
        staging = Path(temporary) / svgstore.STORE_DIRNAME
        if (staging / svgstore_inputs.DIRNAME).exists():
            checked = svgstore.inspect_portable_store(storage_root=staging)
            captures = packageexecution.captures_from_facts(checked)
            if captures:
                capture_facts = checked
                captured_ids = {row["snapshot_ref"]["snapshotId"] for row in captures}
        for name, source in snapshots.members.items():
            sha256, size = figcapture.hash_file(source)
            resources.append(
                chartpackage.ResourceFile(
                    {"kind": "figure_snapshot", "path": name, "sha256": sha256, "bytes": size},
                    source,
                )
            )
        warnings = sorted(
            {
                obj["fileId"]
                for obj in objects
                if obj.get("type") == "panel"
                and obj.get("chart") is None
                and (obj.get("overrides") or runtimeasset.is_runtime_id(obj["fileId"]))
                and not obj.get("figureSnapshot")
            }
        )
        missing.update(warnings)
        metadata = {
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "export_settings": settings,
            "missing_at_pack_time": sorted(missing),
            "scripts": sorted(scripts),
            "runtime_assets": runtime_assets,
            "figure_snapshots": snapshot_count,
        }
        if warnings:
            metadata["svg_snapshot_warnings"] = warnings
        if scripts or capture_facts is not None:
            source_uses = []
            for obj in objects:
                if obj.get("type") != "panel" or obj["fileId"] not in resolved_sources:
                    continue
                # Historical captures already carry their own script/input
                # bytes. Keep an uncaptured panel with the same script on
                # the original current-resource path.
                source_reference = (
                    (obj.get("figureOrigin") or {}).get("snapshot")
                    or obj.get("figureSnapshot")
                    or {}
                )
                if source_reference.get("snapshotId") in captured_ids:
                    continue
                use = dict(resolved_sources[obj["fileId"]])
                # Only the archive just verified by bundle_snapshots can
                # identify a disk Figure's historical arguments. Current
                # defaults are not evidence of how that Figure was produced.
                owner = source_reference.get("executionOwner")
                if owner is not None and owner["script"] == use["script"]:
                    use.update(run_config=owner["run_config"], run_config_known=True)
                source_uses.append(use)
            collected = packageexecution_export.collect_execution(
                root,
                hooks.registry(),
                source_uses,
                resource=resource,
                **({"capture_facts": capture_facts} if capture_facts is not None else {}),
            )
            by_resource = {
                (item.record["kind"], item.record.get("id", item.record["path"])): item
                for item in resources
            }
            for item in collected.resources:
                key = item.record["kind"], item.record["id"]
                previous = by_resource.get(key)
                if previous is not None and previous.record != item.record:
                    raise chartpackage.PackageError(
                        "execution_resource_mismatch", "Project resource changed during export"
                    )
                by_resource[key] = item
            resources = list(by_resource.values())
            asset_count = sum(item.record["kind"] == "file" for item in resources)
            missing.update(collected.missing)
            metadata["missing_at_pack_time"] = sorted(missing)
            metadata["execution"] = collected.execution
            execution_coverage = collected.execution["coverage"]
        yield Chart(
            resources,
            metadata,
            sorted(missing),
            asset_count,
            execution_coverage,
            sorted(
                item.record["id"]
                for item in resources
                if item.record["kind"] == "file" and item.record["id"] not in panel_files
            ),
        )


def write_chart(
    out: Path,
    doc: dict,
    store: Path,
    chart: Chart,
    *,
    include_origin_projects: bool = False,
) -> dict:
    from . import chartpackage, packagebudget

    return chartpackage.write_chart_package(
        out,
        doc,
        store,
        budget_factory=packagebudget.portable_output_budget,
        overwrite=False,
        resources=chart.resources,
        metadata=chart.metadata,
        include_origin_projects=include_origin_projects,
    )


# ------------------------------- 宿主插件：预览 → 写入 ---------------------------------


def headless_hooks(root: Path) -> Hooks:
    """没有 Flask、没有 worker 的只读视图：不运行脚本、不纠偏注册表、不补冻结归档。"""
    from . import registry as registry_mod

    reg = registry_mod.Registry()
    try:
        reg.load(root)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, RuntimeError) as exc:
        raise PackageFailed("bad_registry", "脚本注册表读不出来") from exc

    def resolve_file(source_id: str) -> Path:
        approved = projectenv.contained_path(root, source_id)
        if approved is None:
            raise ValueError("outside project")
        return Path(approved)

    def current(root_, source_id, record, *, explicit=False, static=False) -> bool:
        # 本进程没有执行收据：只认排版里明写的引用，或与当前磁盘字节核对过的静态图
        return record is not None and (explicit or static)

    def bundle(doc, root_, archive, *, temporary_root=None, strict_references=False) -> int:
        return bundle_snapshots(
            doc,
            root_,
            archive,
            temporary_root=temporary_root,
            strict_references=strict_references,
            storage=storage_root,
            snapshot_current=current,
            resolve_file=resolve_file,
        )

    def unfrozen(doc: dict) -> list:
        return sorted(
            {
                obj["fileId"]
                for obj in projecthistory.doc_objects(doc)
                if obj.get("type") == "panel"
                and obj.get("fileId")
                and (obj.get("overrides") or runtimeasset.is_runtime_id(obj["fileId"]))
                and not obj.get("figureSnapshot")
            }
        )

    return Hooks(
        runtime_info=lambda asset_id: runtimeasset.resolve(asset_id, reg),
        panel_info=reg.for_artifact,
        registry=lambda: reg,
        bundle_snapshots=bundle,
        freeze=unfrozen,
    )


def _sha256(source: bytes | Path) -> str:
    if isinstance(source, bytes):
        return hashlib.sha256(source).hexdigest()
    return figcapture.hash_file(source)[0]


@dataclass
class _Job:
    """一次清点：`entries` = `[(类别, 包内名, 字节数, 指纹)]`，`write` 把同一批内容写出去。"""

    kind: str
    entries: list
    missing: list
    notes: dict
    stem: str
    layout_revision: str
    canvases: list
    write: Callable[[Path], None]


def _relative_name(member: str) -> str:
    return member.split("/", 1)[1] if "/" in member else member


def _category(member: str, panel_files: set) -> str:
    from . import documentpackage, svgstore, svgstore_inputs

    if member in (documentpackage.LAYOUT_MEMBER, documentpackage.MANIFEST_MEMBER):
        return "layout"
    if member.startswith("scripts/"):
        return "scripts"
    marker = f"/{svgstore.STORE_DIRNAME}/"
    if marker in member:
        tail = PurePosixPath(member.split(marker, 1)[1])
        if tail.parts[0] == svgstore_inputs.DIRNAME and tail.suffix != ".json":
            return "captured_inputs"
        return "snapshots"
    if _relative_name(member) in panel_files:
        return "figures"
    return "data_files" if member.startswith("assets/") else "chart_sources"


def _legacy_job(doc: dict, root: Path, legacy: Legacy, snapshot_failed: bool) -> dict:
    panel_files = {entry["id"] for entry in legacy.assets}
    entries = []
    for member, source in legacy.plan.members.items():
        size = len(source) if isinstance(source, bytes) else source.stat().st_size
        entries.append((_category(member, panel_files), member, size, _sha256(source)))

    def write(out: Path) -> None:
        # 先写到同目录的暂存名，逐成员核对清点时的指纹，一致才独占发布：清点与写入之间被改过就什么都不留
        staged = out.with_name(f".{out.name}.verify")
        try:
            write_legacy(staged, legacy.plan.members)
            with zipfile.ZipFile(staged) as archive:
                for category, member, _size, digest in entries:
                    if category == "layout":
                        continue
                    with archive.open(member) as stream:
                        actual = hashlib.sha256()
                        while chunk := stream.read(64 * 1024):
                            actual.update(chunk)
                    if actual.hexdigest() != digest:
                        raise PackageFailed("source_changed", "装包期间项目文件被改过")
            atomicio.publish_file_if_absent(staged, out)
        finally:
            staged.unlink(missing_ok=True)

    notes = {
        # 旧清单包的 `figures_dir` 记的是项目文件夹的完整路径（桌面同样）
        "records_project_folder_path": True,
        "editable_archive_failed": snapshot_failed,
    }
    return {"entries": entries, "missing": legacy.missing, "write": write, "notes": notes}


@contextlib.contextmanager
def _assemble(project: Path, layout: str, canvas_ids: list | None):
    from . import chartpackage, documentassets, documentpackage, layoutannotate as la, packagebudget

    root = project.resolve()
    opened = la.open_layout(root, layout)
    doc = copy.deepcopy(opened.doc)
    if canvas_ids is not None:
        doc = select_canvases(doc, canvas_ids)
    doc = documents.validate_document(doc, require_sources=True)
    hooks = headless_hooks(root)
    stem = (doc.get("project") or {}).get("name") or layout
    canvases = [str(c.get("name") or c.get("id")) for c in doc["canvases"] if isinstance(c, dict)]
    common = {"stem": str(stem), "layout_revision": opened.revision, "canvases": canvases}

    if doc.get("schema") != documents.SCHEMA_CHART_PROJECT:
        with legacy_plan(doc, root, {}, hooks) as legacy:
            manifest = json.loads(legacy.plan.members[documentpackage.MANIFEST_MEMBER])
            job = _legacy_job(doc, root, legacy, bool(manifest.get("svg_snapshot_warning")))
            job["notes"]["edits_without_archive"] = manifest.get("svg_snapshot_warnings", [])
            yield _Job(kind="manifest", **job, **common)
        return

    store = engine_config.project_store_dir(root)
    with chart_plan(doc, root, {}, hooks) as chart:
        panel_files = set(_panel_ids(doc))
        sources = []
        for name, refs in chartpackage._chart_refs(doc).items():  # noqa: SLF001 — 同一份来源清单
            loaded = documentassets.load_source(store, refs[0])
            raw = loaded.input_svg
            sources.append(("chart_sources", name, len(raw), _sha256(raw)))
        entries = [
            (
                _category(item.record["path"], panel_files),
                item.record["path"],
                item.record["bytes"],
                item.record["sha256"],
            )
            for item in chart.resources
        ] + sources
        body = atomicio.dumps_json(doc)
        meta = atomicio.dumps_json({k: v for k, v in chart.metadata.items() if k != "created_at"})
        # 写入端会按同一预算拒绝超限的包；预览就要说出来
        census = {member: size for _category_, member, size, _digest in entries}
        census[documentpackage.LAYOUT_MEMBER] = len(body)
        census[documentpackage.MANIFEST_MEMBER] = len(meta)
        packagebudget.portable_output_budget(census)
        entries.append(("layout", documentpackage.LAYOUT_MEMBER, len(body), _sha256(body)))
        entries.append(("layout", documentpackage.MANIFEST_MEMBER, len(meta), _sha256(meta)))
        execution = chart.metadata.get("execution") or {}

        def write(out: Path) -> None:
            write_chart(out, doc, store, chart)

        yield _Job(
            kind="portable",
            entries=entries,
            missing=chart.missing,
            notes={
                "records_project_folder_path": False,
                "edits_without_archive": chart.metadata.get("svg_snapshot_warnings", []),
                "run_parameters": len(execution.get("runs", [])),
                "environment_incomplete": bool(
                    chart.execution_coverage and chart.execution_coverage.get("state") != "complete"
                ),
            },
            write=write,
            **common,
        )


@contextlib.contextmanager
def _checked(project: Path, layout: str, canvas_ids: list | None):
    """装包链各层的失败收成一个稳定码；排版打不开（`LayoutError`）原样抛给调用方。"""
    from . import chartpackage, layoutannotate as la

    try:
        with _assemble(project, layout, canvas_ids) as job:
            yield job
    except (PackageFailed, la.LayoutError):
        raise
    except documents.DocumentError as exc:
        raise PackageFailed(exc.code, exc.message) from exc
    except chartpackage.PackageError as exc:
        raise PackageFailed(exc.reason, exc.detail) from exc
    except (OSError, ValueError, RuntimeError) as exc:
        LOG.info("Project package failed", exc_info=True)
        raise PackageFailed("package_io", type(exc).__name__) from exc


#: 这些类别里有用户的原始数据（计算图表来源的 SVG 带着数值本身）
_DATA_CATEGORIES = ("data_files", "captured_inputs", "chart_sources")
_LISTED = ("figures", "scripts", "data_files")


def _summary(job: _Job, target_dir: Path) -> dict:
    categories: dict[str, dict] = {}
    for category, member, size, _digest in job.entries:
        row = categories.setdefault(category, {"files": 0, "bytes": 0})
        row["files"] += 1
        row["bytes"] += size
        if category in _LISTED:
            names = row.setdefault("names", [])
            names.append(_relative_name(member))
    for row in categories.values():
        if "names" in row:
            row["names"] = sorted(row["names"])[:NAMES_MAX]
    # 指纹只认内容：清单（带打包时刻）不参与；归档目录里的成员只认名字（按内容寻址，记录里带写入时刻）
    from . import documentpackage

    stable = sorted(
        (category, member, None if category in ("snapshots",) else digest)
        for category, member, _size, digest in job.entries
        if member != documentpackage.MANIFEST_MEMBER or job.kind == "portable"
    )
    digest = hashlib.sha256(
        json.dumps(
            [job.kind, job.layout_revision, job.canvases, str(target_dir), stable, job.notes]
        ).encode("utf-8")
    ).hexdigest()
    return {
        "format": job.kind,
        "canvases": job.canvases,
        "directory": str(target_dir),
        "extension": brand.PACKAGE_EXT,
        "files": len(job.entries),
        "bytes": sum(size for _c, _m, size, _d in job.entries),
        "categories": categories,
        "includes_data": any(c in categories for c in _DATA_CATEGORIES),
        "missing": job.missing[:NAMES_MAX],
        "missing_total": len(job.missing),
        **job.notes,
        "digest": digest,
    }


def preview(project: str | Path, layout: str, *, canvas_ids: list | None, target_dir: Path) -> dict:
    """清点会装什么。项目与目标目录零改动。"""
    with _checked(Path(project), layout, canvas_ids) as job:
        return _summary(job, Path(target_dir))


def export(
    project: str | Path,
    layout: str,
    *,
    canvas_ids: list | None,
    target_dir: Path,
    expect_digest: str,
) -> dict:
    """内容与预览一致才写：`{written: True, path, ...}`；不一致回 `{written: False, preview}`，什么都没写。"""
    from . import chartpackage

    target = Path(target_dir)
    with _checked(Path(project), layout, canvas_ids) as job:
        summary = _summary(job, target)
        if summary["digest"] != expect_digest:
            return {"written": False, "preview": summary}
        out = target / package_filename(job.stem)
        try:
            projectroot.mkdirs(target)
            if os.path.lexists(out):
                raise PackageFailed("target_exists", "同名文件已存在")
            job.write(out)
        except chartpackage.PackageError as exc:
            raise PackageFailed(exc.reason, exc.detail) from exc
        except OSError as exc:
            raise PackageFailed("write_failed", type(exc).__name__) from exc
        return {
            "written": True,
            "path": str(out),
            "name": out.name,
            "size": out.stat().st_size,
            **{k: summary[k] for k in ("format", "files", "includes_data", "missing_total")},
        }
