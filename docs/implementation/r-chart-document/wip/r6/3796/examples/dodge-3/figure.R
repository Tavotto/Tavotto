suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(k=rep(c("wet","dry"),each=12),a=rep(c("A","B"),12),
  v=c(-1,-1,-1,-1,0,0,1,1,1,1,5,5,2,2,2,2,3,3,3,3,3,3,4,4))
p <- ggplot(d,aes(k,v)) +
    geom_violin(aes(group=interaction(k,a)),fill="#F3E8D9",colour="#8D7454",position=position_dodge(.8)) +
    geom_point(aes(colour=a),position=position_dodge(.8),size=3.4) +
    coord_flip()+theme_minimal() +labs(y="Yield",x="Soil")
print(p)
