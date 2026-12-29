//! Python sidecar 的解析、启动、握手与退出。
//!
//! 进程关系与协议见 docs/adr/0002-tauri-desktop-shell.md：
//! - 启动 nonce 经 **stdin 首行 JSON** 传入（环境变量对同用户进程可见，管道不可见）；
//!   之后这条管道保持打开，EOF 就是「壳没了」的信号，sidecar 据此自行退出。
//! - sidecar 把 ready/port/pid（或失败原因）原子写进握手文件；文件里没有任何密钥。
//! - 退出：先关 stdin（触发 sidecar 优雅关停，连带 worker/AI 子进程），
//!   限时等不到再 kill —— 任何路径都不留孤儿进程。
//! - 端口：stdin 首行同时带上次记住的 `preferred_port`，sidecar 优先绑它，让窗口的
//!   origin（进而 localStorage）跨重启稳定；记忆策略在 [`port_memory`]（ADR 0108）。

pub mod install_check;
#[cfg(any(windows, test))]
mod installation;
mod port_memory;
pub mod safe_start;
pub mod startup_error;
pub mod startup_phase;

use std::fs::OpenOptions;
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::Deserialize;

/// 握手超时：PyInstaller onedir 冷启动通常 1–3 秒，Windows 上杀软扫描可能拖长。
const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(60);
/// 优雅退出等待：sidecar 关 worker（wait=True, 6s）之后才退，给足余量。
const SHUTDOWN_GRACE: Duration = Duration::from_secs(10);

#[derive(Deserialize)]
struct Handshake {
    ready: bool,
    port: Option<u16>,
    #[allow(dead_code)]
    pid: Option<u32>,
    error: Option<String>,
}

/// 启动失败：给用户看的原文（走 error.html 的 `msg`，不翻译、不进报告）+ 结构化事实（阶段 / 稳定码 / 退出码，
/// 进 shell 最小报告，见 `rescue.rs`）。两者分开，报告里就没有任何自由文本的入口。
pub struct StartError {
    pub message: String,
    /// 装箱：事实字段多了之后 `Result<_, StartError>` 的 Err 变体过大（clippy `result_large_err`）。
    pub info: Box<crate::rescue::FailureInfo>,
}

impl StartError {
    fn with_install_files(mut self, files: Option<crate::rescue::InstallFiles>) -> Self {
        *self.info = self.info.with_install_files(files);
        self
    }

    fn with_spawn_error(mut self, kind: &'static str) -> Self {
        *self.info = self.info.with_spawn_error(kind);
        self
    }

    fn with_startup_phase(mut self, phase: &'static str) -> Self {
        *self.info = self.info.with_startup_phase(phase);
        self
    }

    fn with_install_check(mut self, result: install_check::Inspection) -> Self {
        *self.info = self.info.with_install_check(result);
        self
    }

    fn with_startup_error(
        mut self,
        kind: &'static str,
        detail: Option<startup_error::Detail>,
    ) -> Self {
        *self.info = self.info.with_startup_error(kind, detail);
        self
    }

    fn new(stage: &'static str, code: &'static str, message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
            info: Box::new(crate::rescue::FailureInfo::new(stage, code)),
        }
    }
}

/// The sidecar publishes `<path>.tmp` by rename (desktop.py). On an early
/// exit or timeout it may never reach its own cleanup, or even publish valid
/// JSON. Scope cleanup to these two names and to this launch only.
struct HandshakeFiles<'a>(&'a Path);

impl Drop for HandshakeFiles<'_> {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(self.0);
        let mut tmp = self.0.as_os_str().to_owned();
        tmp.push(".tmp");
        let _ = std::fs::remove_file(tmp);
    }
}

/// 握手失败时还没有 Sidecar 接管子进程。结束本次创建的进程并收回退出状态。
fn stop_unready(child: &mut Child) {
    if child.kill().is_ok() {
        let _ = child.wait();
    } else {
        let _ = child.try_wait();
    }
}

pub struct Sidecar {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    pub log_path: PathBuf,
}

/// 打包 sidecar 的可执行文件名 = 应用名（测试版是 `Tavotto Beta`，与 `packaging/tavotto.spec` 同源）。目录名 `sidecar/Tavotto`
/// 两版相同。为什么文件名要分开：Windows 安装器**按进程名**关掉正在运行的程序，同名的话装 / 卸一版会把另一版的渲染服务一起结束。
fn bundled_exe_name() -> &'static str {
    if cfg!(windows) {
        concat!(env!("TAVOTTO_DISPLAY_NAME"), ".exe")
    } else {
        env!("TAVOTTO_DISPLAY_NAME")
    }
}

/// 打包 sidecar 的三样东西在不在：`sidecar/Tavotto` 目录、其下 `_internal`、可执行文件。只回布尔值
/// （不含路径 / 文本），进启动诊断区分「exe 被杀软隔离」与「安装不完整」。资源目录拿不到 → `None`。
pub fn probe_install_files(resource_dir: Option<&Path>) -> Option<crate::rescue::InstallFiles> {
    let dir = resource_dir?.join("sidecar").join("Tavotto");
    Some(crate::rescue::InstallFiles {
        sidecar_dir: dir.is_dir(),
        internal_dir: dir.join("_internal").is_dir(),
        exe: dir.join(bundled_exe_name()).is_file(),
    })
}

struct ServiceCommand {
    exe: PathBuf,
    args: Vec<String>,
    bundled_internal: Option<PathBuf>,
}

/// 解析 sidecar 可执行文件。优先级：
/// 1. `TAVOTTO_SIDECAR_EXE`（开发/排障覆盖，可配 `TAVOTTO_SIDECAR_ARGS`）
/// 2. 打包资源 `resources/sidecar/Tavotto/Tavotto(.exe)`（PyInstaller onedir）
/// 3. 源码树回退：从可执行文件与 cwd 向上找 `pyproject.toml` 旁的 `.venv` 里的 tavotto
fn resolve_command(
    resource_dir: Option<&Path>,
    locale: crate::i18n::Locale,
) -> Result<ServiceCommand, String> {
    let m = crate::i18n::text(locale);
    if let Ok(exe) = std::env::var("TAVOTTO_SIDECAR_EXE") {
        let args = std::env::var("TAVOTTO_SIDECAR_ARGS")
            .map(|s| s.split_whitespace().map(String::from).collect())
            .unwrap_or_default();
        let p = PathBuf::from(exe);
        if !p.is_file() {
            return Err(m
                .sidecar_exe_missing
                .replace("{path}", &p.display().to_string()));
        }
        return Ok(ServiceCommand {
            exe: p,
            args,
            bundled_internal: None,
        });
    }

    let exe_name = bundled_exe_name();
    if let Some(res) = resource_dir {
        let bundled = res.join("sidecar").join("Tavotto").join(exe_name);
        if bundled.is_file() {
            return Ok(ServiceCommand {
                bundled_internal: bundled.parent().map(|dir| dir.join("_internal")),
                exe: bundled,
                args: Vec::new(),
            });
        }
    }

    if let Some(cli) = source_tree_venv_bin() {
        return Ok(ServiceCommand {
            exe: cli,
            args: Vec::new(),
            bundled_internal: None,
        });
    }
    Err(m.sidecar_not_found.into())
}

/// 源码树回退：从可执行文件与 cwd 向上找 `pyproject.toml` 旁 `.venv` 里的 `tavotto`。
///
/// **sidecar 与 `tavotto-cli` 在开发形态下是同一个入口**（`.venv/bin/tavotto`
/// 既能 `--desktop-sidecar` 也能 `codex install`），所以这段查找只有一份——
/// 抄第二份的结果是「开发机上按钮能用、sidecar 起不来」这类各修各的的怪状。
fn source_tree_venv_bin() -> Option<PathBuf> {
    let rel = if cfg!(windows) {
        "Scripts\\tavotto.exe"
    } else {
        "bin/tavotto"
    };
    let mut starts: Vec<PathBuf> = Vec::new();
    if let Ok(me) = std::env::current_exe() {
        starts.push(me);
    }
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    for start in starts {
        for dir in start.ancestors() {
            if dir.join("pyproject.toml").is_file() {
                let cli = dir.join(".venv").join(rel);
                if cli.is_file() {
                    return Some(cli);
                }
            }
        }
    }
    None
}

