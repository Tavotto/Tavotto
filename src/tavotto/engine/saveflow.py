"""Save an edited copy of another program's project: the steps every source needs.

Judge each change, list what cannot be written, ask a preview suggestion again only while
that can help, and reopen the result to compare it. Nothing here knows the source's file
format; a *writer* (``originsave.WRITER``) supplies that:

* ``PAGE_FAILED``, ``PAGE_FAILED_RENDER``: its refusal codes for one page of several.
* ``open(original)``, ``page_of(body)``, ``plan(host, body, project)``, ``is_plan(value)``.
* ``new_edits()``, ``fork_edits(edits)`` (with ``include`` and ``apply(original)``),
  ``has_edits(plan)``.
* ``assert_same_source(project, body, embedded)``, ``align_dataset(like, base)``.
* ``restated(hot, embedded)``: the displayed overrides in the spelling the copy reads back
  as, or ``None`` when it is the same.
* ``compared_values(gid, values)``: an element's values as the reopen comparison reads them.
* ``read_page(host, data, body, hot, embedded)``, ``read_stored(data, body)``,
  ``read_chart(host, data, body, hot, embedded)``.
* ``refresh_previews(host, project, candidate, plans)``.
* ``conflict_reason(exc)``, ``refusal(host, exc)``.

A plan carries ``name``, ``hot``, ``edits``, ``dataset``, ``rounded``, ``widened``,
``reopen(candidate)`` and ``verify(candidate)`` (``None`` or the ``SaveRefused`` to return).

A redraw that breaks down for a passing reason (``redraw_failed``) says nothing about a change:
it is tried again, or the page it stopped at is named. It is never recorded as "cannot be
written" or "cannot be read", and no verdict of a trial is remembered. A new step that redraws
runs through ``twice`` and calls ``raise_redraw_failure`` before handling what is left.
"""

from __future__ import annotations

import dataclasses
import functools
import logging
import tempfile
from collections.abc import Callable
from pathlib import Path

from .. import pdfbackend
from . import assetimport as engine_assetimport

LOG = logging.getLogger("tavotto")


@dataclasses.dataclass(frozen=True)
class Host:
    """The capabilities of the running application that the save borrows."""

    #: ``(file_id, chart, **options)`` -> the frozen drawing of one panel.
    render_snapshot: Callable
    compose_chart: Callable
    source_frame: Callable
    engine_identity: Callable[[], dict]
    #: ``(svg, frame_pt, width)`` -> PNG bytes.
    thumbnail: Callable
    frame_pt: Callable
    compare_manifests: Callable
    #: ``(path, sha256)``; raises when the displayed source changed.
    assert_source: Callable
    layout_dir: Callable[[], Path]
    cache_dir: Path
    replay_width: int
    #: Params as the interface receives them (the response's JSON round trip).
    wire: Callable[[dict], dict]


@dataclasses.dataclass(frozen=True)
class SaveRefused:
    """No copy: what the interface is told, or the preview it is asked to accept first.

    Returned, not raised: a raised refusal held in a local of the frame it passed
    through keeps that frame, and the project's bytes in it, until a collection.
    """

    code: str
    status: int
    params: dict


@dataclasses.dataclass
class Copy:
    candidate: bytes
    plans: list
    previews: dict
    sibling_previews: dict
    #: ``None`` unless something of the request is not written.
    notes: dict | None


def refused_save(host: Host, code: str, status: int, params: dict | None = None) -> SaveRefused:
    return SaveRefused(code, status, host.wire(params or {}))


def pixels_match(host, shown: str, saved: str) -> bool:
    host.cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="save-verify-", dir=host.cache_dir) as temp:
        return pdfbackend.compare_svg_preview_pixels(shown, saved, host.replay_width, Path(temp))


