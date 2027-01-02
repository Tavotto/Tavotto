"""A composite key owns only the artwork in its declared guide cell."""

import pytest

from tavotto import chartdoc


@pytest.mark.parametrize("blank", [False, True])
def test_members_receive_only_their_slot_after_their_own_samples(blank):
    first = "axes_0.legend"
    second = "fig.legend_0"
    role = {"a": "series:a", "b": "series:b", "c": "series:c", "d": "series:d"}
    role.update({first: "legend:one", second: "legend:two"})
    elements = [dict(gid=g, role="region") for g in ("a", "b", "c", "d")]
    binding = {
        "legend": [
            dict(
                id="one",
                entries=[
                    dict(index=7, series="c"),
                    dict(index=2, series="a", members=["a", "b", "d"]),
                ],
            ),
            dict(
                id="two",
                entries=[
                    dict(index=0, series="b"),
                    dict(index=3, series="a"),
                    dict(index=4, series="c", members=["c", "d", "b"]),
                ],
            ),
        ]
    }
    groups = []
    for gid, slots in [
        (first, [("a", ["sample1", "stroke1"]), ("c", ["sample2"])]),
        (second, [("b", ["own-b"]), ("a", ["own-a"]), ("c", ["sample3"])]),
    ]:
        elements.append(dict(gid=gid, role="legend"))
        groups.append(f'<g id="{gid}">')
        for row, (sid, stamps) in enumerate(slots):
            label = f"{gid}.texts_{row}"
            groups.append(f'<g id="{label}.key">')
            groups.extend(f'<path id="{mark}"/>' for mark in stamps)
            groups.append("</g>")
            if (gid, row) != (first, 0) or blank:
                entries = dict(source_gid=sid, index=row)
                elements.append(dict(gid=label, role="legend_text", legend_entry=entries))
                groups.append(f'<text id="{label}">{"" if blank else sid}</text>')
        groups.append("</g>")
    page = ("<svg>" + "".join(groups) + "</svg>").encode()
    manifest = dict(elements=elements)
    for _ in range(2):
        table = chartdoc._legend_members(binding, role, manifest)
        assert chartdoc._legend_samples(page, manifest, table) == {
            "a": ["sample1", "stroke1", "own-a"],
            "b": ["own-b", "sample1", "stroke1", "sample3"],
            "c": ["sample2", "sample3"],
            "d": ["sample1", "stroke1", "sample3"],
        }
