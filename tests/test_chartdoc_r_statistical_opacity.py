"""Quantised inks and separately edited brush opacities from the same R device."""

import json

import pytest

from tavotto import chartdoc_r
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_lines import _plot
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_statistics import _fill


@pytest.mark.parametrize(
    "layers,byte,alpha",
    [
        ('geom_smooth(method="lm",formula=y~x,n=17,alpha=.42)', 107, 0.32),
        ('geom_density(aes(weight=w),fill="#428647",n=32,alpha=.38)', 97, 0.32),
        (
            'annotate("rect",xmin=2,xmax=5,ymin=-Inf,ymax=Inf,fill="#8346AA",alpha=.4)'
            " + geom_point()",
            102,
            0.61,
        ),
    ],
    ids=["fitted", "weighted", "span"],
)
def test_edited_brush_reopens_with_the_device_opacity(tmp_path, layers, byte, alpha):
    source = _plot(
        tmp_path,
        "d <- data.frame(x=1:8,y=c(2,1,4,3,8,3,5,7),w=c(1,2,1,4))\n"
        + ("p <- ggplot(d,aes(x)) + " if "density" in layers else "p <- ggplot(d,aes(x,y)) + ")
        + layers,
    )
    opened, _ = _round_trip(
        source,
        [_fill(0, "alpha", alpha)],
        f"stopifnot(all(ggplot_build(printed[[1]])$data[[1]]$alpha == {alpha}))",
    )
    assert opened["chart"]["model"]["series"][0]["style"]["alpha"] == pytest.approx(byte / 255)
    reopened = json.loads((tmp_path / "c.json").read_bytes())
    assert reopened["chart"]["model"]["series"][0]["style"]["alpha"] == alpha
    assert f"fill-opacity: {alpha};" in (tmp_path / "redrawn.svg").read_text("utf-8")
    assert (tmp_path / "b.svg").read_bytes() == (tmp_path / "c.svg").read_bytes()


def test_device_rounding_does_not_reinterpret_unedited_or_shared_inks(tmp_path):
    # Use the actual copy helpers and a single device for both geometries.
    helpers = "\n".join(
        (chartdoc_r._R / f"r_layer_{name}.R").read_text("utf-8") for name in ("helpers", "bands")
    )
    source = _plot(
        tmp_path,
        helpers
        + """
d <- data.frame(x=1:5,y=1:5)
p <- ggplot(d,aes(x,y,ymin=y-.5,ymax=y+.5))
values <- c(.32,.3215,.001,.003,1/255,.997,.999,0,1)
for (a in values) {
  p <- p + geom_ribbon(fill="#32845360",alpha=.38) +
    annotate("rect",xmin=1,xmax=2,ymin=-Inf,ymax=Inf,fill="#875379",alpha=.38)
}
p <- p + geom_ribbon(alpha=.32) + geom_ribbon(alpha=.32) +
  geom_ribbon(fill=NA,colour="blue",alpha=.38) +
  geom_ribbon(colour="blue",outline.type="full",alpha=.38) +
  annotate("rect",xmin=2,xmax=3,ymin=-Inf,ymax=Inf,colour="blue",alpha=.38) +
  annotate("rect",xmin=3,xmax=4,ymin=-Inf,ymax=Inf,alpha=.61) +
  geom_ribbon(fill="#32845360",alpha=1/255) +
  annotate("rect",xmin=1,xmax=2,ymin=-Inf,ymax=Inf,fill="#875379",alpha=1/255)
for (i in seq_along(values)) {
  p <- tavotto_band(p,2*i-1,-1L,NULL,FALSE,"alpha",values[i])
  p <- tavotto_band(p,2*i,NULL,NULL,FALSE,"alpha",values[i],row=1L)
}
base <- 2*length(values)
p <- tavotto_band(p,base+2,-1L,NULL,FALSE,"facecolor","#258867")
for (i in 3:5) p <- tavotto_band(p,base+i,-1L,NULL,FALSE,"alpha",.32,
                                row=if (i==5) 1L else NULL)
""",
    )
    untouched = source.read_bytes()
    facts, _ = chartdoc_r._read(source, "", None)
    assert source.read_bytes() == untouched
    inks = []
    for layer in facts["layers"]:
        (row,) = layer["data"]
        inks.append(row["opacity"] if "edges" in row else row["fill"]["alpha"])
    # scales::alpha can treat 1/255 differently for a scalar and a vector.
    # Compare the edited values to their respective original-device controls.
    expected = [0.32, 82 / 255, 0, 1 / 255, 254 / 255, 1, 0, 1]
    assert inks[8:10] == inks[-2:]
    assert inks[:8] + inks[10:-8] == pytest.approx([v for x in expected for v in (x, x)])
    assert inks[-8:-2] == pytest.approx([82 / 255] * 5 + [156 / 255])
