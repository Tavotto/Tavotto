from pathlib import Path
from hashlib import sha256
import json,os,re
root=Path(os.environ["Q"])/"plain-ident"
old,now=root/"old",root/"v3"
rows={}
for a,b in [("a","replay"),("a","a"),("b","b"),("undo","undo"),("c","c")]:
    for suffix in ["svg","manifest",*(["json"] if b not in ("c","replay") else [])]:
        before=old/(a+"."+suffix)
        after=now/(b+"."+suffix)
        pair=a+'.'+suffix+' -> '+b+'.'+suffix
        rows[pair]={"same_bytes":before.read_bytes()==after.read_bytes(),"before":sha256(before.read_bytes()).hexdigest(),"after":sha256(after.read_bytes()).hexdigest()}
        print(pair,rows[pair]["same_bytes"])
# Script generation deliberately gives each saved copy its own identifier.
# Compare the full script prefix and suffix on either side of the token.
def parts(path):
    raw=path.read_bytes()
    matches=list(re.finditer(rb'copy_outputs\("([0-9a-f]{32})", "copy.R"\)',raw))
    assert len(matches)==1,len(matches)
    offset=matches[0].span(1)
    return raw[:offset[0]],raw[offset[1]:]
rows["copy script except per-copy identifier"]={"same_bytes":parts(old/'copy.R')==parts(now/'copy.R')}
(root/'comparison.json').write_text(json.dumps(rows,sort_keys=True,indent=1))
print("stable",sum(r["same_bytes"] for r in rows.values()),"/",len(rows))
assert all(r["same_bytes"] for r in rows.values())
