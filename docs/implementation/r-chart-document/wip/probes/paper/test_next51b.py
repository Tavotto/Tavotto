"""Inspect the same R script against the agreed legend split, plus a real archived next edit."""
from pathlib import Path
import json,os,hashlib,functools
import pytest
from tavotto import chartdoc,chartbundle,chartrender
from tavotto.engine import chartlooks,chartprofile
from tavotto.svgscene import scene_inventory
from tests.test_chartdoc_r import _ok,_renderer as _renderer,pytestmark as pytestmark
from tests.test_chartdoc_r_multilayer import _round_trip
from tests.test_chartdoc_r_bars import _paint
root=Path(os.environ["A"])/'order-tests'
def replay(bundle,tmp_path):
    frame=chartrender.source_frame(bundle.source_svg,scene_inventory(bundle.source_svg))
    svg,info=chartrender.compose_declared(bundle.source_svg,bundle.model,bundle.binding,frame,bundle.render_profile,bundle.overrides,archive=bundle,scaffold=functools.partial(chartrender.scaffold,tmp_path))
    chartbundle.verify_replay(bundle,svg)
    return info['former_looks']

@pytest.mark.parametrize("mode",["plain","zoom"])
def test_from_actual_next(tmp_path,mode):
    original=root/'rx50-screen/scatter/next'/('scatter-'+mode+'.svg')
    bundle=chartbundle.extract_chart(original.read_bytes())
    assert bundle is not None
    assert chartlooks.ORDER.index("bar_key_opacity")<chartlooks.ORDER.index("offpage_paths")
    assert replay(bundle,tmp_path)==(() if mode=="plain" else ["offpage_paths"])

def test_bars_under_points_beyond_key(tmp_path):
    older=root/'rx50-both/scatter/joined/plot.R'
    source=tmp_path/'plot.R'
    source.write_bytes(older.read_bytes())
    data,records=_round_trip(source,[_paint()],"d <- ggplot_build(printed[[1]])$data\n"+'stopifnot(identical(which(d[[1]]$fill=="#34785B"),1:2),all(d[[1]]$alpha==.5),length(d[[2]]$x)==6L,identical(as.numeric(d[[2]]$x),c(-6,1,2,3,4,11)))')
    assert source.read_bytes()==older.read_bytes()
    assert records[0]['writable']
    for path in ('a','b','c'):
        doc=json.loads((tmp_path/(path+'.json')).read_bytes())
        rendered=(tmp_path/(path+'.svg')).read_bytes()
        vector=chartbundle.embed_chart(rendered,doc['scene'].encode(),doc['chart'],render_profile=chartprofile.NATIVE_PROFILE,overrides=chartdoc.effective_overrides(doc))
        saved=chartbundle.extract_chart(vector)
        assert saved
        assert not replay(saved,tmp_path)