def copy_differences(
    writer, host, hot, embedded, dataset, manifest, svg, captions, *, listing=False
) -> list[dict]:
    """What a reopened copy shows differently from the displayed panel.

    ``listing`` leaves out what only comes from the stored opacity levels. A
    refused check is still explained by it.
    """
    from . import originsoftsave

    wanted = writer.align_dataset(dataset, hot.chart["model"]["dataset"])
    differences = (
        originsoftsave.data_differences(wanted, dataset)
        + originsoftsave.caption_differences(
            hot.chart["model"].get("column_metadata", {}),
            embedded.model.get("column_metadata", {}),
            captions,
        )
        + originsoftsave.object_differences(hot.manifest, manifest, writer.compared_values)
    )
    if not differences and not pixels_match(host, hot.svg, svg):
        shown, saved = hot.svg, svg
        if listing:
            shown, saved = map(originsoftsave.stored_opacity, (shown, saved))
        if not listing or not pixels_match(host, shown, saved):
            differences = originsoftsave.redrawn(hot.manifest, shown, saved) or [
                originsoftsave.appearance()
            ]
    return differences


# (project digest, page, code) -> what was last suggested for it, and for which chart. Bounded: it
# only has to outlive the preview the user is looking at.
PROMPTS: dict = {}


def prompt_repeats(writer, host, digest, body, response) -> bool:
    """Whether asking a preview suggestion again cannot help, so the copy is saved.

    That is so when the suggestion holds nothing to accept, or when it was already
    accepted: the panel shows its patches, holds its chart, or holds another chart
    than when the same question was last asked.
    """
    from . import chartmodel

    params = response.params
    if not params:
        return False
    if not any(params.values()):
        return True
    # Scoped to the project: the same file opened elsewhere starts over.
    key = str(host.layout_dir()), body.get("id"), digest, writer.page_of(body), response.code
    previous = PROMPTS.pop(key, None)
    chart = chartmodel.digest_of(body.get("chart"))
    if previous:
        asked, before = previous
        suggested, patches = asked.get("chart"), asked.get("patches") or []
        shown = [(p["gid"], p["prop"], p["value"]) for p in body.get("patches", [])]
        applied = all((p["gid"], p["prop"], p["value"]) in shown for p in patches)
        if suggested:
            accepted = chartmodel.digest_of(suggested) == chart and applied
        else:
            accepted = bool(patches) and applied
        if accepted or (asked == params and before != chart):
            return True
    PROMPTS[key] = params, chart
    while len(PROMPTS) > 64:
        del PROMPTS[next(iter(PROMPTS))]
    return False


def redraw_failed(exc) -> bool:
    """The redraw used for checking broke down: retrying may work, the change is not at fault."""
    from ..rendercore.fonts import FontsUnavailable
    from ..rendercore.renderhost import RenderChildError
    from . import pool

    if isinstance(exc, pool.WorkerError):
        return bool(_chart_fault(exc))
    if isinstance(exc, RenderChildError):
        return exc.code in {
            "render_child_died",
            "render_child_timeout",
            "render_child_unavailable",
            "render_child_protocol",
        }
    return isinstance(exc, (FontsUnavailable, OSError, MemoryError))


def timed_out(exc) -> bool:
    """A chart draw that used its whole time: asking again would wait as long once more."""
    from . import pool

    return isinstance(exc, pool.WorkerError) and _chart_fault(exc) == "timeout"


def _chart_fault(exc) -> str:
    """``pool.chart_execution_fault``, plus the chart channel's own name for a drawing timeout."""
    from . import pool

    return "timeout" if exc.code == "svg_scaffold_timeout" else pool.chart_execution_fault(exc)


def raise_redraw_failure(exc, page) -> None:
    if redraw_failed(exc):
        exc.origin_page = page
        raise exc


def save_with_notes(writer, host, pages, original):
    """Save every page that can be checked; leave out one whose redraw keeps breaking down.

    A page left out keeps the original bytes and is named in ``pages_not_updated``.
    Only when no page at all can be checked does the failure reach the caller.
    """
    left_out: set[int] = set()
    while True:
        try:
            return save_pages(writer, host, pages, original, frozenset(left_out))
        except Exception as exc:
            index = getattr(exc, "origin_index", None)
            if index is None or index in left_out or len(left_out) + 1 == len(pages):
                raise
            LOG.warning("Saved copy leaves out a page it cannot redraw", exc_info=True)
            left_out.add(index)


