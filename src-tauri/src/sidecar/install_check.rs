//! 引擎起来了却没握手（提前退出 / 超时）时，安装目录里的文件还在不在、能不能读（TVD-MHQJ）。
//!
//! Windows Lab 实测（0.21.2）：杀软隔离或锁住 `_internal` 里一个 `.pyd`，PyInstaller 在我们的入口之前就导入失败，
//! 日志里没有任何启动阶段标记；[`super::probe_install_files`] 的三个布尔值照样全是真。所以构建时在 sidecar 目录
//! 写一份文件清单（[`MANIFEST_NAME`]），失败后逐项核对：
//! - 有文件不在 → [`MISSING`]（被隔离 / 安装不完整）；
//! - 都在但有打不开读的 → [`UNREADABLE`]（被锁 / 被拒绝访问）；
//! - 都在都能读，但带摘要的数据文件内容对不上 → [`CORRUPTED`]（TVD-T56B：坏了的 JSON 让引擎在导入期崩溃，在不在、能不能读都看不出来）；
//! - 都在都能读、摘要都对得上 → [`INTACT`]；
//! - 清单本身不在、引擎（exe + `_internal`）却在 → [`MISSING`]（TVD-EDXB：正式安装包都带清单，安装没展开完整时它和别的文件一起丢）；
//! - 清单不在且旁边也没有引擎、清单读不了、写坏了、核对超时 → [`UNKNOWN`]。
//!
//! exe / dll 只核在不在、能不能打开读一个字节：签名会改它们的字节。构建时签名不改的那几类（启动期引擎要读的）在路径后带 TAB + sha256。
//! 只回闭集值，不带路径。
//! 清单格式是与构建脚本的严格同源对：两侧各读 `tests/golden/desktop_install_manifest.json`。

use sha2::{Digest, Sha256};
use std::io::Read;
use std::path::{Component, Path};
use std::time::{Duration, Instant};

pub const MANIFEST_NAME: &str = "install-files.txt";
pub const HEADER: &str = "# tavotto-install-files v2";
pub const INTACT: &str = "intact";
pub const MISSING: &str = "missing";
pub const UNREADABLE: &str = "unreadable";
/// 在、能读，内容和构建时记下的不一样。
pub const CORRUPTED: &str = "corrupted";
pub const UNKNOWN: &str = "unknown";
/// 报告里允许出现的值。
pub const CHECKS: &[&str] = &[INTACT, MISSING, UNREADABLE, CORRUPTED, UNKNOWN];
/// 核对的时间上限：Lab 上 5167 个文件全打开读一遍 1.15 s（Defender 开）；超了就不下结论。
pub const BUDGET: Duration = Duration::from_secs(10);

pub fn is_known(value: &str) -> bool {
    CHECKS.contains(&value)
}

/// 清单里的一行是不是一个老老实实的相对路径（不许绝对路径、`..`、盘符、反斜杠）。
fn plain_relative(line: &str) -> bool {
    !line.is_empty()
        && !line.contains('\\')
        && !line.contains(':')
        && Path::new(line)
            .components()
            .all(|c| matches!(c, Component::Normal(_)))
}

/// 清单一行 → （相对路径，内容摘要）。摘要在就必须是 64 位小写十六进制；不合形状 → `None`。
fn parse_line(line: &str) -> Option<(&str, Option<&str>)> {
    let (rel, digest) = match line.split_once('\t') {
        Some((rel, d)) => (rel, Some(d)),
        None => (line, None),
    };
    let digest_ok = digest.is_none_or(|d| {
        d.len() == 64
            && d.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    });
    (plain_relative(rel) && digest_ok).then_some((rel, digest))
}

/// The report keeps its closed vocabulary. The rescue page can distinguish a
/// sharing violation locally, without retaining the file path or raw message.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Inspection {
    pub verdict: &'static str,
    pub in_use: bool,
}

