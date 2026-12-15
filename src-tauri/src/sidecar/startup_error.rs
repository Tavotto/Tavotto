//! 握手前 sidecar 以未处理异常退出时的出错类别（TVD-3HE6）：从 `sidecar.log` **本次新增**的部分里取最后一个出错类别标记。
//!
//! Windows 冻结产物的运行时钩子（`packaging/rthooks/pyi_rth_tavotto_no_crash_dialog.py`）在写堆栈之前调
//! `startupphase.mark_error`，往 fd 2（壳重定向的 `sidecar.log`）写独占一行的 `TAVOTTO_STARTUP_ERROR=<类别>`。
//! 堆栈本身在入口改道之后进 app.log，不进最小诊断包；这里只认闭集 [`KINDS`]：
//! - 找到合法标记 → 最后一个；
//! - 一个都没有 → [`NONE`]：这次退出没有 Python 层面的未处理异常（多半是被外部结束，如安全软件）。
//!
//! 只认完整的一行、且类别在闭集里：日志里别的文本（含异常原文、路径）都不会流进报告。闭集与标记格式是与 Python 一侧的
//! 严格同源对：两侧各读 `tests/golden/desktop_startup_error.json`。钩子只装在 Windows 冻结产物里，所以壳也只在 Windows 上读
//! （[`collected_here`]）：别的平台「没有标记」说明不了任何事。

use std::path::Path;

pub const MARKER_PREFIX: &str = "TAVOTTO_STARTUP_ERROR=";
/// 与 Python 侧 `startupphase.ERROR_KINDS` 同序。
pub const KINDS: &[&str] = &[
    "os_policy",
    "module_missing",
    "dll_load",
    "permission",
    "other",
];
pub const OS_POLICY: &str = "os_policy";
pub const MODULE_MISSING: &str = "module_missing";
pub const DLL_LOAD: &str = "dll_load";
/// 本次新增部分里没有任何合法标记。
pub const NONE: &str = "none";

/// 这个平台上的 sidecar 会不会写出错类别（钩子只装在 Windows 冻结产物里）。
pub const fn collected_here() -> bool {
    cfg!(windows)
}

/// 报告里允许出现的值：[`KINDS`] 加 [`NONE`]。
pub fn is_known(value: &str) -> bool {
    value == NONE || KINDS.contains(&value)
}

/// 日志文本 → 最后一个合法类别；没有则 [`NONE`]。
pub fn last_kind(text: &str) -> &'static str {
    let mut found = NONE;
    for line in text.lines() {
        if let Some(name) = line.trim_end().strip_prefix(MARKER_PREFIX) {
            if let Some(k) = KINDS.iter().find(|k| **k == name) {
                found = k;
            }
        }
    }
    found
}

/// 读 `path` 里 `start` 之后新增的部分（与启动阶段同一份读法与上限），取最后一个合法类别。读不了 → [`NONE`]。
pub fn from_log(path: &Path, start: u64) -> &'static str {
    super::startup_phase::new_tail(path, start).map_or(NONE, |text| last_kind(&text))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn marker(k: &str) -> String {
        format!("\n{MARKER_PREFIX}{k}\n")
    }

    #[test]
    fn kinds_are_the_golden_pair() {
        let g: serde_json::Value = serde_json::from_str(include_str!(
            "../../../tests/golden/desktop_startup_error.json"
        ))
        .unwrap();
        assert_eq!(g["marker_prefix"], MARKER_PREFIX);
        assert_eq!(g["none_value"], NONE);
        let want: Vec<&str> = g["kinds"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(KINDS, want.as_slice());
        assert!(!KINDS.contains(&NONE));
        for k in [OS_POLICY, MODULE_MISSING, DLL_LOAD] {
            assert!(KINDS.contains(&k), "{k}");
        }
    }

    #[test]
    fn the_last_valid_marker_wins_and_anything_else_is_ignored() {
        assert_eq!(last_kind(""), NONE);
        assert_eq!(
            last_kind("Traceback (most recent call last):\nValueError: x\n"),
            NONE
        );
        let text = format!(
            "{}{}TAVOTTO_STARTUP_ERROR=C:/Users/x/secret.pyd\n{}TAVOTTO_STARTUP_ERROR=other extra\n",
            marker("permission"),
            marker("bogus"),
            "x TAVOTTO_STARTUP_ERROR=dll_load\n"
        );
        assert_eq!(last_kind(&text), "permission");
        assert_eq!(
            last_kind("TAVOTTO_STARTUP_ERROR=os_policy\r\n"),
            "os_policy"
        );
        // 启动阶段标记不算出错类别
        assert_eq!(last_kind("TAVOTTO_STARTUP_PHASE=interpreter\n"), NONE);
        assert!(is_known("none") && is_known("other") && !is_known("bogus") && !is_known(""));
    }

    #[test]
    fn only_what_this_launch_appended_counts() {
        let d = std::env::temp_dir().join(format!(
            "tavotto-starterr-{}-{:08x}",
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(&d).unwrap();
        let p = d.join("sidecar.log");
        std::fs::write(&p, marker("dll_load")).unwrap(); // 上一次启动留下的
        let start = super::super::startup_phase::log_len(&p);
        assert_eq!(from_log(&p, start), NONE);
        let mut data = std::fs::read(&p).unwrap();
        data.extend_from_slice(b"\nTAVOTTO_STARTUP_PHASE=interpreter\n");
        data.extend_from_slice(marker("module_missing").as_bytes());
        std::fs::write(&p, data).unwrap();
        assert_eq!(from_log(&p, start), "module_missing");
        assert_eq!(from_log(&d.join("nope.log"), 0), NONE);
    }
}
