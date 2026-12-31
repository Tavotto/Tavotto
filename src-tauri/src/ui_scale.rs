//! 界面大小（设置 › 通用 › 界面大小）：主窗口整页缩放。
//!
//! 档位是闭集，与 `web/src/lib/uiScale.ts` 的 `UI_SCALES` 严格同源（`tests/test_desktop_ui_scale.py`）。
//! 偏好存在页面那边；壳不落盘，页面每次开机来要一次。

/// 允许的档位（百分比）。
pub const UI_SCALES: [u32; 3] = [100, 110, 125];

/// 百分比 → WebView 倍率；不在档位里 = `None`（页面传什么都不能把窗口缩到用不了）。
pub fn factor(percent: u32) -> Option<f64> {
    UI_SCALES
        .contains(&percent)
        .then(|| f64::from(percent) / 100.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_listed_steps_are_accepted() {
        assert_eq!(factor(100), Some(1.0));
        assert_eq!(factor(110), Some(1.1));
        assert_eq!(factor(125), Some(1.25));
        for bad in [0, 99, 101, 150, 500, u32::MAX] {
            assert_eq!(factor(bad), None, "{bad}");
        }
    }
}
