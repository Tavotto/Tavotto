"""Read the actual pre-fix docs preserved by the negative run. Never change them."""
from pathlib import Path
from hashlib import sha256
import os,json
import pytest
from tavotto import chartdoc, chartdoc_r
from tests.test_chartdoc_r import _colors, _ok, _renderer as _renderer, pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _run_copy
from tests.test_chartdoc_r_bars import _paint

def checksum(fs):
    return [sha256(f.read_bytes()).hexdigest() for f in fs]

def inspect_old(folder,earlier,old,expected,point=False):
    payload=json.loads(old.read_bytes())
    path=Path(payload["source"]["path"])
    assert path.parent.samefile(old.parent) and sha256(path.read_bytes()).hexdigest()==payload["source"]["sha256"]
    latest=payload["overrides"]
    bar=latest[0]["gid"]
    assert latest[0]["prop"]=="facecolor" and latest[0]["value"]=="#34785B"
    assert len(latest)==int(point)+1
    files=[path,earlier,old]
    hashes=checksum(files)
    def picture(doc,stem):
        out=folder/(stem+".svg")
        _ok(chartdoc.render(doc,out))
        return out.read_bytes()
    def prove(doc,stem,ink):
        copy=folder/(stem+".R")
        _ok(chartdoc.write_copy(doc,copy))
        condition=('d <- ggplot_build(printed[[1]])$data\n'
                   'stopifnot(is.na(d[[1]]$y[2]),identical(which(d[[1]]$fill=="%s"),%dL))\n' % (ink,expected))
        if point:
            condition+='stopifnot(identical(which(d[[2]]$colour=="#903437"),c(3L,4L,6L)))'
        fresh=_run_copy(folder,copy,condition)
        reopened=folder/(stem+"-reopened.json")
        _ok(chartdoc.open_source(copy,reopened))
        assert not chartdoc_r.picture_differs(fresh,picture(doc,stem))
        assert not chartdoc_r.picture_differs(fresh,picture(reopened,stem+"-reopened"))
        assert _colors(doc)==_colors(reopened)
        assert checksum(files)==hashes
    prove(old,'original','#34785B')
    recolored=folder/'recolored.json'
    edit=_ok(chartdoc.edit(old,[_paint(bar,"#B73729")],recolored))
    status=chartdoc.copy_status(edit["copy"]["seq"],wait=120)
    assert status["state"]=="ok"
    assert edit["records"][0]["locators"][0]["row"]==expected
    prove(recolored,'later','#B73729')
    prior=recolored
    for index,change in enumerate(latest):
        new=folder/("reset-%d.json"%index)
        pending=_ok(chartdoc.reset(prior,change["gid"],new))
        prior=new
    assert chartdoc.copy_status(pending["copy"]["seq"],wait=120)["state"]=="ok"
    assert picture(earlier,'initial')==picture(prior,'after-reset')
    assert checksum(files)==hashes

@pytest.mark.parametrize('expected',[3,5])
def test_two_ordinary_legacy_docs(tmp_path,expected):
    root=Path(os.environ["A"])/"j49baseline"
    candidates=[f for f in root.glob('pytest-*/pytest-0/test*/changed.json') if not f.parent.is_symlink()]
    old,=(doc for doc in candidates if ("barseries_0" in json.loads(doc.read_bytes())["overrides"][0]["gid"])==(expected==3))
    inspect_old(tmp_path,old.parent/'opened.json',old,expected)

def test_legacy_composite_doc(tmp_path):
    root=Path(os.environ["A"])/"j49gaps"
    old,=(f for f in root.glob('pytest-*/pytest-0/test*/b.json') if not f.parent.is_symlink())
    inspect_old(tmp_path,old.parent/'a.json',old,5,True)