/// 解析安装包里那个 **console 版 `tavotto-cli`**——「安装 Codex 集成」按钮
/// spawn 的就是它（ADR 0012）。
///
/// **壳里没有第二套安装器。** 按钮的全部职责是跑
/// `tavotto-cli codex install --json` 并渲染那一行 JSON；安装步骤（marketplace、
/// 插件、引擎、体检）一条都不在 Rust 里，也不该在前端里。
///
/// 优先级与 sidecar 同源：`TAVOTTO_CLI_EXE` 覆盖 → 打包资源
/// `resources/sidecar/Tavotto/tavotto-cli(.exe)`（与 sidecar 同目录，
/// `packaging/tavotto.spec` 让两个 exe 共用一份 `_internal/`）→ 源码树 `.venv`。
///
/// **GUI 那个 `Tavotto` exe 不能拿来当 CLI 用**：它是 windows 子系统的产物，
/// 没有终端时 stdout 落进日志，我们等的那行 JSON 永远回不来。
pub fn resolve_cli(resource_dir: Option<&Path>) -> Result<PathBuf, String> {
    if let Ok(exe) = std::env::var("TAVOTTO_CLI_EXE") {
        let p = PathBuf::from(exe);
        return if p.is_file() {
            Ok(p)
        } else {
            Err("cli_not_found".into())
        };
    }
    let cli_name = if cfg!(windows) {
        "tavotto-cli.exe"
    } else {
        "tavotto-cli"
    };
    if let Some(res) = resource_dir {
        let bundled = res.join("sidecar").join("Tavotto").join(cli_name);
        if bundled.is_file() {
            return Ok(bundled);
        }
    }
    source_tree_venv_bin().ok_or_else(|| "cli_not_found".to_string())
}

/// `{path}` + `{err}` 两个占位符一起填。文案模板里的占位符名字与
/// `i18n.rs` 里那几条严格对应——两侧都是纯字符串替换，没有格式化宏参与，
/// 所以加一条文案不必再动这里。
fn fill2(template: &str, path: &str, err: &str) -> String {
    template.replace("{path}", path).replace("{err}", err)
}

/// 写 hello 失败后，等子进程退出的上限。
const EXIT_GRACE: Duration = Duration::from_secs(2);

/// 握手阶段发现 sidecar 已退出：带退出码，stderr 尾巴只进 message。
/// 握手前 sidecar 自己退出了。`log_start` 是 spawn 前日志的长度：只在本次新增部分里找最后一个启动阶段标记，
/// 分清崩在导入之前（装坏了 / 杀软）还是打开项目时（TVD-MHQJ）。
fn exited_error(
    status: std::process::ExitStatus,
    log_path: &Path,
    log_start: u64,
    m: &crate::i18n::ShellText,
) -> StartError {
    use crate::rescue::{code, stage};
    let tail = log_tail(log_path, 2000);
    let mut e = StartError::new(
        stage::HANDSHAKE,
        code::SIDECAR_EXITED,
        m.sidecar_exited
            .replace("{status}", &status.to_string())
            .replace("{tail}", &tail),
    );
    e.info.exit_code = status.code();
    let e = e.with_startup_phase(startup_phase::from_log(log_path, log_start));
    // 未处理异常的类别（TVD-3HE6）：只有装了钩子的平台上「没有标记」才说明问题
    if startup_error::collected_here() {
        let (kind, detail) = startup_error::from_log(log_path, log_start);
        e.with_startup_error(kind, detail)
    } else {
        e
    }
}

