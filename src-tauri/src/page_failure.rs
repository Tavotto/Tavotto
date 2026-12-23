//! 主窗口的应用页没有加载出来 / 页面进程没了时，壳自带的失败页（`shell/page-failed.html`）背后的状态机与命令。
//!
//! 与原生救援页（`rescue.rs`）是两件事：那边管「引擎没起来、从未导航到应用页」，这里管「已经导航到应用页之后，
//! 页面自己没出来」。此时 `RescueState::entered` 已经置位、救援命令一律拒绝；这里不改那条语义，也不碰任何 `rescue_*`。
//!
//! 信号来源：Windows 是 WebView2 的导航与进程事件（`page_failure_win.rs`），macOS 是 WebKit 的内容进程终止回调；
//! Linux 没有对应的回调，不接。HTML 已经到了但脚本没起来由 `web/index.html` 的开机看门狗负责，不归这里。
//!
//! 判定全部在 [`Machine`]（纯函数，不认识 Tauri）：
//!
//! - 页面**还没接手**（没有 arm 过关窗 / 退出闸）时失败：自动重试一次，再失败显示 `load`；用户重新加载后再失败显示 `again`；
//! - 页面**接手过**之后进程没了：显示 `crash`；macOS 先静默重新加载一次（每次启动引擎一回，用户亲手重新加载后再给一回）；
//! - 「重新启动」只在 `again` 上、且从未有页面接手过或引擎已经退出时允许（引擎都没了，重新加载不可能成功）。
//!   接手过、引擎还在的会话重新加载又失败时回到 `load`（同样先自动重试一次），不落到一颗按了会被拒绝的「重新启动」上。
//!
//! 日志只写闭集原因码与 WebView2 错误枚举名，不写地址、nonce、路径。

use std::io::Write as _;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::Duration;

use percent_encoding::{utf8_percent_encode, NON_ALPHANUMERIC};
use tauri::Manager;

/// 失败原因（闭集；写日志，也是页面「错误代码」显示的那个词）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Reason {
    LoadFailed,
    ProcessGone,
}

impl Reason {
    pub fn code(self) -> &'static str {
        match self {
            Reason::LoadFailed => "page_load_failed",
            Reason::ProcessGone => "page_process_gone",
        }
    }
}

/// 失败页的三种情况。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Load,
    Again,
    Crash,
}

impl Kind {
    pub fn tag(self) -> &'static str {
        match self {
            Kind::Load => "load",
            Kind::Again => "again",
            Kind::Crash => "crash",
        }
    }
}

/// 主窗口此刻处在哪一步。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
enum Phase {
    /// 还没指向应用页（splash / 救援页）。这里的事件都不归本模块。
    #[default]
    Idle,
    /// 已下令去应用页，导航还没开始。`retry`：这次是上一次失败之后壳自己发的——同一次失败可能先后报
    /// 「导航失败」和「进程退出」两个事件，后到的那个落在这一档，不再算一次。
    Aimed { retry: bool },
    /// 应用页的导航进行中（WebView2 的导航号）。
    Navigating(u64),
    /// 文档已到。
    Loaded,
    /// 失败页正显示着。
    Showing(Kind),
}

/// 要壳去做的事。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    None,
    /// 自动重试：再去一次应用页。带代号，睡醒之后对得上才动手。
    Retry(u64),
    Show(Kind),
}

#[derive(Debug, Default)]
pub struct Machine {
    phase: Phase,
    /// 还剩几次自动重试。
    retries: u8,
    /// 自动重试用完之后显示 `again`（用户已经手动重新加载过）还是 `load`。
    reloaded: bool,
    /// 当前这份文档接手了没有。
    mounted: bool,
    /// 本进程里有没有任何页面接手过。只进不出：置位后再也不许从这里重启整个应用。
    ever_mounted: bool,
    /// 接手过的页面进程没了时，还剩几次不打扰用户的重新加载（只有 macOS 给，见 [`SILENT_RELOADS`]）。
    silent: u8,
    /// 每次改变去向 +1；睡着的重试醒来对不上就作废。
    generation: u64,
}

