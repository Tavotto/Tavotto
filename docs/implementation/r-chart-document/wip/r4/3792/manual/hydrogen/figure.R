library(ggplot2)
d <- data.frame(n=1:8, mol=c(.021,.11,.029,.8,1.3,0.86,5,34))
p <- ggplot(d,aes(n,mol))+geom_point(size=2.8,colour="#215A78")+
  scale_y_log10(name="Concentration (mM)",sec.axis=sec_axis(~.*1000,name="μM",breaks=c(50,500,5000,25000)))+
  labs(x="Observation",title="Hydrogen") + theme_light() +
  theme(axis.text.y.right=element_text(angle=18,hjust=0,vjust=.75))
pdf.options(width = 6.1, height = 3.4)
print(p)
