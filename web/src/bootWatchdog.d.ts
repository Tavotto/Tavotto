/**
 * index.html 里开机看门狗挂在 window 上的两个出口（只有类型，没有运行时代码：入口 main.tsx 不能为它
 * 多 import 一个模块——看门狗要兜的正是「分块加载失败」）。舞台（`/?stage=1`）不装，所以是可选的。
 */
interface Window {
  __tavottoBoot?: { fail(): void; done(): void }
}
