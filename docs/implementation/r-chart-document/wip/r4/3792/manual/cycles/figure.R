library(ggplot2)
d <- data.frame(visit=c(1,2,3,4,6,7,8,9),mass=c(2.3,2.6,2.7,3.2,2.9,4.1,4.5,5))
p <- ggplot(d, aes(visit,mass)) + geom_point(size=3.1,colour="#1B687A") +
  scale_x_continuous(name="Visit",breaks=1:9,sec.axis=sec_axis(~ . * 7,name="Day")) +
  scale_y_continuous(name="Load, kg",sec.axis=sec_axis(~ . * 1000,name="Load, g")) +
  theme_bw() + theme(axis.title.x.top=element_text(face="italic"),
                     axis.title.y.right=element_text(face="bold.italic"),
                     axis.text.y.right=element_text(face="italic"),
                     axis.text.y.left=element_text(face="bold"),
                     axis.text.x.bottom=element_text(face="bold.italic"))
pdf.options(width = 6.65, height = 3.8)
print(p)
