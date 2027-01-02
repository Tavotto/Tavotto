from pathlib import Path
import os,json,sys
from tavotto import chartdoc
from tavotto.rchart import text
q=Path(os.environ['Q'])
old=q/'math-round-one.tmp'/'test_page_and_axis_titles_keep0'/'a.json'
source=old.with_name('plot.R')
saved=source.read_bytes()
target=q/sys.argv[1]
target.mkdir(exist_ok=True)
new=target/'b.json'
copy=target/'copy.R'
before=json.loads(old.read_bytes())['chart']['model']['texts'][0]['text']
print('before',repr(before))
print('dry plain',text.call("p",dict(after='x$^{3}$',prop="text",locators=[dict(title="title")])))
result=chartdoc.edit(old,[dict(object="fig.texts_0",prop="text",value="x$^{3}$")],new)
print('edit',result['ok'],result.get('code'),result.get('copy',{}).get('state'))
if result['ok']:
    record=result['records'][0]
    print('record',record['writable'],record['reason'])
    preview=chartdoc.render(new,target/'b.svg')
    print('preview',preview['ok'],preview.get('code'))
    status=chartdoc.copy_status(result['copy']['seq'],wait=120)
    print('preflight',status.get('state'),status.get('code'))
    out=chartdoc.write_copy(new,copy)
    print('write',out['ok'],out.get('code'),copy.exists())
    (target/'result.json').write_text(json.dumps([result,status,out],default=str,ensure_ascii=False,indent=1))
print('same original',source.read_bytes()==saved)
