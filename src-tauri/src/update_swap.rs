//! 差异更新换文件之后的收尾（ADR 0258 第五节，只有 Windows 会走到）。
//!
//! 小安装程序（`windows/installer.nsi` 的 `TAVOTTO_SWAP` 一支）在安装目录的 `.tu` 里留记号：
//! * `swapping`：动过手、还没做完。最糟的时刻是旧引擎目录已挪走、新的还没放进来——主程序打得开、项目打不开。
//!   壳一启动就再运行一次 `.tu` 里留着的小安装程序，重跑从任何一步都接得上；
//! * `failed`：换不上、已退回旧版。清掉暂存，这一版改走整包；
//! * 都没有：下好了却没装（比如直接关机），清掉即可，下次重新下。
//!
//! 与差异更新的开关无关：换到一半时主程序可能已经是新版，新版即使关着开关也要把剩下的做完。

use std::path::{Path, PathBuf};

use crate::update_delta::SETUP;
#[cfg(any(windows, test))]
use crate::update_delta::WORK_DIR;

/// 接着装最多试几次：一直不成就照常启动，由救援页引导重新安装，不能让应用反复弹安装进度
#[cfg(any(windows, test))]
const MAX_RESUMES: usize = 3;
const SKIP_FILE: &str = "update-delta-skip";

#[derive(Debug, PartialEq, Eq)]
enum Left {
    Nothing,
    Resume,
    /// 退回了旧版：清掉，并记住这一版
    Failed,
    Junk,
}

fn left_behind(work: &Path) -> Left {
    if !work.is_dir() {
        Left::Nothing
    } else if work.join("swapping").exists() {
        // 小安装程序已不在 = 已走到最后的清理，新版是完整的
        if work.join(SETUP).exists() {
            Left::Resume
        } else {
            Left::Junk
        }
    } else if work.join("failed").exists() {
        Left::Failed
    } else {
        Left::Junk
    }
}

/// 记一次「接着装」，回这是不是还在次数之内。记不下来就当超了：宁可走救援页，也不能无限循环。
#[cfg(any(windows, test))]
fn count_resume(work: &Path) -> bool {
    use std::io::Write;
    let log = work.join("resumed");
    let done = std::fs::read(&log).map_or(0, |b| b.len());
    done < MAX_RESUMES
        && std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&log)
            .and_then(|mut f| f.write_all(b"."))
            .is_ok()
}

/// `main()` 最早期调用（建 Builder 之前）：上次换到一半就接着装，并退出本进程让它换主程序。
/// 任何失败都只是照常启动，绝不拦死启动。
#[cfg(not(windows))]
pub fn resume_if_interrupted() {}

#[cfg(windows)]
pub fn resume_if_interrupted() {
    let Some(dir) = std::env::current_exe()
        .ok()
        .and_then(|e| e.parent().map(Path::to_path_buf))
    else {
        return;
    };
    let work = dir.join(WORK_DIR);
    if left_behind(&work) != Left::Resume || crate::sidecar::installing_now(&dir) {
        return;
    }
    if !count_resume(&work) {
        return;
    }
    // 从临时目录运行：它最后要删掉整个 `.tu`，删不掉正在运行的自己
    let exe =
        std::env::temp_dir().join(format!("Tavotto-update-{:016x}.exe", rand::random::<u64>()));
    let started = std::fs::copy(work.join(SETUP), &exe).and_then(|_| {
        std::process::Command::new(&exe)
            .args(["/P", "/R", "/UPDATE"])
            .env_remove(crate::app_update::NO_RELAUNCH_ENV)
            .spawn()
    });
    match started {
        Ok(_) => std::process::exit(0),
        Err(e) => eprintln!("[updater] 上次更新没做完，接着装没起来: {e}"),
    }
}

/// 单实例确立之后调用一次：清掉用不着的暂存（几百 MB，放后台删），换不上的那一版记进配置目录。
/// 先改名再删：后台下载随时可能重新建 `.tu`，不能删到它的。
pub fn tidy(work: PathBuf, config_dir: Option<&Path>) {
    let left = left_behind(&work);
    if left == Left::Failed {
        // 记号由 `ready` 改名而来，内容就是那一版的版本号
        if let (Ok(version), Some(dir)) = (std::fs::read(work.join("failed")), config_dir) {
            let _ = std::fs::write(dir.join(SKIP_FILE), version);
        }
    }
    let junk = work.with_extension("old");
    if matches!(left, Left::Failed | Left::Junk) {
        let _ = std::fs::rename(&work, &junk);
    }
    if junk.exists() {
        std::thread::spawn(move || {
            let _ = std::fs::remove_dir_all(&junk);
        });
    }
}

/// 上次用差异包换不上的那一版：它改走整包
pub fn version_to_skip(config_dir: Option<&Path>) -> Option<String> {
    let raw = std::fs::read_to_string(config_dir?.join(SKIP_FILE)).ok()?;
    let v = raw.trim();
    (!v.is_empty()).then(|| v.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::update_delta::tests::Tmp;

    fn staged(files: &[(&str, &str)]) -> (Tmp, PathBuf) {
        let tmp = Tmp::new();
        let work = tmp.0.join(WORK_DIR);
        std::fs::create_dir_all(work.join("new")).unwrap();
        for (name, body) in files {
            std::fs::write(work.join(name), body).unwrap();
        }
        (tmp, work)
    }

    #[test]
    fn only_an_unfinished_swap_is_resumed() {
        assert_eq!(left_behind(Path::new("/no/such/dir")), Left::Nothing);
        for (files, want) in [
            (&[("swapping", "2"), (SETUP, "MZ")][..], Left::Resume),
            (&[("swapping", "2")], Left::Junk),
            (&[("ready", "2"), (SETUP, "MZ")], Left::Junk),
            (&[("failed", "2"), (SETUP, "MZ")], Left::Failed),
            (&[], Left::Junk),
        ] {
            assert_eq!(left_behind(&staged(files).1), want, "{files:?}");
        }
    }

    #[test]
    fn resuming_gives_up_after_a_few_tries() {
        let (_tmp, work) = staged(&[("swapping", "2"), (SETUP, "MZ")]);
        let tries: Vec<bool> = (0..5).map(|_| count_resume(&work)).collect();
        assert_eq!(tries, [true, true, true, false, false]);
        assert!(!count_resume(&work.join("missing")), "记不下来就不能再试");
    }

    fn wait_gone(p: &Path) {
        for _ in 0..200 {
            if !p.exists() {
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(10));
        }
        panic!("{} 还在", p.display());
    }

    #[test]
    fn leftovers_are_removed_but_an_unfinished_swap_is_kept() {
        let (tmp, work) = staged(&[("ready", "9.9.9")]);
        tidy(work.clone(), Some(&tmp.0));
        assert!(!work.exists(), "名字要立刻让出来");
        wait_gone(&work.with_extension("old"));
        assert_eq!(version_to_skip(Some(&tmp.0)), None);

        let (tmp, work) = staged(&[("swapping", "9.9.9"), (SETUP, "MZ")]);
        tidy(work.clone(), Some(&tmp.0));
        assert!(work.join("swapping").exists() && work.join(SETUP).exists());
    }

    #[test]
    fn a_version_that_could_not_be_swapped_in_is_remembered() {
        let (tmp, work) = staged(&[("failed", "9.9.9")]);
        tidy(work.clone(), Some(&tmp.0));
        assert!(!work.exists());
        assert_eq!(version_to_skip(Some(&tmp.0)).as_deref(), Some("9.9.9"));
        assert_eq!(version_to_skip(None), None);
    }
}
