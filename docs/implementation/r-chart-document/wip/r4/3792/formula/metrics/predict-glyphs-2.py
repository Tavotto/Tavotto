from pathlib import Path
import csv,sys,statistics
from collections import defaultdict
for group in sys.argv[1:]:
    directory=Path(group)
    metrics={}
    all_data=defaultdict(list)
    for path in sorted(directory.glob('*-*.csv')):
        for row in csv.DictReader(path.open()):
            metrics[row['family'],float(row['size']),row['word'],float(row['scale'])]=float(row['ascent'])/float(row['size'])
    for row in csv.DictReader((directory/'data.csv').open()):
        font=row['font'];size=float(row['points']);kind=row['kind']
        a=float(row['ascent_em']);d=float(row['descent_em']);sub=float(row['rise_em'])
        x=metrics[font,size,'x',1.]
        correction=metrics[font,size,row['base'],1.]*.15 if row['base_style']=='italic' else 0
        gap=correction*(2 if kind=='sup' else 1)
        expect={'sub':-max(.35*x,a-.56*x),'paired':-.45*metrics[font,size,'Y',.7]/.7,'sup':.95*x}[kind]
        error=(expect-sub)*size
        all_data[font,size,kind].append((error,row['expression'],float(row['rise_em'])/x,x,(float(row['gap_em'])-gap)*size))
    for key,items in sorted(all_data.items()):
        worst=max(items,key=lambda s:abs(s[0]))
        badgap=max(items,key=lambda s:abs(s[4]))
        print(*key,'x',round(worst[3],4),'worst',round(worst[0],4),worst[1],'ratio',round(worst[2],4),'gap',round(badgap[4],4),badgap[1])