/// macOS 上系统会在内存紧张时收掉页面进程，Tauri 原本的默认就是自动重新加载；保留一次，再停止才显示失败页。
const SILENT_RELOADS: u8 = if cfg!(target_os = "macos") { 1 } else { 0 };

impl Machine {
    fn go(&mut self, phase: Phase) {
        self.phase = phase;
        self.generation += 1;
    }

    /// `boot_engine` 把主窗口指向（新）引擎的应用页。
    pub fn aim(&mut self, silent: u8) {
        self.go(Phase::Aimed { retry: false });
        self.silent = silent;
        self.retries = 1;
        self.reloaded = false;
        self.mounted = false;
    }

    /// 主窗口改去救援页：之后的事件不归这里。
    pub fn idle(&mut self) {
        self.go(Phase::Idle);
    }

    /// 应用页的主框架导航开始。
    pub fn started(&mut self, nav: u64) {
        // 失败页显示期间只有「重新加载」能离开它，那条路先经 `reload`
        if matches!(self.phase, Phase::Idle | Phase::Showing(_)) {
            return;
        }
        self.phase = Phase::Navigating(nav);
        self.mounted = false;
    }

    /// 导航结束。`failed`：`None` = 成功；`Some(canceled)` = 没成功，`canceled` 为真是用户取消 / 被取代，不算失败。
    /// `engine_gone`：引擎已经自己退出。
    pub fn completed(&mut self, nav: u64, failed: Option<bool>, engine_gone: bool) -> Action {
        if self.phase != Phase::Navigating(nav) {
            return Action::None;
        }
        match failed {
            Some(false) => self.fail(engine_gone),
            None | Some(true) => {
                self.phase = Phase::Loaded;
                Action::None
            }
        }
    }

    /// 页面接手：前端挂载完、开始应答关窗 / 退出询问。之后用户可能已经有编辑。
    pub fn mounted(&mut self) {
        self.ever_mounted = true;
        if matches!(self.phase, Phase::Idle | Phase::Showing(_)) {
            return;
        }
        self.mounted = true;
        self.retries = 1;
        self.reloaded = false;
    }

    /// 页面（渲染）进程没了。
    pub fn process_gone(&mut self, engine_gone: bool) -> Action {
        match self.phase {
            Phase::Idle | Phase::Showing(_) | Phase::Aimed { retry: true } => Action::None,
            // 不在 `mounted` 里回填：否则「加载完就停止」会一直静默重载下去
            _ if self.mounted && self.silent > 0 => {
                self.silent -= 1;
                // 这一次就是自动重试：没等到接手又失败，直接显示失败页
                self.retries = 0;
                self.mounted = false;
                self.go(Phase::Aimed { retry: true });
                Action::Retry(self.generation)
            }
            _ if self.mounted => self.show(Kind::Crash),
            _ => self.fail(engine_gone),
        }
    }

    fn fail(&mut self, engine_gone: bool) -> Action {
        if self.retries > 0 {
            self.retries -= 1;
            self.go(Phase::Aimed { retry: true });
            return Action::Retry(self.generation);
        }
        self.show(if self.reloaded || (self.ever_mounted && engine_gone) {
            Kind::Again
        } else {
            Kind::Load
        })
    }

    fn show(&mut self, kind: Kind) -> Action {
        self.go(Phase::Showing(kind));
        self.mounted = false;
        Action::Show(kind)
    }

    /// 用户点「重新加载」。`None` = 失败页并没有显示着（重复点击、别处来的调用），什么都不做。
    pub fn reload(&mut self, silent: u8) -> Option<u64> {
        if !matches!(self.phase, Phase::Showing(_)) {
            return None;
        }
        self.silent = silent;
        self.go(Phase::Aimed { retry: false });
        // 从未接手过：这次失败直接到 `again`（那里才有「重新启动」）；接手过：回到 `load`，照样先自动重试一次
        self.reloaded = !self.ever_mounted;
        self.retries = u8::from(self.ever_mounted);
        Some(self.generation)
    }

    /// 「重新启动」只在 `again` 上，且从未有页面接手过、或引擎已经退出时允许。
    pub fn may_restart(&self, engine_gone: bool) -> bool {
        self.phase == Phase::Showing(Kind::Again) && (!self.ever_mounted || engine_gone)
    }

