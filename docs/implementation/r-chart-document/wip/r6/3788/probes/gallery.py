"""Assemble the three independent chart renderings from each accepted run."""
from pathlib import Path
from io import BytesIO
from PIL import Image, ImageFont, ImageDraw
import os,subprocess,json,sys,re
root=Path.cwd()
base=Path(sys.argv[1]); name=sys.argv[2]; examples=sys.argv[3:]
target = root/'proofs'
target.mkdir(parents=True,exist_ok=True)
rows=[]
for ex in examples:
    info=json.loads((base/f'{ex}.json').read_text())
    assert info['ok'] and info['copy_status']=='ok'
    assert info['open'] and info['reopen'] and info['preview']
    images=[]
    for item in ('original','open','redrawn'):
        chart=base/ex/f'{item}.svg'
        data=subprocess.check_output(['rsvg-convert','--background-color=white','-d','115.2','-p','115.2',str(chart)])
        images.append(Image.open(BytesIO(data)).convert('RGB'))
    assert len({i.size for i in images})==1
    rows.append(images)
width=max(i.width for row in rows for i in row)
padding=16
gutter=3
head=75
col=width+2*padding
canvas=Image.new('RGB',(3*col+gutter*2,head+sum(r[0].height+2*padding+gutter for r in rows)),'#E1E7EF')
draw=ImageDraw.Draw(canvas)
font=ImageFont.truetype(os.environ['R6_BOLD_FONT'],28)
for n,title in enumerate(['R 原图','打开后的画面','R 独立重画副本']):
    x=n*(col+gutter)
    draw.rectangle((x,0,x+col-1,head-1),fill='#21384D')
    draw.text((x+col//2,head//2-1),title,font=font,fill='#FFFFFF',anchor='mm')
y=head+gutter
for row in rows:
    for n,image in enumerate(row):
        x=n*(col+gutter)
        draw.rectangle((x,y,x+col-1,y+image.height+2*padding-1),fill='white')
        canvas.paste(image,(x+(col-image.width)//2,y+padding))
    y+=2*padding+row[0].height+gutter
out=target/(name+'.png')
canvas.save(out,compress_level=8)
print(out,canvas.size,out.stat().st_size)
