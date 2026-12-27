"""导出产物检查的接线层（统一实施包 U08 第三切片，ADR 0068）——HTTP 与 MCP 两个入口共用的那一份。

`rendercore/inspector.py` 只认识文件与政策，不认识作业；`app.py` / `codex-plugin` 的 bridge 各有一条导出路，
「怎么把作业里的 `Produced` 变成 manifest、拒绝的换成 `artifact_rejected`」这段逻辑只有这里一份——两个入口各写一遍
就是「HTTP 导出核了、MCP 导出没核」那种形状（RC-086 / RC-087）。

纯粹的胶水：计划半张（生产者给了就用，旧后端只有请求级事实）、严格政策的规范解析（`profilestore.resolve_spec`
是唯一权威）、检查器异常的处置（全 unknown，不是通过）。Flask 父进程 import 链上（`rendercore.inspector` 的 pikepdf
只在函数里 import；没装时 PDF 走 `probe` 基本观测）。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable

from . import (
    databinding,
    exportjob,
    exportreq,
    figcapture,
    pool,
    profiles,
    profilestore,
    receipt,
    workdir,
)

LOG = logging.getLogger(__name__)


def normalize_worker_svg(path: Path, expected: dict | None = None) -> None:
    """Normalize only trusted worker output before its bytes are frozen or inspected.

    The parser itself always rejects DTDs. Only this producer boundary removes the
    exact inert Matplotlib declaration and renames ids outside the safe grammar
    (`svgcheck.repair_worker_ids`); custom DTDs and active content still fail.
    """
    from ..rendercore import svgcheck

    budget = svgcheck.SVGBudget()
    data = svgcheck.read_svg_bytes(path, budget)
    if expected is not None:
        import hashlib

        if expected.get("sha256") != hashlib.sha256(data).hexdigest() or expected.get(
            "size_bytes"
        ) != len(data):
            raise exportreq.ExportRequestError(
                "export_render_failed", "SVG companion changed", {"reason": "source_changed"}
            )
    normalized = svgcheck.strip_matplotlib_doctype(data)
    try:
        svgcheck.parse_svg(normalized, budget=budget)
    except svgcheck.SVGError:
        # 用户 `set_gid("面板 A")` 是合法的 matplotlib 输出，只是不在安全 id 语法里。闸按文档顺序报第一处
        # 问题：引用 / 样式表写在定义前面时先报的是 svg_external_resource / svg_unsafe_css，所以不按错误码
        # 分流——只在可信 worker 边界试一次改名（引用同步）；没东西可改就原样抛，改了就让结果重新过整道闸。
        # 任意导入文件不走这条（svgcheck.repair_worker_ids）
        repaired = svgcheck.repair_worker_ids(normalized, budget=budget)
        if repaired == normalized:
            raise
        svgcheck.parse_svg(repaired, budget=budget)
        normalized = repaired
    if normalized != data:
        Path(path).write_bytes(normalized)


_SVG_DATE = re.compile(rb"<dc:date>[^<]*</dc:date>")
#: matplotlib `_make_id`：类型前缀 + 10 位十六进制；没设 `svg.hashsalt` 时每写一次都换
_SVG_RANDOM_ID = re.compile(rb'(\bid="|url\(#|href="#)([^"()#\s]*?)([0-9a-f]{10})(?=["\)])')


def same_worker_svg(first: bytes, second: bytes) -> bool:
    """两份 matplotlib path 版 SVG 是不是同一幅画：除写出时间与随机编号外逐字节相同。

    编号按首次出现的次序对应，只认 `id` / `url(#…)` / `href="#…"` 三处，正文、坐标、颜色一概不动。
    宁可把同一幅画判成不同，也不把两幅不同的画判成相同。"""

    def canonical(data: bytes) -> bytes:
        seen: dict[bytes, bytes] = {}

        def rename(match):
            token = seen.setdefault(match[3], b"~%d" % len(seen))
            return match[1] + match[2] + token

        return _SVG_RANDOM_ID.sub(rename, _SVG_DATE.sub(b"<dc:date/>", data, count=1))

    return canonical(first) == canonical(second)


def normalize_worker_pdf(path: Path) -> int:
    """worker 刚写出的导出 PDF：把 matplotlib 塞进 TrueType 槽的 CFF 字体程序换成真 TrueType（摸底 T-003，
    `rendercore.pdfwriter.repair_cff_in_truetype_slots`）；回修了几个字体。与 `normalize_worker_svg` 同一条边界：
    只改可信 worker 的产物，在字节被冻结 / 检查之前；用户磁盘上的原件不经这里，由检查器如实报。
    调用点两处：导出（`app._serialize_figure_with_worker`）与写回的 staging（`app._write_source_files`，
    一次性 worker 现画、替换原件之前）——写回刻进原件的也是 worker 产物，同一道边界。"""
    from ..rendercore import pdfwriter

    return pdfwriter.repair_cff_in_truetype_slots(Path(path))


def svg_vector(path: Path) -> bool:
    """Classify generated SVG artwork without claiming that raster images are vectors.

    This is a producer fact, not an inspection verdict. Nonpainted definitions do
    not qualify; local use references are followed after bounded safe validation.
    """
    from ..rendercore import svgcheck

    budget = svgcheck.SVGBudget()
    root = svgcheck.parse_svg(
        svgcheck.read_svg_bytes(path, budget), budget=budget, unicode_ids=True
    )  # 我们自己写出的产物：id 可以是中文名（ADR 0208 §七之三）
    ids = {node.get("id"): node for node in root.iter() if node.get("id")}
    stack = [root]
    has_image = False
    vector_tags = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text"}
    while stack:
        node = stack.pop()
        tag = node.tag.removeprefix(f"{{{svgcheck.SVG_NS}}}")
        if tag in vector_tags:
            return True
        if tag == "image":
            has_image = True
        elif tag == "use":
            href = node.get("href") or node.get(f"{{{svgcheck.XLINK_NS}}}href")
            stack.append(ids[href[1:]])
        elif tag in ("svg", "g", "symbol"):
            stack.extend(node)
    return not has_image


def execution_provenance(
    job: exportjob.ExportJob,
    worker,
    *,
    script: str,
    source_id: str,
    patch_hash: str,
    tmp_path,
    kind: str,
) -> dict:
    """worker **直接序列化**那条导出路（MCP `tavotto_export`：matplotlib 自己写 PDF / PNG，没有 RenderPlan）
    的计划半张补丁（U09，ADR 0070）：回执从这条会话的账本装配（`receipt.from_worker`，与 HTTP 候选路同一份
    `grant` / `binding`），产出的文件本身就是 `origin=execution` 的源产物，`plan_identity` 经
    `exportreq.render_plan_ref()`（同一份身份算法：请求语义 + 源的语义坐标，字节 hash 不进），`render_identity`
    由 `rendercore.identity.render_identity`（backend=worker、backend_version=matplotlib 版本）。

    结果只含公开事实（`receipt.public_facts()` / 身份串），可以直接进 manifest。
    """
    from ..rendercore import identity as rc_identity

    spec = worker.spec
    binding = None
    try:
        binding = databinding.binding_for(
            Path(spec.project_root) / figcapture.normalize_relative_script(script),
            spec.project_root,
            spec.cwd_mode,
        )
    except (OSError, ValueError):
        binding = None
    rcpt = receipt.from_worker(
        worker,
        {
            "descriptors": list(getattr(worker, "last_build_descriptors", None) or []),
            "runtime": getattr(worker, "last_build_runtime", None),
        },
        control_plane=pool.control_plane_of(worker),
        grant=workdir.grant_for(spec.project_root),
        binding=binding,
    )
    sha, size = figcapture.hash_file(tmp_path)
    # 源是**这次执行的 Figure**（同一份热态图写成 PDF / PNG 是同一个语义），不是产出文件的扩展名——
    # `kind=figure` 让 semantic 身份对格式不变；产出文件的字节 hash 是 artifact 身份，不进 semantic
    art = figcapture.SourceArtifact(
        source_id=source_id,
        origin=figcapture.ORIGIN_EXECUTION,
        kind="figure",
        bytes_sha256=sha,
        size_bytes=size,
        receipt_id=rcpt.receipt_id,
        generation=rcpt.generation,
        patch_hash=patch_hash,
        receipt_identity=rcpt.public_identity(),
    )
    ref = exportreq.render_plan_ref(job.request, [art.to_payload()])
    facts = rcpt.public_facts()
    plan_identity = ref["plan_identity"]
    return {
        "plan_identity": plan_identity,
        "render_identity": rc_identity.render_identity(
            plan_identity,
            backend="worker",
            backend_version=str(facts.get("packages", {}).get("matplotlib") or ""),
            renderer="matplotlib",
            renderer_version=str(facts.get("packages", {}).get("matplotlib") or ""),
            ppi=float(job.request.ppi)
            if kind in exportreq.RASTER_FORMATS and job.request.ppi
            else None,
        ),
        "sources": [
            {
                "source_id": art.source_id,
                "origin": art.origin,
                "kind": art.kind,
                "bytes_sha256": art.bytes_sha256,
                "receipt_identity": art.receipt_identity,
                "patch_hash": art.patch_hash,
            }
        ],
        "execution_receipts": [art.receipt_identity],
        "receipts": [facts],
        "nodes": [
            {
                "id": source_id,
                "node": source_id,
                "instance": 1,
                "kind": "figure",
                "source_id": source_id,
                "origin": art.origin,
                "receipt_identity": art.receipt_identity,
                "internal": None,
            }
        ],
        "nodes_truncated": False,
    }


def plan_half(job: exportjob.ExportJob, p: exportjob.Produced, *, backend: str) -> dict:
    """计划半张：生产者给了（候选路 `rendercore.job.produce` 的 `manifest["plan"]`）就用它；否则只有请求级的事实
    （页面 mm → pt、报出来的像素 / ppi、`vector`），期望文字行 / 对象框 / 回执它给不出——那几维就是 unknown。
    生产者只给了来源补丁（`manifest["provenance"]`，worker 直出那条路的 `execution_provenance()`）时，请求级事实
    + 补丁。"""
    req = job.request
    given = (p.manifest or {}).get("plan") if isinstance(p.manifest, dict) else None
    if given:
        return dict(given)
    plan: dict = {"backend": backend, "plan_identity": None, "vector": bool(p.vector)}
    patch = (p.manifest or {}).get("provenance") if isinstance(p.manifest, dict) else None
    if isinstance(patch, dict):
        plan.update(patch)
    if p.width_mm and p.height_mm:
        plan["page_pt"] = [p.width_mm * 72.0 / 25.4, p.height_mm * 72.0 / 25.4]
    if p.width_px and p.height_px:
        plan["px"] = [int(p.width_px), int(p.height_px)]
    if p.format in exportreq.RASTER_FORMATS:
        if p.source_dpi is not None:
            plan["ppi"], plan["ppi_y"] = p.source_dpi
        elif p.background != exportjob.BG_AS_SOURCE:
            plan["ppi"] = float(req.ppi) if req.ppi else None
    return plan


def inspection_profile(policy: exportreq.InspectionPolicy) -> dict | None:
    """严格政策的阈值只从出版规范来（`profilestore.resolve_spec` 是唯一权威，RC-071）。standard 不需要。
    回的就是整份规范：`min_raster_dpi` 与成品字号的下限 `min_effective_font_size_pt`（ADR 0203）都从这里取。
    规范 id 不认识 → `bad_inspection`（不退默认）。"""
    if policy.mode != exportreq.INSPECTION_STRICT:
        return None
    try:
        spec = profilestore.resolve_spec(policy.profile_id)
    except profilestore.ProfileStoreError as exc:
        raise exportreq.ExportRequestError(
            "bad_inspection",
            f"严格检查指向的出版规范不可用：{exc}",
            {"value": str(policy.profile_id or "")},
        ) from exc
    return {"profile_id": spec.get("profile_id") or policy.profile_id, **spec}


def inspect_produced(
    job: exportjob.ExportJob,
    produced: list[exportjob.Produced],
    *,
    backend: str,
    probe: Callable | None,
) -> list[exportjob.Produced]:
    """`exportjob.run` 的 `inspect` 钩子本体：每个封口的临时文件重新打开检查，拒绝的换成 `artifact_rejected`
    （带 manifest 投影），合格的附上 manifest。检查器自己炸了 = 那一项全 unknown 而不是通过（standard 如实记录并
    交付，strict 按「必需 unknown」阻断）。"""
    from ..rendercore import inspector

    policy = job.request.inspection
    profile = inspection_profile(policy)

    def inspect_file(p: exportjob.Produced) -> tuple[dict, list[str] | None]:
        """一个封口文件的完整检查：回 (manifest, 拦住它的检查码；通过则 None)。"""
        plan = plan_half(job, p, backend=backend)
        try:
            manifest = inspector.inspect(
                p.tmp_path,
                p.format,
                plan=plan,
                policy=policy.mode,
                profile=profile,
                probe=probe,
                run_id=job.id,
                # 成品字号（ADR 0203）：下限是 `profile` 里规范自己的 `min_effective_font_size_pt`，容差与预检
                # 的字号判据同一个数（`profiles.FONT_FLOOR_TOL_PT`）；standard 没有规范 → 这一项 unknown
                text_size_tol_pt=profiles.FONT_FLOOR_TOL_PT,
            )
        except Exception as exc:  # noqa: BLE001 —— 检查器炸了 = 没检查，不是通过
            LOG.warning("产物检查器异常（%s）：%s", p.format, exc, exc_info=True)
            manifest = inspector.uninspected(
                p.tmp_path,
                p.format,
                plan=plan,
                policy=policy.mode,
                reason=str(exc)[:200],
                run_id=job.id,
            )
        if manifest["policy"]["verdict"] != inspector.REJECTED:
            return manifest, None
        # 拦住这一项的是哪些检查：失败的；严格政策下必需 unknown 也算（D08）
        blocked = list(manifest["policy"]["failed"])
        if manifest["policy"]["mode"] == inspector.POLICY_STRICT or p.format == "svg":
            blocked += manifest["policy"]["unknown"]
        return manifest, blocked

    out: list[exportjob.Produced] = []
    for p in produced:
        if p.error_code is not None or p.tmp_path is None or p.format == exportjob.SCRIPT_KEY:
            # 脚本不是图：它的「对不对」已经由重放验证量过（ADR 0171）
            out.append(p)
            continue
        # 多页 PDF（#1370）：检查器只读首页，所以**每一页**各自带着自己的单页文件走同一套检查，
        # 任何一页不过整份不发布（码前加页号）；合并后的文件再整份检查一次（完整性 + 首页）
        blocked: list[str] | None = None
        checked: dict[str, list[str] | None] = {}
        for n, part in enumerate(p.parts or [], start=1):
            key = str(part.tmp_path)
            if key not in checked:
                checked[key] = inspect_file(part)[1]
            if checked[key] and blocked is None:
                blocked = [f"page {n}: {c}" for c in checked[key]]
        manifest = None
        if blocked is None:
            manifest, blocked = inspect_file(p)
        if blocked is not None:
            out.append(
                exportjob.Produced(
                    format=p.format,
                    error_code="artifact_rejected",
                    error_params={
                        "failed": ", ".join(blocked),
                        "policy": policy.mode,
                    },
                    manifest=inspector.summary(manifest) if manifest else None,
                )
            )
            continue
        p.manifest = inspector.summary(manifest)
        out.append(p)
    return out


__all__ = [
    "execution_provenance",
    "inspect_produced",
    "inspection_profile",
    "normalize_worker_pdf",
    "normalize_worker_svg",
    "plan_half",
    "svg_vector",
]


#: `original_font_facts` 的记忆：(真实路径, 字节数, mtime_ns) → 结果。文件一变键就变，旧项留着也不会被读到；
#: 上限只防一个长会话里换过很多版的大项目把它撑大。
_FONT_FACTS: dict[tuple[str, int, int], dict] = {}
_FONT_FACTS_MAX = 512
#: 读不出时的回答：哪一项都不说「有问题」
_NO_FONT_FACTS = {
    "readable": False,
    "type3": False,
    "missing_glyphs": False,
    "not_embedded": False,
}


def original_font_facts(path: Path) -> dict:
    """磁盘上的 PDF 原件（脚本自己存的那份）有没有「投稿会被挑」的字体问题（ADR 0139 修订 2026-11-24 补充）。

    * `type3`：首页真正用到 Type 3 字体（matplotlib 默认 `pdf.fonttype=3`；不少期刊与 PDF eXpress 拒收）；
    * `missing_glyphs`：首页真正用到的字里有缺字方块——退到 LastResort（matplotlib ≥ 3.11），或画成 `.notdef`
      （检查器认得出时）；
    * `not_embedded`：首页真正落了笔的字体没有（正确）嵌进文件。脚本开着 `pdf.use14corefonts` 就是这样：只写
      Helvetica 的名字，α 与负号存盘时已经变成「?」，照原件导出就与画布不是同一张图。只认 matplotlib 自己存的
      PDF：R 的 `pdf()` 默认也不嵌入，而旁边同名的 Python 脚本画的未必是同一张图，不能拿它顶替原件。

    只读文件、不执行脚本（ADR 0013 §6：这是画布选中一张图时的事实，不是打开项目时的工作）。读不出 / 不是 PDF：
    各项都 False、`readable` False——不凭空给出「有问题」的结论。按文件身份记住，同一份文件只走一遍内容流。
    """
    from ..rendercore import inspector

    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return dict(_NO_FONT_FACTS)
    key = (str(p.resolve()), st.st_size, st.st_mtime_ns)
    hit = _FONT_FACTS.get(key)
    if hit is not None:
        return dict(hit)
    try:
        observed = inspector.observe_pdf(p)
    except Exception:  # noqa: BLE001 — 检查器自己出错：当作读不出，不当作有问题
        LOG.warning("原件字体普查失败: %s", p.name, exc_info=True)
        observed = {}
    used = observed.get("fonts_used") if observed.get("integrity") == inspector.VERIFIED else None
    if used is None:
        facts = dict(_NO_FONT_FACTS)
    else:
        facts = {
            "readable": True,
            "type3": any(f.get("type3") for f in used),
            # LastResort 只在真落了笔时才算缺字（检查器给 `painted` 时；选了没画、或只用在不可见的文本层里不算）
            "missing_glyphs": any(
                f.get("notdef")
                or (
                    (f.get("last_resort") or "LastResort" in (f.get("name") or ""))
                    and f.get("painted", True)
                )
                for f in used
            ),
            "not_embedded": any(
                f.get("embedded") == inspector.FAILED and f.get("painted", True) for f in used
            )
            and str(observed.get("producer") or "").startswith("Matplotlib"),
        }
    if len(_FONT_FACTS) >= _FONT_FACTS_MAX:
        _FONT_FACTS.clear()
    _FONT_FACTS[key] = facts
    return dict(facts)