def _wordings(body) -> dict:
    """The text each patch of a request asks for."""
    return {
        (p["gid"], p["prop"]): p["value"]
        for p in body.get("patches", [])
        if isinstance(p["value"], str)
    }


def _approximate_wordings(wording, items, dropped, stored, characters, bare=()) -> dict:
    """Changed texts that were written with characters Origin may not draw as previewed."""
    from . import origintext

    found = {}
    for item in items:
        if item[0] != "style" or item[2] != "text" or item in dropped:
            continue
        key = item[1], item[2]
        text = wording.get(key, "")
        before = stored.get(key)
        before = before if isinstance(before, str) else ""
        added = text.translate(str.maketrans("", "", before))
        if (
            (item[1] in characters and origintext.has_runs(added))
            or origintext.unwritable_scripts(text, before)
            or origintext.printed_formula(text, before)
            or (item[1] in bare and origintext.rare_scripts(text, before))
        ):
            found[item[1]] = text
    return found


def _stored_values(embedded) -> dict:
    return {(p["gid"], p["prop"]): p["value"] for p in embedded.overrides}


def _unwritable_wordings(body, hot, bare) -> dict:
    """``_approximate_wordings`` of a page whose every change was written and read back."""
    from .. import chartbundle

    wording, stored = _wordings(body), _stored_values(chartbundle.extract_chart(hot.input_svg))
    items = [("style", *key) for key, text in wording.items() if stored.get(key) != text]
    return _approximate_wordings(wording, items, (), stored, (), bare)


def _past_the_edge(body, hot) -> list[dict]:
    """Hidden texts this save turns on where their previewed box reaches the page edge.

    Origin draws them with its own face, which can push them off the page. Texts
    that were already showing sit where Origin itself put them.
    """
    from .. import chartbundle

    stored = _stored_values(chartbundle.extract_chart(hot.input_svg))
    shown = {
        p["gid"]
        for p in body.get("patches", [])
        if p["prop"] == "visible"
        and p["value"] is True
        and stored.get((p["gid"], "visible")) is False
    }
    found = []
    for element in hot.manifest["elements"]:
        if element["gid"] not in shown or "text_block" not in element:
            continue
        left, top, width, height = element["bbox"]
        if left < 0 or top < 0 or left + width > 1 or top + height > 1:
            found.append({"gid": element["gid"], "prop": "visible", "kind": "style"})
    return found


def _as_characters(gid, text) -> dict:
    return {"gid": gid, "prop": "text", "wanted": text, "actual": text, "kind": "style"}


