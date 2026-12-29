# ggplot2 对象 → 图形配方（docs/figure-recipe-contract.md）。
# 用法：Rscript ggplot_recipe.R <脚本> <对象名> <宽pt> <高pt> <输出目录>；写出 recipe.json 与参照图 reference.svg（有 rsvg-convert 时另出 800 dpi 的 reference.png）。
# 本文件只做装配；三部分各在自己的文件里，共用函数放 ggplot_common.R。
local({
  args <- commandArgs(trailingOnly = TRUE)
  here <- dirname(normalizePath(sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1])))
  env <- new.env(parent = globalenv())
  for (part in c("common", "panels", "marks", "guides")) sys.source(file.path(here, sprintf("ggplot_%s.R", part)), env)
  user <- new.env(parent = globalenv())
  sys.source(args[1], user, chdir = TRUE)
  plot <- get(args[2], user)
  env$write_recipe(plot, as.numeric(args[3:4]), args[5], reference = TRUE)
})
