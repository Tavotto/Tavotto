# 只改该层的绘制参数。外框和横杠共用原始颜色时也能分别修改。
tavotto_range <- function(plot, layer, part, field, value) {
  force(part); force(field); force(value)
  prepare <- function(item) {
    if (part == "data") return(item)
    params <- item$geom_params
    params[[part]][[field]] <- value
    ggplot2::ggproto(NULL, item, geom_params = params)
  }
  paint <- function(data, original, built) {
    if (part == "data") data[[field]] <- value
    data
  }
  tavotto_layer(plot, layer, paint, prepare)
}
