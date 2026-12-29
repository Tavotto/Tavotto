//! During a Windows installation the shell executable is present before its
//! resources. Only the installer holds this file exclusively, only while copying.
//! Never inspect its contents or modify a user's installation from the runtime.
use std::time::Duration;

#[cfg(windows)]
const MARKER: &str = ".tavotto-installing";
// A first install can spend over 30 seconds unpacking thousands of files.
// Match the time allowed for a clean install. This is not a handshake retry.
const BUDGET: Duration = Duration::from_secs(180);
const POLL: Duration = Duration::from_millis(100);

fn wait_for_copy(
    mut probe: impl FnMut() -> std::io::Result<()>,
    mut pause: impl FnMut(Duration),
    elapsed: impl Fn() -> Duration,
) -> std::io::Result<()> {
    loop {
        match probe() {
            Err(e)
                if crate::rescue::spawn_error_kind(e.raw_os_error(), e.kind(), true)
                    == "file_in_use" =>
            {
                // Count actual time spent probing and any oversleep as well.
                let remaining = BUDGET.saturating_sub(elapsed());
                if remaining.is_zero() {
                    return Err(e);
                }
                pause(POLL.min(remaining));
            }
            // Normal case = no marker. A stale file or an unrelated error
            // does not prove an install is active. Use normal launch checks.
            _ => return Ok(()),
        }
    }
}

#[cfg(windows)]
fn probe(path: &std::path::Path) -> std::io::Result<()> {
    use std::os::windows::fs::OpenOptionsExt;
    use windows::Win32::Storage::FileSystem::FILE_FLAG_OPEN_REPARSE_POINT;
    std::fs::OpenOptions::new()
        .read(true)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT.0)
        .open(path)
        .map(drop)
}

/// 此刻有安装程序正在往 `dir` 里写（不等）
#[cfg(windows)]
pub(super) fn active(dir: &std::path::Path) -> bool {
    probe(&dir.join(MARKER)).is_err_and(|e| e.kind() != std::io::ErrorKind::NotFound)
}

#[cfg(windows)]
pub(super) fn wait(dir: &std::path::Path, mut progress: impl FnMut(bool)) -> std::io::Result<()> {
    let path = dir.join(MARKER);
    let started = std::time::Instant::now();
    let mut last_notice = None;
    let result = wait_for_copy(
        || probe(&path),
        |delay| {
            let seconds = started.elapsed().as_secs();
            if last_notice.is_none() {
                eprintln!("TAVOTTO_WAITING_FOR_INSTALL_FILES");
            }
            // The first probe can precede the creation of the splash page.
            if last_notice != Some(seconds) {
                progress(true);
                last_notice = Some(seconds);
            }
            std::thread::sleep(delay);
        },
        || started.elapsed(),
    );
    if last_notice.is_some() {
        let outcome = if result.is_ok() {
            "released"
        } else {
            "timeout"
        };
        eprintln!(
            "TAVOTTO_INSTALL_WAIT={outcome} ms={}",
            started.elapsed().as_millis()
        );
        progress(false);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Error;

    #[test]
    fn spawn_accepts_a_slow_first_install_without_restarting_or_opening_early() {
        // A clean CI installation took 34 seconds. Also model a slower disk.
        for copied_at in [31, 75, 179] {
            let elapsed = std::cell::Cell::new(Duration::ZERO);
            let release = Duration::from_secs(copied_at);
            wait_for_copy(
                || {
                    if elapsed.get() >= release {
                        Err(Error::from_raw_os_error(2))
                    } else {
                        Err(Error::from_raw_os_error(32))
                    }
                },
                |pause| elapsed.set(elapsed.get() + pause),
                || elapsed.get(),
            )
            .unwrap();
            assert_eq!(elapsed.get(), release);
        }
    }

    #[test]
    fn spawn_waits_only_for_an_exclusive_copy_and_never_forever() {
        let mut left = 21;
        let waited = std::cell::Cell::new(Duration::ZERO);
        wait_for_copy(
            || {
                if left == 0 {
                    return Err(Error::from_raw_os_error(2));
                }
                left -= 1;
                Err(Error::from_raw_os_error(32))
            },
            |d| waited.set(waited.get() + d),
            || waited.get(),
        )
        .unwrap();
        assert_eq!(waited.get(), Duration::from_millis(2100));
        for code in [2, 5, 225, 226, 1260, 4551] {
            wait_for_copy(
                || Err(Error::from_raw_os_error(code)),
                |_| panic!("no lock"),
                || panic!("no wait"),
            )
            .unwrap();
        }
        wait_for_copy(|| Ok(()), |_| panic!("unused marker"), || panic!("no wait")).unwrap();
        let total = std::cell::Cell::new(Duration::ZERO);
        let err = wait_for_copy(
            || Err(Error::from_raw_os_error(32)),
            |d| {
                total.set(total.get() + d);
                assert!(total.get() <= Duration::from_secs(180));
            },
            || total.get(),
        )
        .unwrap_err();
        assert_eq!(total.get(), Duration::from_secs(180));
        assert_eq!(err.raw_os_error(), Some(32));
        let err = wait_for_copy(
            || Err(Error::from_raw_os_error(33)),
            |_| panic!("already past deadline"),
            || Duration::from_secs(181),
        )
        .unwrap_err();
        assert_eq!(err.raw_os_error(), Some(33));
    }

    #[cfg(windows)]
    #[test]
    fn spawn_detects_a_delete_on_close_install_handle_and_ignores_stale_files() {
        use std::os::windows::fs::OpenOptionsExt;
        use windows::Win32::Storage::FileSystem::{
            FILE_ATTRIBUTE_TEMPORARY, FILE_FLAG_DELETE_ON_CLOSE, FILE_FLAG_OPEN_REPARSE_POINT,
        };
        let temp = std::env::temp_dir().join(format!(
            "tavotto-install-test-{:016x}",
            rand::random::<u64>()
        ));
        std::fs::create_dir(&temp).unwrap();
        let path = temp.join(MARKER);
        let mut marker = std::fs::OpenOptions::new();
        marker
            .write(true)
            .create_new(true)
            .share_mode(0)
            .custom_flags(
                FILE_FLAG_DELETE_ON_CLOSE.0
                    | FILE_FLAG_OPEN_REPARSE_POINT.0
                    | FILE_ATTRIBUTE_TEMPORARY.0,
            );
        let mut lock = Some(marker.open(&path).unwrap());
        let mut pauses = 0;
        wait_for_copy(
            || probe(&path),
            |_| {
                pauses += 1;
                drop(lock.take());
            },
            || Duration::ZERO,
        )
        .unwrap();
        assert_eq!(pauses, 1);
        assert!(!path.try_exists().unwrap());
        std::fs::write(&path, b"existing").unwrap();
        assert!(marker.open(&path).is_err());
        wait_for_copy(
            || probe(&path),
            |_| panic!("not held"),
            || panic!("no wait"),
        )
        .unwrap();
        assert_eq!(std::fs::read(path).unwrap(), b"existing");
        std::fs::remove_dir_all(temp).unwrap();
    }
}
