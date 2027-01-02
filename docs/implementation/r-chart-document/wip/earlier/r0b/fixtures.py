"""Synthetic data only. Reuse the exact same files from the old and new checkouts."""
from pathlib import Path
import json

root = Path(__file__).resolve().parent / "inputs"
root.mkdir(exist_ok=True)
def add(key, data, plot, edits=(), *, csv=None, size=None, end="print(fig)",description=""):
    directory = root / key
    directory.mkdir(exist_ok=True)
    def put(name,text):
        path = directory / name
        if path.exists():
            assert path.read_bytes() == text.encode("utf-8")
        else:
            path.write_text(text,encoding="utf-8")
    put("figure.R",f"library(ggplot2)\n{data}\nfig <- {plot}\n{end}\n")
    if csv: put("测量 1.csv", csv)
    put("case.json",json.dumps({"edits":[dict(object=g,prop=p,value=v) for g,p,v in edits],"size":size,"description":description},ensure_ascii=False))
S = "axes_0.barseries_0"
U = "axes_0.barseries_1"
T = "fig.texts_0"
add("01", 's <- data.frame(stratum=c("O","B","A"), p=c(0.34,0.18,0.48))',
    '''ggplot(s, aes(stratum, p)) + geom_col(width=.58, fill="#606AA0") +
    theme_bw() + labs(title="Soil carbon", x="Horizon", y="Fraction") +
    theme(plot.title=element_text(size=11))''', [(T,"fontsize",22)],description="土壤碳储量，标题字号由 11 加倍到 22")
add("02", 'x <- data.frame(lane=c("B","B","D","D","B","B","A","C","A","B","C"))',
    '''ggplot(x, aes(lane)) + geom_bar(width=.53, fill="#267764") +
    labs(title="Exits",y="Records",x="Lane") + theme_linedraw()''',
    [(T,"text","Exits\nWeekend"),(S+".bar_0","facecolor","#D08322")],description="计数柱，标题变两行并改单柱填充")
add("03", '''b <- data.frame(pool=c("甲","乙","丙","丁"), larva=c(9,2,8,11))''',
    '''ggplot(b,aes(pool,larva)) + geom_col(width=0.75,fill="#135889") +
    labs(x="样池", y="幼体数", title="孵化试验", subtitle="第二批") + theme_classic()''',
    [(T,"text","孵化记录"),("fig.texts_1","color","#BC413C")],description="中文轴、标题副标题及类别")
add("04", '''b <- data.frame(r=rep(c("3D","6D","9D"),each=2),
     w=rep(c('a_"N"_%','b_$p$'),3), v=c(14,11,13,17,18,12))''',
    '''ggplot(b,aes(r, v, fill=w)) + geom_col(position="dodge", width=.72) +
    scale_fill_manual(values=c("#29A798","#5B4690")) +
    labs(title="Water uptake", x="Day", y="mL", fill="Source") + theme_minimal()''',
    [(S,"facecolor","#1578B9"),(U+".bar_1","facecolor","#CB7338")],description='组名含双引号、下划线、百分号、成对美元号，整组与单柱改色')
add("05",'''z <- data.frame(date=c("Aug","Jul","Oct","Sep"), delta=c(1.5,-1.75,.6,-2.1))''',
    '''ggplot(z,aes(date,delta)) + geom_col(fill="#639136") + theme_light() +
    labs(title="Anomaly", x="Month",y="Relative change")''',
    [(S+".bar_2","facecolor","#7946AC")],description="正负值并存的单柱填充")
add("06",'''u <- data.frame(val=c(-2, NA, 4, 9), point=c("S4","S3","S1","S2"))''',
    '''ggplot(u, aes(point,val)) + geom_col(width=.67, na.rm=TRUE) + theme_gray()''',description="NA 和负值，显式 na.rm")
add("07 样方",'''q <- read.csv("测量 1.csv")''',
    '''ggplot(q, aes(P, rate)) + geom_col(width=.55, fill="tan", colour="#463322", linewidth=.25) +
    labs(x="Quadrat", y="Rate", caption="Survey 1") + theme_bw()''',
    [(S+".bar_1","edgecolor","#3F84B8"),(S+".bar_1","linewidth",1.25),(T,"text","Survey II")],
    csv="P,rate\nR2,0.35\nR4,0.12\nR3,0.16\nR1,0.7\n",description="中文空格路径相对 CSV、已有描边改色与线宽、图注")
