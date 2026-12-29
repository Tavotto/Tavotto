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

#[cfg(any(windows, test))]
use crate::update_delta::{SETUP, WORK_DIR};

/// 接着装最多试几次：一直不成就退回旧版（[`roll_back`]），不能让应用反复弹安装进度
#[cfg(any(windows, test))]
const MAX_RESUMES: usize = 3;

/// 接着装时放在系统临时目录里运行的那份小安装程序，后面接随机数
const RESUME_COPY: &str = "Tavotto-update-";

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
        Left::Resume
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

/// 接不下去时退回旧版，让应用照常打开，再由后台改下整包。主程序是最后换的：
/// * 它还没换 → 把旧引擎目录放回去，旧版完整；
/// * 它已换 → 引擎也早换好了，只差两份许可文件，顺手换上，新版完整。
///
/// 改名失败就留着 `swapping`，下次启动再来；绝不删 `old`——那可能是唯一一份能用的引擎。
#[cfg(any(windows, test))]
fn roll_back(dir: &Path, work: &Path) -> std::io::Result<()> {
    let exe = std::env::current_exe()?;
    let shell_is_old = exe
        .file_name()
        .is_some_and(|name| work.join("new").join(name).exists());
    let (live, old) = (
        dir.join("sidecar").join("Tavotto"),
        work.join("old").join("engine"),
    );
    if shell_is_old && old.exists() {
        if live.exists() {
            let back = work.join("new").join("sidecar");
            std::fs::create_dir_all(&back)?;
            std::fs::rename(&live, back.join("Tavotto"))?;
        }
        std::fs::rename(&old, &live)?;
    } else if !shell_is_old {
        for name in ["LICENSE.txt", "THIRD_PARTY_NOTICES.txt"] {
            let from = work.join("new").join(name);
            if from.exists() {
                std::fs::rename(from, dir.join(name))?;
            }
        }
    }
    std::fs::rename(work.join("swapping"), work.join("failed"))
}

/// 本次启动的参数里的一个，写成小安装程序 `/ARGS` 之后能原样交还给应用的样子（它装完照这串拉起应用）。
/// 与正常更新同一套转义（tauri-plugin-updater 的 `escape_nsis_current_exe_arg`，它不对外）：
/// 带 `/` 的也要加引号，否则 `tavotto://` 链接会被 NSIS 当成选项切开。
#[cfg(any(windows, test))]
fn escape_arg(arg: &str) -> String {
    let quote = arg.is_empty() || arg.contains([' ', '\t', '/']);
    let mut out = String::new();
    let mut backslashes = 0;
    for c in arg.chars() {
        if c == '\\' {
            backslashes += 1;
        } else {
            if c == '"' {
                out.extend(std::iter::repeat_n('\\', backslashes + 1));
            }
            backslashes = 0;
        }
        out.push(c);
    }
    if quote {
        out.extend(std::iter::repeat_n('\\', backslashes));
        out = format!("\"{out}\"");
    }
    out
}

/// 接着装时小安装程序的命令行。`args` 是本次启动带的参数（`--open` 交接、激活链接），进程这就退出，
/// 不交给它就丢了。就装在 `dir`，不靠注册表里记的位置；NSIS 要求 `/D=` 在最后、不带引号。
#[cfg(any(windows, test))]
fn resume_command_line(args: &[String], dir: &Path) -> Vec<String> {
    ["/P", "/R", "/UPDATE", "/ARGS"]
        .into_iter()
        .map(String::from)
        .chain(args.iter().map(|a| escape_arg(a)))
        .chain([format!("/D={}", dir.display())])
        .collect()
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
    let give_up = |why: &str| {
        let done = roll_back(&dir, &work);
        eprintln!("[updater] 上次更新没做完，接着装不成（{why}），退回旧版: {done:?}");
    };
    if !work.join(SETUP).exists() {
        return give_up("小安装程序不在了");
    }
    if !count_resume(&work) {
        return give_up("试过几次了");
    }
    // 从临时目录运行：它最后要删掉整个 `.tu`，删不掉正在运行的自己
    let exe = std::env::temp_dir().join(format!("{RESUME_COPY}{:016x}.exe", rand::random::<u64>()));
    let args: Vec<String> = std::env::args_os()
        .skip(1)
        .map(|a| a.to_string_lossy().into_owned())
        .collect();
    let started = std::fs::copy(work.join(SETUP), &exe).and_then(|_| {
        let mut setup = std::process::Command::new(&exe);
        for part in resume_command_line(&args, &dir) {
            setup.raw_arg(part);
        }
        setup.env_remove(crate::app_update::NO_RELAUNCH_ENV).spawn()
    });
    match started {
        Ok(_) => std::process::exit(0),
        Err(e) => give_up(&e.to_string()),
    }
}

/// 单实例确立之后调用一次：清掉用不着的暂存（几百 MB，放后台删）。
/// 先改名再删：后台下载随时可能重新建 `.tu`，不能删到它的。
pub fn tidy(work: PathBuf) {
    let junk = work.with_extension("old");
    if left_behind(&work) == Left::Junk {
        let _ = std::fs::rename(&work, &junk);
    }
    std::thread::spawn(move || {
        let _ = std::fs::remove_dir_all(&junk);
        if cfg!(windows) {
            remove_used_installers(&std::env::temp_dir(), env!("TAVOTTO_DISPLAY_NAME"));
        }
    });
}

