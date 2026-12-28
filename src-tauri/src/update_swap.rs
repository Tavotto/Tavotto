//! 差异更新换文件之后的收尾（ADR 0258 第五节，只有 Windows 会走到）。
//!
//! 小安装程序（`windows/installer.nsi` 的 `TAVOTTO_SWAP` 一支）在安装目录的 `.tu` 里留记号：
//! * `swapping`：动过手、还没做完。最糟的时刻是旧引擎目录已挪走、新的还没放进来——主程序打得开、项目打不开。
//!   壳一启动就再运行一次 `.tu` 里留着的小安装程序，重跑从任何一步都接得上；
//! * 别的（`failed` = 换不上、已退回旧版；`ready` = 下好了却没装）：清掉即可。
//!
//! 交给安装程序之前把版本记下来（[`remember`]）：下次还在提示更新到同一版，就说明没换成，不论原因，这一版改走整包。
//!
//! 与差异更新的开关无关：换到一半时主程序可能已经是新版，新版即使关着开关也要把剩下的做完。

use std::path::{Path, PathBuf};

use crate::update_delta::SETUP;
#[cfg(any(windows, test))]
use crate::update_delta::WORK_DIR;

/// 接着装最多试几次：一直不成就照常启动，由救援页引导重新安装，不能让应用反复弹安装进度
#[cfg(any(windows, test))]
const MAX_RESUMES: usize = 3;

#[derive(Debug, PartialEq, Eq)]
enum Left {
    Nothing,
    Resume,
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
    use std::os::windows::process::CommandExt;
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
            // 就装在这个目录，不靠注册表里记的位置；NSIS 要求 /D= 在最后、不带引号
            .raw_arg(format!("/D={}", dir.display()))
            .env_remove(crate::app_update::NO_RELAUNCH_ENV)
            .spawn()
    });
    match started {
        Ok(_) => std::process::exit(0),
        Err(e) => eprintln!("[updater] 上次更新没做完，接着装没起来: {e}"),
    }
}

/// 单实例确立之后调用一次：清掉用不着的暂存（几百 MB，放后台删）。
/// 先改名再删：后台下载随时可能重新建 `.tu`，不能删到它的。
pub fn tidy(work: PathBuf) {
    let junk = work.with_extension("old");
    if left_behind(&work) == Left::Junk {
        let _ = std::fs::rename(&work, &junk);
    }
    if junk.exists() {
        std::thread::spawn(move || {
            let _ = std::fs::remove_dir_all(&junk);
        });
    }
}

pub fn tried_file(config_dir: &Path) -> PathBuf {
    config_dir.join("update-delta-tried")
}

/// 即将把 `version` 交给安装程序。记不下来不拦更新
pub fn remember(file: &Path, version: &str) {
    if let Some(dir) = file.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let _ = std::fs::write(file, version);
}

/// `version` 已经用差异包装过一次（而现在还在提示更新到它）
pub fn tried(file: Option<&Path>, version: &str) -> bool {
    file.and_then(|f| std::fs::read_to_string(f).ok())
        .is_some_and(|v| v.trim() == version)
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
            (&[("failed", "2"), (SETUP, "MZ")], Left::Junk),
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
        let (_tmp, work) = staged(&[("ready", "9.9.9")]);
        tidy(work.clone());
        assert!(!work.exists(), "名字要立刻让出来");
        wait_gone(&work.with_extension("old"));

        let (_tmp, work) = staged(&[("swapping", "9.9.9"), (SETUP, "MZ")]);
        tidy(work.clone());
        assert!(work.join("swapping").exists() && work.join(SETUP).exists());
    }

    #[test]
    fn the_version_handed_to_the_installer_is_remembered() {
        let tmp = Tmp::new();
        let file = tried_file(&tmp.0.join("not-yet"));
        assert!(!tried(Some(&file), "9.9.9"));
        remember(&file, "9.9.9");
        assert!(tried(Some(&file), "9.9.9"));
        assert!(!tried(Some(&file), "9.9.10") && !tried(None, "9.9.9"));
    }
}