def save_pages(writer, host, pages, original, left_out):
    """Write every change that has a native form and report every other one.

    Each page keeps the largest set of its changes that plans, merges with the
    pages before it and reopens. A page that cannot be planned at all is left as
    it is in the original. The report compares the previewed panels with a fresh
    import of the final bytes, so it does not depend on knowing what was dropped.
    """
    from .. import chartbundle
    from ..rendercore.renderhost import RenderChildError
    from . import chartprofile, originowners, originsoftsave, origintext

    failures = (ValueError, OverflowError, OSError, RuntimeError, RenderChildError)
    # An unforeseen state while probing a reduced page must not refuse the save.
    probing = (*failures, KeyError, IndexError, TypeError)

    def snapshot(body):
        source = {"chart_source": body["chart_source"]} if "chart_source" in body else {}
        return host.render_snapshot(
            body["id"],
            body.get("chart"),
            render_profile=body.get("render_profile", chartprofile.NATIVE_PROFILE),
            overrides=body.get("patches", []),
            **source,
        )

    def twice(index, body, run):
        """Run a step that redraws; try once more, then say which page broke down.

        A chart draw that timed out is not tried again: the save already tried once
        before this search, and each wait is the drawing's whole time budget.
        """
        for again in (True, False):
            try:
                return run()
            except (*failures, MemoryError) as exc:
                if not redraw_failed(exc):
                    raise
                if again and not timed_out(exc):
                    continue
                exc.origin_index = index
                exc.origin_page = writer.page_of(body)
                raise

    def described(snap):
        return originowners.owners(snap.manifest, snap.gid_roles, snap.chart)

    def follow_objects(body, hot, embedded, dropped, items):
        """The reduced request with every kept edit on the object it was made on.

        Returns ``(request, its snapshot, edits that lost their object, mapping)``,
        the mapping from shown numbers to the request's.
        """
        reduced = originsoftsave.without(body, embedded, dropped)
        asked = {(i[1], i[2]) for i in items if i[0] == "style" and i not in dropped}
        imported = {(p["gid"], p["prop"]): p["value"] for p in embedded.overrides}
        try:
            drawn = snapshot(reduced)
        except probing as exc:
            raise_redraw_failure(exc, writer.page_of(body))
            # An edit left on a number that is now another object may not apply to it.
            drawn = snapshot(
                {
                    **reduced,
                    "patches": [
                        p
                        for p in reduced["patches"]
                        if (p["gid"], p["prop"]) not in asked or p["prop"] == "entry_order"
                    ],
                }
            )
        mapping = originowners.rehome(described(hot), described(drawn))
        identities = {e["gid"]: e.get("identity") for e in drawn.manifest["elements"]}
        patches, lost = originowners.moved_patches(
            reduced["patches"], asked, mapping, imported, identities
        )
        if patches != drawn.overrides:
            reduced = {**reduced, "patches": patches}
            drawn = snapshot(reduced)
        return reduced, drawn, lost, mapping

    def renumbered(hot, mapping):
        """The preview the user saw, numbered as the restored panel numbers its objects."""
        if all(new == old for old, new in mapping.items()):
            return hot
        elements = [
            {**e, "gid": mapping.get(e["gid"], e["gid"]) or f"shown:{e['gid']}"}
            for e in hot.manifest["elements"]
        ]
        return dataclasses.replace(hot, manifest={**hot.manifest, "elements": elements})

    def read_page(data, body, hot, embedded, plan):
        """``(dataset, manifest, svg, captions)`` of one page of ``data``."""
        if plan is not None:
            return plan.reopen(data)
        return writer.read_page(host, data, body, hot, embedded)

    def preview(hot, like):
        dataset = writer.align_dataset(like, hot.chart["model"]["dataset"])
        return hot.manifest, dataset, hot.chart["model"].get("column_metadata", {})

    def shared_data(base, like):
        """A worksheet is shared: a cell may hold what any displayed page asked for."""
        manifest, _, captions = base
        return [(manifest, preview(hot, like)[1], captions) for _, _, hot, _ in displayed]

    project = writer.open(original)
    # The displayed panels must be exactly what the user saw; a bad request still fails.
    displayed = []
    for index, body in enumerate(pages):
        if index in left_out:
            continue
        hot = twice(index, body, functools.partial(snapshot, body))
        if hot.render_revision != body.get("chart_revision"):
            raise ValueError("The displayed chart revision has changed")
        embedded = chartbundle.extract_chart(hot.input_svg)
        if embedded is None:
            raise ValueError("Missing original worksheet binding")
        writer.assert_same_source(project, body, embedded)
        displayed.append((index, body, hot, embedded))

    def read_today(index, body, hot, embedded):
        """The page as today's reader sees the source, or ``None``."""
        try:
            read = functools.partial(writer.read_chart, host, original, body, hot, embedded)
            return twice(index, body, read)
        except probing as exc:
            raise_redraw_failure(exc, writer.page_of(body))
            LOG.warning("Saved copy page cannot be read again", exc_info=True)
            return None

    combined = writer.new_edits()
    plans, outcomes, approximate = [], [], {}
    for index, body, hot, embedded in displayed:
        name = writer.page_of(body)
        items = originsoftsave.changes(
            body, embedded, functools.partial(read_today, index, body, hot, embedded)
        )
        hints, declared = [], {}

        accepted = {}

        def attempt(
            dropped,
            body=body,
            hot=hot,
            embedded=embedded,
            hints=hints,
            declared=declared,
            accepted=accepted,
            name=name,
            items=items,
        ):
            try:
                clamped, mapping, viewed = [], {}, hot
                reduced = body
                if dropped:
                    reduced, drawn, lost, mapping = follow_objects(
                        body, hot, embedded, dropped, items
                    )
                    reduced = {**reduced, "chart_revision": drawn.render_revision}
                    clamped = [("style", gid, prop) for gid, prop in lost]
                    viewed = renumbered(hot, mapping)
                back = {new: old for old, new in mapping.items() if new}
                # The reduced request numbers its objects its own way.
                renamed = (mapping.get(g) or g for g in origintext.AS_CHARACTERS.get())
                with origintext.writing_as_characters(renamed):
                    try:
                        plan = writer.plan(host, reduced, project)
                    except originsoftsave.FixedHeight as exc:
                        moved = {(p["gid"], p["prop"]): p for p in exc.positions}
                        patches = [moved.get((p["gid"], p["prop"]), p) for p in reduced["patches"]]
                        reduced = {**reduced, "patches": patches}
                        reduced["chart_revision"] = snapshot(reduced).render_revision
                        plan = writer.plan(host, reduced, project)
                        clamped += [("style", back.get(gid, gid), prop) for gid, prop in moved]
                if not writer.is_plan(plan):
                    return None, "preview_required"
                trial = writer.fork_edits(combined)
                trial.include(plan.edits)
                candidate = trial.apply(original)
                if len(candidate) > engine_assetimport.MAX_BYTES:
                    return None, "too_large"
                dataset, manifest, svg, captions = plan.reopen(candidate)
                if dataset != plan.dataset:
                    return None, "data_differs"
                # A check the pictures cannot explain (colour intervals, a setting
                # that draws nothing) is not a mismatch that could be listed.
                try:
                    refused = plan.verify(candidate) is not None
                except originsoftsave.UnseenMismatch:
                    return None, "unsupported"
                except probing as exc:
                    raise_redraw_failure(exc, name)
                    refused = True
                if refused:
                    if not copy_differences(
                        writer, host, plan.hot, embedded, dataset, manifest, svg, captions
                    ):
                        return None, "unsupported"
                    # Differences can be listed only when each value is either the
                    # one asked for or the original's. Anything else is damage.
                    base_data, base_manifest, _, base_captions = plan.reopen(original)
                    if originsoftsave.written_wrongly(
                        (manifest, dataset, captions),
                        [
                            preview(plan.hot, dataset),
                            preview(viewed, dataset),
                            (base_manifest, base_data, base_captions),
                            *shared_data((base_manifest, base_data, base_captions), dataset),
                        ],
                        writer.compared_values,
                    ):
                        return None, "unsupported"
                kept = [
                    (i[0], mapping.get(i[1], i[1]), i[2]) if i[0] == "style" else i
                    for i in items
                    if i not in dropped and i not in clamped
                ]
                if originsoftsave.vanished(viewed.manifest, manifest, kept):
                    return None, "unsupported"
                asked = [
                    (i[1], i[2])
                    for i in items
                    if i[0] == "style" and i not in dropped and i not in clamped
                ]
                if any(item[0] != "style" for item in dropped) and (
                    originowners.wrong_rows(
                        hot.chart, plan.hot.chart, hot.gid_roles, mapping, asked
                    )
                    or originowners.misplaced(
                        hot.manifest,
                        described(hot),
                        manifest,
                        plan.reopen(original)[1],
                        described(plan.hot),
                        asked,
                    )
                ):
                    return None, "unsupported"
            except probing as exc:
                if reason := writer.conflict_reason(exc):
                    return None, reason
                raise_redraw_failure(exc, name)
                LOG.info("Saved copy attempt refused: %s", type(exc).__name__, exc_info=True)
                named = [
                    ("style", back.get(gid, gid), prop) for gid, prop in getattr(exc, "items", ())
                ]
                hints.extend(named)
                declared.update(dict.fromkeys(named, getattr(exc, "reason", "unsupported")))
                return None, "unsupported"
            accepted[tuple(dropped)] = (manifest, dataset, captions), clamped, mapping
            return (plan, trial), None

        def probe(dropped, index=index, body=body, attempt=attempt):
            return twice(index, body, functools.partial(attempt, dropped))

        wording = _wordings(body)

        def search(index=index, probe=probe, items=items, hints=hints, declared=declared):
            result, _ = probe([])
            if result is None and items:
                isolation = originsoftsave.Isolation(items, probe)
                result, dropped = isolation.run(hints)
                why = {**isolation.reasons, **{k: v for k, v in declared.items() if k in dropped}}
                return result, dropped, why
            return result, [] if result is not None else items, {}

        result, dropped, reasons = search()
        mapping = {}
        # Runs our reader cannot read back would leave the wording unwritten.
        # Write those as characters instead, as long as that writes more.
        plain = frozenset(
            item[1]
            for item in dropped
            if item[0] == "style"
            and item[2] == "text"
            and origintext.has_runs(wording.get((item[1], item[2]), ""))
        )
        characters = frozenset()
        if plain:
            first = dict(accepted)
            hints.clear()
            declared.clear()
            accepted.clear()
            with origintext.writing_as_characters(plain):
                again = search()
            if len(again[1]) < len(dropped):
                result, dropped, reasons = again
                characters = plain
            else:
                accepted.clear()
                accepted.update(first)
        if result is None:
            reasons = {item: reasons.get(item, "page") for item in dropped}
            plan, reading = None, None
        else:
            plan, combined = result
            plans.append(plan)
            reading, clamped, mapping = next(
                v for k, v in accepted.items() if set(k) == set(dropped)
            )
            dropped = [*dropped, *clamped]
        with origintext.writing_as_characters(characters):
            stated = writer.restated(hot, embedded)
        if stated:  # The copy is compared with the panel as the copy spells it.
            hot = twice(index, body, functools.partial(snapshot, {**body, "patches": stated}))
        hot = renumbered(hot, mapping)
        bare = plan.bare_wordings if plan else ()
        approximate[index] = _approximate_wordings(
            wording,
            items,
            dropped,
            _stored_values(embedded),
            characters,
            {i[1] for i in items if (mapping.get(i[1]) or i[1]) in bare},
        )
        outcomes.append(
            (index, name, body, hot, embedded, plan, dropped, reasons, reading, items, mapping)
        )

    candidate = combined.apply(original)
    previews, sibling_previews = dict.fromkeys((p.name for p in plans), "unchanged"), {}
    if candidate != original:
        try:
            candidate, previews, sibling_previews = writer.refresh_previews(
                host, project, candidate, plans
            )
            if len(candidate) > engine_assetimport.MAX_BYTES:
                raise ValueError("Edited project exceeds the Origin import size limit")
        except probing:
            # A thumbnail is a convenience; the edited records are the file.
            LOG.warning("Saved copy keeps its stored thumbnails", exc_info=True)
            candidate = combined.apply(original)
            previews = dict.fromkeys((p.name for p in plans), "retained")

    def damaged(index, name, body, hot, embedded, plan, dropped, reasons, reading, *_):
        """Whether the final bytes hold something no accepted page or original does."""
        try:
            dataset, manifest, _, captions = twice(
                index,
                body,
                functools.partial(read_page, candidate, body, hot, embedded, plan),
            )
            base_data, base_manifest, _, base_captions = twice(
                index,
                body,
                functools.partial(read_page, original, body, hot, embedded, plan),
            )
            base = base_manifest, base_data, base_captions
            allowed = [base, preview(hot, dataset), *shared_data(base, dataset)]
            return bool(
                originsoftsave.written_wrongly(
                    (manifest, dataset, captions),
                    [*allowed, *([reading] if reading else [])],
                    writer.compared_values,
                )
            )
        except probing as exc:
            raise_redraw_failure(exc, name)
            LOG.warning("Saved copy page cannot be compared", exc_info=True)
            return True

    def reached(index):
        """Whether a page left out now holds anything but worksheet values another page asked for.

        It cannot be redrawn, so it is only read back: nothing else of it may differ.
        """
        body = pages[index]
        try:
            (_, before, *rest), (_, after, *now) = (
                twice(index, body, functools.partial(writer.read_stored, data, body))
                for data in (original, candidate)
            )
            was, held = before["model"].pop("dataset"), after["model"].pop("dataset")
            del before["model"]["data_digest"], after["model"]["data_digest"]  # follows the data
            if (before, rest) != (after, now):
                return True
            empty = {"elements": []}
            allowed = [(empty, was, {})]
            allowed += [(empty, preview(hot, held)[1], {}) for _, _, hot, _ in displayed]
            return bool(
                originsoftsave.written_wrongly((empty, held, {}), allowed, writer.compared_values)
            )
        except probing as exc:
            raise_redraw_failure(exc, writer.page_of(body))
            LOG.warning("Saved copy page cannot be compared", exc_info=True)
            return True

    # One page's records can reach another. Then nothing is written at all.
    if candidate != original and (
        any(damaged(*outcome) for outcome in outcomes) or any(map(reached, left_out))
    ):
        LOG.warning("Saved copy keeps the original bytes: a page would be damaged")
        candidate, plans, sibling_previews = original, [], {}
        previews = {}
        outcomes = [
            (i, name, body, hot, emb, None, items, {}, None, items, mapping)
            for i, name, body, hot, emb, *_, items, mapping in outcomes
        ]
    for body in pages:
        previews.setdefault(writer.page_of(body), "unchanged")

    not_saved, unwritten = [], []
    for index, name, body, hot, embedded, plan, dropped, reasons, _, asked, mapping in outcomes:
        differences = []
        try:
            dataset, manifest, svg, captions = twice(
                index,
                body,
                functools.partial(read_page, candidate, body, hot, embedded, plan),
            )
            differences = copy_differences(
                writer, host, hot, embedded, dataset, manifest, svg, captions, listing=True
            )
        except probing as exc:
            raise_redraw_failure(exc, name)
            # The page itself cannot be reread: every change of it is unsaved.
            LOG.warning("Saved copy page cannot be compared", exc_info=True)
            dropped = asked
            differences = [originsoftsave.appearance()]
        if asked and set(asked) <= set(dropped):
            unwritten.append(name)
        else:
            # Written as characters: Origin may draw them from another face.
            named = {(d["gid"], d["prop"]) for d in differences}
            differences += [
                _as_characters(gid, text)
                for gid, text in approximate.get(index, {}).items()
                if (gid, "text") not in named
            ]
            differences += [
                {"wanted": None, "actual": None, **item}
                for item in _past_the_edge(body, hot)
                if (item["gid"], item["prop"]) not in named
            ]

        def numbered(gid, mapping=mapping):
            return mapping.get(gid, gid) or f"shown:{gid}"

        def now(item, numbered=numbered):
            return ("style", numbered(item[1]), item[2]) if item[0] == "style" else item

        entries = originsoftsave.report(
            name,
            [now(item) for item in dropped],
            differences,
            patches=[{**p, "gid": numbered(p["gid"])} for p in body.get("patches", [])],
            reasons={now(item): why for item, why in reasons.items()},
            changed={(numbered(item[1]), item[2]) for item in asked if item[0] == "style"},
        )
        # The panel on screen names objects by the numbers it was shown with.
        back = {numbered(old): old for old in mapping}
        entries = [{**e, "gid": back.get(e["gid"], e["gid"])} for e in entries]
        changed = bool(asked)
        # Nothing to report on a page without changes that writes nothing: an older
        # panel, or a view of data another page changed, only looks different.
        if not changed and (plan is None or not writer.has_edits(plan)):
            continue
        not_saved += originsoftsave.attributed(entries, changed)
    for _, _, hot, _ in displayed:
        host.assert_source(hot.path, hot.source_sha256)
    notes = {"not_saved": not_saved} if not_saved else {}
    if left_out:
        notes["pages_not_updated"] = [
            writer.page_of(pages[i]) or Path(pages[i]["id"]).stem for i in sorted(left_out)
        ]
    if (not_saved or left_out) and candidate == original:
        notes["nothing_written"] = True
    elif unwritten and len(pages) > 1:
        notes["unwritten_pages"] = unwritten
    return candidate, plans, previews, sibling_previews, notes


