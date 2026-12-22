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

//!
//! **出错细节**（TVD-T56B）：类别行之后的 `TAVOTTO_STARTUP_ERROR_DETAIL=<异常类型>,<winerror>,<errno>,<模块>` 解析成 [`Detail`]。
//! 异常类型是闭集、错误号有上限、模块只认 Tavotto 自家模块名的形状；任何一项不合就整行不要。

use serde::Serialize;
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

pub const DETAIL_PREFIX: &str = "TAVOTTO_STARTUP_ERROR_DETAIL=";
pub const DETAIL_EMPTY: &str = "-";
pub const OS_ERROR_MAX: u32 = 99_999;
/// 与 Python 侧 `startupphase.EXCEPTION_NAMES` 同序。
pub const EXCEPTIONS: &[&str] = &[
    "Exception",
    "ArithmeticError",
    "AssertionError",
    "AttributeError",
    "BlockingIOError",
    "BrokenPipeError",
    "BufferError",
    "ConnectionError",
    "EOFError",
    "FileExistsError",
    "FileNotFoundError",
    "ImportError",
    "IndexError",
    "IsADirectoryError",
    "KeyError",
    "LookupError",
    "MemoryError",
    "ModuleNotFoundError",
    "NameError",
    "NotADirectoryError",
    "NotImplementedError",
    "OSError",
    "PermissionError",
    "RecursionError",
    "RuntimeError",
    "SyntaxError",
    "SystemError",
    "TimeoutError",
    "TypeError",
    "UnicodeDecodeError",
    "UnicodeEncodeError",
    "UnicodeError",
    "ValueError",
];

/// 出错细节。字段私有、只能由 [`parse_detail`] 造出来：进报告的值不可能绕过形状检查。
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Detail {
    exception: &'static str,
    winerror: Option<u32>,
    errno: Option<u32>,
    module: Option<String>,
}

/// golden 的 `module_pattern`：`tavotto` 后跟至多 5 段 `.[a-z_][a-z0-9_]{0,39}`。
fn own_module(name: &str) -> bool {
    let mut parts = name.split('.');
    parts.next() == Some("tavotto")
        && parts.clone().count() <= 5
        && parts.all(|p| {
            p.len() <= 40
                && p.starts_with(|c: char| c.is_ascii_lowercase() || c == '_')
                && p.bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
        })
}

/// `-` → `Some(None)`；合法的数 → `Some(Some(n))`；别的 → `None`（整行不要）。
fn os_error(text: &str) -> Option<Option<u32>> {
    if text == DETAIL_EMPTY {
        return Some(None);
    }
    if text.is_empty() || !text.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    text.parse().ok().filter(|n| *n <= OS_ERROR_MAX).map(Some)
}

impl Detail {
    /// Tavotto 自家模块抛的「文件找不到」（TVD-EDXB：安装不完整，导入期要读的包内数据文件不在）。
    pub fn own_file_not_found(&self) -> bool {
        self.exception == "FileNotFoundError" && self.module.is_some()
    }
}

/// 前缀之后的那一段 → [`Detail`]。
pub fn parse_detail(text: &str) -> Option<Detail> {
    let parts: Vec<&str> = text.split(',').collect();
    let [exception, winerror, errno, module] = parts[..] else {
        return None;
    };
    Some(Detail {
        exception: EXCEPTIONS.iter().find(|e| **e == exception)?,
        winerror: os_error(winerror)?,
        errno: os_error(errno)?,
        module: match module {
            DETAIL_EMPTY => None,
            m if own_module(m) => Some(m.to_string()),
            _ => return None,
        },
    })
}

/// 这个平台上的 sidecar 会不会写出错类别（钩子只装在 Windows 冻结产物里）。
pub const fn collected_here() -> bool {
    cfg!(windows)
}

/// 报告里允许出现的值：[`KINDS`] 加 [`NONE`]。
pub fn is_known(value: &str) -> bool {
    value == NONE || KINDS.contains(&value)
}

/// 日志文本 → 最后一个合法类别（没有则 [`NONE`]）与**紧随它**的出错细节。新的类别行把旧细节作废：两者必须说的是同一次异常。
pub fn last_error(text: &str) -> (&'static str, Option<Detail>) {
    let mut found = NONE;
    let mut detail = None;
    for line in text.lines() {
        if let Some(name) = line.trim_end().strip_prefix(MARKER_PREFIX) {
            if let Some(k) = KINDS.iter().find(|k| **k == name) {
                found = k;
                detail = None;
            }
        } else if let Some(rest) = line.trim_end().strip_prefix(DETAIL_PREFIX) {
            if found != NONE && detail.is_none() {
                detail = parse_detail(rest);
            }
        }
    }
    (found, detail)
}

/// 读 `path` 里 `start` 之后新增的部分（与启动阶段同一份读法与上限），取最后一个合法类别与它的细节。读不了 → [`NONE`]。
pub fn from_log(path: &Path, start: u64) -> (&'static str, Option<Detail>) {
    super::startup_phase::new_tail(path, start).map_or((NONE, None), |text| last_error(&text))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn last_kind(text: &str) -> &'static str {
        last_error(text).0
    }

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
        assert_eq!(from_log(&p, start).0, NONE);
        let mut data = std::fs::read(&p).unwrap();
        data.extend_from_slice(b"\nTAVOTTO_STARTUP_PHASE=interpreter\n");
        data.extend_from_slice(marker("module_missing").as_bytes());
        std::fs::write(&p, data).unwrap();
        assert_eq!(from_log(&p, start).0, "module_missing");
        assert_eq!(from_log(&d.join("nope.log"), 0), (NONE, None));
    }

    #[test]
    fn the_detail_is_the_golden_pair_and_anything_off_shape_is_dropped() {
        let g: serde_json::Value = serde_json::from_str(include_str!(
            "../../../tests/golden/desktop_startup_error.json"
        ))
        .unwrap();
        assert_eq!(g["detail_prefix"], DETAIL_PREFIX);
        assert_eq!(g["detail_empty"], DETAIL_EMPTY);
        assert_eq!(g["os_error_max"], OS_ERROR_MAX);
        assert_eq!(g["exceptions"], serde_json::json!(EXCEPTIONS));
        let vectors = g["detail_vectors"].as_array().unwrap();
        assert!(vectors.len() > 5);
        for v in vectors {
            let got = parse_detail(v["line"].as_str().unwrap());
            assert_eq!(serde_json::to_value(&got).unwrap(), v["detail"], "{v}");
        }
        let seg = "a".repeat(40);
        assert!(own_module(&format!("tavotto.{seg}")));
        assert!(!own_module(&format!("tavotto.{seg}a")));
        assert!(own_module("tavotto.a.b.c.d.e") && !own_module("tavotto.a.b.c.d.e.f"));
        assert!(!own_module("tavotto.9a") && !own_module("tavotto.A"));
    }

    #[test]
    fn the_detail_belongs_to_the_last_kind() {
        let detail = |s: &str| format!("\n{DETAIL_PREFIX}{s}\n");
        let old = detail("ValueError,-,-,tavotto.app");
        assert_eq!(last_error(&old), (NONE, None), "没有类别的细节不算");
        let one = format!("{}{old}", marker("other"));
        let (kind, got) = last_error(&one);
        assert_eq!((kind, got.unwrap().exception), ("other", "ValueError"));
        // 钩子兜底只写类别：不许把上一次的细节安在它头上
        let fallback = format!("{one}{}", marker("other"));
        assert_eq!(last_error(&fallback), ("other", None));
    }
}
