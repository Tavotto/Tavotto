"""Private synthetic R3 cases. The two archived controls remain read only."""
from pathlib import Path
import hashlib,json,os,subprocess
ROOT=Path(__file__).resolve().parent
HOME=ROOT/'clip-audit'
cases={}
def item(i,prop,value):
    return dict(object=f'fig.texts_{i}',prop=prop,value=value)
def case(name,desc,code,edits,clip=True):
    cases[name]=dict(name=name,desc=desc,code=code,edits=edits,clip=clip)

for n in (1,2):
    source=ROOT/f'studies/r3/cut-{n}/figure.R'
    case(f'cut-{n}','archived high baseline, clip '+('on' if n==1 else 'off'),source.read_text(),[
        item(0,'text','Visible'),item(4,'color','#BE493D')],n==1)

def bars(data, label, more):
    return f'''library(ggplot2)
d <- data.frame({data})
p <- ggplot(d,aes(site,value)) + geom_col(fill="#437B78",width=.71) +
    geom_text(aes(label=word),colour="#8D421F",{label}) +
    theme_minimal(base_size=11) + {more}
print(p)
'''

case('upper','slight clipping at positive maximum, reflow plus larger label',
     bars('site=c("A","B","C","D"),value=c(3,12,4,-2),word=c("3","12","4","-2")',
          'vjust=-.56,size=3.95',
          'labs(title="Net count",x="Site",y="Difference")'),
     [item(0,'text','Net count\nby site'), item(2,'fontsize',21),item(2,'color','#A03670')])

case('lower','descending ink and low baseline at negative minimum',
     bars('site=c("A","B","C"),value=c(-7,2,8),word=c("pgy","two","eight")',
          'vjust=1.05,size=4.2',
          'scale_y_continuous(expand=expansion(mult=c(.01,.08))) + labs(x="Zone",y="Flow")'),
     [item(0,'fontsize',19),item(0,'color','#803B77')])

case('lower-edge','partially visible descenders at lower edge, enlarge and recolour',
     bars('site=c("A","B","C"),value=c(-7,2,8),word=c("pgy","two","eight")',
          'vjust=.48,size=4.2',
          'scale_y_continuous(expand=expansion(mult=c(.01,.08))) + labs(x="Zone",y="Flow")'),
     [item(0,'fontsize',18),item(0,'color','#803B77')])

case('subtitle','identical header and label in the subtitle area',
     bars('site=c("Jan","Jun","Oct"),value=c(10,7,1),word=c("January","June","October")',
          'vjust=-2.1,size=3.9',
          'labs(title="Visits",subtitle="January",x="Month",y="Total")'),
     [item(0,'text','Monthly\nvisits'),item(1,'text','First month'),item(2,'color','#A0387B')])

case('flip-move','inward anchors cross the centre on flipped axes',
     bars('site=c("A","B","C","D"),value=c(-3,-8,6,12),word=c("one","two","three","four")',
          'hjust="inward",vjust="inward",size=3.35',
          'coord_flip() + labs(title="Balance",x="Site",y="Value")'),
     [item(0,'text','Balance\nby site'),item(1,'pos_data',[9.1,3.38]),item(1,'fontsize',20),item(1,'color','#2E457F')])

case('tilted','angled baseline crosses the upper panel edge',
     bars('site=c("Q1","Q2","Q3"),value=c(2,6,4),word=c("flat","upturn","end")',
          'angle=33,hjust=.5,vjust=-.34,size=4',
          'labs(title="Change",x="Period",y="Rate")'),
     [item(2,'fontsize',18),item(2,'color','#675A92')])

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def prepare():
    inp=HOME/'inputs'
    ref=HOME/'reference'
    inp.mkdir(parents=True,exist_ok=False)
    ref.mkdir()
    commands=['suppressPackageStartupMessages(library(svglite))']
    for name,c in cases.items():
        script=inp/(name+'.R')
        script.write_text(c['code'])
        c['sha']=digest(script)
        if name.startswith('cut-'):
            original=ROOT/'references'/'r3'/name
            assert c['sha']==(original/'hashes').read_text().splitlines()[0]
            (ref/(name+'.svg')).write_bytes((original/'original.svg').read_bytes())
            continue
        commands += [f'svglite("reference/{name}.svg",width=5,height=4)',
            f'sys.source("inputs/{name}.R",envir=new.env(parent=globalenv()))','invisible(dev.off())']
    (HOME/'originals.R').write_text('\n'.join(commands)+'\n')
    subprocess.run(['Rscript','--vanilla','originals.R'],cwd=HOME,env=dict(os.environ,LANG='en_US.UTF-8'),check=True,timeout=380)
    for name,c in cases.items():
        c['reference']=digest(ref/(name+'.svg'))
        assert digest(inp/(name+'.R'))==c['sha']
        print(name,c['desc'],c['sha'][:10])
    (HOME/'cases.json').write_text(json.dumps(cases,indent=2))
if __name__=='__main__':prepare()
