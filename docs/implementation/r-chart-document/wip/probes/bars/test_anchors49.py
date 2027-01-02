"""Both row groups in one figure. Standalone, against the isolated three-tip index only."""
import json
from pathlib import Path
from xml.etree import ElementTree as ET
import pytest
from tavotto import chartdoc, chartdoc_r
from tavotto.rchart import layers, legend
from tests.test_chartdoc_r import _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_bars import _paint
from tests.test_chartdoc_r_lines import _edit, _plot

_A = 'axes_0.barseries_0'
_B = 'axes_0.barseries_1'
_PA = 'axes_0.lines_0'
_PB = 'axes_0.lines_1'


from tests.test_chartdoc_r import _ok
from hashlib import sha256
import os
def check(source,edits,cond,ids):
    parent=source.parent
    initial=sha256(source.read_bytes()).digest()
    open_doc=parent/"opened.json"
    change_doc=parent/"changed.json"
    _ok(chartdoc.open_source(source,open_doc))
    a=_ok(chartdoc.edit(open_doc,edits,change_doc))
    done=chartdoc.copy_status(a["copy"]["seq"],wait=120)
    print({"state":done["state"],"code":done.get("code"),"params":done.get("params"),
           "records":[[r["object"],r["writable"],r.get("locators",[])] for r in done["records"]]},flush=True)
    target=parent/"never-overwrite.R"
    assert not target.exists()
    if done["state"]!="ok":
        write=chartdoc.write_copy(change_doc,target)
        print({"write":write.get("ok"),"code":write.get("code"),"params":write.get("params"),
            "does_not_exist":not target.exists()},flush=True)
        assert not write.get("ok") and not target.exists()
    assert sha256(source.read_bytes()).digest()==initial
    assert done["state"]=="ok" and all(r["writable"] for r in done["records"])
    opened,records=_round_trip(source,edits,cond)
    assert [r["object"] for r in records]==ids
    assert sha256(source.read_bytes()).digest()==initial

def test_one_visible_and_one_missing_in_same_category(tmp_path):
    source=_plot(tmp_path, """
d <- data.frame(x=c("A","B","B"),y=c(1,NA,4))
p <- ggplot(d,aes(x,y)) + geom_col(position="identity",fill="black",na.rm=TRUE)
""")
    check(source,[_paint(_A+".bar_1")],
          """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(nrow(b)==3L,is.na(b$y[2]), identical(which(b$fill=="#34785B"),3L),b$fill[2]=="black")""",[_A+".bar_1"])
def test_one_visible_and_one_missing_in_same_group(tmp_path):
    source=_plot(tmp_path, """
d <- data.frame(x=c("C","B","C","B","B"),y=c(3,NA,7,5,4),
                g=factor(c("B","B","A","A","B"),levels=c("A","B")))
p <- ggplot(d,aes(x,y)) +
   geom_col(aes(fill=g),position="identity",colour="#122438",linewidth=.65,na.rm=TRUE)
""")
    check(source,[_paint(_B+".bar_1")],
          """b <- ggplot_build(printed[[1]])$data[[1]]
stopifnot(nrow(b)==5L,is.na(b$y[2]),identical(which(b$fill=="#34785B"),5L),b$fill[2]==b$fill[1])""",[_B+".bar_1"])
