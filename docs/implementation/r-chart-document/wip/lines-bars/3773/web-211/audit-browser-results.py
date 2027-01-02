"""Compare the intercepted live DOM before network reply against the real chartdoc renderer."""
from pathlib import Path
from xml.etree import ElementTree as ET
import json, sys, re
base=Path(__file__).resolve().parent

def pick(path): return json.loads(path.read_text())
def painted(name):
    ref=pick(base/"web"/(name+".json"))
    found={}
    for n in ET.fromstring(ref["svg"]).iter():
        ident=n.get("id","")
        if not re.fullmatch(r"axes_\d+\.barseries_\d+\.bar_\d+",ident): continue
        assert len(n)==1
        attrs=dict(c.strip().split(": ",1) for c in n[0].attrib["style"].split(";") if c.strip())
        color=attrs["fill"]
        assert re.fullmatch(r"#[a-fA-F0-9]{6}",color)
        found[ident]="rgb(%d, %d, %d)" % tuple(bytes.fromhex(color[1:]))
    assert found
    return found

def check(folder,name):
    v=pick(base/folder/(name+".json"))
    src=painted(name)
    dst=painted(name.removesuffix("-full")+"-colour")
    gid=v['id']
    assert set(src)==set(dst)
    visible={ident for ident in src if ident.startswith(gid+".bar_")}
    assert set(v["ids"])==visible
    selected=[]
    for source in ["fromLegend","fromTree"]:
        actual=v[source]
        assert actual["select"]==[gid]
        stack={b['id']:b["stack"] for b in actual["bars"]}
        assert all(gid in stack[k] and k in stack[k] for k in visible)
        assert {b['id']:b["fill"] for b in actual["bars"]}==src
        assert len(actual["outline"])==1
        selected.append(max(abs(e) for e in v[source+"Diff"]))
    assert max(selected)<0.04, selected
    after=v["instant"]
    changed={k for k in dst if src[k]!=dst[k]}
    assert changed and changed<=visible
    actual={b['id']:b["fill"] for b in after["bars"]}
    mismatches=[(k,actual.get(k),dst[k]) for k in dst if actual.get(k)!=dst[k]]
    assert not mismatches, mismatches
    assert set(v["changed"])==changed
    assert set(actual)==set(dst)
    assert any(o['gid']==gid and o['prop']=='facecolor' and o['value'].lower()=='#ab4c39' for o in after['actions'])
    print(name,"visible",len(visible),"changed",len(changed),"unaffected",len(dst)-len(changed),"max outline px",max(selected),"during gesture",len(after['renders']),"id order",[(k,dst[k]) for k in sorted(visible)])

if __name__=="__main__":
    for name in sys.argv[2:] or ['vertical-full','horizontal-full','vertical-hidden','horizontal-hidden','vertical-individual','horizontal-individual']:
        check(sys.argv[1],name)