add("08",'''st <- data.frame(k=rep(c("Near","Far"),3), size=rep(c("heavy","light","mid"),each=2), mass=c(15,12,3,4,8,9))''',
    '''ggplot(st, aes(k,mass,fill=size)) + geom_col(position=position_dodge2(padding=.18)) +
    guides(fill=guide_legend(reverse=TRUE)) + labs(fill="Grade") + theme_light()''',
    [(U,"facecolor","#B45323")],description="三组反序图例，dodge2，改整组")
add("09",'''ev <- data.frame(area=c("Lowland","Highmoor","Riverbend","Uplands"), wet=c(.0042,.0075,.0053,.0091))''',
    '''ggplot(ev,aes(area,wet)) + geom_col(width=.78,fill="#1E719B") + theme_classic() +
    theme(axis.text.x=element_text(angle=55,hjust=1))''',
    [(S+".bar_3","edgecolor","#305166"),(S+".bar_3","linewidth",1.5)],description="小数、55 度刻度、给单柱补齐描边")
add("10",'''z <- data.frame(grade=c("M","N","P"), v=c(13,22,14))''',
    '''ggplot(z,aes(grade,v)) + geom_col(fill="#33674D") + theme_bw()''',
    [(S,"facecolor","#A3AB56")],description="固定填充整组改色，核对 R3 遗留")
add("11", '''l <- data.frame(lot=c("v1","v2","v3","v4","v5"), concentration=c(5.3,3.7,4.2,5.1,2.8))''',
    '''ggplot(l,aes(lot,concentration)) + geom_col(width=.63, fill="coral3") + theme_minimal() + labs(title="Reference lots")''',
    size=[8.25,3.75], description="宽幅 8.25 × 3.75 英寸")
add("12", '''n <- data.frame(day=c("D0","D5","D9"), t=c(12,15,23))''',
    '''ggplot(n,aes(day,t)) + geom_col(width=.62, fill="#783276") + theme_classic() + labs(title="Temperatures")''',
    size=[3.25,5.5], description="竖幅 3.25 × 5.5 英寸")
add("13",'''a <- data.frame(phase=1:3, reads=c(6,9,12))''','''ggplot(a,aes(phase,reads))+geom_col()''',description="柱形图连续横轴")
add("14",'''a <- data.frame(s=c("n","p","k"), v=c(12,16,22), w=c(5,7,9))''',
    '''ggplot(a, aes(s,v)) + geom_col(fill="red") + geom_col(aes(y=w),width=.46,fill="red")''',description="同色两层柱")
add("15",'''a <- data.frame(s=c("n","p","k"), v=c(12,16,22), w=c(5,7,9))''',
    '''ggplot(a,aes(s,v))+geom_col()+geom_line(aes(y=w,group=1))''', description="柱叠线")
add("16",'''s <- data.frame(group=c("gas","coal","solar"), year=c(2018,2019,2020), fraction=c(.2,.4,.1))''',
    '''ggplot(s,aes(year,fraction,colour=group))+geom_point()''',description="单层点")
add("17",'''s <- data.frame(dep=c("lo","hi","lo","hi"), zone=c("coast","plain","plain","coast"), gain=c(4,2,3,6))''',
    '''ggplot(s,aes(dep,gain,fill=zone))+geom_col()''',description="堆叠")
add("18",'''m <- data.frame(t=c("a","b","c"), bits=c(3,8,5))''',
    '''ggplot(m,aes(t,bits))+geom_col()+scale_y_log10()+facet_wrap(~t)''',description="分面和对数同时，核对首拒")
add("19",'''e <- data.frame(f=c("soft","medium","hard"), n=c(9,10,6))''',
    '''ggplot(e,aes(f,n)) + geom_col(width=.5,fill="white",colour="grey25") +
    theme_classic() + labs(y="Number",x="Grade",title="Soils")''',
    [(S+".bar_0","facecolor","#374780")],description="白底白柱、灰描边")
add("20",'''x <- data.frame(s=c("Pr","Nu","Ma"),ratio=c(.2,.6,.7))''',
    '''ggplot(x,aes(s,ratio)) + geom_col(width=.77,fill="#2F877C") +
    labs(title="Report",caption="A unit test",subtitle="Sample A") + theme_minimal()''',
    [("fig.texts_2","text","May\nFinal readings"),("fig.texts_1","color","#334C34")],description="图注两行和副标题改色")
print(len(list(root.iterdir())),"new independent inputs")