    fn current(&self, generation: u64) -> bool {
        self.generation == generation
    }
}

/// 去应用页要用的东西。每次（重新）启动引擎换一份；含一次性 nonce，不进日志、不实现 `Debug`。
#[derive(Clone)]
pub struct Landing {
    pub port: u16,
    pub nonce: String,
    /// 首启的落地查询（可能带交接请求 `?open=`）。
    pub query: String,
    /// 不带交接请求的那份：页面接手过之后重新加载，不把一次性的交接再放一遍。
    pub plain_query: String,
}

impl Landing {
    /// nonce 已经兑换过也照样能进：页面的 bootstrap 得到 403 之后会问一次 ping，会话 cookie 还在就放行
    /// （`web/src/lib/desktop.ts::bootstrapDesktopSession`）。
    pub fn url(&self, replay_open: bool) -> String {
        let query = if replay_open {
            &self.query
        } else {
            &self.plain_query
        };
        format!(
            "http://127.0.0.1:{}/{query}#dnonce={}",
            self.port, self.nonce
        )
    }
}

#[derive(Default)]
pub struct PageState {
    machine: Mutex<Machine>,
    landing: Mutex<Option<Landing>>,
    restarting: AtomicBool,
}

impl PageState {
    pub fn aim(&self, landing: Landing) {
        *self.landing.lock().unwrap() = Some(landing);
        self.machine.lock().unwrap().aim(SILENT_RELOADS);
    }

    pub fn idle(&self) {
        self.machine.lock().unwrap().idle();
    }

    pub fn mounted(&self) {
        self.machine.lock().unwrap().mounted();
    }

    fn landing_url(&self) -> Option<String> {
        let replay = !self.machine.lock().unwrap().ever_mounted;
        self.landing.lock().unwrap().as_ref().map(|l| l.url(replay))
    }

    /// 是不是当前引擎的应用页（整串比对协议、主机、端口与根路径）。
    #[cfg_attr(not(windows), allow(dead_code))]
    pub fn is_app_page(&self, url: &str) -> bool {
        let port = self.landing.lock().unwrap().as_ref().map(|l| l.port);
        is_app_url(url, port)
    }

    #[cfg_attr(not(windows), allow(dead_code))]
    pub fn started(&self, nav: u64) {
        self.machine.lock().unwrap().started(nav);
    }
}

#[cfg_attr(not(any(windows, test)), allow(dead_code))]
fn is_app_url(url: &str, port: Option<u16>) -> bool {
    url::Url::parse(url).is_ok_and(|u| {
        port.is_some()
            && u.scheme() == "http"
            && u.host_str() == Some("127.0.0.1")
            && u.port() == port
            && u.path() == "/"
    })
}

/// 自动重试前等一会儿：本机请求被网络层拒掉这类错误通常是瞬时的，立刻再来一次多半撞上同一个原因。
const RETRY_DELAY: Duration = Duration::from_millis(800);

/// 导航结束（Windows）。`failed` 见 [`Machine::completed`]，`detail` 是 WebView2 错误枚举名。
#[cfg_attr(not(windows), allow(dead_code))]
pub fn on_completed(app: &tauri::AppHandle, nav: u64, failed: Option<bool>, detail: &'static str) {
    let engine_gone = crate::engine_gone(app);
    let action =
        app.state::<PageState>()
            .machine
            .lock()
            .unwrap()
            .completed(nav, failed, engine_gone);
    act(app, action, Reason::LoadFailed, detail);
}

/// 页面进程没了。`detail` 是进程事件的闭集名字。返回 `false` = 那时显示的不是应用页，不归这里管。
#[cfg_attr(not(any(windows, target_os = "macos")), allow(dead_code))]
pub fn on_process_gone(app: &tauri::AppHandle, detail: &'static str) -> bool {
    let engine_gone = crate::engine_gone(app);
    let action = app
        .state::<PageState>()
        .machine
        .lock()
        .unwrap()
        .process_gone(engine_gone);
    act(app, action, Reason::ProcessGone, detail);
    action != Action::None
}

/// 浏览器进程整体退出：这个窗口已经显示不了任何页面，只记一行。
#[cfg_attr(not(windows), allow(dead_code))]
pub fn on_browser_gone(app: &tauri::AppHandle) {
    let app = app.clone();
    std::thread::spawn(move || {
        write_log(
            &app,
            &log_line(Reason::ProcessGone, "browser_process_exited", "none"),
        );
    });
}

