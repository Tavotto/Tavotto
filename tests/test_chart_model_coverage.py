"""每个图表模型字段与闭集取值都要出现在至少一个被接受的 golden 样例里。

坏值向量（``chart_model_mutations.json``）只从合法样例派生：样例里没有的字段，
两端校验不一致也不会有用例发现。新增字段或取值时，在
``scripts/gen_chart_model_vectors.py``（或 ``chart_model_seeds.json``）里补一个样例。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from tavotto.engine import chartfields, chartmodel as cm

VECTORS = Path(__file__).resolve().parent / "golden" / "chart_model_vectors.json"
GENERATOR = Path(__file__).resolve().parents[1] / "scripts" / "gen_chart_model_vectors.py"
MODEL_SETS = (
    "AXIS_KINDS",
    "DATE_INTERVALS",
    "DATE_LABELS",
    "LINE_CONNECTIONS",
    "SCALES",
    "SERIES_KINDS",
    "VOLUME_SHAPES",
)

# 目前没有样例的（键集合名, 字段或取值）。只减不增：新字段补样例，不加到这里。
_CONTOUR = "等值线色标只在少数图里出现，采集到的模型没有带色标外观字段的"
_UNSEEN = "引擎测试采到的模型里没有，对现有样例改一处也不被接受；要手工造整套关联字段"
NO_SAMPLE_YET: dict[tuple[str, str], str] = {
    **{
        ("CONTOUR_SCALE_KEYS", key): _CONTOUR
        for key in (
            "colorbar_decimal_places",
            "colorbar_extend",
            "colorbar_rect",
            "colorbar_significant_digits",
            "colorbar_style",
            "colorbar_ticks",
            "colorbar_title",
            "colorbar_trim_zeros",
            "horizontal_endcap_pt",
        )
    },
    **dict.fromkeys(
        (
            ("BOX_CACHED_PART_VALUES", "median"),
            ("CALIBRATED_POLAR_SERIES_KEYS", "stroke_scale"),
            ("CAMERA_BACKPLANES_KEYS", "yz"),
            ("CURVE_INK_KEYS", "right"),
            ("EVENT_SERIES_KEYS", "missing_rows"),
            ("MEAN_MARKERS_KEYS", "markeredgewidth"),
            ("POINT_SCALE_KEYS", "horizontal_endcap_pt"),
            ("PROJECTED_CURVE_KEYS", "y2"),
            ("ROW_POSITION_SERIES_KEYS", "signed_fill"),
            ("ROW_POSITION_SERIES_KEYS", "style_sources"),
            ("SPATIAL_CURVE_KEYS", "y2"),
            ("STACK_BY_VALUES", "all"),
            ("TICK_DIVISOR_KEYS", "right"),
            ("Z_GRID_FACE_VALUES", "xz"),
            ("Z_GRID_FACE_VALUES", "yz"),
        ),
        _UNSEEN,
    ),
}


# 值不写在自己身上、从别处取的位置。两端各自解析来源，字段名相同也可能解析得不一样，
# 所以每一处都要有「省略后通过」的样例和「来源不存在被拒」的坏值。
LINKED_STYLES = {
    "band": "alpha facecolor",
    "bar": "alpha edgecolor facecolor hatch hatch_linewidth hatchcolor linewidth visible",
    "errorbar": "alpha",
    "line": "alpha color linestyle linewidth marker markeredgecolor markerfacecolor "
    "markersize visible",
    "region": "alpha edgecolor facecolor linestyle linewidth",
    "scatter": "alpha color linewidth marker markeredgecolor markerfacecolor markersize",
}
SERIES_REFERENCES = (
    ("error_anchor", "symbol"),
    ("bar_anchor", "series"),
    ("interval_scale_source",),
    ("bar_volume", "width_source"),
    ("bar_volume", "shape_source"),
    ("bar_plane", "width_source"),
    ("bar_plane", "shape_source"),
)


def test_every_inherited_value_has_an_omitted_sample_and_a_dangling_source():
    vectors = json.loads(VECTORS.read_text(encoding="utf-8"))["vectors"]
    accepted = {v["name"]: v["model"] for v in vectors if v["expect"] == "ok"}
    omitted: set[tuple] = set()
    for model in accepted.values():
        for series in model["series"]:
            for prop in series.get("style_sources", {}):
                if prop not in series.get("style", {}):
                    omitted.add((series["kind"], prop))
            for path in SERIES_REFERENCES:
                node = series
                for key in path:
                    node = node.get(key) if isinstance(node, dict) else None
                if node is not None:
                    omitted.add(path)
        if any("right_y_of" in axis for axis in model["axes"]):
            omitted.add(("right_y_of",))

    dangling: set[tuple] = set()
    spec = importlib.util.spec_from_file_location("gen_chart_model_vectors", GENERATOR)
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    for seed, (_, rows) in generator.mutation_cases(vectors).items():
        for _, path, mutation, verdict in rows:
            if verdict or mutation != "string" or path[0] != "model":
                continue
            if path[1] == "axes" and path[-1] == "right_y_of":
                dangling.add(("right_y_of",))
            if path[1] != "series":
                continue
            if path[-2] == "style_sources":
                dangling.add((accepted[seed]["series"][path[2]]["kind"], path[-1]))
            dangling.add(tuple(path[3:]))

    required = {(kind, p) for kind, props in LINKED_STYLES.items() for p in props.split()}
    required |= set(SERIES_REFERENCES) | {("right_y_of",)}
    assert {p for props in LINKED_STYLES.values() for p in props.split()} == set(
        chartfields.STYLE_SOURCE_KEYS
    )
    assert sorted(required - omitted) == [], "add an accepted sample that omits the value"
    assert sorted(required - dangling) == [], "add a sample so a missing source gets derived"


def test_every_field_and_value_has_an_accepted_sample(monkeypatch):
    values: set[tuple[str, str]] = set()
    fields: set[tuple[str, str]] = set()
    checked: set[str] = set()
    present: set[str] = set()

    class Watched(tuple):
        def __contains__(self, item):
            found = tuple.__contains__(self, item)
            if found:
                values.add((self.name, item))
            return found

    def watch(module, name):
        watched = Watched(getattr(module, name))
        watched.name = name
        monkeypatch.setattr(module, name, watched)

    value_sets = [(chartfields, n) for n in vars(chartfields) if n.endswith("_VALUES")]
    value_sets += [(cm, n) for n in MODEL_SETS]
    for module, name in value_sets:
        watch(module, name)

    key_sets = {n: v for n, v in vars(chartfields).items() if n.endswith("_KEYS")}
    check_keys = cm._keys

    def record(obj, allowed, where):
        check_keys(obj, allowed, where)
        for name, keys in key_sets.items():
            if keys is allowed:
                checked.add(name)
                fields.update((name, key) for key in obj)

    monkeypatch.setattr(cm, "_keys", record)

    def walk(value):
        if isinstance(value, dict):
            present.update(value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for vector in json.loads(VECTORS.read_text(encoding="utf-8"))["vectors"]:
        if vector["expect"] != "ok":
            continue
        cm.validate_model(vector["model"])
        cm.validate_binding(vector["binding"], vector["model"])
        walk([vector["model"], vector["binding"]])

    missing = {(n, v) for module, n in value_sets for v in getattr(module, n)} - values
    for name, keys in key_sets.items():
        # 不经 _keys 核对的键集合只能按字段名判断，比上面宽。
        seen = {k for n, k in fields if n == name} if name in checked else present
        missing |= {(name, key) for key in keys if key not in seen}

    assert sorted(missing - set(NO_SAMPLE_YET)) == [], "add an accepted golden sample"
    assert sorted(set(NO_SAMPLE_YET) - missing) == [], "covered now: drop the exception"
