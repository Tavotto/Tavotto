suppressPackageStartupMessages(library(ggplot2))
p <- ggplot() + annotate("text",x=2,y=3,label="Early",colour="#265568",
                          size=6,fontface="bold.italic",hjust=.2,angle=-12) +
  xlim(0,4) + ylim(0,4) + theme_minimal()
print(p)