/// 把 hello 行写进 sidecar 的 stdin。
///
/// 写失败（EPIPE）多半是 sidecar 在父进程写之前就退出了（Python 一启动 import 失败等）：
/// 此时报 `handshake / sidecar_exited` + 退出码，与握手循环里发现退出走同一条路径；
/// 只有子进程仍在运行时才是真正的「stdin 写不进去」。
fn send_hello(
    child: &mut Child,
    stdin: &mut ChildStdin,
    line: &str,
    log_path: &Path,
    log_start: u64,
    m: &crate::i18n::ShellText,
) -> Result<(), StartError> {
    use crate::rescue::{code, stage};
    let err = match stdin
        .write_all(line.as_bytes())
        .and_then(|()| stdin.flush())
    {
        Ok(()) => return Ok(()),
        Err(e) => e,
    };
    // 管道断了但进程还没被回收：短暂轮询，给它一点时间把退出状态交出来
    let deadline = Instant::now() + EXIT_GRACE;
    loop {
        if let Ok(Some(status)) = child.try_wait() {
            return Err(exited_error(status, log_path, log_start, m));
        }
        if Instant::now() >= deadline {
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    stop_unready(child);
    Err(StartError::new(
        stage::LAUNCH,
        code::SIDECAR_STDIN_FAILED,
        m.sidecar_stdin_write_failed
            .replace("{err}", &err.to_string()),
    ))
}

fn log_tail(path: &Path, max: u64) -> String {
    let Ok(mut f) = std::fs::File::open(path) else {
        return String::new();
    };
    let len = f.metadata().map(|m| m.len()).unwrap_or(0);
    let _ = f.seek(SeekFrom::Start(len.saturating_sub(max)));
    let mut buf = String::new();
    let _ = f.read_to_string(&mut buf);
    buf
}

// Only pass a stem as a startup hint for an unambiguous direct open. Native
// handoffs stay behind their confirmation UI. The actual landing selection
// still travels in the URL (including the multi-figure picker).
fn append_open_args(cmd: &mut Command, open: Option<&crate::OpenRequest>, safe: bool) {
    if let Some(open) = open {
        cmd.arg("--figures").arg(&open.project);
        if !safe && open.native.is_none() && open.pick.is_none() {
            if let Some(stem) = &open.stem {
                cmd.arg(format!("--open-stem={stem}"));
            }
        }
    }
}

// Windows PyInstaller onedir, relative to the service's _internal directory.
// These extension and library locks failed imports after Python started.
// Keep them advisory. An import could become optional in another build.
const STARTUP_MODULES: [&str; 11] = [
    "_ctypes.pyd",
    "_lzma.pyd",
    "_socket.pyd",
    "_sqlite3.pyd",
    "_ssl.pyd",
    "select.pyd",
    "unicodedata.pyd",
    "libcrypto-3.dll",
    "libffi-8.dll",
    "libssl-3.dll",
    "sqlite3.dll",
];

// Every one of these locks stopped the windowed bootloader *before*
// Python could run, leaving a modal dialog and no handshake. The DLL name
// comes from the packaged sidecar at build time, not the worker's version.
const BOOT_FILES: [&str; 3] = [
    "base_library.zip",
    "VCRUNTIME140.dll",
    env!("TAVOTTO_SERVICE_PYTHON_DLL"),
];

fn sharing_error(dir: &Path, names: &[&str]) -> Option<std::io::Error> {
    names
        .iter()
        .filter(|name| !name.is_empty())
        .find_map(|name| {
            std::fs::File::open(dir.join(name)).err().filter(|e| {
                crate::rescue::spawn_error_kind(e.raw_os_error(), e.kind(), true) == "file_in_use"
            })
        })
}

fn spawn_service<T>(
    mut spawn: impl FnMut() -> std::io::Result<T>,
    windows: bool,
    bundled_internal: Option<&Path>,
    wait: impl FnMut(Duration),
) -> std::io::Result<T> {
    let internal = bundled_internal.filter(|_| windows);
    spawn_when_available(
        || {
            // Check again on the last attempt. Any other failure, including a
            // policy decision, belongs to the normal launch and rescue path.
            if let Some(e) = internal.and_then(|dir| sharing_error(dir, &BOOT_FILES)) {
                return Err(e);
            }
            spawn()
        },
        windows,
        || internal.is_some_and(|dir| sharing_error(dir, &STARTUP_MODULES).is_some()),
        wait,
    )
}

/// 只在系统明确返回「文件占用」、尚未创建 sidecar 时重试同一个命令。
/// 正常启动不等待。等待预算 2 s，最后一次失败照常交给启动救援。
/// 凭据、握手和脚本都在创建成功之后，绝不因握手慢或进程退出而重复执行。
fn spawn_when_available<T>(
    mut spawn: impl FnMut() -> std::io::Result<T>,
    windows: bool,
    mut module_busy: impl FnMut() -> bool,
    mut wait: impl FnMut(Duration),
) -> std::io::Result<T> {
    for delay in [50, 150, 300, 500, 1000] {
        // Deferred Python imports cannot veto the final attempt. That attempt
        // still checks the bootloader inputs. Never retry a started child.
        if windows && module_busy() {
            wait(Duration::from_millis(delay));
            continue;
        }
        match spawn() {
            Err(e)
                if crate::rescue::spawn_error_kind(e.raw_os_error(), e.kind(), windows)
                    == "file_in_use" =>
            {
                wait(Duration::from_millis(delay));
            }
            result => return result,
        }
    }
    spawn()
}

fn launch_error(target: &Path, e: std::io::Error, locale: crate::i18n::Locale) -> StartError {
    use crate::rescue::{code, stage};
    StartError::new(
        stage::LAUNCH,
        code::SIDECAR_SPAWN_FAILED,
        fill2(
            crate::i18n::text(locale).sidecar_spawn_failed,
            &target.display().to_string(),
            &e.to_string(),
        ),
    )
    .with_spawn_error(crate::rescue::spawn_error_kind(
        e.raw_os_error(),
        e.kind(),
        cfg!(windows),
    ))
}

/// 此刻有安装程序正在往安装目录里写文件（差异更新的「接着装」不许与它抢）
#[cfg(windows)]
pub fn installing_now(dir: &Path) -> bool {
    installation::active(dir)
}

impl Sidecar {
    /// 启动 sidecar 并等到握手完成，返回 (Sidecar, 端口)。
    /// `project` 是首启交接（`Tavotto --open <目录>`），项目目录原样转成
    /// sidecar 的 `--figures`。**不做任何存在性判断**——目录有没有、注册表长
    /// 什么样，是 Python 那边（app.open_project）唯一说了算的事，壳里再判一次
    /// 只会制造第二个权威，还会在两边给出不一样的错误。
    #[cfg_attr(windows, allow(clippy::too_many_arguments))]
    pub fn start(
        resource_dir: Option<PathBuf>,
        log_dir: &Path,
        nonce: &str,
        project: Option<&crate::OpenRequest>,
        // `app_config_dir()`：端口记忆文件放这里（与 `menu-locale` 同一处）；拿不到就不记
        config_dir: Option<&Path>,
        // 起不来时这些话会显示在 error.html 上，得说用户选的那门语言
        locale: crate::i18n::Locale,
        // 安全启动（握手超时后的「重新启动」，[`safe_start`]）：hello 里带 `safe_start`，这次不恢复上次项目
        safe: bool,
        #[cfg(windows)] install_progress: impl FnMut(bool),
    ) -> Result<(Sidecar, u16), StartError> {
        // NSIS writes the shell first. Wait on the boot thread before resolving
        // an incomplete sidecar directory or falling back to a development CLI.
        #[cfg(windows)]
        if let Some(dir) = &resource_dir {
            installation::wait(dir, install_progress).map_err(|e| launch_error(dir, e, locale))?;
        }
        Self::start_with(
            resource_dir,
            log_dir,
            nonce,
            project,
            config_dir,
            locale,
            safe,
            HANDSHAKE_TIMEOUT,
        )
    }

    /// [`Sidecar::start`] 的本体；握手超时可注入，测试不必真等 60 秒。
    /// 引擎起来了却没握手（[`crate::rescue::install_check_applies`]）时，再核一遍安装文件（[`install_check`]）。
    #[allow(clippy::too_many_arguments)]
    fn start_with(
        resource_dir: Option<PathBuf>,
        log_dir: &Path,
        nonce: &str,
        project: Option<&crate::OpenRequest>,
        config_dir: Option<&Path>,
        locale: crate::i18n::Locale,
        safe: bool,
        handshake_timeout: Duration,
    ) -> Result<(Sidecar, u16), StartError> {
        let dir = resource_dir
            .as_deref()
            .map(|r| r.join("sidecar").join("Tavotto"));
        Self::launch(
            resource_dir,
            log_dir,
            nonce,
            project,
            config_dir,
            locale,
            safe,
            handshake_timeout,
        )
        .map_err(|e| {
            if crate::rescue::install_check_applies(e.info.code) {
                let result = dir
                    .as_deref()
                    .map_or(install_check::Inspection::NOT_CHECKED, |d| {
                        install_check::check(d, install_check::BUDGET)
                    });
                e.with_install_check(result)
            } else {
                e
            }
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn launch(
        resource_dir: Option<PathBuf>,
        log_dir: &Path,
        nonce: &str,
        project: Option<&crate::OpenRequest>,
        config_dir: Option<&Path>,
        locale: crate::i18n::Locale,
        safe: bool,
        handshake_timeout: Duration,
    ) -> Result<(Sidecar, u16), StartError> {
        use crate::rescue::{code, stage};
        let m = crate::i18n::text(locale);
        let ServiceCommand {
            exe,
            args: extra_args,
            bundled_internal,
        } = resolve_command(resource_dir.as_deref(), locale).map_err(|e| {
            StartError::new(stage::LOCATE, code::SIDECAR_NOT_FOUND, e)
                .with_install_files(probe_install_files(resource_dir.as_deref()))
        })?;

        std::fs::create_dir_all(log_dir).map_err(|e| {
            StartError::new(
                stage::LAUNCH,
                code::SIDECAR_LOG_UNAVAILABLE,
                fill2(
                    m.sidecar_log_dir_failed,
                    &log_dir.display().to_string(),
                    &e.to_string(),
                ),
            )
        })?;
        let log_path = log_dir.join("sidecar.log");
        let log_out = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&log_path)
            .map_err(|e| {
                StartError::new(
                    stage::LAUNCH,
                    code::SIDECAR_LOG_UNAVAILABLE,
                    fill2(
                        m.sidecar_log_open_failed,
                        &log_path.display().to_string(),
                        &e.to_string(),
                    ),
                )
            })?;
        // 本次启动的日志从这里开始：超时后只在这之后新增的部分里找启动阶段标记（上一次启动留下的不算）
        let log_start = startup_phase::log_len(&log_path);
        let log_err = log_out.try_clone().map_err(|e| {
            StartError::new(
                stage::LAUNCH,
                code::SIDECAR_LOG_UNAVAILABLE,
                m.sidecar_log_clone_failed.replace("{err}", &e.to_string()),
            )
        })?;

        // 已在这里打开本轮日志。握手同用应用的目录，不再要求系统临时目录也可用。
        let handshake = log_dir.join(format!(
            "tavotto-handshake-{}-{:016x}.json",
            std::process::id(),
            rand::random::<u64>()
        ));
        let _cleanup = HandshakeFiles(&handshake);

        let mut cmd = Command::new(&exe);
        cmd.args(&extra_args);
        append_open_args(&mut cmd, project, safe);
        // 「联系作者」（ADR 0145）选线路要用“大陆环境”的结论；判据只有一处（`app_update::source_order`，ADR 0121），
        // 引擎读这个环境变量，不在 Python 里再抄一份时区 / 语言表。界面语言此刻还不知道——引擎侧另有 zh-CN 兜底。
        let region = match crate::app_update::detect_order(None).first() {
            Some(crate::app_update::Source::Mirror) => "cn",
            _ => "global",
        };
        // 测试版自己的版本号（`1.0.4-beta.57`）只有壳知道，引擎的 `__version__` 不带后缀；设置页要显示它（ADR 0234 第三期）
        cmd.env_remove("TAVOTTO_BETA_VERSION");
        if env!("TAVOTTO_CHANNEL") == "beta" {
            cmd.env("TAVOTTO_BETA_VERSION", env!("TAVOTTO_APP_VERSION"));
        }
        // 提权复制（ADR 0173）要拉起壳自己带固定子命令：引擎不猜路径，只认壳放进来的这一个
        if let Ok(shell) = std::env::current_exe() {
            cmd.env("TAVOTTO_SHELL_EXE", shell);
        }
        cmd.arg("--desktop-sidecar")
            // 壳只经 stdin 交付本次凭据和父 PID。遗留的独立调试值会让服务跳过首行。
            .env_remove("TAVOTTO_DESKTOP_NONCE")
            .env_remove("TAVOTTO_DESKTOP_PARENT_PID")
            .env("TAVOTTO_DESKTOP_HANDSHAKE", &handshake)
            .env("TAVOTTO_NETWORK_REGION", region)
            .stdin(Stdio::piped())
            .stdout(Stdio::from(log_out))
            .stderr(Stdio::from(log_err));
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = spawn_service(
            || cmd.spawn(),
            cfg!(windows),
            bundled_internal.as_deref(),
            std::thread::sleep,
        )
        .map_err(|e| launch_error(&exe, e, locale))?;

        // 凭据走 stdin 首行；这条管道随后保持打开作为「父进程还活着」的信号。
        // 同一行带上建议端口：sidecar 占得到就用它，占不到自己退回系统分配（desktop.py）
        let memory_path = port_memory::path(config_dir);
        let stored = port_memory::load(memory_path.as_deref());
        let preferred = port_memory::preferred(stored, rand::random::<u16>());
        let mut stdin = child.stdin.take().ok_or_else(|| {
            stop_unready(&mut child);
            StartError::new(
                stage::LAUNCH,
                code::SIDECAR_STDIN_FAILED,
                m.sidecar_stdin_missing,
            )
        })?;
        let mut hello = serde_json::json!({
            "nonce": nonce,
            "parent_pid": std::process::id(),
        });
        hello[port_memory::HELLO_FIELD] = serde_json::json!(preferred);
        if safe {
            hello[safe_start::HELLO_FIELD] = serde_json::json!(true);
        }
        send_hello(
            &mut child,
            &mut stdin,
            &format!("{hello}\n"),
            &log_path,
            log_start,
            m,
        )?;

        let deadline = Instant::now() + handshake_timeout;
        // 握手文件只证明端口已经 listen。Python 还可能卡在 serve_forever 之前。
        // 先用公开的只读 GET 等到 HTTP 应答，再记端口、交给窗口导航。登录仍只由页面做一次。
        let mut announced = None;
        let mut probes = 0;
        let port = loop {
            if announced.is_none() {
                if let Some(hs) = std::fs::read_to_string(&handshake)
                    .ok()
                    .and_then(|text| serde_json::from_str::<Handshake>(&text).ok())
                {
                    if !hs.ready {
                        stop_unready(&mut child);
                        return Err(StartError::new(
                            stage::HANDSHAKE,
                            code::SIDECAR_HANDSHAKE_FAILED,
                            hs.error.unwrap_or_else(|| m.sidecar_start_failed.into()),
                        ));
                    }
                    announced = hs.port.filter(|p| *p != 0);
                    if announced.is_none() {
                        stop_unready(&mut child);
                        return Err(StartError::new(
                            stage::HANDSHAKE,
                            code::SIDECAR_HANDSHAKE_FAILED,
                            m.sidecar_handshake_no_port,
                        ));
                    }
                }
            }
            if let Ok(Some(status)) = child.try_wait() {
                return Err(exited_error(status, &log_path, log_start, m));
            }
            let reply = announced.map(|p| {
                probes += 1;
                crate::remote::sidecar_ready(p, deadline).map(|()| p)
            });
            if reply.is_some() {
                if let Ok(Some(status)) = child.try_wait() {
                    return Err(exited_error(status, &log_path, log_start, m));
                }
            }
            if Instant::now() >= deadline {
                stop_unready(&mut child);
                return Err(StartError::new(
                    stage::HANDSHAKE,
                    code::SIDECAR_TIMEOUT,
                    m.sidecar_timeout,
                )
                // 卡在启动的哪一步：闭集值，不含日志原文（TVD-DT76）
                .with_startup_phase(startup_phase::from_log(&log_path, log_start)));
            }
            match reply {
                Some(Ok(p)) => break p,
                // 只给连接中断两次补问机会。不重启进程、不请求用户项目、不重发凭据。
                Some(Err(crate::remote::ConnectError::Unreachable)) if probes < 3 => {}
                Some(Err(_)) => {
                    stop_unready(&mut child);
                    return Err(StartError::new(
                        stage::HANDSHAKE,
                        code::SIDECAR_HANDSHAKE_FAILED,
                        m.sidecar_start_failed,
                    ));
                }
                None => {}
            }
            std::thread::sleep(
                Duration::from_millis(100).min(deadline.saturating_duration_since(Instant::now())),
            );
        };

        let next = port_memory::after_launch(stored, preferred, port);
        if let Some(mem) = next.filter(|n| Some(*n) != stored) {
            port_memory::store(memory_path.as_deref(), &mem);
        }

        Ok((
            Sidecar {
                child: Mutex::new(Some(child)),
                stdin: Mutex::new(Some(stdin)),
                log_path,
            },
            port,
        ))
    }

    /// 引擎有没有自己（意外）退出了。非阻塞。
    ///
    /// - 还在跑 / 已被 [`Sidecar::shutdown`] 收走（`child` 被 take）→ `None`：
    ///   **shutdown 之后的 `None` 是正常关闭，不是崩溃**；
    /// - 已退出 → 回收子进程（置空，之后 `shutdown` 是空操作）并返回闭集类型，
    ///   不带 status 文本与日志（退出标记的内容见 `exit_marker`）。
    pub fn poll_exit(&self) -> Option<crate::exit_marker::EngineExit> {
        let mut guard = self.child.lock().unwrap();
        let status = guard.as_mut()?.try_wait().ok().flatten()?;
        guard.take();
        drop(self.stdin.lock().unwrap().take());
        Some(crate::exit_marker::EngineExit::classify(status.code()))
    }

    /// 优雅退出：关 stdin（EOF → sidecar 自行收 worker/AI 并退出），
    /// 限时等不到再 kill。幂等。
    pub fn shutdown(&self) {
        drop(self.stdin.lock().unwrap().take());
        let Some(mut child) = self.child.lock().unwrap().take() else {
            return;
        };
        let deadline = Instant::now() + SHUTDOWN_GRACE;
        loop {
            match child.try_wait() {
                Ok(Some(_)) => return,
                Ok(None) if Instant::now() < deadline => {
                    std::thread::sleep(Duration::from_millis(100));
                }
                _ => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return;
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn startup_only_forwards_unambiguous_stem_hints() {
        let args = |open: Option<&crate::OpenRequest>, safe| {
            let mut cmd = Command::new("unused");
            append_open_args(&mut cmd, open, safe);
            cmd.get_args()
                .map(|a| a.to_string_lossy().into_owned())
                .collect::<Vec<_>>()
        };
        let mut req = crate::OpenRequest {
            project: "/project with spaces".into(),
            stem: Some("-my figure".into()),
            native: None,
            pick: None,
        };
        let project = ["--figures", "/project with spaces"];
        assert!(args(None, false).is_empty());
        assert_eq!(
            args(Some(&req), false),
            [
                "--figures",
                "/project with spaces",
                "--open-stem=-my figure"
            ]
        );
        assert_eq!(args(Some(&req), true), project);
        req.native = Some("private-handoff".into());
        assert_eq!(args(Some(&req), false), project);
        req.native = None;
        req.stem = None;
        req.pick = Some("choose.py".into());
        assert_eq!(args(Some(&req), false), project);
    }
    use crate::exit_marker::EngineExit;

    fn fake(args: &[&str]) -> Sidecar {
        #[cfg(unix)]
        let mut cmd = Command::new("sh");
        #[cfg(unix)]
        cmd.arg("-c");
        #[cfg(windows)]
        let mut cmd = Command::new("cmd");
        #[cfg(windows)]
        cmd.arg("/C");
        cmd.args(args).stdin(Stdio::piped());
        let mut child = spawn_gate(|| cmd.spawn()).unwrap();
        let stdin = child.stdin.take();
        Sidecar {
            child: Mutex::new(Some(child)),
            stdin: Mutex::new(stdin),
            log_path: PathBuf::new(),
        }
    }

    fn wait_exit(sc: &Sidecar) -> Option<EngineExit> {
        let deadline = Instant::now() + Duration::from_secs(10);
        while Instant::now() < deadline {
            if let Some(k) = sc.poll_exit() {
                return Some(k);
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        None
    }

    #[test]
    fn poll_exit_reports_a_nonzero_exit_once() {
        let sc = fake(&["exit 3"]);
        assert_eq!(wait_exit(&sc), Some(EngineExit::Nonzero));
        assert_eq!(sc.poll_exit(), None, "reported once");
        sc.shutdown(); // 之后的 shutdown 是空操作
    }

    #[test]
    fn poll_exit_reports_a_zero_exit() {
        let sc = fake(&["exit 0"]);
        assert_eq!(wait_exit(&sc), Some(EngineExit::Zero));
    }

    #[cfg(unix)]
    #[test]
    fn poll_exit_reports_a_signal_death() {
        let sc = fake(&["kill -9 $$"]);
        assert_eq!(wait_exit(&sc), Some(EngineExit::Signal));
    }

    #[test]
    fn a_running_engine_is_not_an_exit() {
        #[cfg(unix)]
        let sc = fake(&["cat >/dev/null"]); // 读 stdin 直到 EOF
        #[cfg(windows)]
        let sc = fake(&["more >nul"]);
        assert_eq!(sc.poll_exit(), None);
        sc.shutdown();
    }

    #[test]
    fn setup_failure_or_closed_window_reaps_an_already_started_engine() {
        for setup_finished in [false, true] {
            #[cfg(unix)]
            let sc = fake(&["cat >/dev/null"]);
            #[cfg(windows)]
            let sc = fake(&["more >nul"]);
            let (ready, window) = std::sync::mpsc::channel();
            if setup_finished {
                ready.send(()).unwrap();
            }
            drop(ready);
            let win =
                crate::main_after_setup(Some(window), || (!setup_finished).then_some(1), Some(&sc));
            let reaped = sc.child.lock().unwrap().is_none() && sc.stdin.lock().unwrap().is_none();
            sc.shutdown();
            assert_eq!(win, None);
            assert!(reaped, "setup_finished={setup_finished}");
        }
    }

    #[test]
    fn poll_exit_after_shutdown_is_none_not_a_crash() {
        #[cfg(unix)]
        let sc = fake(&["cat >/dev/null"]);
        #[cfg(windows)]
        let sc = fake(&["more >nul"]);
        sc.shutdown(); // 正常关闭：EOF → 子进程以 0 退出
        assert_eq!(sc.poll_exit(), None);
    }
    // ---- 启动失败的结构化事实（阶段 / 稳定码 / 退出码）：shell 最小报告只读这些，不读错误原文 ----
    #[test]
    fn spawn_retries_only_a_busy_executable_before_process_creation() {
        use std::io::Error;
        for (windows, code) in [(true, 32), (true, 33), (false, 26)] {
            for locked in 0..=5 {
                let mut attempts = 0;
                let mut sleeps = vec![];
                let child = spawn_when_available(
                    || {
                        attempts += 1;
                        if attempts <= locked {
                            Err(Error::from_raw_os_error(code))
                        } else {
                            Ok(42)
                        }
                    },
                    windows,
                    || false,
                    |d| sleeps.push(d.as_millis()),
                );
                assert_eq!(child.unwrap(), 42);
                assert_eq!(attempts, locked + 1);
                assert_eq!(sleeps, &[50, 150, 300, 500, 1000][..locked]);
            }
        }
        // A policy denial on the second attempt must stop retries and remain the reported error.
        for (windows, hard) in [
            (true, 5),
            (true, 225),
            (true, 226),
            (true, 1260),
            (true, 4551),
            (true, 4581),
            (true, 577),
            (true, 2),
            (true, 193),
            (true, 26),
            (false, 13),
            (false, 32),
            (false, 33),
        ] {
            for locked in 0..=1 {
                let mut waits = 0;
                let mut attempts = 0;
                let err = spawn_when_available(
                    || {
                        attempts += 1;
                        let code = if attempts > locked {
                            hard
                        } else if windows {
                            32
                        } else {
                            26
                        };
                        Err::<(), _>(Error::from_raw_os_error(code))
                    },
                    windows,
                    || false,
                    |_| waits += 1,
                )
                .unwrap_err();
                assert_eq!((attempts, waits), (locked + 1, locked));
                assert_eq!(err.raw_os_error(), Some(hard));
            }
        }
    }

    #[test]
    fn spawn_import_locks_share_the_executable_budget_and_cannot_veto_launch() {
        // The module check is advisory. After all five delays, the OS still decides
        // whether this build can launch even if an import has become optional.
        use std::cell::Cell;
        for windows in [false, true] {
            for held in 0..=6 {
                let probes = Cell::new(0);
                let mut attempts = 0;
                let mut waits = Vec::new();
                let child = spawn_when_available(
                    || {
                        attempts += 1;
                        Ok(42)
                    },
                    windows,
                    || {
                        probes.set(probes.get() + 1);
                        probes.get() <= held
                    },
                    |d| waits.push(d.as_millis()),
                )
                .unwrap();
                assert_eq!((child, attempts), (42, 1));
                let stop = if windows { held.min(5) } else { 0 };
                assert_eq!(waits, [50, 150, 300, 500, 1000][..stop]);
                assert_eq!(probes.get(), if windows { (held + 1).min(5) } else { 0 });
            }
        }
        let mut attempts = 0;
        let mut elapsed = Duration::ZERO;
        let mut pending = 3;
        let err = spawn_when_available(
            || {
                attempts += 1;
                Err::<(), _>(std::io::Error::from_raw_os_error(32))
            },
            true,
            || {
                if pending == 0 {
                    return false;
                }
                pending -= 1;
                true
            },
            |d| elapsed += d,
        )
        .unwrap_err();
        assert_eq!(err.raw_os_error(), Some(32));
        assert_eq!((attempts, elapsed), (3, Duration::from_secs(2)));
    }

    #[test]
    fn spawn_permanent_lock_ends_after_two_seconds_of_backoff() {
        let mut attempts = 0;
        let mut total = Duration::ZERO;
        let err = spawn_when_available(
            || {
                attempts += 1;
                assert!(attempts <= 6);
                Err::<(), _>(std::io::Error::from_raw_os_error(if attempts == 6 {
                    33
                } else {
                    32
                }))
            },
            true,
            || false,
            |wait| total += wait,
        )
        .unwrap_err();
        assert_eq!(err.raw_os_error(), Some(33));
        assert_eq!((attempts, total), (6, Duration::from_secs(2)));
    }

    // Windows may still hold a read handle after the previous child exited.
    // Prepare a real exclusive lock before starting any measured CreateProcess
    // attempt. Only ERROR_SHARING_VIOLATION is transient in this test setup.
    #[cfg(windows)]
    pub(super) fn lock_test_copy(
        exe: &Path,
        mut wait: impl FnMut(Duration),
    ) -> std::io::Result<std::fs::File> {
        use std::os::windows::fs::OpenOptionsExt;

        let open = || OpenOptions::new().read(true).share_mode(0).open(exe);
        for _ in 0..80 {
            match open() {
                Err(e) if e.raw_os_error() == Some(32) => wait(Duration::from_millis(25)),
                result => return result,
            }
        }
        open()
    }

    #[cfg(windows)]
    #[test]
    fn spawn_fixture_waits_only_for_sharing_and_stops_on_persistent_contention() {
        let temp = scratch("lock-setup");
        let exe = temp.join("fixture");
        let mut waits = 0;
        let absent = lock_test_copy(&exe, |_| waits += 1).unwrap_err();
        assert_eq!((absent.raw_os_error(), waits), (Some(2), 0));
        std::fs::write(&exe, b"fixture").unwrap();
        let mut reader = Some(std::fs::File::open(&exe).unwrap());
        let exclusive = lock_test_copy(&exe, |delay| {
            waits += 1;
            if reader.take().is_none() {
                std::thread::sleep(delay);
            }
        })
        .unwrap();
        assert!((1..=80).contains(&waits));
        let mut elapsed = Duration::ZERO;
        let last = lock_test_copy(&exe, |delay| elapsed += delay).unwrap_err();
        assert_eq!(last.raw_os_error(), Some(32));
        assert_eq!(elapsed, Duration::from_secs(2));
        drop(exclusive);
        std::fs::remove_dir_all(temp).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn spawn_waits_for_locked_desktop_imports_but_skips_optional_libraries() {
        let dir = scratch("locked-imports");
        let mut released = 0;
        let mut paths = std::collections::HashSet::new();
        for name in STARTUP_MODULES
            .into_iter()
            .chain(BOOT_FILES)
            .filter(|s| !s.is_empty())
        {
            let path = dir.join(name);
            assert!(paths.insert(path.clone()));
            std::fs::write(&path, b"native module").unwrap();
            let mut handle = Some(lock_test_copy(&path, std::thread::sleep).unwrap());
            let mut attempts = 0;
            let mut waits = vec![];
            spawn_service(
                || {
                    attempts += 1;
                    std::fs::File::open(&path).map(|_| ())
                },
                true,
                Some(&dir),
                |d| {
                    waits.push(d.as_millis());
                    drop(handle.take());
                },
            )
            .unwrap();
            assert_eq!(attempts, 1, "{name}");
            assert_eq!(waits, [50], "{name}");
            released += 1;
        }
        for name in [
            "_decimal.pyd",
            "optional.dll",
            "runtime/_socket.pyd",
            "python3.dll",
            "VCRUNTIME140_1.dll",
        ] {
            let path = dir.join(name);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, b"optional").unwrap();
            let handle = lock_test_copy(&path, std::thread::sleep).unwrap();
            spawn_service(|| Ok(()), true, Some(&dir), |_| panic!("{name}")).unwrap();
            drop(handle);
        }
        std::fs::remove_dir_all(dir).unwrap();
        println!("TAVOTTO_TEST_BUSY_IMPORTS={released}");
    }

    #[cfg(windows)]
    #[test]
    fn spawn_prevents_a_boot_dialog_only_on_a_confirmed_persistent_lock() {
        let dir = scratch("boot-dialog");
        for name in BOOT_FILES.into_iter().filter(|s| !s.is_empty()) {
            let path = dir.join(name);
            std::fs::write(&path, b"required").unwrap();
            let mut handle = Some(lock_test_copy(&path, std::thread::sleep).unwrap());
            // External commands and non-Windows services do not consume this bundle.
            for (windows, internal) in [(false, Some(dir.as_path())), (true, None)] {
                spawn_service(|| Ok(()), windows, internal, |_| panic!("unexpected wait")).unwrap();
            }
            let mut waits = Vec::new();
            let error = spawn_service::<()>(
                || panic!("would start a blocked bootloader"),
                true,
                Some(&dir),
                |d| waits.push(d.as_millis()),
            )
            .unwrap_err();
            assert_eq!(waits, [50, 150, 300, 500, 1000]);
            assert_eq!(error.raw_os_error(), Some(32));
            // A release even during the very last delay still permits one launch.
            let mut elapsed = Duration::ZERO;
            let mut attempts = 0;
            spawn_service(
                || {
                    attempts += 1;
                    std::fs::File::open(&path).map(|_| ())
                },
                true,
                Some(&dir),
                |d| {
                    elapsed += d;
                    if elapsed >= Duration::from_secs(2) {
                        drop(handle.take());
                    }
                },
            )
            .unwrap();
            assert_eq!((attempts, elapsed), (1, Duration::from_secs(2)));
        }
        std::fs::remove_dir_all(dir).unwrap();
        println!("TAVOTTO_TEST_BOOT_DIALOG=guarded");
    }

    #[cfg(windows)]
    #[test]
    fn spawn_survives_a_real_windows_sharing_violation() {
        let temp = scratch("locked-exe");
        let exe = temp.join("locked.exe");
        std::fs::copy(std::env::current_exe().unwrap(), &exe).unwrap();
        // One real CreateProcess failure per held lock, including every
        // permitted release point and an unrecoverable sixth attempt. Use the
        // real delays once in nightly and virtual time for repeated samples.
        let soak = std::env::var_os("TAVOTTO_TEST_WINDOWS_LOCK_SOAK").is_some();
        let delays = [50_u128, 150, 300, 500, 1000];
        let cases = if soak { 300 } else { delays.len() };
        let mut recovered = 0;
        let mut setup_wait = Duration::ZERO;
        for trial in 0..=cases {
            let release_at = if trial == cases {
                delays.len() + 1
            } else {
                trial % delays.len() + 1
            };
            let mut lock = Some(
                lock_test_copy(&exe, |delay| {
                    setup_wait += delay;
                    std::thread::sleep(delay);
                })
                .unwrap_or_else(|e| panic!("lock setup for trial {trial}: {e}")),
            );
            let mut cmd = Command::new(&exe);
            cmd.arg("--list")
                .stdin(Stdio::piped())
                .stdout(Stdio::null())
                .stderr(Stdio::null());
            let mut waits = vec![];
            let mut attempts = 0;
            let result = spawn_when_available(
                || {
                    attempts += 1;
                    cmd.spawn()
                },
                true,
                || false,
                |d| {
                    waits.push(d.as_millis());
                    if soak && trial < delays.len() {
                        std::thread::sleep(d);
                    }
                    if waits.len() == release_at {
                        drop(lock.take());
                    }
                },
            );
            drop(lock);
            match result {
                Ok(mut child) => {
                    let piped = child.stdin.is_some();
                    let status = child.wait().unwrap();
                    assert!(piped && status.success());
                    assert!(trial < cases);
                    assert_eq!(attempts, release_at + 1);
                    assert_eq!(waits, delays[..release_at]);
                    recovered += 1;
                }
                Err(err) => {
                    assert_eq!(trial, cases, "trial {trial}: {err}");
                    assert_eq!(err.raw_os_error(), Some(32));
                    assert_eq!(attempts, delays.len() + 1);
                    assert_eq!(waits, delays);
                }
            }
        }
        std::fs::remove_dir_all(temp).unwrap();
        assert_eq!(recovered, cases);
        println!("TAVOTTO_TEST_LOCK_SETUP_WAIT_MS={}", setup_wait.as_millis());
        println!("TAVOTTO_TEST_BUSY_RECOVERED={recovered}/{cases}");
    }

    fn scratch(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!(
            "tavotto-sidecar-test-{tag}-{}-{:08x}",
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    /// 测试里「写出可执行脚本」与「任何 fork」互斥。
    ///
    /// 并行用例里一个线程在写假 sidecar（fd 以写方式开着）时，另一个线程 fork 出的子进程会在 exec 之前
    /// 继承这个 fd；写线程关掉 fd 后立刻 exec 那份脚本，就撞上 ETXTBSY（"Text file busy"），
    /// 被误判成 `sidecar_spawn_failed`（偶发红，见 lessons）。锁住「写」与「spawn」两类操作：
    /// `spawn()` 返回时子进程必已 exec（CLOEXEC 管道），所以写的窗口里不会有人带着那个 fd 在途。
    /// 产品里不写正在启动的 exe，没有这个竞态。
    fn spawn_gate<T>(f: impl FnOnce() -> T) -> T {
        static GATE: Mutex<()> = Mutex::new(());
        let _held = GATE.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        f()
    }

    /// 在假资源目录里放一个「打包的 sidecar」。
    fn bundled(res: &Path, body: &[u8]) {
        spawn_gate(|| write_bundled(res, body));
    }

    fn write_bundled(res: &Path, body: &[u8]) {
        let exe = res.join("sidecar").join("Tavotto").join(bundled_exe_name());
        std::fs::create_dir_all(exe.parent().unwrap()).unwrap();
        std::fs::write(&exe, body).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&exe, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
    }

    fn start_in(res: &Path, log_dir: &Path) -> StartError {
        let started = spawn_gate(|| {
            Sidecar::start(
                Some(res.to_path_buf()),
                log_dir,
                "n",
                None,
                None,
                crate::i18n::DEFAULT_LOCALE,
                false,
                #[cfg(windows)]
                |_| {},
            )
        });
        match started {
            Ok(_) => panic!("must not start"),
            Err(e) => e,
        }
    }

    #[test]
    fn the_install_probe_reports_which_of_the_three_pieces_exist() {
        use crate::rescue::InstallFiles;
        let facts = |sidecar_dir, internal_dir, exe| {
            Some(InstallFiles {
                sidecar_dir,
                internal_dir,
                exe,
            })
        };
        // 资源目录拿不到：整体 None（与「三项都缺」区分）
        assert_eq!(probe_install_files(None), None);
        // 整个 sidecar 目录不在
        let res = scratch("res");
        assert_eq!(probe_install_files(Some(&res)), facts(false, false, false));
        // 全在
        bundled(&res, b"x");
        std::fs::create_dir_all(res.join("sidecar").join("Tavotto").join("_internal")).unwrap();
        assert_eq!(probe_install_files(Some(&res)), facts(true, true, true));
        // 缺 exe（杀软隔离的形状）：目录与 _internal 还在
        std::fs::remove_file(res.join("sidecar").join("Tavotto").join(bundled_exe_name())).unwrap();
        assert_eq!(probe_install_files(Some(&res)), facts(true, true, false));
        // 同名目录不算 exe（is_file，不是 exists）
        std::fs::create_dir(res.join("sidecar").join("Tavotto").join(bundled_exe_name())).unwrap();
        assert_eq!(probe_install_files(Some(&res)), facts(true, true, false));
    }

    #[test]
    fn a_missing_bundled_sidecar_is_a_locate_failure_that_carries_the_install_facts() {
        if source_tree_venv_bin().is_some() {
            return; // 开发机上源码树回退会找到 .venv 里的入口，locate 不会失败
        }
        let res = scratch("res");
        let dir = res.join("sidecar").join("Tavotto");
        std::fs::create_dir_all(dir.join("_internal")).unwrap();
        let e = start_in(&res, &scratch("logs"));
        assert_eq!((e.info.stage, e.info.code), ("locate", "sidecar_not_found"));
        assert_eq!(
            e.info.install_files,
            Some(crate::rescue::InstallFiles {
                sidecar_dir: true,
                internal_dir: true,
                exe: false
            })
        );
    }

    #[test]
    fn an_unwritable_log_dir_is_a_launch_failure_with_a_stable_code() {
        let res = scratch("res");
        bundled(&res, b"x");
        let blocker = scratch("blk").join("file");
        std::fs::write(&blocker, b"x").unwrap();
        // 日志目录建在一个普通文件下面：create_dir_all 必然失败
        let e = start_in(&res, &blocker.join("logs"));
        assert_eq!(
            (e.info.stage, e.info.code, e.info.exit_code),
            ("launch", "sidecar_log_unavailable", None)
        );
        assert!(
            !e.message.is_empty(),
            "the human-readable message is still there"
        );
    }

    #[cfg(unix)]
    #[test]
    fn a_sidecar_that_dies_during_the_handshake_reports_its_exit_code_not_its_stderr() {
        let res = scratch("res");
        // Enter the handshake only after the parent has delivered its bootstrap line.
        // Exiting before that races the separate launch-stage stdin failure path.
        bundled(
            &res,
            b"#!/bin/sh\nIFS= read -r hello\necho SECRET_STDERR_TEXT >&2\nexit 3\n",
        );
        let logs = scratch("logs");
        let e = start_in(&res, &logs);
        assert_eq!(
            (e.info.stage, e.info.code, e.info.exit_code),
            ("handshake", "sidecar_exited", Some(3))
        );
        // 原文（含 stderr 尾巴）只在 message 里；结构化事实里没有任何文本
        assert!(e.message.contains("SECRET_STDERR_TEXT"));
        let facts = serde_json::to_string(&e.info).unwrap();
        assert!(!facts.contains("SECRET_STDERR_TEXT"));
    }

    /// 握手前提前退出（TVD-MHQJ）也记本次启动的最后一个阶段：分清是没跑到导入完（装坏了 / 杀软）还是在打开项目时崩了。
    #[cfg(unix)]
    #[test]
    fn a_sidecar_that_exits_during_the_handshake_records_the_last_startup_phase_of_this_launch() {
        let res = scratch("res");
        let logs = scratch("logs");
        // 上一次启动留在日志里的标记不算本次
        std::fs::write(
            logs.join("sidecar.log"),
            "TAVOTTO_STARTUP_PHASE=serving\nold run\n",
        )
        .unwrap();
        bundled(
            &res,
            b"#!/bin/sh\nIFS= read -r hello\necho TAVOTTO_STARTUP_PHASE=imports_done >&2\necho TAVOTTO_STARTUP_PHASE=project_open >&2\necho 'Traceback /home/u/secret' >&2\nexit 1\n",
        );
        let e = start_in(&res, &logs);
        assert_eq!(
            (
                e.info.stage,
                e.info.code,
                e.info.exit_code,
                e.info.startup_phase
            ),
            ("handshake", "sidecar_exited", Some(1), Some("project_open"))
        );
        let facts = serde_json::to_string(&e.info).unwrap();
        assert!(
            !facts.contains("secret"),
            "no log text in the structured facts"
        );
    }

    /// 引擎没握手就退出 / 超时：再核一遍安装文件，结论进失败事实（TVD-MHQJ：杀软隔离了 `_internal` 里的文件，三个布尔值看不出来）。
    #[cfg(unix)]
    #[test]
    fn an_engine_that_never_shook_hands_gets_an_install_check_and_others_do_not() {
        let body = b"#!/bin/sh\nIFS= read -r hello\nexit 1\n";
        let manifest = |res: &Path, files: &[&str]| {
            let dir = res.join("sidecar").join("Tavotto");
            std::fs::create_dir_all(dir.join("_internal")).unwrap();
            let mut text = format!("{}\n", install_check::HEADER);
            for f in files {
                text.push_str(f);
                text.push('\n');
            }
            std::fs::write(dir.join(install_check::MANIFEST_NAME), text).unwrap();
        };
        // 清单里列的 .pyd 不在了 → missing
        let res = scratch("res");
        bundled(&res, body);
        manifest(&res, &[bundled_exe_name(), "_internal/_socket.pyd"]);
        let e = start_in(&res, &scratch("logs"));
        assert_eq!(
            (e.info.code, e.info.install_check),
            ("sidecar_exited", Some(install_check::MISSING))
        );
        // 都在 → intact（崩溃不是文件的事，不放行重装）
        let res = scratch("res");
        bundled(&res, body);
        manifest(&res, &[bundled_exe_name(), "_internal/_socket.pyd"]);
        std::fs::write(res.join("sidecar/Tavotto/_internal/_socket.pyd"), b"x").unwrap();
        let e = start_in(&res, &scratch("logs"));
        assert_eq!(e.info.install_check, Some(install_check::INTACT));
        // 没有清单（旧包 / 开发构建）→ unknown
        let res = scratch("res");
        bundled(&res, body);
        let e = start_in(&res, &scratch("logs"));
        assert_eq!(e.info.install_check, Some(install_check::UNKNOWN));
        // 起都没起来（spawn 失败）的不核：那条路有自己的事实
        let res = scratch("res");
        bundled(&res, b"x");
        {
            use std::os::unix::fs::PermissionsExt;
            let exe = res.join("sidecar").join("Tavotto").join(bundled_exe_name());
            std::fs::set_permissions(&exe, std::fs::Permissions::from_mode(0o644)).unwrap();
        }
        let e = start_in(&res, &scratch("logs"));
        assert_eq!(
            (e.info.code, e.info.install_check),
            ("sidecar_spawn_failed", None)
        );
    }

    /// 起一个 `sh -c body` 子进程，返回 (child, stdin)。
    #[cfg(unix)]
    fn spawn_sh(body: &str) -> (Child, ChildStdin) {
        let mut child = spawn_gate(|| {
            Command::new("sh")
                .args(["-c", body])
                .stdin(Stdio::piped())
                .spawn()
        })
        .unwrap();
        let stdin = child.stdin.take().unwrap();
        (child, stdin)
    }

    /// 写 hello 失败且子进程已退出（确定性：先等它退出、读端必已关闭）→ sidecar_exited + 退出码。
    #[cfg(unix)]
    #[test]
    fn a_hello_write_to_an_already_dead_sidecar_reports_its_exit_code() {
        let (mut child, mut stdin) = spawn_sh("echo SECRET_STDERR_TEXT >&2; exit 3");
        while child.try_wait().unwrap().is_none() {
            std::thread::sleep(Duration::from_millis(10));
        }
        let log = scratch("log").join("sidecar.log");
        std::fs::write(&log, b"SECRET_STDERR_TEXT\n").unwrap();
        let m = crate::i18n::text(crate::i18n::DEFAULT_LOCALE);
        let e = send_hello(&mut child, &mut stdin, "{}\n", &log, 0, m).unwrap_err();
        assert_eq!(
            (e.info.stage, e.info.code, e.info.exit_code),
            ("handshake", "sidecar_exited", Some(3))
        );
        assert!(e.message.contains("SECRET_STDERR_TEXT"));
    }

    // Calling wait/try_wait would reap a zombie and hide a missing wait in the
    // shell. Observe only the two PIDs, and require the parent as a positive control.
    #[cfg(unix)]
    fn child_state(pid: u32) -> Option<String> {
        let parent = std::process::id().to_string();
        let pid = pid.to_string();
        let output = spawn_gate(|| {
            Command::new("ps")
                .args(["-o", "pid=,ppid=,stat=", "-p", &format!("{parent},{pid}")])
                .output()
        })
        .unwrap();
        assert!(output.status.success());
        let table = String::from_utf8(output.stdout).unwrap();
        let mut visible = false;
        let mut state = None;
        for row in table.lines() {
            let mut fields = row.split_whitespace();
            let id = fields.next().unwrap();
            visible |= id == parent;
            if id == pid && fields.next().unwrap() == parent {
                state = Some(fields.next().unwrap().to_owned());
            }
        }
        assert!(visible, "ps missed the parent");
        state
    }

    /// 写失败而子进程仍在跑（自己关了 stdin 读端）→ 仍是 sidecar_stdin_failed，且不留孤儿。
    #[cfg(unix)]
    #[test]
    fn a_hello_write_to_a_live_sidecar_with_closed_stdin_is_a_stdin_failure() {
        let (mut child, mut stdin) = spawn_sh("exec 0<&-; exec sleep 30");
        assert!(child_state(child.id()).is_some());
        let log = scratch("log").join("sidecar.log");
        let m = crate::i18n::text(crate::i18n::DEFAULT_LOCALE);
        // 等 sh 真把 stdin 关掉：写到失败为止（sh 启动前管道缓冲区能吃下小写入）
        let mut last = Ok(());
        for _ in 0..200 {
            last = send_hello(&mut child, &mut stdin, "{}\n", &log, 0, m);
            if last.is_err() {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        let e = last.unwrap_err();
        assert_eq!(
            (e.info.stage, e.info.code, e.info.exit_code),
            ("launch", "sidecar_stdin_failed", None)
        );
        let pending = child_state(child.id());
        child.wait().unwrap();
        assert_eq!(pending, None, "send_hello left a child behind");
    }

    #[cfg(unix)]
    #[test]
    fn a_sidecar_that_cannot_be_executed_is_a_spawn_failure() {
        let res = scratch("res");
        bundled(&res, b"x");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let exe = res.join("sidecar").join("Tavotto").join(bundled_exe_name());
            std::fs::set_permissions(&exe, std::fs::Permissions::from_mode(0o644)).unwrap();
        }
        let e = start_in(&res, &scratch("logs"));
        assert_eq!(
            (e.info.stage, e.info.code),
            ("launch", "sidecar_spawn_failed")
        );
        // 没有执行权限 = EACCES：报告里记闭集类别，不记原文
        assert_eq!(e.info.spawn_error, Some("access_denied"));
    }

    /// 起一个会在握手前卡住的假 sidecar：读完 hello 后把它回显到 stderr（= 日志）、写若干阶段标记，然后睡着。
    #[cfg(unix)]
    fn start_hanging(res: &Path, logs: &Path, safe: bool, script_body: &str) -> StartError {
        bundled(
            res,
            format!("#!/bin/sh\nIFS= read -r hello\n{script_body}\nexec sleep 30\n").as_bytes(),
        );
        let started = spawn_gate(|| {
            Sidecar::start_with(
                Some(res.to_path_buf()),
                logs,
                "n",
                None,
                None,
                crate::i18n::DEFAULT_LOCALE,
                safe,
                Duration::from_millis(800),
            )
        });
        match started {
            Ok(_) => panic!("must not start"),
            Err(e) => e,
        }
    }

    #[cfg(unix)]
    #[test]
    fn shell_launch_ignores_inherited_debug_credentials_and_broken_system_temp() {
        // 只给单独的子进程注入旧值，其他并发测试的环境不变。
        const CHILD: &str = "TAVOTTO_TEST_HANDSHAKE_DIR";
        if let Some(dir) = std::env::var_os(CHILD) {
            let base = PathBuf::from(dir);
            let logs = base.join("données logs");
            let res = base.join("res");
            let error = start_hanging(
                &res,
                &logs,
                true,
                r#"set -e
if [ "${TAVOTTO_DESKTOP_NONCE+set}" = set ]; then echo stale-nonce >&2; fi
if [ "${TAVOTTO_DESKTOP_PARENT_PID+set}" = set ]; then echo stale-parent >&2; fi
printf 'PATH:%s\n' "$TAVOTTO_DESKTOP_HANDSHAKE" >&2
printf '{}' > "$TAVOTTO_DESKTOP_HANDSHAKE.tmp"
exit 41"#,
            );
            let output = std::fs::read_to_string(logs.join("sidecar.log")).unwrap();
            assert!(!output.contains("stale-"), "{output}");
            let path = output
                .lines()
                .find_map(|s| s.strip_prefix("PATH:"))
                .unwrap();
            assert_eq!(Path::new(path).parent(), Some(logs.as_path()));
            assert_eq!(error.info.exit_code, Some(41));
            assert!(!Path::new(&format!("{path}.tmp")).try_exists().unwrap());
            std::fs::write(base.join("checked"), b"ok").unwrap();
            return;
        }
        let base = scratch("isolated-launch");
        let invalid = base.join("not-a-directory");
        std::fs::write(&invalid, b"keep").unwrap();
        let result = spawn_gate(|| {
            Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "sidecar::tests::shell_launch_ignores_inherited_debug_credentials_and_broken_system_temp"])
                .env(CHILD, &base)
                .env("TMPDIR", &invalid)
                .env("TAVOTTO_DESKTOP_NONCE", "stale")
                .env("TAVOTTO_DESKTOP_PARENT_PID", "1")
                .env_remove("TAVOTTO_SIDECAR_EXE")
                .output()
                .unwrap()
        });
        assert_eq!(std::fs::read(&invalid).unwrap(), b"keep");
        let checked = base.join("checked").is_file();
        std::fs::remove_dir_all(&base).unwrap();
        assert!(
            result.status.success() && checked,
            "{}",
            String::from_utf8_lossy(&result.stdout)
        );
    }

    #[cfg(unix)]
    #[test]
    fn only_this_launch_can_report_a_handshake_write_failure() {
        let res = scratch("res");
        let logs = scratch("logs");
        for (script, hint) in [
            (
                "echo TAVOTTO_STARTUP_PHASE=serving >&2; exit 73",
                Some("handshake_file"),
            ),
            ("exit 73", None),
            ("echo TAVOTTO_STARTUP_PHASE=project_open >&2; exit 73", None),
            ("echo TAVOTTO_STARTUP_PHASE=serving >&2; exit 1", None),
        ] {
            let error = start_hanging(&res, &logs, false, script);
            assert_eq!(error.info.code, crate::rescue::code::SIDECAR_EXITED);
            assert_eq!(crate::rescue::startup_hint(&error.info), hint);
        }
        std::fs::remove_dir_all(res).unwrap();
        std::fs::remove_dir_all(logs).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn failed_startup_removes_its_unreadable_handshake_and_unpublished_temporary_file() {
        for (stop, expected) in [("exit 3", "sidecar_exited"), (":", "sidecar_timeout")] {
            let res = scratch("res");
            let logs = scratch("logs");
            let script = format!(
                r#"set -e
h="$TAVOTTO_DESKTOP_HANDSHAKE"
printf '{{' > "$h"
printf 'partial' > "$h.tmp"
printf 'keep' > "$h.other"
printf 'WROTE:%s\n' "$h" >&2
{stop}"#
            );
            let e = start_hanging(&res, &logs, false, &script);
            let log = std::fs::read_to_string(logs.join("sidecar.log")).unwrap();
            let h = log.lines().find_map(|l| l.strip_prefix("WROTE:")).unwrap();
            let tmp = format!("{h}.tmp");
            let other = format!("{h}.other");
            let left = [h, &tmp].map(|name| Path::new(name).try_exists().unwrap());
            assert_eq!(std::fs::read(&other).unwrap(), b"keep");
            for path in [h, &tmp, &other] {
                let _ = std::fs::remove_file(path);
            }
            let _ = std::fs::remove_dir_all(res);
            let _ = std::fs::remove_dir_all(logs);
            assert_eq!(e.info.code, expected);
            assert_eq!(left, [false, false], "{expected}");
        }
    }

    #[cfg(unix)]
    fn start_with_listener(port: u16, budget: Duration) -> Result<(Sidecar, u16), StartError> {
        let res = scratch("listen");
        let logs = scratch("logs");
        let body = format!(
            r#"#!/bin/sh
IFS= read -r hello
printf 'TAVOTTO_STARTUP_PHASE=serving\n' >&2
printf '{{"ready":true,"pid":%s,"port":{port}}}\n' "$$" > "$TAVOTTO_DESKTOP_HANDSHAKE"
while IFS= read -r line; do :; done
"#
        );
        bundled(&res, body.as_bytes());
        let result = spawn_gate(|| {
            Sidecar::start_with(
                Some(res.clone()),
                &logs,
                &crate::random_nonce(),
                None,
                None,
                crate::i18n::DEFAULT_LOCALE,
                false,
                budget,
            )
        });
        let _ = std::fs::remove_dir_all(&res);
        let _ = std::fs::remove_dir_all(&logs);
        result
    }

    #[cfg(unix)]
    #[test]
    fn a_dropped_readiness_probe_can_recover_without_restarting_the_engine() {
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            for attempt in 1..=2 {
                let mut stream = crate::remote::read_test_probe(&listener);
                if attempt == 2 {
                    stream
                        .write_all(b"HTTP/1.0 200 OK\r\n\r\n{\"version\":\"1\",\"build\":\"ui\"}")
                        .unwrap();
                }
            }
        });
        let result = start_with_listener(port, Duration::from_secs(5));
        let Ok((sidecar, connected)) = result else {
            panic!("did not recover");
        };
        sidecar.shutdown();
        server.join().unwrap();
        assert_eq!(connected, port);
    }

    #[cfg(unix)]
    #[test]
    fn interrupted_http_probes_stop_after_three_attempts() {
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            for _ in 0..3 {
                drop(crate::remote::read_test_probe(&listener));
            }
            listener
        });
        match start_with_listener(port, Duration::from_secs(5)) {
            Ok((sidecar, _)) => {
                sidecar.shutdown();
                panic!("connection interruptions cannot authorize navigation");
            }
            Err(err) => {
                assert_eq!(err.info.code, crate::rescue::code::SIDECAR_HANDSHAKE_FAILED);
                let listener = server.join().unwrap();
                assert_eq!(
                    listener.accept().unwrap_err().kind(),
                    std::io::ErrorKind::WouldBlock
                );
            }
        }
    }

    #[cfg(unix)]
    #[test]
    fn listening_without_an_http_response_cannot_finish_startup() {
        // Simulate a sidecar stalled between writing the handshake and
        // serve_forever. The TCP handshake succeeds, but HTTP cannot respond.
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let budget = Duration::from_millis(900);
        let start = Instant::now();
        let result = start_with_listener(port, budget);
        let elapsed = start.elapsed();
        match result {
            Ok((sidecar, _)) => {
                sidecar.shutdown();
                panic!("a listening port alone cannot authorize navigation");
            }
            Err(err) => {
                assert_eq!(err.info.code, crate::rescue::code::SIDECAR_TIMEOUT);
                assert_eq!(err.info.startup_phase, Some("serving"));
                assert!(elapsed >= budget);
                listener.set_nonblocking(true).unwrap();
                assert!(listener.accept().is_ok(), "did not check the HTTP listener");
            }
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_handshake_timeout_records_the_last_startup_phase_of_this_launch_only() {
        let res = scratch("res");
        let logs = scratch("logs");
        // 上一次启动留在日志里的标记不算本次
        std::fs::write(
            logs.join("sidecar.log"),
            "TAVOTTO_STARTUP_PHASE=serving\nold run\n",
        )
        .unwrap();
        let e = start_hanging(
            &res,
            &logs,
            false,
            "echo TAVOTTO_STARTUP_PHASE=interpreter >&2\necho TAVOTTO_STARTUP_PHASE=housekeeping >&2\necho 'free text /home/u/secret' >&2\necho TAVOTTO_STARTUP_PHASE=bogus >&2",
        );
        assert_eq!(
            (e.info.stage, e.info.code, e.info.startup_phase),
            ("handshake", "sidecar_timeout", Some("housekeeping"))
        );
        let facts = serde_json::to_string(&e.info).unwrap();
        assert!(
            !facts.contains("secret"),
            "no log text in the structured facts"
        );
    }

    #[cfg(unix)]
    #[test]
    fn a_handshake_timeout_without_any_marker_in_this_launch_is_none() {
        let res = scratch("res");
        let logs = scratch("logs");
        std::fs::write(logs.join("sidecar.log"), "TAVOTTO_STARTUP_PHASE=serving\n").unwrap();
        let e = start_hanging(&res, &logs, false, "true");
        assert_eq!(e.info.code, "sidecar_timeout");
        assert_eq!(e.info.startup_phase, Some("none"));
    }

    #[cfg(unix)]
    #[test]
    fn only_a_safe_start_puts_the_field_in_the_hello_line() {
        for (safe, want) in [(true, true), (false, false)] {
            let res = scratch("res");
            let logs = scratch("logs");
            // 把收到的 hello 原样回显进日志
            start_hanging(&res, &logs, safe, "echo \"HELLO:$hello\" >&2");
            let log = std::fs::read_to_string(logs.join("sidecar.log")).unwrap();
            let line = log
                .lines()
                .find(|l| l.starts_with("HELLO:"))
                .expect("hello echoed");
            let hello: serde_json::Value = serde_json::from_str(&line["HELLO:".len()..]).unwrap();
            let expected = serde_json::json!(true);
            assert_eq!(
                hello.get(safe_start::HELLO_FIELD),
                want.then_some(&expected)
            );
            assert_eq!(hello["nonce"], "n", "credentials are still sent");
        }
    }

    #[test]
    fn every_start_failure_code_in_the_source_is_in_the_closed_set() {
        // 源码里所有 `StartError::new(stage::X, code::Y, …)` 的 Y 都必须在 rescue::CODES 里（编译已保证存在，
        // 这里再保证没有人绕过常量直接写字符串字面量）
        let src = include_str!("sidecar.rs");
        let prod = &src[..src.find("#[cfg(test)]\nmod tests").unwrap()];
        assert!(!prod.contains("StartError::new(\"") && !prod.contains("FailureInfo::new(\""));
        assert!(!prod.contains("code: \""));
    }
}