def plan_copy(writer, pages, read_original, host, *, digest, batch) -> Copy | SaveRefused:
    """The bytes of one edited copy of the archived project, checked but not yet published.

    ``read_original()`` returns the archived bytes; ``digest`` is their SHA-256 and
    ``batch`` says the request named several pages.
    """
    from ..rendercore.renderhost import RenderChildError

    failures = (ValueError, OverflowError, OSError, RuntimeError, RenderChildError)
    name = None
    notes = None

    def page_error(refused):
        # Suggestions from one panel must never be applied to another panel by the UI.
        if batch and name:
            return refused_save(
                host,
                writer.PAGE_FAILED,
                409,
                {"page": name, "reason": refused.code, "cause": refused.params},
            )
        return refused

    try:
        original = read_original()
        project = writer.open(original)
        combined = writer.new_edits()
        plans = []
        for item in pages:
            name = writer.page_of(item)
            plan = writer.plan(host, item, project)
            if not writer.is_plan(plan):
                if prompt_repeats(writer, host, digest, item, plan):
                    raise ValueError("The preview suggestion was accepted and is asked again")
                return page_error(plan)
            combined.include(plan.edits)
            plans.append(plan)
        name = None
        candidate = combined.apply(original)
        candidate, previews, sibling_previews = writer.refresh_previews(
            host, project, candidate, plans
        )
        name = None
        if len(candidate) > engine_assetimport.MAX_BYTES:
            raise ValueError("Edited project exceeds the Origin import size limit")
        for plan in plans:
            name = plan.name
            failure = plan.verify(candidate)
            if failure is not None:
                return page_error(failure)
        for plan in plans:
            name = plan.name
            host.assert_source(plan.hot.path, plan.hot.source_sha256)
        moved = [{"page": plan.name, **entry} for plan in plans for entry in plan.rounded]
        for item, plan in zip(pages, plans, strict=True):
            moved += [
                {"page": plan.name, **_as_characters(gid, text), "reason": "mismatch"}
                for gid, text in _unwritable_wordings(item, plan.hot, plan.bare_wordings).items()
            ]
            moved += [
                {"page": plan.name, "wanted": None, "actual": None, "reason": "mismatch", **entry}
                for entry in _past_the_edge(item, plan.hot)
            ]
        if moved:
            notes = {"not_saved": moved}
    # An unforeseen state inside the writer must not refuse the whole save either.
    except (*failures, KeyError, IndexError, TypeError, MemoryError) as exc:
        refusal = writer.refusal(host, exc)
        # Not everything could be written. Save what can be, and say what cannot.
        try:
            soft = save_with_notes(writer, host, pages, read_original())
        except (*failures, KeyError, IndexError, TypeError, MemoryError) as broke:
            LOG.warning("Saved copy could not be saved with notes", exc_info=True)
            if redraw_failed(broke):
                page = getattr(broke, "origin_page", None) or writer.page_of(pages[0])
                return refused_save(
                    host,
                    writer.PAGE_FAILED_RENDER,
                    409,
                    {"page": page or Path(pages[0]["id"]).stem},
                )
            return page_error(refusal)
        candidate, plans, previews, sibling_previews, notes = soft
    return Copy(candidate, plans, previews, sibling_previews, notes)