impl Inspection {
    pub const NOT_CHECKED: Self = Self {
        verdict: UNKNOWN,
        in_use: false,
    };
    pub fn from_result(result: std::io::Result<&'static str>, windows: bool) -> Self {
        match result {
            Ok(verdict) => Self {
                verdict,
                in_use: false,
            },
            Err(e) => Self {
                verdict: UNREADABLE,
                in_use: windows
                    && crate::rescue::spawn_error_kind(e.raw_os_error(), e.kind(), true)
                        == "file_in_use",
            },
        }
    }
}

/// `dir` 像一份装好的引擎：可执行文件与 `_internal` 都在。清单不在时只有这样才算「安装缺了清单」；
/// 开发构建、路径不对的目录里本来就没有清单，说明不了什么。
fn engine_present(dir: &Path) -> bool {
    dir.join(super::bundled_exe_name()).is_file() && dir.join("_internal").is_dir()
}

/// 核对 `dir`（sidecar 目录）。`budget` 是总时间上限。
pub fn check(dir: &Path, budget: Duration) -> Inspection {
    Inspection::from_result(inspect(dir, budget), cfg!(windows))
}

fn inspect(dir: &Path, budget: Duration) -> std::io::Result<&'static str> {
    let started = Instant::now();
    let text = match std::fs::read_to_string(dir.join(MANIFEST_NAME)) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound && engine_present(dir) => {
            return Ok(MISSING)
        }
        Err(_) => return Ok(UNKNOWN),
    };
    let mut lines = text.lines();
    if lines.next().map(str::trim_end) != Some(HEADER) {
        return Ok(UNKNOWN);
    }
    let mut entries = Vec::new();
    for line in lines {
        // 不用 trim_end：它会吃掉 TAB，把「摘要被截没了」的一行当成没带摘要
        let line = line.trim_end_matches(['\r', ' ']);
        if line.is_empty() {
            continue;
        }
        let Some((rel, digest)) = parse_line(line) else {
            return Ok(UNKNOWN);
        };
        entries.push((dir.join(rel), digest));
    }
    if entries.is_empty() {
        return Ok(UNKNOWN);
    }
    // 先只看在不在（便宜）：有缺就是 missing，不必再逐个打开
    let mut denied = None;
    for (p, _) in &entries {
        if started.elapsed() > budget {
            return Ok(UNKNOWN);
        }
        match std::fs::metadata(p) {
            Ok(m) if m.is_file() => {}
            Ok(_) => return Ok(MISSING),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(MISSING),
            Err(error) => denied = Some(error),
        }
    }
    if let Some(error) = denied {
        return Err(error);
    }
    let mut buf = [0u8; 1];
    for (p, _) in &entries {
        if started.elapsed() > budget {
            return Ok(UNKNOWN);
        }
        let _ = std::fs::File::open(p)?.read(&mut buf)?;
    }
    // 最后才比内容：前两步的结论（缺 / 读不了）更具体，正文也不同
    for (p, digest) in &entries {
        let Some(want) = digest else { continue };
        if started.elapsed() > budget {
            return Ok(UNKNOWN);
        }
        let bytes = std::fs::read(p)?;
        let got: String = Sha256::digest(&bytes)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        if got != *want {
            return Ok(CORRUPTED);
        }
    }
    Ok(INTACT)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!(
            "tavotto-instcheck-{tag}-{}-{:08x}",
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(d.join("_internal").join("pkg")).unwrap();
        d
    }

    fn install(dir: &Path, files: &[&str]) {
        let mut text = format!("{HEADER}\n");
        for f in files {
            std::fs::write(dir.join(f), b"x").unwrap();
            text.push_str(f);
            text.push('\n');
        }
        std::fs::write(dir.join(MANIFEST_NAME), text).unwrap();
    }

    const FILES: &[&str] = &["Tavotto.exe", "_internal/a.dll", "_internal/pkg/_b.pyd"];

    #[test]
    fn manifest_is_the_golden_pair() {
        let g: serde_json::Value = serde_json::from_str(include_str!(
            "../../../tests/golden/desktop_install_manifest.json"
        ))
        .unwrap();
        assert_eq!(g["file_name"], MANIFEST_NAME);
        assert_eq!(g["header"], HEADER);
        let want: Vec<&str> = g["checks"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(CHECKS, want.as_slice());
        // 构建侧按 golden 写出的那一行，壳读得懂，且摘要算法相同
        let line = g["digest_vector"]["line"].as_str().unwrap();
        let (rel, digest) = parse_line(line).unwrap();
        assert!(digest.is_some());
        let d = scratch("vec");
        std::fs::create_dir_all(d.join("_internal/tavotto")).unwrap();
        std::fs::write(d.join(rel), g["digest_vector"]["content"].as_str().unwrap()).unwrap();
        std::fs::write(d.join(MANIFEST_NAME), format!("{HEADER}\n{line}\n")).unwrap();
        assert_eq!(check(&d, BUDGET).verdict, INTACT);
    }

    /// TVD-T56B：内容坏了（清零 / 截断）但在、也读得了 → corrupted；缺与读不了优先；没带摘要的二进制不比内容。
    #[test]
    fn a_data_file_whose_content_changed_is_corrupted() {
        let digest: String = Sha256::digest(b"{}")
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        for bad in [&b"\0\0"[..], b"", b"{"] {
            let d = scratch("bad-content");
            install(&d, FILES);
            let mani = d.join(MANIFEST_NAME);
            let text = std::fs::read_to_string(&mani).unwrap();
            std::fs::write(&mani, format!("{text}_internal/pkg/c.json\t{digest}\n")).unwrap();
            let json = d.join("_internal/pkg/c.json");
            std::fs::write(&json, b"{}").unwrap();
            assert_eq!(check(&d, BUDGET).verdict, INTACT);
            std::fs::write(d.join("_internal/a.dll"), b"signed later").unwrap();
            assert_eq!(check(&d, BUDGET).verdict, INTACT, "签名改过的二进制不算坏");
            std::fs::write(&json, bad).unwrap();
            assert_eq!(check(&d, BUDGET).verdict, CORRUPTED);
            std::fs::remove_file(d.join("Tavotto.exe")).unwrap();
            assert_eq!(check(&d, BUDGET).verdict, MISSING, "缺文件优先");
        }
    }

    #[test]
    fn a_malformed_digest_makes_the_manifest_unknown() {
        for bad in ["", "abc", &"g".repeat(64), &"A".repeat(64), &"a".repeat(65)] {
            let d = scratch("bad-digest");
            std::fs::write(d.join("Tavotto.exe"), b"x").unwrap();
            let text = format!("{HEADER}\nTavotto.exe\t{bad}\n");
            std::fs::write(d.join(MANIFEST_NAME), text).unwrap();
            assert_eq!(check(&d, BUDGET).verdict, UNKNOWN, "{bad:?}");
        }
    }

    #[test]
    fn a_complete_install_is_intact() {
        let d = scratch("ok");
        install(&d, FILES);
        assert_eq!(check(&d, BUDGET).verdict, INTACT);
    }

    #[test]
    fn a_quarantined_file_is_missing() {
        let d = scratch("gone");
        install(&d, FILES);
        std::fs::remove_file(d.join("_internal/pkg/_b.pyd")).unwrap();
        assert_eq!(check(&d, BUDGET).verdict, MISSING);
    }

    #[test]
    fn a_directory_where_a_file_should_be_is_missing() {
        let d = scratch("dir");
        install(&d, FILES);
        std::fs::remove_file(d.join("_internal/a.dll")).unwrap();
        std::fs::create_dir(d.join("_internal/a.dll")).unwrap();
        assert_eq!(check(&d, BUDGET).verdict, MISSING);
    }

    #[cfg(windows)]
    #[test]
    fn spawn_install_check_identifies_a_busy_extension_and_still_prioritizes_missing_files() {
        use crate::sidecar::tests::lock_test_copy;
        let d = scratch("busy");
        install(&d, FILES);
        let handle = lock_test_copy(&d.join(FILES[2]), std::thread::sleep).unwrap();
        let result = check(&d, BUDGET);
        assert_eq!((result.verdict, result.in_use), (UNREADABLE, true));
        let exe = d.join(FILES[0]);
        std::fs::remove_file(&exe).unwrap();
        let result = check(&d, BUDGET);
        assert_eq!((result.verdict, result.in_use), (MISSING, false));
        drop(handle);
        std::fs::write(exe, b"x").unwrap();
        let result = check(&d, BUDGET);
        assert_eq!((result.verdict, result.in_use), (INTACT, false));
        std::fs::remove_dir_all(d).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_locked_file_is_unreadable() {
        use std::os::unix::fs::PermissionsExt;
        let d = scratch("locked");
        install(&d, FILES);
        let p = d.join("_internal/a.dll");
        std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o000)).unwrap();
        // root 不受权限位约束：那种环境下这条判据测不了
        if std::fs::File::open(&p).is_ok() {
            return;
        }
        assert_eq!(check(&d, BUDGET).verdict, UNREADABLE);
        std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o644)).unwrap();
    }

    #[test]
    fn missing_wins_over_unreadable_and_no_manifest_is_unknown() {
        let d = scratch("nomani");
        assert_eq!(check(&d, BUDGET).verdict, UNKNOWN);
        std::fs::write(d.join(MANIFEST_NAME), "not the header\nTavotto.exe\n").unwrap();
        assert_eq!(check(&d, BUDGET).verdict, UNKNOWN, "wrong header");
        std::fs::write(d.join(MANIFEST_NAME), format!("{HEADER}\n")).unwrap();
        assert_eq!(check(&d, BUDGET).verdict, UNKNOWN, "empty list");
    }

    #[test]
    fn a_lost_manifest_next_to_the_engine_is_missing() {
        // TVD-EDXB：安装没展开完整，清单和后面的数据文件一起不在，引擎本身却在。正式安装包都带清单，
        // 它不在就是安装不完整；没有引擎的目录（开发构建、路径不对）仍说明不了什么。
        let d = scratch("lostmani");
        std::fs::write(d.join(super::super::bundled_exe_name()), b"x").unwrap();
        assert_eq!(check(&d, BUDGET).verdict, MISSING);
        // 清单在但读不了（这里是同名目录）不是「丢了」
        std::fs::create_dir(d.join(MANIFEST_NAME)).unwrap();
        assert_eq!(check(&d, BUDGET).verdict, UNKNOWN);
        // 有 exe 没有 _internal：不像一份安装，不下结论
        let e = std::env::temp_dir().join(format!(
            "tavotto-instcheck-noint-{}-{:08x}",
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(&e).unwrap();
        std::fs::write(e.join(super::super::bundled_exe_name()), b"x").unwrap();
        assert_eq!(check(&e, BUDGET).verdict, UNKNOWN);
    }

    #[test]
    fn paths_that_leave_the_sidecar_dir_make_the_manifest_unknown() {
        for bad in ["../x", "/etc/passwd", "C:/x", "a\\b", "a/../../b"] {
            let d = scratch("bad");
            std::fs::write(d.join(MANIFEST_NAME), format!("{HEADER}\n{bad}\n")).unwrap();
            assert_eq!(check(&d, BUDGET).verdict, UNKNOWN, "{bad}");
        }
    }

    #[test]
    fn running_out_of_budget_is_unknown() {
        let d = scratch("slow");
        install(&d, FILES);
        assert_eq!(check(&d, Duration::ZERO).verdict, UNKNOWN);
    }
}
