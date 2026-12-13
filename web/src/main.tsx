/**
 * 主入口只做分流（ADR 0229 §2）：
 * - `/?stage=1`：新手引导右侧的舞台（同源 iframe）。`onboardingStage/entry` 先同步装隔离层、再动态加载舞台；
 * - 其余：应用本身（`appMain.tsx`）。
 * 两边都是动态加载：正常打开应用时，舞台的代码与夹具一个字节都不下载；舞台里也不会先求值应用入口的副作用
 * （会话交换、遥测、桌面菜单……）。
 */
// 全局样式随入口本身链接在 index.html 上（应用与舞台都用它，首帧之前就位；只是 CSS，不求值任何应用模块）
import './index.css'

if (new URLSearchParams(window.location.search).get('stage') === '1') void import('./onboardingStage/entry')
// 应用入口或它依赖的任一分块加载失败：交给 index.html 的开机看门狗（静默重载一次，仍不行就给一句话 +「重新加载」），
// 不留一整窗白屏
else import('./appMain').catch(() => window.__tavottoBoot?.fail())
