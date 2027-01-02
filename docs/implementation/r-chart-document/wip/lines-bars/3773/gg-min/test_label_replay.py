import json, os, subprocess
from tests.test_chartdoc_r import _renderer as _renderer
from tests.test_chartdoc_r_multilayer import _round_trip, _run_copy
from tavotto import chartdoc_r, chartdoc

def test_character_vjust_and_size_unit(tmp_path):
    src = tmp_path / "bars.R"
    src.write_text("""library(ggplot2)
d <- data.frame(site=c("A","B","C"), value=c(2,4,6))
p <- ggplot(d, aes(site,value)) +
  geom_col(fill="#286381", width=.55) +
  geom_text(aes(label=site), size=10, size.unit="pt", vjust="inward") +
  scale_y_continuous(limits=c(0,8))
print(p)
""", encoding='utf-8')
    v = os.environ["GGP_VERSION"]
    other_v = os.environ["GGP_NEXT"]
    facts, _ = chartdoc_r.draft(src)
    assert facts["versions"]["ggplot2"] == v
    condition = """
rows <- ggplot_build(printed[[1]])$data[[2]]
stopifnot(identical(as.numeric(rows$size), c(10,10,14)))
stopifnot(isTRUE(all.equal(as.numeric(rows$vjust), c(0,.5,10/14))))
"""
    opened, records = _round_trip(
        src,[dict(object="fig.texts_2",prop="fontsize",value=14)],
        condition + 'stopifnot(as.character(packageVersion("ggplot2")) == "'+v+'")\n')
    copy = tmp_path/"copy.R"
    assert "ggplot2:::compute_just(" in copy.read_text()
    again = tmp_path / "cross"
    again.mkdir()
    os.environ["R_LIBS_USER"] = os.environ["GGP_NEXT_DIR"]
    redrawn = _run_copy(again, copy, condition + 'stopifnot(as.character(packageVersion("ggplot2")) == "'+other_v+'")\n')
    assert not chartdoc_r.picture_differs(redrawn, (tmp_path/"b.svg").read_bytes())
    facts2, _ = chartdoc_r.draft(copy)
    assert facts2["versions"]["ggplot2"] == other_v
    assert chartdoc.open_source(copy, again/"open.json")["ok"]
    assert chartdoc.render(again/"open.json",again/"open.svg")["ok"]
    assert not chartdoc_r.picture_differs(redrawn, (again/"open.svg").read_bytes())
    print("Real ggplot2",v,"->",other_v,"accepted, resized 10 -> 14, vjust 1 -> 10/14. Verified cross-version SVG replay and reopen.")
