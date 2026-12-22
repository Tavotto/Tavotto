"""内置 Agent 按需取的排版组（ADR 0248 §三 / §四，第 13 期）：读排版、出方案 → 写入 → 撤销、看图、整页预检。

与宿主同名工具走**同一批引擎服务**（`layoutannotate` / `vectoredit` / `layoutarrangeapply` / `layoutexport` / `drawingsession`），
这里只把它们接起来。与宿主不同的只有三处：项目由会话决定（没有 `project_path`），量子图由应用注入的 `layout host` 做
（不开 MCP 会话），`layout` 在项目里只有一份排版时可以省略。

**写入**只落项目里的排版文件，且都要 `base_revision` + `echo_digest`：与磁盘对不上就拒绝，从不碰桌面的自动保存槽位与内存里的
未保存修改（桌面发现文件变了走它自己的「别处有改动 / 并进 Agent 的改动」）。引擎模块一律用到时才 import（见 `journaltools`）。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from . import catalog as C, ondemand as od

#: 两类方案各自的输入字段名
_FIELD = {"annotate": "items", "edit": "ops"}


class _Fail(Exception):
    def __init__(self, code: str, message: str = "", **detail):
        super().__init__(code)
        self.code, self.message, self.detail = code, message or code, detail


def _dumps(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _image(png: bytes | None, label: str) -> list[dict]:
    from ..agent_runner import media

    img = media.from_bytes(png, label) if png else None
    return [img.as_dict()] if img is not None else []


def _wrap(fn):
    """引擎的各类拒绝 → `(False, JSON{code, …}, code)`；其余异常交给 `ondemand.handle`（`tool_crashed`）。"""

    def run(args: dict, ctx: od.Context):
        from .. import drawingsession as ds, layoutannotate as la, layoutarrange, layoutarrangeapply

        try:
            result, images = fn(args, ctx)
            return True, _fit(result), "", images
        except _Fail as exc:
            return False, _dumps({"code": exc.code, "error": exc.message, **exc.detail}), exc.code
        except la.LayoutError as exc:
            return False, _dumps({"code": exc.code, **exc.detail}), exc.code
        except ds.BudgetExhausted as exc:
            payload = _exhausted(exc)
            return False, _dumps(payload), payload["code"]
        except layoutarrange.ArrangeInputError as exc:
            return False, str(exc), "bad_arguments"
        except layoutarrangeapply.ArrangeApplyError as exc:
            if exc.code == "not_licensed":
                return True, _dumps(layoutarrangeapply.pro_required_result()), ""
            code = f"arrange_{exc.code}"
            return False, layoutarrangeapply.failure_text(exc.code, getattr(exc, "why", "")), code

    return run


def _budget(status: dict) -> dict:
    """账本状态里去掉「退路方案」那一项：内置不给退路。"""
    return {k: v for k, v in status.items() if k != "fallback_left"}


def _exhausted(exc) -> dict:
    """次数用完时回给模型的话。账本与数值同宿主；宿主的退路方案 / 最佳一版内置不做，所以下一步自己写。"""
    if exc.kind == "renders":
        next_step = "No more screenshots for this page. Go on with the facts you have."
    elif exc.status["written"]:
        next_step = (
            "Stop planning and writing. What was written stays (layout_annotate_undo can undo it); "
            "tell the user what is done and what is not."
        )
    else:
        next_step = "Stop planning. Nothing was written; tell the user the attempts are used up."
    return {
        "code": exc.payload["code"],
        "kind": exc.kind,
        "next_step": next_step,
        "drawing": _budget(exc.status),
    }


def _fit(out: dict) -> str:
    """装不下一次回复时丢掉最大的那一类（元素清单），而不是把 JSON 拦腰截断。"""
    text = _dumps(out)
    if len(text) <= od.MAX_CONTENT_CHARS:
        return text
    scene = out.get("scene", out)
    for panel in scene.get("panels") or []:
        if panel.pop("elements", None) is not None:
            panel["elements_omitted"] = True
    out["note"] = "Too large: per-panel element lists were left out."
    return _dumps(out)


def _name(args: dict, ctx: od.Context) -> str:
    from .. import layoutannotate as la

    if args.get("layout"):
        return args["layout"]
    names = la.list_layouts(ctx.project)
    if len(names) == 1:
        return names[0]
    raise _Fail(
        "layout_required" if names else "layout_not_found",
        "Say which layout." if names else "This project has no saved layout.",
        layouts=names,
    )


def _ledger(ctx: od.Context, name: str, args: dict):
    from .. import drawingsession as ds, layoutannotate as la

    canvas_id = la.effective_canvas_id(ctx.project, name, args.get("canvas_id"))
    return ds, ds.key_of(ctx.project, name, canvas_id)


def _with_reference(out: dict, ds, key) -> None:
    """挂着参考图时把摘要（含结构清单）放进回包，作为后续每轮的对照基准（同宿主）。"""
    view = ds.reference_view(key)
    if view is not None:
        out["reference"] = view


def _uses_paid(payload: object) -> bool:
    """这份标注 `items` / 编辑 `ops` 里有没有高级版条目（与引擎权益判定同一份常量）。"""
    from .. import mechanism

    if isinstance(payload, list):
        return any(_uses_paid(x) for x in payload)
    if isinstance(payload, dict):
        return payload.get("kind") in mechanism.PAID_KINDS or _uses_paid(payload.get("items"))
    return False


def _writable(ctx: od.Context) -> None:
    if not ctx.writable:
        raise _Fail("read_only_task", "This task may only read the layout.")
    if ctx.cancelled():
        raise _Fail("cancelled", "The task was cancelled; nothing was written.")


def _scene(args: dict, ctx: od.Context):
    from .. import vectoredit as ve

    select = {"select": args["select"]} if args.get("select") is not None else {}
    out = ve.read_scene(
        ctx.project,
        _name(args, ctx),
        ctx.host().measure,
        canvas_id=args.get("canvas_id"),
        **select,
    )
    return out, []


def _story(args: dict, ctx: od.Context):
    from .. import layoutannotate as la, layoutarrange as lr, layoutdigest as ld

    name = _name(args, ctx)
    lay = la.open_layout(ctx.project, name)
    raw = la._canvas(lay.doc, args.get("canvas_id"))  # noqa: SLF001 —— 与 layout_scene 同一份「当前画布」
    canvas = lr.check_canvas(raw)
    panels, refs, unmeasured = la.measure_panels(raw, None, ctx.host().measure)
    digest = ld.with_measured(
        ld.build(canvas, scope=[o["id"] for o in canvas["objects"]]), panels, unmeasured
    )
    return {
        "layout": name,
        "canvas_id": raw.get("id"),
        "base_revision": lay.revision,
        "digest": digest,
        "panels_by_ref": refs,
        "unmeasured": unmeasured,
    }, []


def _plan(tool: str, args: dict, ctx: od.Context):
    """标注（`annotate`）与改已有对象（`edit`）的方案：查额度 → 记一轮 → 只算不写。"""
    from .. import layoutannotate as la, vectoredit as ve

    name = _name(args, ctx)
    payload = args[_FIELD[tool]]
    base, canvas_id = args["base_revision"], args.get("canvas_id")
    measure = ctx.host().measure
    ds, key = _ledger(ctx, name, args)

    ds.refuse(key, "rounds")
    ds.charge(key, "rounds")  # 方案每出一次算一轮，含失败的
    lay = la.open_layout(ctx.project, name)
    canvas = la._canvas(lay.doc, canvas_id)  # noqa: SLF001
    if tool == "annotate":
        plan = la.propose(
            ctx.project,
            name,
            payload,
            measure,
            base_revision=base,
            canvas_id=canvas_id,
            fingerprint=args.get("fingerprint"),
        )
    else:
        plan = ve.propose(
            ctx.project, name, payload, measure, base_revision=base, canvas_id=canvas_id
        )
    images: list[dict] = []
    objects = plan.pop("objects", None)
    if ctx.vision and objects is not None and plan.get("base_revision") == lay.revision:
        pdfs = ctx.host().pdfs
        if tool == "annotate":
            view = la.preview(canvas, objects, pdfs) if objects else None
        else:
            view = ve.preview_edit(canvas, {**plan, "objects": objects}, pdfs)
        if view is not None:
            images = _image(view["png"], "preview of the plan")
    plan["drawing"] = _budget(ds.status(key))
    _with_reference(plan, ds, key)
    return plan, images


def _apply(tool: str, args: dict, ctx: od.Context):
    from .. import layoutannotate as la, vectoredit as ve

    _writable(ctx)
    name = _name(args, ctx)
    payload = args[_FIELD[tool]]
    ds, key = _ledger(ctx, name, args)
    ds.refuse(key, "writes")
    extra = {"fingerprint": args.get("fingerprint")} if tool == "annotate" else {}
    commit = la.commit if tool == "annotate" else ve.commit
    out = commit(
        ctx.project,
        name,
        payload,
        ctx.host().measure,
        base_revision=args["base_revision"],
        echo_digest_seen=args["echo_digest"],
        canvas_id=args.get("canvas_id"),
        before_write=lambda: _writable(ctx),
        **extra,
    )
    if out.get("undo_token"):
        ds.charge(key, "writes")  # 真写进去才算一次写入
        ds.record_write(
            key,
            out["undo_token"],
            out.get("revision"),
            args["base_revision"],
            used_pro=_uses_paid(payload),
        )
        ds.note_touched(
            key,
            [
                x.get("id") if isinstance(x, dict) else x
                for field in ("added", "changed")
                for x in out.get(field) or []
            ],
        )
        ctx.layout_writes += 1
    out.get("plan", {}).pop("objects", None)
    out["drawing"] = _budget(ds.status(key))
    _with_reference(out, ds, key)
    return out, []


def _undo(args: dict, ctx: od.Context):
    from .. import layoutannotate as la

    _writable(ctx)
    out = la.undo(ctx.project, _name(args, ctx), args["undo_token"])
    ctx.layout_writes = max(0, ctx.layout_writes - 1)
    return out, []


def _arrange(commit: bool, args: dict, ctx: od.Context):
    from .. import layoutannotate as la, layoutarrangeapply as aa, layoutdigest as ld

    if commit:
        _writable(ctx)
    name = _name(args, ctx)
    lay = la.open_layout(ctx.project, name)
    refs = ld.refs_of(la._canvas(lay.doc, args.get("canvas_id")))  # noqa: SLF001
    scope = args.get("scope") or []
    if any(r not in refs for r in scope):
        raise _Fail(
            "bad_arguments", "scope names a panel that is not on the canvas (layout_story)."
        )
    intent = aa.intent_by_id(args["intent"], refs) if args.get("intent") else None
    extra = (
        {"echo_digest_seen": args["echo_digest"], "before_write": lambda: _writable(ctx)}
        if commit
        else {}
    )
    out = (aa.commit if commit else aa.propose)(
        ctx.project,
        name,
        intent,
        render_for=ctx.host().render_for,
        base_revision=args["base_revision"],
        canvas_id=args.get("canvas_id"),
        scope=[refs[r] for r in scope] or None,
        **extra,
    )
    if commit and out.get("written"):
        ctx.layout_writes += 1
    out.pop("canvas", None)
    out.pop("res", None)
    out["panels_by_ref"] = refs
    return out, []


def _render(args: dict, ctx: od.Context):
    from .. import layoutannotate as la

    name = _name(args, ctx)
    host = ctx.host()
    ds, key = _ledger(ctx, name, args)
    ds.refuse(key, "renders")
    out = la.render(
        ctx.project,
        name,
        host.measure,
        host.pdfs,
        canvas_id=args.get("canvas_id"),
        region=args.get("region", "frame"),
        frame=args.get("frame"),
        region_mm=args.get("region_mm"),
        max_px=args.get("max_px"),
    )
    png = out.pop("png", None)
    reference = ds.get_reference(key)
    if png is not None and reference is not None and ctx.vision:
        from .. import referenceimage as ri

        try:
            sheet = ri.compose_sheet(reference["png"], png)  # 左参考右渲染
            png = sheet.pop("png")
            out["reference_sheet"] = sheet
        except Exception:  # noqa: BLE001 —— 对照图是辅助：拼不出来就只给截图
            pass
    _with_reference(out, ds, key)
    images = _image(png, "layout screenshot") if ctx.vision else []
    if images:
        ds.charge(key, "renders")  # 只有真发给模型的截图才扣
    elif png is not None:
        out["note"] = "The screenshot is not sent to this model; use the facts."
    out["drawing"] = _budget(ds.status(key))
    return out, images


def _page(args: dict, ctx: od.Context):
    """整页预检与导出共用的一次读取：排版当前这页 + 每张子图这次怎么来 + 量到的 manifest。"""
    from .. import layoutannotate as la, layoutexport as lx

    name = _name(args, ctx)
    host = ctx.host()
    lay = la.open_layout(ctx.project, name)
    canvas = la._canvas(lay.doc, args.get("canvas_id"))  # noqa: SLF001
    panels, refs, unmeasured = la.measure_panels(canvas, None, host.measure)
    return SimpleNamespace(
        layout=name,
        canvas=canvas,
        revision=lay.revision,
        plans=lx.classify_panels(
            canvas, ctx.project, host.pdfs, {refs[k]: v for k, v in unmeasured.items()}
        ),
        manifests={refs[k]: e.get("draw_manifest") for k, e in panels.items()},
        opened=[],
    )


def _checks(state, amend=lambda _issues: None) -> tuple[dict, dict]:
    """→ `(检查依据, 整页预检回包)`。依据同桌面问题面板：这张画布绑定的期刊 / 规范，没绑才是通用可读性。"""
    from .. import layoutarrangeapply, layoutexport as lx, profiles

    binding = state.canvas.get("profile")
    profile = layoutarrangeapply.check_spec_of_binding(binding)
    journal = binding.get("journalRef") if isinstance(binding, dict) else None
    if isinstance(journal, dict) and journal.get("label"):
        profile = {**profile, "journal_ref": {k: journal.get(k) for k in ("id", "label")}}
    out = lx.preflight_report(
        state,
        profile,
        stamp=dict(profiles.stamp(profile)),
        amend=amend,
        object_label=lambda u: f"{u['type']} {u['object']}",
        blocking_note="有阻断项：如实告诉用户哪里不合要求。",
    )
    out.pop("opened_sessions", None)
    return profile, out


def _preflight(args: dict, ctx: od.Context):
    return _checks(_page(args, ctx))[1], []


def _export(args: dict, ctx: od.Context):
    """把磁盘上已保存的这页排版导出到项目导出目录。检查结果照实带回、不拦；画不出来的内容整页拒绝（同宿主）；不覆盖已有文件。"""
    from .. import artifactinspect, config, exportjob, exportreq, layoutexport as lx

    _writable(ctx)
    state = _page(args, ctx)
    profile, _ = _checks(state)
    formats = [f.lower() for f in args.get("formats") or [] if isinstance(f, str)]
    if not formats:
        preferred = (profile.get("preferred_formats") or {}).get("export_default") or []
        formats = [f for f in preferred if f in lx.FORMATS] or ["pdf"]
    if any(f not in lx.FORMATS for f in formats):
        raise _Fail("bad_format", f"Supported formats: {', '.join(lx.FORMATS)}.")
    dpi = args.get("dpi", 600)
    if dpi <= 0:
        raise _Fail("bad_dpi", "dpi must be positive.")
    pdf_options = args.get("pdf_options") or {}
    if any(k not in lx.PDF_OPTIONS or not isinstance(v, bool) for k, v in pdf_options.items()):
        raise _Fail("bad_arguments", f"pdf_options takes booleans: {', '.join(lx.PDF_OPTIONS)}.")
    _, checks = _checks(
        state, lambda issues: issues.extend(lx.raster_export_issues(profile, formats, dpi))
    )
    refused = lx.refusals(state.canvas, state.plans)
    if refused:
        raise _Fail(
            "layout_export_unfaithful",
            "Nothing was exported: the page has content only the app's own export can draw.",
            refusals=refused,
        )
    opts = {k: True for k in lx.PDF_OPTIONS} | pdf_options
    try:
        objects = lx.export_objects(
            state.canvas,
            bookmarks=bool(opts["pdf_panel_bookmarks"] or opts["pdf_panel_layers"]),
        )
        spec = lx.export_spec(
            state.canvas,
            objects,
            formats=formats,
            dpi=dpi,
            stem=state.layout,
            pdf_options=opts,
            proof=False,
        )
        # 新命名契约 + rename：撞名自动加序号，从不覆盖已有文件
        spec["filename"] = str(args.get("stem") or spec.pop("stem"))
        spec.pop("stem", None)
        spec["overwrite"] = exportreq.OVERWRITE_RENAME
        target = config.project_export_dir(ctx.project)
        target.mkdir(parents=True, exist_ok=True)
        job = exportjob.prepare(spec, target, allowed_formats=exportreq.FORMATS)
    except lx.LayoutExportError as exc:
        raise _Fail(exc.code, "Nothing was exported.", **exc.detail) from exc
    except exportreq.ExportRequestError as exc:
        raise _Fail(exc.code, exc.message) from exc
    if ctx.cancelled():
        raise _Fail("cancelled", "The task was cancelled; nothing was written.")
    exportjob.sweep_stale_tmp_dirs(target)

    def produce(job, tmp_dir):
        from ... import pdfbackend
        from ...rendercore import facade, job as rc_job

        pdfbackend.selected()
        try:
            return rc_job.produce(
                job,
                tmp_dir,
                sources=lx.resolver(ctx.project, state.plans),
                provider=facade.provider(),
                host=facade.host(),
                math=lx.math_layouts(objects, ctx.project),
            )
        except exportreq.ExportRequestError as exc:
            return [
                exportjob.Produced(
                    format=f, error_code=exc.code, error_params={**exc.params, "error": exc.message}
                )
                for f in job.request.formats
            ]

    def inspect(job, produced):
        from ... import pdfbackend

        return artifactinspect.inspect_produced(
            job, produced, backend=pdfbackend.selected(), probe=pdfbackend.probe_asset
        )

    exportjob.run(job, produce, inspect=inspect)
    if job.status == exportjob.STATUS_FAILED:
        raise _Fail(job.error_code or "export_failed", "The export failed; nothing was written.")
    files = [
        {
            "format": o.format,
            "name": o.name,
            "status": o.status,
            **({"error": o.error_code} if o.error_code else {}),
        }
        for o in job.outputs
    ]
    done = [o.name for o in job.outputs if o.status == exportjob.STATUS_DONE and o.name]
    if done:
        ctx.exports.append(
            {
                "dir": str(target),
                "files": done,
                "failed": [f["format"] for f in files if f["status"] != exportjob.STATUS_DONE],
                "errors": len(checks["errors"]),
                "warnings": len(checks["warnings"]),
                "not_verifiable": len(checks["not_verifiable"]),
            }
        )
    return {
        "ok": job.status == exportjob.STATUS_DONE,
        "status": job.status,
        "layout": state.layout,
        "revision": state.revision,
        "export_dir": str(target),
        "files": files,
        "profile": checks["profile"],
        "preflight": {
            k: checks[k]
            for k in ("counts", "errors", "warnings", "not_verifiable", "skipped_checks")
        },
        "note": "This is the version saved on disk; changes the user has not saved in the app are not in it. "
        "Tell the user that, the file names and folder, and every problem found.",
    }, []


def _mechanism(args: dict, ctx: od.Context):
    from .. import mechanism

    return mechanism.catalog_view(args.get("family"), search=args.get("search")), []


# --------------------------------------------------------------------------- 登记
_S = {"type": "string"}
_TARGET = {
    "layout": {"type": "string", "description": "Layout name; optional if the project has one."},
    "canvas_id": {"type": "string", "description": "Page of a multi-page layout."},
}
_REV = {"type": "string", "description": "From layout_scene / layout_story."}
_DIGEST = {"type": "string", "description": "echo_digest of the plan you are applying."}
_SELECT = {
    "type": "object",
    "description": "Filter vector_objects (AND): ids, types (text/arrow/shape/path), name, text, by_agent, "
    "within [x,y,w,h] mm, anchored_to (panel ref P1).",
}
_INTENT = {
    "type": "object",
    "description": "Panel refs P1… from layout_story: order (each panel once), compare (groups), emphasis (main panel), "
    "span [rows, cols] and placement (left/top/right/bottom) only if the user said so, rationale (required).",
}
_SCOPE = {"type": "array", "items": _S, "description": "Only these panel refs; default all."}


#: 默认给模型的补丁说明：只列常用操作。完整词汇（分组、路径、样式变量、机理图条目…）每轮带着约 5 千字，
#: 改由 `layout_edit_reference` 用到时取回一次。
_OPS_SHORT = (
    "Operations, applied in order; the server recomputes geometry. Each is {op, ...}: "
    "set {id, set: {field: value}} (camelCase fields as in the scene style: color, fill, strokePt, sizePt, bold, text, "
    "dash solid|dashed|dotted, x, y, w, h, rotationDeg, name, locked, hidden); "
    "move {id, by_mm: [dx, dy]} or {id, to: position, attach?}; delete {id}; "
    'align {ids, mode: left|hcenter|right|top|vcenter|bottom, to?: "selection"|"page"|{key: id}|{panel: "P1"}}; '
    "distribute {ids, axis: h|v, gap_mm?}; order {id, to: front|back|forward|backward}; "
    "add {items: [...]} (items as in layout_annotate_plan). ids come from layout_scene vector_objects. "
    "For anything else (grouping, rotate, boolean or path-anchor ops, style tokens, mechanism frames and glyphs), "
    "or if an op is refused, call layout_edit_reference first."
)


def _reference(args: dict, ctx: od.Context):
    from .. import vectoredit as ve

    full = ve.OPS_DOC + ve.OPS_DOC_TOKENS + "id 取 layout_scene 的 vector_objects。"
    # 引擎里的说明按宿主工具名写清单入口；内置这条路线上叫 mechanism_catalog
    return {"reference": full.replace("tavotto_mechanism_catalog", "mechanism_catalog")}, []


def _formats() -> tuple:
    from .. import layoutexport

    return layoutexport.FORMATS


def _items() -> dict:
    from .. import layoutannotate as la

    return {"type": "array", "items": {"type": "object"}, "description": la.ITEMS_DOC}


def _ops() -> dict:
    return {"type": "array", "items": {"type": "object"}, "description": _OPS_SHORT}


def _schema(required: list[str], **props) -> dict:
    return {"type": "object", "properties": {**_TARGET, **props}, "required": required}


def _has_host(ctx: object) -> bool:
    return isinstance(ctx, od.Context) and ctx.open_layout_host is not None


def _can_write(ctx: object) -> bool:
    return _has_host(ctx) and ctx.writable  # type: ignore[union-attr]


def _register(name: str, description: str, schema, fn, available=_has_host) -> None:
    # `schema` 可以是无参函数：长说明在引擎模块里，读到时才 import
    od.register(
        od.OnDemandTool(
            f"{C.BUILTIN}:figure_edit:{name}",
            description,
            schema,
            _wrap(fn),
            available,
            needs_context=True,
        )
    )


def register_all() -> None:
    _register(
        "layout_scene",
        "Read-only: panels, axes, named elements, free space and editable vector objects in canvas mm, with "
        "base_revision. Reflects the saved project, not unsaved edits or script changes. If the user's words match "
        "several objects, ask which.",
        lambda: _schema([], select=_SELECT),
        _scene,
    )
    _register(
        "layout_story",
        "Read-only: a short digest of the multi-panel page (refs P1…, sizes, plot kinds) and base_revision.",
        lambda: _schema([]),
        _story,
    )
    _register(
        "layout_annotate_plan",
        "Writes nothing: solve new annotations (arrows, text, brackets) and report where each anchor landed. "
        "Compare that echo with the user's words before applying. Whole diagrams go through layout_edit_plan add.",
        lambda: _schema(
            ["items", "base_revision"], items=_items(), base_revision=_REV, fingerprint=_S
        ),
        lambda a, c: _plan("annotate", a, c),
    )
    _register(
        "layout_annotate_apply",
        "Write the planned annotations to the layout file (append only). Same items, base_revision and echo_digest; "
        "refused if the layout changed. Then tell the user what was added; undo_token undoes it.",
        lambda: _schema(
            ["items", "base_revision", "echo_digest"],
            items={
                "type": "array",
                "items": {"type": "object"},
                "description": "As in layout_annotate_plan.",
            },
            base_revision=_REV,
            fingerprint=_S,
            echo_digest=_DIGEST,
        ),
        lambda a, c: _apply("annotate", a, c),
        _can_write,
    )
    _register(
        "layout_annotate_undo",
        "Restore the layout from before one of your writes (annotate, edit or arrange). Refused if it changed since.",
        lambda: _schema(["undo_token"], undo_token=_S),
        _undo,
        _can_write,
    )
    _register(
        "layout_arrange_plan",
        "Premium. Writes nothing: rearrange the panels on the current page from an intent; get base_revision from layout_story.",
        lambda: _schema(
            ["intent", "base_revision"], intent=_INTENT, scope=_SCOPE, base_revision=_REV
        ),
        lambda a, c: _arrange(False, a, c),
    )
    _register(
        "layout_arrange_apply",
        "Premium. Write a checked arrangement (same intent, scope, base_revision, echo_digest).",
        lambda: _schema(
            ["intent", "base_revision", "echo_digest"],
            intent=_INTENT,
            scope=_SCOPE,
            base_revision=_REV,
            echo_digest=_DIGEST,
        ),
        lambda a, c: _arrange(True, a, c),
        _can_write,
    )
    _register(
        "layout_edit_plan",
        "Writes nothing: change or add vector objects already on the canvas; returns the echo and a preview.",
        lambda: _schema(["ops", "base_revision"], ops=_ops(), base_revision=_REV),
        lambda a, c: _plan("edit", a, c),
    )
    _register(
        "layout_edit_reference",
        "Read-only: the full vocabulary of layout_edit_plan ops and add items. Fetch once, only when needed.",
        lambda: {"type": "object", "properties": {}, "required": []},
        _reference,
    )
    _register(
        "layout_edit_apply",
        "Write a checked edit plan (same ops, base_revision, echo_digest); refused if the layout changed.",
        lambda: _schema(
            ["ops", "base_revision", "echo_digest"],
            ops={
                "type": "array",
                "items": {"type": "object"},
                "description": "As in layout_edit_plan.",
            },
            base_revision=_REV,
            echo_digest=_DIGEST,
        ),
        lambda a, c: _apply("edit", a, c),
        _can_write,
    )
    _register(
        "layout_render",
        "Read-only screenshot of part of the layout plus facts about the objects in it. Limited per figure; "
        "look again only after a change.",
        lambda: _schema(
            [],
            region={"type": "string", "enum": ["frame", "page"]},
            frame=_S,
            region_mm={
                "type": "array",
                "items": {"type": "number"},
                "description": "[x,y,w,h] mm.",
            },
            max_px={"type": "integer", "description": "Long edge, 200-1600."},
        ),
        _render,
    )
    _register(
        "layout_preflight",
        "Read-only whole-page check (each panel plus canvas-level rules) against this canvas's target journal "
        "or specification, as the app's problem list does.",
        lambda: _schema([]),
        _preflight,
    )
    _register(
        "layout_export",
        "Export the saved layout page as files into the project's export folder (never overwrites). Checks it "
        "against this canvas's journal first; problems are reported, not blocking. EPS has no whole-page export.",
        lambda: _schema(
            [],
            formats={"type": "array", "items": {"type": "string", "enum": list(_formats())}},
            dpi={"type": "integer", "description": "PNG / TIFF resolution, default 600."},
            stem={
                "type": "string",
                "description": "File name without extension; default the layout name.",
            },
            pdf_options={
                "type": "object",
                "description": "pdf_panel_layers / pdf_panel_bookmarks / pdf_annotation_layer / pdf_text_attachment, all on by default.",
            },
        ),
        _export,
        _can_write,
    )
    _register(
        "mechanism_catalog",
        "Read-only catalog of mechanism-diagram glyphs for layout_edit add ops.",
        {"type": "object", "properties": {"family": _S, "search": _S}},
        _mechanism,
    )


register_all()