/// 用过的安装程序删不掉正在运行的自己，留给下次启动删；还在运行的删不掉，再等下一次。
///
/// 两种：接着装时放的那一份；更新插件每次安装留下的 `<应用名>-<版本>-updater-<随机>` 目录
/// （它不清理，整包每次留约 210 MB）。`app` 带上分隔符比，测试版与正式版各清各的
fn remove_used_installers(temp: &Path, app: &str) {
    let ours = format!("{app}-");
    for entry in std::fs::read_dir(temp).into_iter().flatten().flatten() {
        let name = entry.file_name();
        let name = name.to_string_lossy();
        // file_type 不跟随链接：只删真目录
        let is_dir = entry.file_type().is_ok_and(|t| t.is_dir());
        if !is_dir && name.starts_with(RESUME_COPY) && name.ends_with(".exe") {
            let _ = std::fs::remove_file(entry.path());
        } else if is_dir && name.starts_with(&ours) && name.contains("-updater-") {
            let _ = std::fs::remove_dir_all(entry.path());
        }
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
            (&[("swapping", "2")], Left::Resume),
            (&[("ready", "2"), (SETUP, "MZ")], Left::Junk),
            (&[("failed", "2"), (SETUP, "MZ")], Left::Junk),
            (&[], Left::Junk),
        ] {
            assert_eq!(left_behind(&staged(files).1), want, "{files:?}");
        }
    }

    /// 期望值与 tauri-plugin-updater 自己的用例一致：两条更新路径交还的参数要一个样
    #[test]
    fn resuming_hands_the_launch_arguments_back_to_the_app() {
        for (arg, want) in [
            ("--flag", "--flag"),
            ("--empty=", "--empty="),
            ("some space", r#""some space""#),
            (r#"--arg="wrapped""#, r#"--arg=\"wrapped\""#),
            (r#"--arg="wrapped space""#, r#""--arg=\"wrapped space\"""#),
            ("", r#""""#),
            (r"D:\my fig\", r#""D:\my fig\\""#),
        ] {
            assert_eq!(escape_arg(arg), want, "{arg:?}");
        }
        let args = ["--open", r"D:\my fig", "tavotto://activate?code=X"].map(String::from);
        assert_eq!(
            resume_command_line(&args, Path::new("C:/Apps/Tavotto")),
            [
                "/P",
                "/R",
                "/UPDATE",
                "/ARGS",
                "--open",
                r#""D:\my fig""#,
                r#""tavotto://activate?code=X""#,
                "/D=C:/Apps/Tavotto",
            ]
        );
    }

    #[test]
    fn only_our_own_copies_are_removed_from_the_temp_folder() {
        let tmp = Tmp::new();
        std::fs::create_dir_all(&tmp.0).unwrap();
        for name in ["Tavotto-update-00ff.exe", "Tavotto-update.txt", "other.exe"] {
            std::fs::write(tmp.0.join(name), "x").unwrap();
        }
        let dirs = [
            "Tavotto-1.1.1-updater-a1B2c3",
            "Tavotto Beta-1.1.1-beta.164-updater-a1B2c3",
            "Tavotto-notes",
            "Other-1.0-updater-a1B2c3",
        ];
        for name in dirs {
            std::fs::create_dir_all(tmp.0.join(name)).unwrap();
            std::fs::write(tmp.0.join(name).join("setup.exe"), "x").unwrap();
        }
        remove_used_installers(&tmp.0, "Tavotto");
        assert!(!tmp.0.join("Tavotto-update-00ff.exe").exists());
        assert_eq!(
            dirs.map(|d| tmp.0.join(d).exists()),
            [false, true, true, true]
        );
        assert!(tmp.0.join("Tavotto-update.txt").exists() && tmp.0.join("other.exe").exists());
    }

    #[test]
    fn resuming_gives_up_after_a_few_tries() {
        let (_tmp, work) = staged(&[("swapping", "2"), (SETUP, "MZ")]);
        let tries: Vec<bool> = (0..5).map(|_| count_resume(&work)).collect();
        assert_eq!(tries, [true, true, true, false, false]);
        assert!(!count_resume(&work.join("missing")), "记不下来就不能再试");
    }

    /// 停在每个时刻都能退回一个完整的版本，旧引擎一次都不会丢
    #[test]
    fn rolling_back_always_leaves_one_whole_version() {
        let exe = std::env::current_exe().unwrap();
        let exe = exe.file_name().unwrap();
        for (step, want) in [(1, "old"), (2, "old"), (3, "old"), (4, "new")] {
            let (tmp, work) = staged(&[("swapping", "2")]);
            let live = tmp.0.join("sidecar").join("Tavotto");
            let put = |at: PathBuf, which: &str| {
                std::fs::create_dir_all(&at).unwrap();
                std::fs::write(at.join("engine.txt"), which).unwrap();
            };
            put(
                if step == 1 {
                    live.clone()
                } else {
                    work.join("old").join("engine")
                },
                "old",
            );
            put(
                if step <= 2 {
                    work.join("new").join("sidecar").join("Tavotto")
                } else {
                    live.clone()
                },
                "new",
            );
            std::fs::create_dir_all(live.parent().unwrap()).unwrap();
            if step <= 3 {
                std::fs::write(work.join("new").join(exe), "new shell").unwrap();
            }
            std::fs::write(tmp.0.join("LICENSE.txt"), "old").unwrap();
            std::fs::write(work.join("new").join("LICENSE.txt"), "new").unwrap();
            roll_back(&tmp.0, &work).unwrap();
            let licence = std::fs::read_to_string(tmp.0.join("LICENSE.txt")).unwrap();
            assert_eq!(licence, want, "停在第 {step} 步");
            let got = std::fs::read_to_string(live.join("engine.txt")).unwrap();
            assert_eq!(got, want, "停在第 {step} 步");
            assert_eq!(left_behind(&work), Left::Junk, "退回之后只剩清理");
        }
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
