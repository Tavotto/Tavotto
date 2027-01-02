from pathlib import Path
from collections import defaultdict
from statistics import mean
from xml.etree import ElementTree as ET
import csv
import sys

root = Path(sys.argv[1])
rows = list(csv.DictReader((root/'rows.csv').open()))
data = []
for path in sorted(root.glob('*-*.svg')):
    font, size = path.stem.split('-')
    size = float(size)
    metrics = {(r['word'],float(r['scale'])):r for r in csv.DictReader(path.with_suffix('.csv').open())}
    byrow = defaultdict(list)
    for word in ET.parse(path).getroot().findall('.//{*}text'):
        style = dict((part.partition(':')[0].strip(),part.partition(':')[-1].strip()) for part in word.get('style').split(';') if part.strip())
        x, y = float(word.get('x')),float(word.get('y'))
        row = round(y/60.)-1
        byrow[row].append((x,y,float(word.get('textLength')[:-2]),float(style['font-size'][:-2]),style['font-family'].strip('"'),word.text,style.get('font-style','normal')))
    assert len(byrow)==len(rows)
    variability = defaultdict(lambda:defaultdict(list))
    for i,info in enumerate(rows):
        words = byrow[i]
        base = [w for w in words if w[3]==size]
        scripts = [w for w in words if w[3]!=size]
        a,b,c,_,family,_,style = base[-1]
        paired = info['paired']=='TRUE'
        assert len(scripts)==(2 if paired else 1)
        for x,y,width,small,scriptfamily,value,slant in scripts:
            kind = 'sup' if y<b else 'paired' if paired else 'sub'
            gap = (x-a-c)/size
            dy = (b-y)/size
            assert abs(small/size-.7)<.001
            S = '2' if kind=='sup' else info['script']
            B = info['base']
            variability[kind][S].append(dy)
            data.append([font,size,info['expr'],B,S,kind,family,scriptfamily,style,slant,
                        round(float(metrics[B,1.]['descent'])/size,6),round(float(metrics[S,.7]['ascent'])/size,6),
                        round(gap,5), round(dy,5)])
    print(font,size,'sub by glyph',[(k,round(min(d),4),round(max(d),4)) for k,d in variability['sub'].items()])
    print('paired',round(min(map(min,variability['paired'].values())),4),round(max(map(max,variability['paired'].values())),4),
          'sup',round(min(map(min,variability['sup'].values())),4),round(max(map(max,variability['sup'].values())),4))
with (root/'data.csv').open('w',newline='') as out:
    w = csv.writer(out)
    w.writerow(['font','points','expression','base','script','kind','base_family','script_family','base_style','script_style','descent_em','ascent_em','gap_em','rise_em'])
    w.writerows(data)
print(len(data),'measurements')