fn log_line(reason: Reason, detail: &str, action: &str) -> String {
    format!("[page] {} detail={detail} action={action}", reason.code())
}

fn log_path(app: &tauri::AppHandle) -> Option<std::path::PathBuf> {
    Some(app.path().app_log_dir().ok()?.join("sidecar.log"))
}

/// 发行版的壳没有控制台，`eprintln` 没人看得到：追加到失败页「日志文件」指的那一份（引擎日志，同样是追加打开）。
fn write_log(app: &tauri::AppHandle, line: &str) {
    eprintln!("{line}");
    let Some(path) = log_path(app) else { return };
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
    {
        let _ = f.write_all(format!("{line}\n").as_bytes());
    }
}

/// 执行状态机的决定。事件回调在主线程、且在 WebView2 的回调栈里：写盘与导航都挪到别的线程，
/// 导航再由 Tauri 排回主线程。
fn act(app: &tauri::AppHandle, action: Action, reason: Reason, detail: &'static str) {
    let what = match action {
        Action::None => return,
        Action::Retry(_) => "retry",
        Action::Show(kind) => kind.tag(),
    };
    let app = app.clone();
    std::thread::spawn(move || {
        // 页面没了，关窗 / 退出闸没有人应答：先放开，否则点关闭要白等看门狗
        crate::release_page_gates(&app);
        write_log(&app, &log_line(reason, detail, what));
        match action {
            Action::None => {}
            Action::Retry(generation) => {
                std::thread::sleep(RETRY_DELAY);
                go_to_app(&app, generation);
            }
            Action::Show(kind) => navigate(&app, &failed_page_url(&app, kind, reason)),
        }
    });
}

/// 用 `navigate` 而不是 `eval`：页面进程已经没了时脚本不会执行。
fn navigate(app: &tauri::AppHandle, url: &str) {
    let (Some(win), Ok(url)) = (
        app.get_webview_window(crate::MAIN_WINDOW),
        url::Url::parse(url),
    ) else {
        return;
    };
    let _ = win.navigate(url);
}

fn go_to_app(app: &tauri::AppHandle, generation: u64) {
    let state = app.state::<PageState>();
    // 睡着的这段时间里去向变了（引擎重启、改去救援页）：这次作废
    if !state.machine.lock().unwrap().current(generation) {
        return;
    }
    let Some(url) = state.landing_url() else {
        return;
    };
    // 这里没有导航事件（macOS）：直接当作已经开始，之后进程再没了才算得上新的一次
    #[cfg(not(windows))]
    state.machine.lock().unwrap().started(generation);
    navigate(app, &url);
}

#[cfg(windows)]
const SHELL_ORIGIN: &str = "http://tauri.localhost";
#[cfg(not(windows))]
const SHELL_ORIGIN: &str = "tauri://localhost";

fn failed_page_url(app: &tauri::AppHandle, kind: Kind, reason: Reason) -> String {
    let log = log_path(app).map_or_else(String::new, |p| p.display().to_string());
    let locale = *app.state::<crate::AppState>().menu_locale.lock().unwrap();
    failed_url(kind, reason, &log, locale.tag())
}

fn failed_url(kind: Kind, reason: Reason, log: &str, lang: &str) -> String {
    format!(
        "{SHELL_ORIGIN}{PAGE_PATH}?kind={}&code={}&log={}&lang={lang}",
        kind.tag(),
        reason.code(),
        utf8_percent_encode(log, NON_ALPHANUMERIC),
    )
}

pub const PAGE_PATH: &str = "/page-failed.html";
pub const DENY_NOT_AVAILABLE: &str = "not_available";

/// ACL 之外再查一道：只许主窗口、且窗口当前就在壳自带的这一页上（与 `rescue::decide` 同一套整串比对）。
fn decide(label: &str, url: Option<&url::Url>) -> Result<(), &'static str> {
    match url {
        Some(u) if crate::rescue::shell_page(label, u, PAGE_PATH) => Ok(()),
        _ => Err(crate::rescue::DENY_NOT_TRUSTED),
    }
}

