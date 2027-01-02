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
T = "fig.texts_0"
add("01", 'trees <- data.frame(site = c("Oak", "Ash", "Elm", "Pine"), canopy = c(2.4, 5.3, 3.2, 4.8))',
    '''ggplot(trees, aes(site, canopy)) + geom_col(width = 0.62, fill = "#1A7779") +
  theme_classic() + labs(title = "Canopy", x = "Stand", y = "Height (m)") +
  theme(plot.title = element_text(size = 12))''',[(T,"fontsize",24)], description="单组，标题 12 到 24 pt")
add("02", 'survey <- data.frame(tide = factor(c("low", "high", "mid", "high", "low", "high", "mid", "low", "high"), levels = c("low", "mid", "high")))',
    '''ggplot(survey, aes(tide)) + geom_bar(fill = "#4559AC", width = 0.7) +
  labs(title = "Surveys", x = "Tide", y = "Visits") + theme_bw()''',
    [(T,"text","Surveys\nNorth inlet"),(S+".bar_2","facecolor","#CC591A")],description="geom_bar 计数，标题改两行并改单柱")
add("03", '''samples <- data.frame(batch = rep(c("N1", "N2", "N3", "N4"), 2),
  run = rep(c('R_$5', 'Q%"mix"'), each = 4), mass = c(8, 4, 9, 7, 3, 6, 11, 8))''',
    '''ggplot(samples, aes(batch, mass, fill = run)) + geom_col(position = "dodge") +
  scale_fill_manual(values = c("#294670", "#D47836")) +
  labs(x = "Batch", y = "Mass (g)", fill = "Run") + theme_minimal()''',
    [(S,"facecolor","#238B63"),("axes_0.barseries_1.bar_1","facecolor","#87335F")],
    description='组名含 $、%、_、双引号，整组和单柱改色')
add("04", '''d <- data.frame(plot = c("东", "南", "西", "北"), value = c(11, 8, 13, 6))''',
    '''ggplot(d, aes(plot, value)) + geom_col(fill = "#4C779F") + theme_bw() +
  labs(title = "春季", subtitle = "四个样地", x = "样地", y = "株数")''',
    [(T,"text","春季调查"),("fig.texts_1","color","#147449")],description="中文标签和标题，改副标题颜色")
add("05", '''delta <- data.frame(month = c("May", "Jun", "Jul", "Aug"), change = c(-2.5, 3, -1, 4.5))''',
    '''ggplot(delta, aes(month, change)) + geom_col(fill = "#B46123") +
  theme_linedraw() + labs(x = "Month", y = "Change")''',
    [(S+".bar_1","edgecolor","#222F42"),(S+".bar_1","linewidth",1.75)],description="正负值，单柱描边")
add("06", '''obs <- data.frame(station = c("South", "North", "East"), temp = c(-4.5, NA_real_, 6.1))''',
    '''ggplot(obs, aes(station, temp)) + geom_col(na.rm = FALSE) + theme_light()''',
    description="缺失值与负值同列")
add("07 空格", '''monthly <- read.csv("测量 1.csv")''',
    '''ggplot(monthly, aes(sensor, volts)) + geom_col(fill = "#C27E4A", colour = "#181822", linewidth = 0.25) +
  labs(x = "Sensor", y = "V", caption = "Lab reading") + theme_classic()''',
    [(S+".bar_2","facecolor","#3769AC"),(T,"text","Bench reading")],
    csv="sensor,volts\nnode3,3.1\nnode1,3.3\nnode2,2.8\nnode4,2.5\n",
    description="中文及空格路径，外部 CSV、图注、非排序数据")
add("08", '''d <- data.frame(t = rep(c("5 min", "8 min", "9 min"), 3),
  zone = rep(c("LO", "MID", "HI"), each = 3), n = c(3, 4, 6, 4, 7, 8, 7, 5, 2))''',
    '''ggplot(d, aes(t, n, fill = zone)) +
  geom_col(position = position_dodge2(preserve = "single"), width = 0.84) +
  guides(fill = guide_legend(reverse = TRUE)) + theme_bw()''',
    [("axes_0.barseries_1","facecolor","#713C91")],description="三组 dodge2，反序图例")
