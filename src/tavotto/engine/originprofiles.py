"""Recognize archived representations of the native paired-marker and stem plots."""

from . import originrowgroups


def archived_marker_updates(current, archived):
    """Recognize archived representations of these same native plots."""
    by_id = {sr["id"]: sr for sr in current}
    updates = {}
    for old in archived:
        sr = by_id.get(old["id"])
        if not sr or sr == old:
            continue
        anchor = sr.get("bar_anchor", {})
        if "stem_profiles" in anchor and "stem_profiles" not in old.get("bar_anchor", {}):
            previous = {k: v for k, v in anchor.items() if k != "stem_profiles"}
            if {**sr, "bar_anchor": previous} == old:
                updates[sr["id"]] = {"bar_anchor": anchor}
            continue
        if "marker_geometry" in sr and "marker_geometry" not in old:
            previous = {k: v for k, v in sr.items() if k != "marker_geometry"}
            previous["style"] = {k: v for k, v in sr["style"].items() if k != "markeredgewidth"}
            if previous == old:
                updates[sr["id"]] = {"marker_geometry": sr["marker_geometry"], "style": sr["style"]}
            continue
        symbols = sr.get("row_groups", {}).get("symbols", {})
        if not symbols or symbols.get("markers") != originrowgroups.paired_markers():
            continue
        links = sr.get("style_sources", {})
        owner = by_id.get(links.get("marker"), sr)
        shape = owner.get("row_groups", {}).get("symbols", {}).get("fixed_shape")
        prior_symbols = {"markers": originrowgroups.filled_markers(), "fixed_shape": shape}
        group = sr["row_groups"]
        prior_group = {k: v for k, v in group.items() if k != "zorder"}
        previous = {
            **sr,
            "style_sources": {k: v for k, v in links.items() if k != "marker"},
            "row_groups": {**prior_group, "symbols": prior_symbols},
        }
        if previous == old or {**sr, "row_groups": prior_group} == old:
            updates[sr["id"]] = {"style_sources": links, "row_groups": sr["row_groups"]}
    return updates