fn gate(window: &tauri::WebviewWindow) -> Result<(), &'static str> {
    decide(window.label(), window.url().ok().as_ref())
}

/// 「重新加载」：回到应用页。重复点击只有第一次动手。
#[tauri::command]
pub async fn page_failed_reload(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    state: tauri::State<'_, PageState>,
) -> Result<(), &'static str> {
    gate(&window)?;
    let generation = state.machine.lock().unwrap().reload(SILENT_RELOADS);
    if let Some(generation) = generation {
        go_to_app(&app, generation);
    }
    Ok(())
}

/// 「重新启动」：收掉引擎 → 写 clean → 重启整个应用（与 `rescue_retry` 同一个次序）。
#[tauri::command]
pub async fn page_failed_restart(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    state: tauri::State<'_, PageState>,
) -> Result<(), &'static str> {
    gate(&window)?;
    let engine_gone = crate::engine_gone(&app);
    if !state.machine.lock().unwrap().may_restart(engine_gone) {
        return Err(DENY_NOT_AVAILABLE);
    }
    if state.restarting.swap(true, Ordering::SeqCst) {
        return Ok(());
    }
    let worker = app.clone();
    // 收 sidecar 最长等 10 s，不占 async 运行时线程
    let _ = tauri::async_runtime::spawn_blocking(move || {
        worker.state::<crate::AppState>().shutdown_sidecar();
    })
    .await;
    crate::mark_clean_exit(&app);
    app.restart()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 指向应用页、导航开始、失败一次。
    fn failing(m: &mut Machine, nav: u64) -> Action {
        m.started(nav);
        m.completed(nav, Some(false), false)
    }

    fn loaded(m: &mut Machine, nav: u64) {
        m.started(nav);
        assert_eq!(m.completed(nav, None, false), Action::None);
    }

    fn showing_again() -> Machine {
        let mut m = Machine::default();
        m.aim(0);
        assert!(matches!(failing(&mut m, 1), Action::Retry(_)));
        assert_eq!(failing(&mut m, 2), Action::Show(Kind::Load));
        assert!(!m.may_restart(false), "load 页不许重启");
        m.reload(0).unwrap();
        assert_eq!(failing(&mut m, 3), Action::Show(Kind::Again));
        m
    }

    #[test]
    fn first_failure_retries_once_then_load_then_again() {
        let mut m = showing_again();
        assert!(m.may_restart(false));
        // again 上再重新加载又失败：还是 again
        m.reload(0).unwrap();
        assert!(!m.may_restart(false), "正在重新加载时不许重启");
        assert_eq!(failing(&mut m, 4), Action::Show(Kind::Again));
    }

    #[test]
    fn canceled_and_superseded_navigations_are_not_failures() {
        let mut m = Machine::default();
        m.aim(0);
        m.started(1);
        m.started(2);
        assert_eq!(
            m.completed(1, Some(false), false),
            Action::None,
            "被 2 取代"
        );
        assert_eq!(m.completed(2, Some(true), false), Action::None, "用户取消");
        // 自动重试的额度没有被它们用掉
        assert!(matches!(failing(&mut m, 3), Action::Retry(_)));
    }

    #[test]
    fn a_page_that_took_over_and_died_shows_crash_without_retrying() {
        let mut m = Machine::default();
        m.aim(0);
        loaded(&mut m, 1);
        m.mounted();
        assert_eq!(m.process_gone(false), Action::Show(Kind::Crash));
        assert!(!m.may_restart(false));
    }

    #[test]
    fn a_page_that_died_before_taking_over_counts_as_not_loaded() {
        let mut m = Machine::default();
        m.aim(0);
        loaded(&mut m, 1);
        assert!(matches!(m.process_gone(false), Action::Retry(_)));
        loaded(&mut m, 2);
        // 文档到了不算成功：额度不回填，否则「加载 → 进程死」会无限重试
        assert_eq!(m.process_gone(false), Action::Show(Kind::Load));
    }

    #[test]
    fn one_failure_reported_twice_uses_one_retry() {
        let mut m = Machine::default();
        m.aim(0);
        assert!(matches!(failing(&mut m, 1), Action::Retry(_)));
        assert_eq!(
            m.process_gone(false),
            Action::None,
            "同一次失败的第二个事件"
        );
        let mut m = Machine::default();
        m.aim(0);
        m.started(1);
        assert!(matches!(m.process_gone(false), Action::Retry(_)));
        assert_eq!(m.completed(1, Some(false), false), Action::None);
    }

    #[test]
    fn after_taking_over_a_failed_reload_never_offers_a_restart() {
        let mut m = Machine::default();
        m.aim(0);
        loaded(&mut m, 1);
        m.mounted();
        m.process_gone(false);
        for nav in [2, 4, 6] {
            m.reload(0).unwrap();
            assert!(matches!(failing(&mut m, nav), Action::Retry(_)));
            assert_eq!(failing(&mut m, nav + 1), Action::Show(Kind::Load));
            assert!(!m.may_restart(false));
        }
        // 引擎重启换一份落地地址也不清「接手过」
        m.aim(0);
        assert!(m.ever_mounted);
    }

    #[test]
    fn with_the_engine_gone_a_failed_reload_offers_a_restart() {
        let mut m = Machine::default();
        m.aim(0);
        loaded(&mut m, 1);
        m.mounted();
        assert_eq!(m.process_gone(true), Action::Show(Kind::Crash));
        assert!(!m.may_restart(true), "crash 页没有重新启动");
        m.reload(0).unwrap();
        m.started(2);
        assert!(matches!(
            m.completed(2, Some(false), true),
            Action::Retry(_)
        ));
        m.started(3);
        assert_eq!(m.completed(3, Some(false), true), Action::Show(Kind::Again));
        assert!(m.may_restart(true));
        // 壳在点击那一刻再核一次：引擎还在就不许从接手过的会话重启
        assert!(!m.may_restart(false));
    }

    #[test]
    fn silent_reload_happens_once_and_a_fresh_mount_does_not_refill_it() {
        let mut m = Machine::default();
        m.aim(1);
        loaded(&mut m, 1);
        m.mounted();
        assert!(matches!(m.process_gone(false), Action::Retry(_)));
        assert_eq!(
            m.process_gone(false),
            Action::None,
            "同一次停止的第二个事件"
        );
        loaded(&mut m, 2);
        m.mounted();
        assert_eq!(m.process_gone(false), Action::Show(Kind::Crash));
        // 静默重载之后没等到接手又停止：不再多试，直接显示
        let mut n = Machine::default();
        n.aim(1);
        loaded(&mut n, 1);
        n.mounted();
        assert!(matches!(n.process_gone(false), Action::Retry(_)));
        loaded(&mut n, 2);
        assert_eq!(n.process_gone(false), Action::Show(Kind::Load));
        // 用户亲手重新加载之后再给一回
        m.reload(1).unwrap();
        loaded(&mut m, 3);
        m.mounted();
        assert!(matches!(m.process_gone(false), Action::Retry(_)));
    }

    #[test]
    fn a_page_that_took_over_refills_the_retry() {
        let mut m = showing_again();
        m.reload(0).unwrap();
        loaded(&mut m, 4);
        m.mounted();
        // 页面自己刷新时失败：重新按「首次失败」算
        assert!(matches!(failing(&mut m, 5), Action::Retry(_)));
    }

    #[test]
    fn events_outside_the_app_page_do_nothing() {
        let mut m = Machine::default();
        m.started(1);
        assert_eq!(m.completed(1, Some(false), false), Action::None);
        assert_eq!(m.process_gone(false), Action::None);
        assert_eq!(m.reload(0), None);
        m.aim(0);
        m.idle();
        assert_eq!(failing(&mut m, 2), Action::None, "已改去救援页");
        let mut m = showing_again();
        assert_eq!(
            m.process_gone(false),
            Action::None,
            "失败页自己的进程没了不循环"
        );
        assert_eq!(failing(&mut m, 9), Action::None);
    }

    #[test]
    fn a_late_mount_on_the_failed_page_still_forbids_restart() {
        let mut m = showing_again();
        m.mounted();
        assert!(!m.may_restart(false));
        assert_eq!(m.phase, Phase::Showing(Kind::Again));
    }

    #[test]
    fn a_sleeping_retry_is_void_once_the_destination_changed() {
        let mut m = Machine::default();
        m.aim(0);
        let Action::Retry(g) = failing(&mut m, 1) else {
            panic!()
        };
        assert!(m.current(g));
        m.aim(0);
        assert!(!m.current(g));
    }

    #[test]
    fn a_second_reload_click_does_nothing() {
        let mut m = showing_again();
        assert!(m.reload(0).is_some());
        assert_eq!(m.reload(0), None);
    }

    #[test]
    fn only_the_main_window_on_this_exact_shell_page_may_call() {
        let u = |s: &str| url::Url::parse(s).unwrap();
        for ok in [
            "tauri://localhost/page-failed.html?kind=load",
            "http://tauri.localhost/page-failed.html",
        ] {
            assert_eq!(decide("main", Some(&u(ok))), Ok(()));
            assert!(decide("remote", Some(&u(ok))).is_err());
        }
        for bad in [
            "http://127.0.0.1:5089/page-failed.html",
            "http://tauri.localhost.evil.com/page-failed.html",
            "http://tauri.localhost/error.html",
            "http://tauri.localhost/x/page-failed.html",
            "https://example.com/page-failed.html",
        ] {
            assert!(decide("main", Some(&u(bad))).is_err(), "{bad}");
        }
        assert!(decide("main", None).is_err());
        // 反过来，这一页也拿不到救援命令
        assert!(crate::rescue::decide(
            "main",
            Some(&u("tauri://localhost/page-failed.html")),
            false
        )
        .is_err());
    }

    #[test]
    fn only_the_current_engine_root_counts_as_the_app_page() {
        assert!(is_app_url("http://127.0.0.1:5089/?lang=zh-CN", Some(5089)));
        for bad in [
            "http://127.0.0.1:5090/",
            "http://localhost:5089/",
            "http://127.0.0.1:5089/api/x",
            "http://tauri.localhost/splash.html",
            "about:blank",
        ] {
            assert!(!is_app_url(bad, Some(5089)), "{bad}");
        }
        assert!(!is_app_url("http://127.0.0.1/", None));
    }

    #[test]
    fn landing_replays_the_handoff_only_when_asked_and_logs_carry_no_secrets() {
        let l = Landing {
            port: 5089,
            nonce: "N0nce".into(),
            query: "?open=fig&lang=en-US".into(),
            plain_query: "?lang=en-US".into(),
        };
        assert_eq!(
            l.url(true),
            "http://127.0.0.1:5089/?open=fig&lang=en-US#dnonce=N0nce"
        );
        assert_eq!(
            l.url(false),
            "http://127.0.0.1:5089/?lang=en-US#dnonce=N0nce"
        );
        assert_eq!(
            log_line(Reason::LoadFailed, "connection_aborted", "retry"),
            "[page] page_load_failed detail=connection_aborted action=retry"
        );
        let page = failed_url(Kind::Again, Reason::ProcessGone, r"C:\a b\x.log", "en-US");
        assert!(page.ends_with(
            "/page-failed.html?kind=again&code=page_process_gone&log=C%3A%5Ca%20b%5Cx%2Elog&lang=en-US"
        ));
    }

    /// 重启走的是绕过 `RunEvent::Exit` 的出口：先过闸、先收引擎、先写 clean。
    #[test]
    fn restart_checks_then_stops_the_engine_then_writes_clean() {
        let src = include_str!("page_failure.rs");
        let at = src.find("pub async fn page_failed_restart(").unwrap();
        let body = &src[at..at + src[at..].find("\n}\n").unwrap()];
        let order: Vec<usize> = [
            "gate(&window)?",
            "may_restart(",
            "shutdown_sidecar()",
            "mark_clean_exit(",
            "app.restart()",
        ]
        .iter()
        .map(|s| body.find(s).unwrap_or_else(|| panic!("缺 {s}")))
        .collect();
        assert!(order.windows(2).all(|w| w[0] < w[1]), "{order:?}");
        let at = src.find("pub async fn page_failed_reload(").unwrap();
        let body = &src[at..at + src[at..].find("\n}\n").unwrap()];
        assert!(body.find("gate(&window)?").unwrap() < body.find(".reload(").unwrap());
    }
}