add("09", '''q <- data.frame(track = c("Upper bend", "Middle bank", "Rail spur", "Wet slope"), index = c(0.002, 0.009, 0.004, 0.006))''',
    '''ggplot(q, aes(track, index)) + geom_col(fill = "#829645") + theme_minimal() +
  theme(axis.text.x = element_text(angle = 35, hjust = 1))''',
    [(S,"facecolor","#90541E")],description="小数值和斜排刻度，整组改色")
add("10", '''study <- data.frame(bin = c("Box A", "Box B"), p = c(0.45, 0.22))''',
    '''ggplot(study, aes(bin, p)) + geom_col(fill = "#3B5C73") + theme_gray() +
  labs(title = "Dry fraction", subtitle = "After drying", caption = "n = 2") +
  theme(plot.title = element_text(hjust = 0.5))''',
    [("fig.texts_2","text","Trial 1\nTrial 2"),("fig.texts_1","color","#80234D")],
    description="居中标题、副标题、两行图注")
add("11", '''d <- data.frame(line = c("control", "irradiated", "heated"), abundance = c(14, 17, 5))''',
    '''ggplot(d, aes(line, abundance)) + geom_col(width = 0.5, fill = "steelblue") +
  theme_light() + labs(title = "Extracts", x = "Treatment", y = "Count")''',
    size=[7.5,3.25], description="宽图 7.5 × 3.25 英寸")
add("12", '''d <- data.frame(cycle = c("I", "II", "III", "IV", "V"), amp = c(21, 15, 19, 24, 18))''',
    '''ggplot(d, aes(cycle, amp)) + geom_col(width = 0.75, fill = "#6B63B2") +
  theme_classic() + labs(title = "Signal")''',size=[3.5,6],description="竖图 3.5 × 6 英寸")
add("13", '''xy <- data.frame(q = 1:4, v = c(2, 1, 7, 4))''',
    '''ggplot(xy, aes(q, v)) + geom_line()''',description="折线")
add("14", '''d <- data.frame(station = c("A1", "A2"), y = c(6, 3))''',
    '''ggplot(d, aes(station, y)) + geom_col() + geom_point()''',description="柱与点叠加")
add("15", '''p <- data.frame(t = rep(c("AM", "PM"), 2), g = rep(c("slow", "fast"), each = 2), v = c(13, 16, 7, 8))''',
    '''ggplot(p, aes(t, v, fill = g)) + geom_col(position = "stack")''',description="两组堆叠")
add("16", '''d <- data.frame(batch = c("blue", "red", "green"), voltage = c(4, 8, 6))''',
    '''ggplot(d, aes(batch, voltage)) + geom_col(width = 0.66) + coord_flip()''',description="翻转坐标")
add("17", '''d <- data.frame(batch = c("A", "B", "C"), copies = c(100, 30, 10))''',
    '''ggplot(d, aes(batch, copies)) + geom_col(width = 0.52) + scale_y_log10()''',description="对数纵轴")
add("18", '''d <- data.frame(x = c("hot", "cold", "warm"), y = c(6, 2, 8), a = c("L", "R", "L"))''',
    '''ggplot(d, aes(x, y, fill = a)) + geom_col() + theme(legend.position = "bottom")''',
    description="底部图例")
add("19", '''d <- data.frame(group = c("East", "West"), v = c(2, 5))''',
    '''ggplot(d, aes(group, v)) + geom_col() + facet_wrap(~ group)''',description="分面")
add("20", '''d <- data.frame(m = c("K", "L"), n = c(11, 7))''',
    '''ggplot(d, aes(m, n)) + geom_col(fill = "#677C53")''', end="fig",description="末行不调用 print")
add("21", '''d <- data.frame(key = c(5, 7, 9), rate = c(0.4, 0.7, 0.1))''',
    '''ggplot(d, aes(key, rate)) + geom_col(width = 0.5)''',description="连续横轴")
add("22", '''d <- data.frame(arm = rep(c("wet", "dry"), 2), cut = rep(c("x", "y"), each = 2), signal = c(8, 3, 4, 5))''',
    '''ggplot(d, aes(arm, signal, fill = cut)) + geom_col(position = "fill") + facet_wrap(~cut)''',description="百分比堆叠与分面同时出现，核对首个拒绝")
print(len(list(root.iterdir())),"new independent inputs")
