//! During a Windows installation the shell executable is present before its
//! resources. Only the installer holds this file exclusively, only while copying.
//! Never inspect its contents or modify a user's installation from the runtime.
use std::time::Duration;

#[cfg(windows)]
const MARKER: &str = ".tavotto-installing";
const BUDGET: Duration = Duration::from_secs(30);
const POLL: Duration = Duration::from_millis(100);

fn wait_for_copy(
    mut probe: impl FnMut() -> std::io::Result<()>,
    mut pause: impl FnMut(Duration),
) -> std::io::Result<()> {
    let mut remaining = BUDGET;
    loop {
        match probe() {
            Err(e)
                if crate::rescue::spawn_error_kind(e.raw_os_error(), e.kind(), true)
                    == "file_in_use" =>
            {
                if remaining.is_zero() {
                    return Err(e);
                }
                let duration = POLL.min(remaining);
                pause(duration);
                remaining -= duration;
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

#[cfg(windows)]
pub(super) fn wait(dir: &std::path::Path) -> std::io::Result<()> {
    let path = dir.join(MARKER);
    let mut announced = false;
    wait_for_copy(
        || probe(&path),
        |delay| {
            if !announced {
                eprintln!("TAVOTTO_WAITING_FOR_INSTALL_FILES");
                announced = true;
            }
            std::thread::sleep(delay);
        },
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Error;

    #[test]
    fn spawn_waits_only_for_an_exclusive_copy_and_never_forever() {
        let mut left = 21;
        let mut waited = Duration::ZERO;
        wait_for_copy(
            || {
                if left == 0 {
                    return Err(Error::from_raw_os_error(2));
                }
                left -= 1;
                Err(Error::from_raw_os_error(32))
            },
            |d| waited += d,
        )
        .unwrap();
        assert_eq!(waited, Duration::from_millis(2100));
        for code in [2, 5, 225, 226, 1260, 4551] {
            wait_for_copy(
                || Err(Error::from_raw_os_error(code)),
                |_| panic!("no lock"),
            )
            .unwrap();
        }
        wait_for_copy(|| Ok(()), |_| panic!("unused marker")).unwrap();
        let mut total = Duration::ZERO;
        let err = wait_for_copy(
            || Err(Error::from_raw_os_error(32)),
            |d| {
                total += d;
                assert!(total <= Duration::from_secs(30));
            },
        )
        .unwrap_err();
        assert_eq!(total, Duration::from_secs(30));
        assert_eq!(err.raw_os_error(), Some(32));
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
        )
        .unwrap();
        assert_eq!(pauses, 1);
        assert!(!path.try_exists().unwrap());
        std::fs::write(&path, b"existing").unwrap();
        assert!(marker.open(&path).is_err());
        wait_for_copy(|| probe(&path), |_| panic!("not held")).unwrap();
        assert_eq!(std::fs::read(path).unwrap(), b"existing");
        std::fs::remove_dir_all(temp).unwrap();
    }
}
