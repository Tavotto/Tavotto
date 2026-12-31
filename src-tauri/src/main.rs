//! Tavotto 桌面壳：只做窗口、生命周期、菜单与安全边界，业务全在 Python sidecar。
//! 见 docs/adr/0002-tauri-desktop-shell.md。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod activate_link;
mod app_update;
#[cfg(test)]
mod app_update_flow_tests;
mod crash_dump;
mod elevated_copy;
// 分派由 macOS 的 native_drop 与 Windows 的 native_drop_win 用；Linux 上它只剩单测（分派规则各平台一样，照样跑）
#[cfg_attr(not(any(target_os = "macos", windows)), allow(dead_code))]
mod drop_paths;
#[cfg(test)]
mod exit_guard_tests;
mod exit_marker;
#[cfg(target_os = "macos")]
mod fullscreen_observer;
mod i18n;
mod msix_breakaway;
#[cfg(target_os = "macos")]
mod native_drop;
#[cfg(windows)]
mod native_drop_win;
mod page_failure;
#[cfg(windows)]
mod page_failure_win;
#[cfg(test)]
mod reinstall_guard_tests;
mod remote;
mod rescue;
mod screen_ppi;
mod shell_report;
mod sidecar;
mod ui_scale;
mod update_delta;
mod update_notes;
mod update_package;
mod update_source_memory;
mod update_swap;
mod window_chrome;
mod window_fit;

use std::collections::{BTreeSet, HashMap};
use std::fmt::Write as _;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex, OnceLock};
use std::time::Duration;

use percent_encoding::{utf8_percent_encode, NON_ALPHANUMERIC};
use tauri::menu::{
    AboutMetadata, AboutMetadataBuilder, Menu, MenuItemBuilder, PredefinedMenuItem, Submenu,
};
use tauri::{Emitter, Manager};
use tauri_plugin_opener::OpenerExt;
use window_chrome::MainWindowChrome as _;

struct AppState {
    sidecar: Mutex<Option<sidecar::Sidecar>>,
    /// 原生菜单当前用的语言。前端 i18n 就绪 / 用户切语言时经
    /// `set_menu_locale` 报上来，Rust 据此重建菜单并记住给下次启动。
    menu_locale: Mutex<i18n::Locale>,
    /// 当前引擎的端口。重启引擎（`restart_engine`）后可能换一个，所以不是 `OnceLock`。
    port: Arc<Mutex<Option<u16>>>,
    /// 当前引擎的一次性 nonce；每次（重新）启动引擎都换一个新的。
    nonce: Mutex<String>,
    /// 退出标记写手（ADR 0129）。`setup` 里拿到配置目录后才建，所以是 `OnceLock`。
    marker: OnceLock<exit_marker::Marker>,
    /// 上次会话的结局（`setup` 里读一次，前端经 `take_previous_exit` 取走即清空）。
    previous_exit: Mutex<Option<exit_marker::Previous>>,
    /// 本次会话里引擎已意外退出（直到重启成功）。前端事件可能早于监听，所以另存一份供回读。
    engine_exit: Mutex<Option<exit_marker::EngineExit>>,
    /// 引擎监视线程的代次：重启引擎时 +1，旧线程醒来发现对不上号就自己退出。
    engine_gen: AtomicU64,
    /// `restart_engine` 正在进行（重复点击幂等）。
    restarting: AtomicBool,
    /// 主窗口上一次告诉页面的全屏状态（macOS，见 `window_chrome::FULLSCREEN_EVENT`）。
    fullscreen: window_chrome::FullscreenTracker,
    /// 主窗口所在屏幕的物理 ppi 去重底账（ADR 0168 第二节，`screen_ppi::SCREEN_PPI_EVENT`）。
    screen_ppi: screen_ppi::PpiCache,
    /// 本次启动带进来的交接请求（`Tavotto --open <目录> [--stem <s>]`）。
    /// 首启走这条：项目交给 sidecar 的 `--figures`，stem 拼进落地 URL 的
    /// `?open=`。**第二次启动不走这里**——单实例插件会把 argv 转发给已经在
    /// 跑的窗口，那条路发 `tavotto:open` 事件。
    open: Option<OpenRequest>,
    /// 用户点了官网的 `tavotto://activate?code=…` 链接带来的激活码（ADR 0242），已校验成 `TVK-XXXX-XXXX-XXXX`。
    /// 前端经 `take_pending_activate` 取走即清空；新到的覆盖旧的。码是凭据：不写日志、不放进事件载荷。
    pending_activate: Mutex<Option<String>>,
    /// 关窗询问闸（issue #223），**每个窗口一道**（键是窗口 label）：主窗口与远程实例
    /// 窗口各自的前端各自 arm、各自答复。窗口关闭按钮 / Alt+F4 / 任务栏关闭都先经过它。
    close_gates: Mutex<HashMap<String, CloseGate>>,
    /// 应用级退出前冲刷的闸（⌘Q / 「退出」菜单 → `RunEvent::ExitRequested`，2026-12-04）。
    /// 整个应用一道，按窗口 arm；默认不拦。
    quit_gate: Mutex<QuitGate>,
    /// 远程实例窗口的代次与此刻放行的本机端口（ADR 0105）。没连上 / 窗口不在时不放
    /// 端口，远程窗口的导航守卫只放行壳自带页面；探测结果按代次认领（`remote::RemoteSlot`）。
    remote: Arc<Mutex<remote::RemoteSlot>>,
}

/// 主窗口：内容来自壳自己拉起的本机 sidecar。
const MAIN_WINDOW: &str = "main";
const MAIN_MIN_SIZE: window_fit::Size = (1024.0, 680.0);
/// 远程实例窗口（ADR 0105）：内容来自经 `ssh -L` 转发过来的服务器上的引擎。
/// **ACL 按这个 label 给权限**（`capabilities/remote.json`）——它拿不到任何本机文件类命令。
const REMOTE_WINDOW: &str = "remote";
/// 注进远程实例窗口的标记。**与 `web/src/lib/desktop.ts` 的 `isRemoteEngineWindow`
/// 读的全局名严格同源**（`tests/test_desktop_remote.py` 比两侧）：前端据它把本机文件类
/// 能力全部让给浏览器模式的回退。
const REMOTE_WINDOW_MARKER: &str = "window.__TAVOTTO_REMOTE_ENGINE__ = true;";

/// 有关窗询问闸的窗口。别的 label（将来可能有的对话框窗口）一律不拦。
fn guarded_window(label: &str) -> bool {
    label == MAIN_WINDOW || label == REMOTE_WINDOW
}

/// 交接契约：`Tavotto --open <项目目录> [--stem <stem> | --pick-script <脚本>]`。
///
/// **与 `src/tavotto/engine/handoff.py` 的 `desktop_argv()` 严格同源**——
/// 那边是唯一的生产者，这边是唯一的消费者，改一边必须同步另一边
/// （Python 侧看护 `tests/test_handoff.py::test_desktop_argv_contract`，
/// Rust 侧看护本文件末尾的单测）。
///
/// `pick`（`--pick-script`）是多 Figure 交接的选择信息（脚本的项目相对
/// 路径）：壳不做任何选择，只把它送进落地 URL 的 `?pick=` / `tavotto:open`
/// 事件，Figure 选择器在前端（不静默选第一张，Session 6 契约）。
#[derive(Clone, serde::Serialize)]
struct OpenRequest {
    project: String,
    stem: Option<String>,
    pick: Option<String>,
    /// `tavotto run` 的一次性交接 ID（ADR 0021 §4）。**不透明串，不是凭据**
    /// ——token、端口、完整命令都在那份 0600 的 descriptor 文件里，argv 上
    /// 只有这个 ID（同机上 `ps` 对别的用户可见）。壳一个字都不解释，原样
    /// 送进落地 URL / `tavotto:open` 事件，确认界面在前端。
    ///
    /// 与 stem / pick **不互斥**：那两个说的是"打开哪张图"，这个说的是
    /// "有一条 native 会话在等你确认"。
    native: Option<String>,
}

/// 认不出的参数一律忽略：macOS 从 Finder / Dock 启动会塞 `-psn_0_12345`，
/// Windows 的关联启动会塞文件路径，这些都不该让交接解析失败。
fn parse_open_args(args: &[String]) -> Option<OpenRequest> {
    let mut project: Option<String> = None;
    let mut stem: Option<String> = None;
    let mut pick: Option<String> = None;
    let mut native: Option<String> = None;
    let mut it = args.iter();
    while let Some(a) = it.next() {
        match a.as_str() {
            "--open" => project = it.next().cloned(),
            "--stem" => stem = it.next().cloned(),
            "--pick-script" => pick = it.next().cloned(),
            "--native-session" => native = it.next().cloned(),
            _ => {}
        }
    }
    let project = project?;
    if project.trim().is_empty() {
        return None;
    }
    let stem = stem.filter(|s| !s.trim().is_empty());
    // stem 定得下来一张就不需要选择器（生产侧本来就互斥，这里兜底同语义）
    let pick = pick
        .filter(|s| !s.trim().is_empty())
        .filter(|_| stem.is_none());
    // ID 的格式判据与 Python 侧（`nativehandoff._ID_RE`）同源：32 个小写
    // 十六进制字符。壳在这里挡一道，是因为它下一步要把这个串拼进落地 URL
    // ——一个含 `&` 或 `#` 的"ID"会把后面的查询参数整个改掉。
    let native = native
        .filter(|s| s.len() == 32 && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')));
    Some(OpenRequest {
        project,
        stem,
        pick,
        native,
    })
}

/// 首启的落地 URL 查询串（不含前导 `?` 时为空串）。
///
/// **抽成函数是为了能被量到。** 这段以前长在 `setup` 的闭包里，谁也测不着
/// ——于是 `--native-session` 在这里被漏掉了整整一轮：壳把它解析出来了、
/// `tavotto:open` 事件也带着它，只有**首启**这一条路把它丢了。表现是
/// `tavotto run` 在 Tavotto 还没开着的时候唤起界面，窗口起来了、确认界面
/// 永远不出现，CLI 一直挂在 "Waiting for Tavotto desktop…" 上直到 attach
/// 超时，而两边都不报错。
///
/// 三个参数的语义与 `handoff.browser_url()` / `tavotto:open` 事件同源：
/// * `open=<stem>` 与 `pick=<脚本>` 互斥（定得下来一张就不需要选择器）；
/// * `native=<ID>` 与那两个**不互斥**——它说的是"有一条 native 会话在等
///   你确认"，不是"打开哪张图"；
/// * `lang=` 只在用户亲手选过语言时带。
fn landing_query(open: Option<&OpenRequest>, lang: Option<&str>) -> String {
    let mut params: Vec<String> = Vec::new();
    if let Some(stem) = open.and_then(|o| o.stem.as_deref()) {
        params.push(format!(
            "open={}",
            utf8_percent_encode(stem, NON_ALPHANUMERIC)
        ));
    } else if let Some(pick) = open.and_then(|o| o.pick.as_deref()) {
        // 多 Figure 交接：把脚本交给前端的 Figure 选择器
        // （与 handoff.browser_url 的 `?pick=` 同一份语义）
        params.push(format!(
            "pick={}",
            utf8_percent_encode(pick, NON_ALPHANUMERIC)
        ));
    }
    if let Some(native) = open.and_then(|o| o.native.as_deref()) {
        // `parse_open_args` 已经把它限成 32 位小写十六进制，编码在这里是
        // 恒等的——留着是因为那道格式判据将来一旦放宽，这里不该跟着变成
        // 一个注入点。
        params.push(format!(
            "native={}",
            utf8_percent_encode(native, NON_ALPHANUMERIC)
        ));
    }
    if let Some(tag) = lang {
        params.push(format!("lang={tag}"));
    }
    if params.is_empty() {
        String::new()
    } else {
        format!("?{}", params.join("&"))
    }
}

impl AppState {
    fn shutdown_sidecar(&self) {
        if let Some(sc) = self.sidecar.lock().unwrap().take() {
            sc.shutdown();
        }
    }
}

fn random_nonce() -> String {
    let bytes: [u8; 32] = rand::random();
    bytes.iter().fold(String::with_capacity(64), |mut s, b| {
        let _ = write!(s, "{b:02x}");
        s
    })
}

/// 导航守卫（每个窗口一份，`port` 是**这个窗口**的引擎端口）：
/// - 壳自带页面（splash/error/connect，tauri://localhost 或 http://tauri.localhost）放行；
/// - 引擎源上只放行 SPA 根路径（应用是单页的，任何其它整页导航都不对——
///   /exports 等由前端走原生「在文件夹中显示」，不允许把主窗口导航成 PDF 视图）；
///   主窗口的引擎是本机 sidecar，远程实例窗口的是转发端口（ADR 0105）——
///   两者都只可能在 127.0.0.1 上，别的回环端口一律不许停；
/// - `about:srcdoc` 放行：macOS 的 WebKit 连 iframe 的导航也来问这里（WebView2 只问主框架），
///   「我的来信」的回信信纸就是 `<iframe srcDoc>`，拒了它就是一张白纸。内容由页面自己给出、不联网；
///   只认这一个完整地址，`about:blank` 等照旧拒；
/// - 其余 http(s)/mailto 一律交给系统默认程序打开，绝不在 WebView 里加载外部网页。
fn navigation_allowed(url: &url::Url, port: Option<u16>) -> NavDecision {
    if url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost") {
        return NavDecision::Allow;
    }
    if url.as_str() == "about:srcdoc" {
        return NavDecision::Allow;
    }
    if url.scheme() == "http" && url.host_str() == Some("127.0.0.1") {
        if let Some(p) = port {
            if url.port() == Some(p) {
                if url.path() == "/" {
                    return NavDecision::Allow;
                }
                return NavDecision::Deny; // 同源非根路径：前端应走原生路径
            }
        }
        return NavDecision::Deny;
    }
    match url.scheme() {
        "http" | "https" | "mailto" => NavDecision::OpenExternal,
        _ => NavDecision::Deny,
    }
}

enum NavDecision {
    Allow,
    Deny,
    OpenExternal,
}

/// 「新窗口请求」守卫（主窗口与远程实例窗口共用这一份）。
///
/// `<a target="_blank">` 与 `window.open(url, '_blank')` 不是同窗导航，**不经过**
/// `on_navigation`：macOS 的 wry 在没装新窗口处理器时直接放弃这次请求（静默无反应），
/// Windows 的 WebView2 则弹出自带的浏览器小窗。所以每个窗口都要另装 `on_new_window`，
/// 并且永远不让它真的新开 webview 窗口：
/// - 外部 http(s)/mailto → `OpenExternal`，交给系统默认程序；
/// - 其余一律 `Deny`。这里**不能**直接用 `navigation_allowed` 的结果：它对壳自带页面与
///   本机引擎根路径会给 `Allow`（同窗导航里是对的），放到新窗口里 `Allow` 就成了多开一个
///   窗口，所以 `Allow` 也要折成 `Deny`；传 `port = None`，本机 127.0.0.1 因此一律 `Deny`。
fn new_window_decision(url: &url::Url) -> NavDecision {
    match navigation_allowed(url, None) {
        NavDecision::OpenExternal => NavDecision::OpenExternal,
        NavDecision::Allow | NavDecision::Deny => NavDecision::Deny,
    }
}

/// 把外链交给系统默认程序。**失败不许静默**：用户看到的只是「点了没反应」，
/// 日志里至少要有一行说清哪条链接、为什么没打开。
fn open_external(app: &tauri::AppHandle, url: &url::Url) {
    if let Err(e) = app.opener().open_url(url.as_str(), None::<&str>) {
        eprintln!("open external link {url}: {e}");
    }
}

/// `on_new_window` 的处理体：外链交给系统浏览器，永远返回 `Deny`（不新开 webview 窗口）。
fn handle_new_window(
    app: &tauri::AppHandle,
    url: &url::Url,
) -> tauri::webview::NewWindowResponse<tauri::Wry> {
    if let NavDecision::OpenExternal = new_window_decision(url) {
        open_external(app, url);
    }
    tauri::webview::NewWindowResponse::Deny
}

/// 在导出目录里定位文件并在文件管理器中显示。前端只能传「目录 + 纯文件名」，
/// 文件名不得含路径分隔符。暴露给（本机 sidecar 页面的）IPC 的文件类能力只有两条，
/// 都只 reveal 不 open：这一条与下面的 `reveal_project_dir`。
#[tauri::command]
fn reveal_export(app: tauri::AppHandle, dir: String, name: String) -> Result<(), String> {
    if name.contains('/') || name.contains('\\') || name.contains("..") || name.is_empty() {
        return Err("非法文件名".into());
    }
    let base =
        std::fs::canonicalize(PathBuf::from(&dir)).map_err(|_| "导出目录不存在".to_string())?;
    let path = base.join(&name);
    if !path.is_file() {
        return Err("文件不存在".into());
    }
    app.opener()
        .reveal_item_in_dir(&path)
        .map_err(|e| e.to_string())
}

/// 主页拖放能不能拿到真实路径（ADR 0092）：macOS / Windows 上旁听装好了才是 true，其余平台
/// 一律 false，前端据此走「提示文件名 + 选择器」的降级。只读、无参数。
#[tauri::command]
fn native_file_drop() -> bool {
    #[cfg(target_os = "macos")]
    {
        native_drop::installed()
    }
    #[cfg(windows)]
    {
        native_drop_win::installed()
    }
    #[cfg(not(any(target_os = "macos", windows)))]
    {
        false
    }
}

/// 左栏工作区右键「在 Finder 中打开」：在文件管理器里打开项目文件夹。
///
/// 项目里有脚本就选中（按名字排第一个的）顶层 `.py`——文件管理器开的正是项目文件夹；
/// 一个都没有就选中项目文件夹本身（开的是它的上一级）。
///
/// 只 reveal、从不 open：macOS 上 `.app` 也是目录，`open_path` 一个目录会把它当应用
/// 启动——webview 递进来的路径只配「在文件夹中显示」这一种效果。路径必须是绝对路径、
/// 此刻真实存在的目录（先 canonicalize，符号链接落到它指向的地方）。失败回稳定 code，
/// 前端不显示原文，只说「没能打开」并给出完整路径。
#[tauri::command]
fn reveal_project_dir(app: tauri::AppHandle, path: String) -> Result<(), String> {
    let dir = checked_project_dir(&path)?;
    app.opener()
        .reveal_item_in_dir(reveal_target(&dir))
        .map_err(|e| e.to_string())
}

/// 要选中的那一项：顶层第一个（按文件名）非隐藏的 `.py` 文件，没有就是目录本身。
fn reveal_target(dir: &std::path::Path) -> PathBuf {
    let mut scripts: Vec<PathBuf> = std::fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.is_file()
                && p.extension().is_some_and(|x| x.eq_ignore_ascii_case("py"))
                && !p
                    .file_name()
                    .is_some_and(|n| n.to_string_lossy().starts_with('.'))
        })
        .collect();
    scripts.sort();
    scripts
        .into_iter()
        .next()
        .unwrap_or_else(|| dir.to_path_buf())
}

fn checked_project_dir(path: &str) -> Result<PathBuf, String> {
    let raw = PathBuf::from(path);
    if path.is_empty() || !raw.is_absolute() {
        return Err("not_absolute".into());
    }
    let dir = std::fs::canonicalize(&raw).map_err(|_| "not_found".to_string())?;
    if !dir.is_dir() {
        return Err("not_a_directory".into());
    }
    Ok(dir)
}

/// 「安装 Codex 集成」/「重新诊断」——**壳里没有第二套安装器**（ADR 0012）。
///
/// 这个命令的全部职责是 spawn `tavotto-cli codex <action> --json`，把它打出来的
/// 那一行 JSON 原样交给前端渲染。marketplace / 插件 / 引擎 / 体检四步一条都不在
/// 这里：安装器只有 `engine/codexinstall.py` 那一份，按钮与终端命令永远走同一条
/// 实现（看护 `tests/test_desktop_codex_button.py`）。
///
/// `action` 是**闭集**（`install` / `doctor` / `upgrade`）——webview 递不进任意 argv，也递不进
/// `uninstall`：卸载不该是一个按得动的按钮。`upgrade` 是面板里「更新」按钮（插件落后时），走引擎同一条升级通道。
///
/// **失败也是一行 JSON**（引擎的 `--json` 纪律），所以这里不看退出码，只找 stdout
/// 里最后那行 JSON。真的一行都没有（CLI 没找到 / spawn 不起来 / 输出被截断）才回
/// `Err`，回的是**稳定 code**，由前端翻成人话——英文 code 不进界面。
#[tauri::command]
async fn codex_integration(app: tauri::AppHandle, action: String) -> Result<String, String> {
    if action != "install" && action != "doctor" && action != "upgrade" {
        return Err("bad_action".into());
    }
    run_cli_json(app, vec!["codex".into(), action, "--json".into()]).await
}

/// 「接入 AI 编辑器」的宿主闭集——**与 `engine/hostconnect.py` 的 `HOST_IDS` 逐字相同**
/// （看护 `tests/test_desktop_hosts_button.py`）。webview 递不进任意宿主名。
const HOST_IDS: [&str; 9] = [
    "codex",
    "claude-code",
    "cursor",
    "vscode",
    "trae",
    "zcode",
    "workbuddy",
    "claude-desktop",
    "antigravity",
];

/// 「接入 AI 编辑器」：spawn `tavotto-cli hosts <action> [<host>] [--project-root <目录>] --json`，
/// 原样交回那一行 JSON——**壳里没有第二套安装器**，写哪些文件、怎么备份、怎么断开都只在
/// `engine/hostconnect.py`（与 `codex_integration` 同一条纪律，ADR 0012）。
///
/// `action` 是闭集 `list` / `connect` / `disconnect`（断开是方案里的 ⋯ 菜单项：只删 tavotto 一条）；
/// `host` 必须在 `HOST_IDS` 里；`project_root` 只给 `connect`，作为一个 argv 元素传（不过 shell），
/// 文件夹本身合不合格由引擎判（根 / HOME 拒绝）。
#[tauri::command]
async fn host_integration(
    app: tauri::AppHandle,
    action: String,
    host: Option<String>,
    project_root: Option<String>,
) -> Result<String, String> {
    let args = host_cli_args(&action, host.as_deref(), project_root.as_deref())?;
    run_cli_json(app, args).await
}

/// `host_integration` 收到的参数 → `tavotto-cli` 的 argv。**校验只在这里**（行为由下面的 `host_cli_tests` 钉住）：
/// action 闭集、宿主必须在 `HOST_IDS`、文件夹只给 `connect` 且非空、作为一个 argv 元素传。
fn host_cli_args(
    action: &str,
    host: Option<&str>,
    project_root: Option<&str>,
) -> Result<Vec<String>, String> {
    let mut args: Vec<String> = vec!["hosts".into()];
    match action {
        "list" => {
            if host.is_some() || project_root.is_some() {
                return Err("bad_args".into());
            }
            args.push(action.into());
        }
        "connect" | "disconnect" | "connect_force_skill" => {
            let h = host.ok_or_else(|| "bad_args".to_string())?;
            if !HOST_IDS.contains(&h) {
                return Err("bad_host".into());
            }
            // 「覆盖」按钮：用户确认过才带 `--force-skill`，覆盖被改过的技能副本；它不收文件夹
            let sub = if action == "disconnect" {
                "disconnect"
            } else {
                "connect"
            };
            args.push(sub.into());
            args.push(h.into());
            if action == "connect_force_skill" {
                if project_root.is_some() {
                    return Err("bad_args".into());
                }
                args.push("--force-skill".into());
            }
            if let Some(root) = project_root {
                if action != "connect" || root.is_empty() {
                    return Err("bad_args".into());
                }
                args.push("--project-root".into());
                args.push(root.into());
            }
        }
        // 「断开所有编辑器」（ADR 0237）：macOS 没有卸载器，删应用之前由用户点
        "disconnect_all" => {
            if host.is_some() || project_root.is_some() {
                return Err("bad_args".into());
            }
            args.push("disconnect-all".into());
        }
        // 启动同步（ADR 0170）：`sync` 只补技能，`sync_plugins` 另外允许更新 Codex 插件（桌面版后台自动下载开着时才发）。
        // 两者都不收宿主和文件夹：同步只处理已接入的宿主。
        "sync" | "sync_plugins" => {
            if host.is_some() || project_root.is_some() {
                return Err("bad_args".into());
            }
            args.push("sync".into());
            if action == "sync_plugins" {
                args.push("--upgrade-plugins".into());
            }
        }
        _ => return Err("bad_action".into()),
    }
    args.push("--json".into());
    Ok(args)
}

#[cfg(test)]
mod host_cli_tests {
    use super::host_cli_args;

    #[test]
    fn disconnect_all_takes_no_host_or_folder() {
        assert_eq!(
            host_cli_args("disconnect_all", None, None),
            ok(&["hosts", "disconnect-all", "--json"])
        );
        assert_eq!(
            host_cli_args("disconnect_all", Some("cursor"), None),
            Err("bad_args".into())
        );
    }

    fn ok(v: &[&str]) -> Result<Vec<String>, String> {
        Ok(v.iter().map(|s| s.to_string()).collect())
    }

    #[test]
    fn list_takes_no_host_or_folder() {
        assert_eq!(
            host_cli_args("list", None, None),
            ok(&["hosts", "list", "--json"])
        );
        assert_eq!(
            host_cli_args("list", Some("cursor"), None),
            Err("bad_args".into())
        );
        assert_eq!(
            host_cli_args("list", None, Some("/p")),
            Err("bad_args".into())
        );
    }

    #[test]
    fn only_known_hosts_pass() {
        assert_eq!(
            host_cli_args("connect", Some("cursor"), None),
            ok(&["hosts", "connect", "cursor", "--json"])
        );
        for bad in ["--project-root", "cursor --json", "", "../x", "sh"] {
            assert_eq!(
                host_cli_args("connect", Some(bad), None),
                Err("bad_host".into()),
                "{bad}"
            );
        }
        assert_eq!(host_cli_args("connect", None, None), Err("bad_args".into()));
    }

    #[test]
    fn the_folder_is_one_argv_element_and_only_for_connect() {
        let root = "/Users/me/论文 a;b/figs";
        assert_eq!(
            host_cli_args("connect", Some("zcode"), Some(root)),
            ok(&[
                "hosts",
                "connect",
                "zcode",
                "--project-root",
                root,
                "--json"
            ])
        );
        assert_eq!(
            host_cli_args("disconnect", Some("zcode"), Some(root)),
            Err("bad_args".into())
        );
        assert_eq!(
            host_cli_args("connect", Some("zcode"), Some("")),
            Err("bad_args".into())
        );
    }

    #[test]
    fn sync_is_a_closed_pair_and_takes_no_host_or_folder() {
        assert_eq!(
            host_cli_args("sync", None, None),
            ok(&["hosts", "sync", "--json"])
        );
        assert_eq!(
            host_cli_args("sync_plugins", None, None),
            ok(&["hosts", "sync", "--upgrade-plugins", "--json"])
        );
        for a in ["sync", "sync_plugins"] {
            assert_eq!(
                host_cli_args(a, Some("codex"), None),
                Err("bad_args".into())
            );
            assert_eq!(host_cli_args(a, None, Some("/p")), Err("bad_args".into()));
        }
        // 开关只能从 sync_plugins 来：没有任何别的 action 能带出 --upgrade-plugins
        assert_eq!(
            host_cli_args("sync --upgrade-plugins", None, None),
            Err("bad_action".into())
        );
    }

    #[test]
    fn force_skill_is_its_own_action_and_takes_a_known_host_only() {
        assert_eq!(
            host_cli_args("connect_force_skill", Some("cursor"), None),
            ok(&["hosts", "connect", "cursor", "--force-skill", "--json"])
        );
        assert_eq!(
            host_cli_args("connect_force_skill", Some("sh"), None),
            Err("bad_host".into())
        );
        assert_eq!(
            host_cli_args("connect_force_skill", Some("cursor"), Some("/p")),
            Err("bad_args".into())
        );
        // 普通 connect / disconnect 永远不带 --force-skill
        for a in ["connect", "disconnect"] {
            let got = host_cli_args(a, Some("cursor"), None).unwrap();
            assert!(!got.iter().any(|x| x == "--force-skill"), "{a}");
        }
    }

    #[test]
    fn unknown_actions_are_refused() {
        for bad in ["install", "uninstall", "LIST", ""] {
            assert_eq!(
                host_cli_args(bad, Some("cursor"), None),
                Err("bad_action".into()),
                "{bad}"
            );
        }
    }
}

/// spawn 桌面版的 `tavotto-cli <args>`，取 stdout 里**最后一行 JSON**。失败也是一行 JSON（引擎的
/// `--json` 纪律），所以不看退出码；真的一行都没有才回稳定 code（`cli_not_found` / `spawn_failed` /
/// `bad_output`），由前端翻成人话——英文 code 不进界面。
async fn run_cli_json(app: tauri::AppHandle, args: Vec<String>) -> Result<String, String> {
    let resource_dir = app.path().resource_dir().ok();
    tauri::async_runtime::spawn_blocking(move || {
        let cli = sidecar::resolve_cli(resource_dir.as_deref())?;
        let mut cmd = std::process::Command::new(&cli);
        cmd.args(&args)
            // 安装要拉一次稀疏检出、写配置后要真握手一次，可能跑上几分钟。stdin 给 null：
            // 这些命令刻意不是交互向导，等在一个没人接的提示上等于挂死。
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::piped())
            .stderr(std::process::Stdio::piped());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        let out = cmd.output().map_err(|_| "spawn_failed".to_string())?;
        let stdout = String::from_utf8_lossy(&out.stdout);
        stdout
            .lines()
            .rev()
            .map(str::trim)
            .find(|l| l.starts_with('{'))
            .map(str::to_string)
            .ok_or_else(|| "bad_output".to_string())
    })
    .await
    .map_err(|_| "spawn_failed".to_string())?
}

/* -------------------------------------------------------------------------- */
/*  关窗询问闸（issue #223）                                                    */
/* -------------------------------------------------------------------------- */

/// 前端**确认收到**这一次询问的时限。超过它就当 webview 已经答不上话
/// （JS 崩了、主线程卡死、页面是 splash/error 那种没有监听器的壳内页），
/// 放行关闭——退回改造前的行为（磁盘自动保存 + 本机崩溃恢复副本兜底）。
///
/// **这不是用户思考的时限**：前端一收到事件就先答一句 `hold` 表示「我接手了，
/// 正在问用户」，此后用户想多久都行。把两件事分成两步，正是为了让这个超时
/// 可以短到用户察觉不到，同时又不会在用户读对话框时把窗口关掉。
const CLOSE_ACK_TIMEOUT: Duration = Duration::from_millis(2000);

/// 前端对一次关窗询问的答复。**闭集**，与 `web/src/lib/desktop.ts` 的
/// `CloseDecision` 严格同源（`tests/test_desktop_close_guard.py` 逐个比）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum CloseDecision {
    /// 我接手了，正在问用户——别再等我，也别强关。
    Hold,
    /// 关吧。
    Close,
    /// 用户改主意了，窗口留着。
    Cancel,
}

impl CloseDecision {
    fn parse(s: &str) -> Option<Self> {
        match s {
            "hold" => Some(Self::Hold),
            "close" => Some(Self::Close),
            "cancel" => Some(Self::Cancel),
            _ => None,
        }
    }
}

/// 壳对一次 `CloseRequested` 的裁决。
#[derive(Debug, PartialEq, Eq)]
enum CloseVerdict {
    /// 放行。
    Close,
    /// 拦住并问前端；带上这一次的代号，看门狗只对自己那一代负责。
    Ask(u64),
}

/// 待决询问的状态。
///
/// **「没人接手」「接手了说继续关」「接手了说取消」是三件不同的事**，看门狗
/// 必须分得出来。把它压成一个 `acknowledged: bool` 就分不出第三种：用户在 2 秒内
/// 点了「取消」会把那一位重置成 false，而**那一次请求的看门狗还在睡**——它醒来
/// 看到 false 就按「前端没接手」放行，于是用户明明点了取消、窗口照样被关掉。
/// 取消也是一种接手：用户表了态。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
enum CloseAsk {
    /// 没有待决的询问（开机态，也是「取消」之后的落点）。
    #[default]
    Idle,
    /// 第 n 代正在等前端说第一句话。**只有这一档的看门狗会开火。**
    Waiting(u64),
    /// 第 n 代已被前端接手（正在问用户）。用户想多久都行。
    Held(u64),
    /// 已经答复「关」。`window.close()` 触发的第二次 `CloseRequested` 靠它放行。
    Confirmed,
}

/// 「关窗前问一句」的闸。
///
/// **默认不拦**（`armed == false`）：只有前端亲口说过「我在，我能答」
/// （`arm_close_guard`）之后才拦。壳自带的 splash / error 页在 `tauri://` 源下，
/// 既没有 i18next 也没有这个监听器——那时候点关闭必须当场关掉，等两秒看门狗
/// 的「按了没反应」比不问更坏。
#[derive(Default)]
struct CloseGate {
    armed: bool,
    /// 每一次 `CloseRequested` 取一个新代号。取消后再点一次关闭是**新的一代**，
    /// 上一代的看门狗醒来时会发现自己那一代已经不在 `Waiting` 上了。
    next_generation: u64,
    ask: CloseAsk,
}

impl CloseGate {
    fn on_close_requested(&mut self) -> CloseVerdict {
        if !self.armed || self.ask == CloseAsk::Confirmed {
            return CloseVerdict::Close;
        }
        self.next_generation += 1;
        self.ask = CloseAsk::Waiting(self.next_generation);
        CloseVerdict::Ask(self.next_generation)
    }

    /// 前端的答复。返回 true = 现在就关。
    fn resolve(&mut self, decision: CloseDecision) -> bool {
        match decision {
            // 接手：看门狗从此不对这一代负责。答复迟到（此刻已经 Idle）就丢掉,
            // 别把一次已经被取消的询问重新挂起来。
            CloseDecision::Hold => {
                if let CloseAsk::Waiting(g) | CloseAsk::Held(g) = self.ask {
                    self.ask = CloseAsk::Held(g);
                }
                false
            }
            CloseDecision::Close => {
                self.ask = CloseAsk::Confirmed;
                true
            }
            // **取消把这一代结掉。** 回到 Idle 之后没有任何代号还在 `Waiting`,
            // 睡着的那条看门狗醒来什么都不会做——这正是「用户点了取消、窗口
            // 却在两秒后自己关掉」那个缺陷的修法。
            CloseDecision::Cancel => {
                self.ask = CloseAsk::Idle;
                false
            }
        }
    }

    /// 这个 label 的窗口没了（远程实例窗口可以关了再开）。回到「没 arm」，但**代号
    /// 不归零**：同名新窗口的询问拿的是新代号，上一个窗口的看门狗对不上。
    fn window_gone(&mut self) {
        self.armed = false;
        self.ask = CloseAsk::Idle;
    }

    /// 看门狗到点。返回 true = 这一代确实没人接手，强关。
    fn watchdog_fires(&mut self, generation: u64) -> bool {
        if self.ask != CloseAsk::Waiting(generation) {
            return false;
        }
        self.ask = CloseAsk::Confirmed;
        true
    }
}

/// 前端就绪：从现在起关窗先问它。
///
/// **必须在监听器注册之后才调**——反过来的话，两者之间的那次关闭会拦下一个
/// 没人听的问题，白等一个看门狗。
///
/// 闸按**发起调用的那个窗口**算：主窗口与远程实例窗口各一道（ADR 0105）。
#[tauri::command]
fn arm_close_guard(app: tauri::AppHandle, window: tauri::Window) {
    let label = window.label();
    if !guarded_window(label) {
        return;
    }
    app.state::<AppState>()
        .close_gates
        .lock()
        .unwrap()
        .entry(label.to_string())
        .or_default()
        .armed = true;
    note_page_mounted(&app, label);
}

/// 主窗口的页面接手了（`page_failure.rs`）：前端挂载完才会来 arm 这两道闸，从这一刻起用户可能已有编辑。
fn note_page_mounted(app: &tauri::AppHandle, label: &str) {
    if label == MAIN_WINDOW {
        app.state::<page_failure::PageState>().mounted();
    }
}

/// 引擎自己退出了（监视线程记下的；重启引擎开始时清掉）。
fn engine_gone(app: &tauri::AppHandle) -> bool {
    app.state::<AppState>()
        .engine_exit
        .lock()
        .unwrap()
        .is_some()
}

/// 主窗口的页面没了：两道询问闸都回到没 arm。不放开的话，失败页上点关闭 / 退出要白等看门狗。
/// 新页面挂载后会重新 arm。正在等它冲刷完再退出的，当作冲完了。
fn release_page_gates(app: &tauri::AppHandle) {
    let state = app.state::<AppState>();
    if let Some(gate) = state.close_gates.lock().unwrap().get_mut(MAIN_WINDOW) {
        gate.window_gone();
    }
    // 锁在这条语句结束就还回去：`request_app_exit` 会再走一遍退出闸
    let code = state.quit_gate.lock().unwrap().window_gone(MAIN_WINDOW);
    if let Some(code) = code {
        request_app_exit(app, code);
    }
}

/// 前端对 `tavotto:close-requested` 的答复。只作用于发起调用的那个窗口。
#[tauri::command]
fn resolve_close_request(
    app: tauri::AppHandle,
    window: tauri::Window,
    decision: String,
) -> Result<(), String> {
    let Some(decision) = CloseDecision::parse(&decision) else {
        return Err(format!("未知的关窗答复：{decision}"));
    };
    let label = window.label().to_string();
    // 锁在这条语句结束就还回去：`close()` 会同步走一遍窗口事件，握着锁进去
    // 等于自己和自己抢。
    let close_now = app
        .state::<AppState>()
        .close_gates
        .lock()
        .unwrap()
        .get_mut(&label)
        .is_some_and(|gate| gate.resolve(decision));
    if close_now {
        if let Some(win) = app.get_webview_window(&label) {
            win.close().map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}

/// 拦一次窗口要做的三件事。**收进一个 trait，是为了让「拦了就一定起了看门狗」
/// 成为一条能跑的断言，而不是在源码文本里搜一个 token。**
///
/// 文本判据的天花板在这里：`if false { spawn_close_watchdog(…) }` 也含那个
/// token，剥掉注释也照样通过——而它守的正是「没有看门狗 = 关不掉的窗口」。
/// 换成行为判据之后，假的实现在录到的动作里当场缺一项（见本文件末尾的
/// `holding_a_window_always_arms_a_watchdog_for_the_same_generation`）。
trait CloseHold {
    /// 别关，我还没问完。
    fn prevent_close(&self);
    /// 问前端：有没有没落盘的工作？
    fn ask_frontend(&self);
    /// 没人应答时的兜底。
    fn arm_watchdog(&self, generation: u64);
}

/// **拦窗口的唯一入口。** 三件事在同一个函数里按同一个代号发生；
/// `api.prevent_close()` 在整个壳里只出现在这个 trait 的实现里
/// （`tests/test_desktop_close_guard.py` 数它出现几次）。
fn hold_window<H: CloseHold + ?Sized>(hold: &H, generation: u64) {
    hold.prevent_close();
    hold.ask_frontend();
    hold.arm_watchdog(generation);
}

/// 生产实现。这层适配器（把三件事接到真的 Tauri 对象上）是这条路上唯一没有
/// 单测覆盖的一小段——它没有分支，全部逻辑在 `CloseGate` 与 `hold_window` 里。
struct TauriCloseHold<'a> {
    api: &'a tauri::CloseRequestApi,
    app: tauri::AppHandle,
    /// 被拦的是哪个窗口：询问只发给它，看门狗也只关它。
    label: String,
}

impl CloseHold for TauriCloseHold<'_> {
    fn prevent_close(&self) {
        self.api.prevent_close();
    }

    fn ask_frontend(&self) {
        // 发不出去也不特殊处理：看门狗是这条路上唯一的兜底，让它只有一条。
        let _ = self
            .app
            .emit_to(self.label.as_str(), "tavotto:close-requested", ());
    }

    fn arm_watchdog(&self, generation: u64) {
        spawn_close_watchdog(self.app.clone(), self.label.clone(), generation);
    }
}

/// 起一条看门狗：`CLOSE_ACK_TIMEOUT` 之后这一代还**停在 `Waiting` 上**就强关。
///
/// 没有它，一个卡死的 webview 就是一个**关不掉的窗口**——那比「关窗不提示」
/// 坏得多，用户只能去杀进程，而杀进程连自动保存的防抖窗口都保不住。
fn spawn_close_watchdog(app: tauri::AppHandle, label: String, generation: u64) {
    std::thread::spawn(move || {
        std::thread::sleep(CLOSE_ACK_TIMEOUT);
        let force = app.try_state::<AppState>().is_some_and(|s| {
            s.close_gates
                .lock()
                .unwrap()
                .get_mut(&label)
                .is_some_and(|gate| gate.watchdog_fires(generation))
        });
        if force {
            eprintln!("[close-guard] {label} 的前端未在 {CLOSE_ACK_TIMEOUT:?} 内应答，放行关闭");
            if let Some(win) = app.get_webview_window(&label) {
                let _ = win.close();
            }
        }
    });
}

/// 窗口关闭按钮 / Alt+F4 / 任务栏关闭 → 先问前端有没有没落盘的工作。
///
/// **应用级退出不走这里**：⌘Q / 「退出」菜单是壳自己的菜单项（`shell-quit`），经 `app.exit`
/// 进 `RunEvent::ExitRequested` → 下面的退出冲刷闸（`QuitGate`），静默冲刷、不弹三选一。
/// Dock「退出」、系统注销 / 关机两条都盖不住（macOS 直达 `terminate:` → `applicationWillTerminate`，
/// Windows 是 `WM_ENDSESSION`，都不经 `ExitRequested`），仍只有 1 s 防抖自动保存 + 本机副本兜底——
/// 见 ADR 0002「已知限制」2026-12-04 修订。
fn on_close_requested(window: &tauri::Window, api: &tauri::CloseRequestApi) {
    let app = window.app_handle().clone();
    let label = window.label().to_string();
    let verdict = match app.try_state::<AppState>() {
        // 这个窗口的前端还没 arm 过（splash / connect 页、老前端）就没有闸：放行
        Some(state) => state
            .close_gates
            .lock()
            .unwrap()
            .get_mut(&label)
            .map_or(CloseVerdict::Close, CloseGate::on_close_requested),
        None => CloseVerdict::Close,
    };
    let CloseVerdict::Ask(generation) = verdict else {
        return;
    };
    hold_window(&TauriCloseHold { api, app, label }, generation);
}

/* -------------------------------------------------------------------------- */
/*  应用级退出前冲刷（2026-12-04，ADR 0002「已知限制」修订）                     */
/* -------------------------------------------------------------------------- */

/// 退出时前端**确认收到**的时限：与关窗闸同一个数、同一条理由（只量「webview 还答不答得上话」，
/// 短到用户察觉不到）。没 arm 的窗口（splash / error / 救援页、老版本的远程实例前端）根本不等。
const QUIT_ACK_TIMEOUT: Duration = CLOSE_ACK_TIMEOUT;

/// 退出前冲刷的**总时限**（从拦下那一刻算）。与关窗闸的 `Held` 不同，退出没有用户在场作答：
/// 前端接手之后也必须有硬上限，否则一个挂住的写盘请求就是「退不掉的应用」。
/// 本机一次自动保存 PUT 是几十毫秒；5 s 盖得住慢盘 / 杀软扫描，又短到不像卡死。
/// 本机副本（localStorage）在前端接手之前就已同步写好，不靠这段时间。
const QUIT_FLUSH_TIMEOUT: Duration = Duration::from_millis(5000);

/// 前端对一次退出冲刷的答复。**闭集**，与 `web/src/lib/desktop.ts` 的 `QuitDecision`
/// 严格同源（`tests/test_desktop_close_guard.py` 逐个比）。与关窗的 `CloseDecision` 分开：
/// 退出不给「取消」——用户要的是退出，前端只能说「在冲刷」与「冲完了」。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum QuitDecision {
    /// 本机副本已写好、磁盘那笔在路上：别按「没人接手」放行，但总时限照算。
    Hold,
    /// 冲完了（或者写不成、不再等了）：可以退。
    Done,
}

impl QuitDecision {
    fn parse(s: &str) -> Option<Self> {
        match s {
            "hold" => Some(Self::Hold),
            "done" => Some(Self::Done),
            _ => None,
        }
    }
}

/// 壳对一次 `RunEvent::ExitRequested` 的裁决。
#[derive(Debug, PartialEq, Eq)]
enum QuitVerdict {
    /// 放行。
    Exit,
    /// 已经在等前端冲刷（重复 ⌘Q）：再拦一次，但**不再起新的一代与看门狗**——
    /// 第一次的两条看门狗照旧在跑，总时限不会被重复按键往后推。
    Hold,
    /// 拦住并通知这些窗口的前端冲刷；带上这一次的代号。
    Ask {
        generation: u64,
        labels: Vec<String>,
    },
}

/// 退出冲刷的状态。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
enum QuitPhase {
    #[default]
    Idle,
    /// 第 n 代：`waiting` 是还没说「冲完了」的窗口，`held` 是其中已经接手的。
    Asking {
        generation: u64,
        code: i32,
        waiting: BTreeSet<String>,
        held: BTreeSet<String>,
    },
    /// 已放行：随后 `app.exit(code)` 再进一次 `ExitRequested` 时靠它直接过。
    Approved,
}

/// 应用级退出（⌘Q / 「退出」菜单 / `app.exit()`）前让前端先把防抖窗口里的编辑冲刷下去的闸。
///
/// 与关窗询问闸同一副骨架（默认不拦、前端 arm 之后才拦、代号、接手、看门狗），三处不同：
/// - **不问用户**：前端只静默冲刷，不弹三选一；
/// - **没有取消**：前端只能答「在冲刷 / 冲完了」；
/// - **两条看门狗**：`QUIT_ACK_TIMEOUT` 内没接手就放行，接手了也在 `QUIT_FLUSH_TIMEOUT` 到点放行。
///
/// 按窗口 arm（主窗口 / 远程实例窗口各自的前端各自 arm），全部答「冲完了」才放行。
#[derive(Default)]
struct QuitGate {
    armed: BTreeSet<String>,
    next_generation: u64,
    phase: QuitPhase,
}

impl QuitGate {
    fn arm(&mut self, label: &str) {
        self.armed.insert(label.to_string());
    }

    /// 这个窗口没了（远程实例窗口可以关了再开）。正在等它时就当它答了「冲完了」：
    /// 返回 `Some(code)` = 现在就退。
    fn window_gone(&mut self, label: &str) -> Option<i32> {
        self.armed.remove(label);
        self.resolve(label, QuitDecision::Done)
    }

    fn on_exit_requested(&mut self, code: Option<i32>) -> QuitVerdict {
        // `code: None` = 最后一个窗口已经销毁（每个窗口都过了关窗闸）：没有前端可问了，
        // 再拦就是一个没有窗口、也退不掉的进程。重启码 Tauri 本来就不许拦。
        let Some(code) = code else {
            return QuitVerdict::Exit;
        };
        if code == tauri::RESTART_EXIT_CODE {
            return QuitVerdict::Exit;
        }
        match self.phase {
            QuitPhase::Approved => QuitVerdict::Exit,
            QuitPhase::Asking { .. } => QuitVerdict::Hold,
            QuitPhase::Idle if self.armed.is_empty() => {
                self.phase = QuitPhase::Approved;
                QuitVerdict::Exit
            }
            QuitPhase::Idle => {
                self.next_generation += 1;
                let generation = self.next_generation;
                self.phase = QuitPhase::Asking {
                    generation,
                    code,
                    waiting: self.armed.clone(),
                    held: BTreeSet::new(),
                };
                QuitVerdict::Ask {
                    generation,
                    labels: self.armed.iter().cloned().collect(),
                }
            }
        }
    }

    /// 某个窗口前端的答复。返回 `Some(code)` = 所有窗口都冲完了，现在就退。
    fn resolve(&mut self, label: &str, decision: QuitDecision) -> Option<i32> {
        let QuitPhase::Asking {
            code,
            ref mut waiting,
            ref mut held,
            ..
        } = self.phase
        else {
            return None;
        };
        if !waiting.contains(label) {
            return None;
        }
        match decision {
            QuitDecision::Hold => {
                held.insert(label.to_string());
                None
            }
            QuitDecision::Done => {
                waiting.remove(label);
                held.remove(label);
                if !waiting.is_empty() {
                    return None;
                }
                self.phase = QuitPhase::Approved;
                Some(code)
            }
        }
    }

    /// 接手看门狗到点：这一代里还有窗口**一句话都没说**就放行。
    fn ack_watchdog_fires(&mut self, generation: u64) -> Option<i32> {
        match &self.phase {
            QuitPhase::Asking {
                generation: g,
                code,
                waiting,
                held,
            } if *g == generation && !waiting.is_subset(held) => {
                let code = *code;
                self.phase = QuitPhase::Approved;
                Some(code)
            }
            _ => None,
        }
    }

    /// 总时限到点：这一代还没放行就放行，接没接手都一样。
    fn deadline_fires(&mut self, generation: u64) -> Option<i32> {
        match &self.phase {
            QuitPhase::Asking {
                generation: g,
                code,
                ..
            } if *g == generation => {
                let code = *code;
                self.phase = QuitPhase::Approved;
                Some(code)
            }
            _ => None,
        }
    }
}

/// 拦一次退出要做的三件事，与 `CloseHold` 同一个理由收成 trait：「拦了就一定起了两条看门狗」
/// 是一条能跑的断言（`holding_the_app_always_arms_both_watchdogs_for_the_same_generation`）。
trait QuitHold {
    /// 别退，前端还在冲刷。
    fn prevent_exit(&self);
    /// 通知各窗口的前端：冲刷自动保存。
    fn ask_frontends(&self);
    /// 两条兜底：接手时限与总时限。
    fn arm_watchdogs(&self, generation: u64);
}

/// **拦退出的唯一入口。** `api.prevent_exit()` 在整个壳里只出现在 `QuitHold` 的实现与
/// 重复退出的那一下（`on_exit_requested`，它不起新的一代，第一代的看门狗仍在跑）——
/// `tests/test_desktop_close_guard.py` 数它出现几次。
fn hold_app<H: QuitHold + ?Sized>(hold: &H, generation: u64) {
    hold.prevent_exit();
    hold.ask_frontends();
    hold.arm_watchdogs(generation);
}

/// 生产实现：没有分支，全部逻辑在 `QuitGate` 与 `hold_app` 里。
struct TauriQuitHold<'a> {
    api: &'a tauri::ExitRequestApi,
    app: tauri::AppHandle,
    labels: Vec<String>,
}

impl QuitHold for TauriQuitHold<'_> {
    fn prevent_exit(&self) {
        self.api.prevent_exit();
    }

    fn ask_frontends(&self) {
        // 发不出去也不特殊处理：两条看门狗是这条路上唯一的兜底
        for label in &self.labels {
            let _ = self
                .app
                .emit_to(label.as_str(), "tavotto:quit-requested", ());
        }
    }

    fn arm_watchdogs(&self, generation: u64) {
        spawn_quit_watchdog(
            self.app.clone(),
            generation,
            QUIT_ACK_TIMEOUT,
            QuitGate::ack_watchdog_fires,
        );
        spawn_quit_watchdog(
            self.app.clone(),
            generation,
            QUIT_FLUSH_TIMEOUT,
            QuitGate::deadline_fires,
        );
    }
}

/// 起一条退出看门狗：到点问闸「这一代该不该放行」，该就退。
///
/// 没有它，一个卡死的 webview 或挂住的写盘就是一个**退不掉的应用**。
fn spawn_quit_watchdog(
    app: tauri::AppHandle,
    generation: u64,
    after: Duration,
    fires: fn(&mut QuitGate, u64) -> Option<i32>,
) {
    std::thread::spawn(move || {
        std::thread::sleep(after);
        // 锁在这条语句结束就还回去：`app.exit` 会再进一次 `ExitRequested`，那里要拿同一把锁
        let code = app
            .try_state::<AppState>()
            .and_then(|s| fires(&mut s.quit_gate.lock().unwrap(), generation));
        if let Some(code) = code {
            eprintln!("[quit-guard] 前端未在 {after:?} 内冲刷完，放行退出");
            request_app_exit(&app, code);
        }
    });
}

/// 壳里**唯一**的 `app.exit` 调用点（`exit_guard_tests.rs` 的允许名单只放它）。两种调用方：
/// - 「退出」菜单（`shell-quit`）：发起退出，进 `ExitRequested` → 退出冲刷闸；
/// - 闸已放行（前端冲完 / 看门狗到点）：再进一次 `ExitRequested`，此时闸是 `Approved`，直接过。
///
/// 两种都经 `RunEvent::Exit`（收 sidecar、写 clean、退出时装更新）——**不绕过**它。
fn request_app_exit(app: &tauri::AppHandle, code: i32) {
    app.exit(code);
}

/// `RunEvent::ExitRequested`：⌘Q / 「退出」菜单（`shell-quit`）/ 任何 `app.exit()`，以及最后一个窗口销毁。
fn on_exit_requested(app: &tauri::AppHandle, code: Option<i32>, api: &tauri::ExitRequestApi) {
    let verdict = match app.try_state::<AppState>() {
        Some(state) => state.quit_gate.lock().unwrap().on_exit_requested(code),
        None => QuitVerdict::Exit,
    };
    match verdict {
        QuitVerdict::Exit => {}
        // 重复按退出：只再拦一次，第一代的两条看门狗仍在跑
        QuitVerdict::Hold => api.prevent_exit(),
        QuitVerdict::Ask { generation, labels } => hold_app(
            &TauriQuitHold {
                api,
                app: app.clone(),
                labels,
            },
            generation,
        ),
    }
}

/// 前端就绪：从现在起应用级退出前先通知它冲刷。**必须在监听器注册之后才调**。
#[tauri::command]
fn arm_quit_guard(app: tauri::AppHandle, window: tauri::Window) {
    let label = window.label();
    if !guarded_window(label) {
        return;
    }
    app.state::<AppState>().quit_gate.lock().unwrap().arm(label);
    note_page_mounted(&app, label);
}

/// 前端对 `tavotto:quit-requested` 的答复。只作用于发起调用的那个窗口。
#[tauri::command]
fn resolve_quit_request(
    app: tauri::AppHandle,
    window: tauri::Window,
    decision: String,
) -> Result<(), String> {
    let Some(decision) = QuitDecision::parse(&decision) else {
        return Err(format!("未知的退出答复：{decision}"));
    };
    // 锁在这条语句结束就还回去（`request_app_exit` 会再进 `ExitRequested`）
    let code = app
        .state::<AppState>()
        .quit_gate
        .lock()
        .unwrap()
        .resolve(window.label(), decision);
    if let Some(code) = code {
        request_app_exit(&app, code);
    }
    Ok(())
}

/// 仓库地址：帮助菜单的两条链接与「关于」里的网站都从它派生。
///
/// **不在这里手写**：`build.rs` 编译时从品牌常量的唯一出处
/// `web/src/lib/brand.ts`（与 `engine/brand.py` 同源）读出来注入——壳在 webview
/// 起来之前就要建菜单，运行时读不到前端的常量。
const REPO_URL: &str = env!("TAVOTTO_REPO_URL");

/// 官网地址：「使用文档」打开它的支持页。同样由 `build.rs` 从 `brand.ts` 注入。
const WEBSITE_URL: &str = env!("TAVOTTO_WEBSITE_URL");

/// 由壳自己处理的帮助链接（不转发给前端）：在前端还没起来、sidecar 起不来的时候最有用，
/// 而前端也没有开外部链接的权限（capability 不开放任意 opener）。
/// 「使用文档」按菜单语言打开官网支持页，路径规则与 `brand.ts` 的 `supportPageUrl` 同一条
/// （单测对着 brand.ts 查）。「报告问题」不再开 GitHub（要账号、国内常打不开）：它是
/// `menu-contact-author`，经 `tavotto:menu` 交给前端开应用内的「联系作者」（1.0 清单 S14）。
/// 其余 `menu-*` 一律经 `tavotto:menu` 交给前端。
fn help_link(id: &str, locale: i18n::Locale) -> Option<String> {
    match id {
        "help-docs" => Some(format!(
            "{WEBSITE_URL}{}",
            // 与 brand.ts 同一口径：只有简体中文去中文页，其余（含繁体与二档各语）一律英文页
            match locale {
                i18n::Locale::ZhCn => "/zh/support/",
                _ => "/support/",
            }
        )),
        _ => None,
    }
}

/// 「连接远程实例…」：壳自己开远程实例窗口（ADR 0105），不转发给前端——主窗口的前端
/// 起不来时它照样要能用，而且开窗口本来就是壳的事。
const CONNECT_REMOTE_ID: &str = "shell-connect-remote";

/// 「退出 Tavotto」（macOS 应用菜单，⌘Q）/「文件 → 退出」（其他平台）：壳自己的菜单项，
/// **不是**系统预定义的退出角色。预定义角色在 macOS 是 `terminate:`、在 Windows 是
/// `PostQuitMessage`，两条都直达 `RunEvent::Exit`、不经 `ExitRequested`——拦不住，
/// 防抖窗口里的最后一次编辑就丢了（2026-12-04）。换成自定义项后经 `app.exit(0)` 进退出冲刷闸。
const QUIT_ID: &str = "shell-quit";

/// 壳自己处理的菜单项。**`menu_spec` 里每个非 `menu-*` 的 id 都必须在这里有着落**
/// （单测 `menu_ids_match_the_golden_pair_on_both_platforms` 逐个查），否则就是一个
/// 点了没反应的菜单项。
#[derive(Debug, PartialEq, Eq)]
enum ShellAction {
    OpenUrl(String),
    ConnectRemote,
    Quit,
}

fn shell_action(id: &str, locale: i18n::Locale) -> Option<ShellAction> {
    if id == CONNECT_REMOTE_ID {
        return Some(ShellAction::ConnectRemote);
    }
    if id == QUIT_ID {
        return Some(ShellAction::Quit);
    }
    help_link(id, locale).map(ShellAction::OpenUrl)
}

/// 菜单动作发给哪个窗口：**当前聚焦的那个**（远程实例窗口在前台时 ⌘S 存的是远程
/// 的排版）。谁都没聚焦（菜单栏在 macOS 上可以脱离窗口被点）就给主窗口。
fn menu_target(focused: &[&str]) -> &'static str {
    if focused.contains(&REMOTE_WINDOW) {
        REMOTE_WINDOW
    } else {
        MAIN_WINDOW
    }
}

fn on_menu_event(app: &tauri::AppHandle, id: &str) {
    let locale = app
        .try_state::<AppState>()
        .map(|s| *s.menu_locale.lock().unwrap())
        .unwrap_or(i18n::DEFAULT_LOCALE);
    match shell_action(id, locale) {
        Some(ShellAction::OpenUrl(url)) => {
            if let Err(e) = app.opener().open_url(url, None::<&str>) {
                eprintln!("open help link {id}: {e}");
            }
            return;
        }
        Some(ShellAction::ConnectRemote) => {
            if let Err(e) = open_remote_window(app) {
                eprintln!("open remote window: {e}");
            }
            return;
        }
        Some(ShellAction::Quit) => {
            request_app_exit(app, 0);
            return;
        }
        None => {}
    }
    if id.starts_with("menu-") {
        let windows = app.webview_windows();
        let focused: Vec<&str> = windows
            .iter()
            .filter(|(_, w)| w.is_focused().unwrap_or(false))
            .map(|(label, _)| label.as_str())
            .collect();
        let _ = app.emit_to(menu_target(&focused), "tavotto:menu", id.to_string());
    }
}

/* -------------------------------------------------------------------------- */
/*  远程实例窗口（ADR 0105）                                                    */
/* -------------------------------------------------------------------------- */

/// 远程实例窗口的起始页。`connect.html` 在 `tauri://` 源下，读不到品牌常量：产品名与
/// 命令名（PyPI 包名）由这里带过去，值是 build.rs 从 `brand.ts` / `engine/brand.py`
/// 注入的——页面里不手写产品名（`tests/test_desktop_i18n.py` 看护）。
fn connect_page_url(locale: i18n::Locale) -> String {
    format!(
        "connect.html?lang={}&product={}&dist={}",
        locale.tag(),
        utf8_percent_encode(env!("TAVOTTO_PRODUCT_NAME"), NON_ALPHANUMERIC),
        utf8_percent_encode(env!("TAVOTTO_DIST_NAME"), NON_ALPHANUMERIC),
    )
}

/// 开（或聚焦已有的）远程实例窗口。先停在壳自带的 `connect.html` 上，用户粘进
/// 服务器打印的登录地址，`connect_remote` 验过之后再导航过去。
///
/// 三处与主窗口不同，都是刻意的：
/// - **`incognito`**：cookie 按主机不按端口隔离，两个引擎都往 `127.0.0.1` 写会话 cookie
///   （名字带端口，但隧道端口可能与本机 sidecar 相同、老版本引擎还是同名的）——共用一个
///   存储会顶掉本机 sidecar 的会话，而且本机的会话 token 会随每个请求发到远程引擎去。
///   无痕存储各窗口各一份、关窗即清。
/// - **注入 `REMOTE_WINDOW_MARKER`**：前端据它把本机文件类能力让给浏览器回退。
/// - **不装 native_drop**：拖进来的是本机路径，远程引擎用不了。
fn open_remote_window(app: &tauri::AppHandle) -> tauri::Result<()> {
    if let Some(win) = app.get_webview_window(REMOTE_WINDOW) {
        let _ = win.unminimize();
        let _ = win.show();
        return win.set_focus();
    }
    let state = app.state::<AppState>();
    // 同一个 label 的**又一个**窗口：新的一代，上一代途中的探测回来一律作废
    let generation = state.remote.lock().unwrap().open_window();
    let locale = *state.menu_locale.lock().unwrap();
    let slot = state.remote.clone();
    let nav_handle = app.clone();
    let new_window_handle = app.clone();
    let (remote_size, remote_min) =
        window_fit::fit_to_primary(app, (1280.0, 860.0), (1024.0, 680.0));
    let win = tauri::WebviewWindowBuilder::new(
        app,
        REMOTE_WINDOW,
        tauri::WebviewUrl::App(connect_page_url(locale).into()),
    )
    .title(i18n::text(locale).remote_window_title)
    .inner_size(remote_size.0, remote_size.1)
    .min_inner_size(remote_min.0, remote_min.1)
    .incognito(true)
    .initialization_script(REMOTE_WINDOW_MARKER)
    // 与主窗口同理：把 HTML5 拖放还给页面（素材拖进画布）
    .disable_drag_drop_handler()
    .on_navigation(move |url| {
        let port = slot.lock().unwrap().allowed_port(generation);
        match navigation_allowed(url, port) {
            NavDecision::Allow => true,
            NavDecision::Deny => false,
            NavDecision::OpenExternal => {
                open_external(&nav_handle, url);
                false
            }
        }
    })
    // target=_blank / window.open 不经 on_navigation（见 new_window_decision）
    .on_new_window(move |url, _features| handle_new_window(&new_window_handle, &url))
    .build()?;
    win.set_focus()
}

/// `connect.html` 的「连接」：验登录地址 → 问远程引擎够不够新 → 放行这个端口 → 导航。
///
/// 只收远程实例窗口的调用（ACL 也只给那个窗口的壳自带页面开了这条命令）。
/// 成功回远程引擎的版本号；失败回 `remote::ConnectError::code()` 的稳定 code。
///
/// **结果绑在发起调用的那一代窗口上**：探测前记下代次，回来时经 `remote::finish_connect`
/// 核对——途中关窗重开的话结果整个丢掉；导航用的是参数里的这个窗口实例，不按 label 重新找。
#[tauri::command]
async fn connect_remote(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    url: String,
) -> Result<String, String> {
    if window.label() != REMOTE_WINDOW {
        return Err(remote::ConnectError::BadWindow.code().into());
    }
    let login = remote::parse_login_url(&url).map_err(|e| e.code().to_string())?;
    let state = app.state::<AppState>();
    // 粘成了壳自己那个 sidecar 的地址：那是本机引擎，用主窗口就好
    if *state.port.lock().unwrap() == Some(login.port) {
        return Err(remote::ConnectError::IsLocalEngine.code().into());
    }
    let generation = state.remote.lock().unwrap().generation();
    let port = login.port;
    let version = tauri::async_runtime::spawn_blocking(move || remote::probe(port))
        .await
        .map_err(|_| remote::ConnectError::Unreachable.code().to_string())?
        .map_err(|e| e.code().to_string())?;
    // 语言与主窗口的落地 URL 同一条规则：只有用户亲手选过才带
    let chosen = i18n::read_stored(i18n::locale_file(app.path().app_config_dir().ok()))
        .filter(|s| s.explicit)
        .map(|s| s.locale.tag());
    let locale = *state.menu_locale.lock().unwrap();
    let nav = ConnectNavigation {
        window: &window,
        title: i18n::text(locale)
            .remote_window_connected_title
            .replace("{port}", &port.to_string()),
        landing: login.landing(chosen),
    };
    remote::finish_connect(&state.remote, generation, port, &nav)
        .map_err(|e| e.code().to_string())?;
    Ok(version)
}

/// `remote::Navigate` 的生产实现：握着发起调用的那个窗口实例。没有分支——
/// 「作废的结果不碰窗口」在 `remote::finish_connect` 里，有单测。
struct ConnectNavigation<'a> {
    window: &'a tauri::WebviewWindow,
    title: String,
    landing: String,
}

impl remote::Navigate for ConnectNavigation<'_> {
    fn navigate(&self) -> Result<(), remote::ConnectError> {
        let _ = self.window.set_title(&self.title);
        self.window
            .eval(format!(
                "window.location.replace({})",
                js_string(&self.landing)
            ))
            .map_err(|_| remote::ConnectError::BadWindow)
    }
}

/// 系统预定义角色（行为归操作系统：剪贴板、隐藏、关窗……）。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Native {
    About,
    Hide,
    HideOthers,
    ShowAll,
    CloseWindow,
    Cut,
    Copy,
    Paste,
    SelectAll,
    Fullscreen,
    Minimize,
    Maximize,
    BringAllToFront,
}

/// 菜单的声明式结构。**`build_menu_in` 只照着它建，单测也只量它**——量的是真正
/// 会挂到菜单上的项，而不是源码里出现过的字符串（注释、死代码里的 id 不算数）。
#[derive(Debug)]
enum Entry {
    /// 自定义项：`menu-*` 经 `tavotto:menu` 转发给前端，`help-*` 由壳开链接
    Item {
        id: &'static str,
        text: &'static str,
        accel: Option<&'static str>,
    },
    Native(Native, &'static str),
    Separator,
    Submenu(&'static str, Vec<Entry>),
}

fn item(id: &'static str, text: &'static str, accel: Option<&'static str>) -> Entry {
    Entry::Item { id, text, accel }
}

/// 整棵菜单。**菜单项 id 与加速键在两种语言下完全相同**——只有显示文案换：
/// 切语言绝不能让 ⌘Z 失灵，那种坏法用户根本不会往语言上联想（单测逐项比两种语言）。
///
/// `macos` 是参数而不是 `cfg`：两个平台的形状在任何一台机器上的单测里都量得到。
///
/// **菜单只接前端已有的命令**，动作全部落到前端既有的 action 上
/// （`web/src/hooks/menuActions.ts`）。加速键只挂在前端**本来就认**的键上
/// （`hooks/useKeyboard.ts`），并且前端对菜单转发做与 keydown 相同的让位判断——
/// 菜单加速键可能先于 webview 的 keydown 截获按键（Windows 一定如此），
/// 输入框聚焦时 ⌘D / ⌘0 / ⌘± 不能被菜单劫持成画布动作。
/// Delete / ? 这类不带修饰键的前端键位**不挂**加速键：挂上等于在输入框里打不了字。
fn menu_spec(m: &'static i18n::ShellText, macos: bool) -> Vec<Entry> {
    use Entry::{Native as N, Separator as Sep, Submenu as Sub};
    use Native::*;

    // 设置 / 检查更新：macOS 放应用菜单，别的平台（没有应用菜单）分别放「文件」与「帮助」
    let settings = || item("menu-settings", m.app_settings, Some("CmdOrCtrl+Comma"));
    let check_updates = || item("menu-check-updates", m.app_check_updates, None);

    let mut menus = Vec::new();
    if macos {
        menus.push(Sub(
            env!("TAVOTTO_DISPLAY_NAME"),
            vec![
                N(About, m.app_about),
                Sep,
                settings(),
                check_updates(),
                Sep,
                N(Hide, m.app_hide),
                N(HideOthers, m.app_hide_others),
                N(ShowAll, m.app_show_all),
                Sep,
                // 不用预定义的退出角色（见 `QUIT_ID`）：⌘Q 由这一项自己挂
                item(QUIT_ID, m.app_quit, Some("CmdOrCtrl+Q")),
            ],
        ));
    }

    let mut file = vec![
        item(
            "menu-open-project",
            m.file_open_project,
            Some("CmdOrCtrl+O"),
        ),
        item(CONNECT_REMOTE_ID, m.file_connect_remote, None),
        Sep,
        item("menu-save", m.file_save, Some("CmdOrCtrl+S")),
        item(
            "menu-save-layout",
            m.file_save_layout,
            Some("CmdOrCtrl+Shift+S"),
        ),
        Sep,
        item("menu-export", m.file_export, Some("CmdOrCtrl+E")),
        Sep,
        // 预定义角色：macOS 走 performClose:、Windows 发 WM_CLOSE，两条都会进
        // `WindowEvent::CloseRequested` → 关窗询问闸，与点红灯同一条路。
        N(CloseWindow, m.file_close_window),
    ];
    if !macos {
        file.extend([Sep, settings(), Sep, item(QUIT_ID, m.quit, None)]);
    }
    menus.push(Sub(m.file, file));

    // 撤销/重做是自定义项：走事件转发给前端（画布 undo 栈），文本框内的
    // 原生撤销由前端按焦点分派。剪贴板项必须用预定义角色——macOS 的
    // WKWebView 里没有这些菜单角色时 ⌘C/⌘V 在输入框里完全失效。
    menus.push(Sub(
        m.edit,
        vec![
            item("menu-undo", m.edit_undo, Some("CmdOrCtrl+Z")),
            item("menu-redo", m.edit_redo, Some("CmdOrCtrl+Shift+Z")),
            Sep,
            N(Cut, m.edit_cut),
            N(Copy, m.edit_copy),
            N(Paste, m.edit_paste),
            item("menu-duplicate", m.edit_duplicate, Some("CmdOrCtrl+D")),
            // 不挂 Delete / Backspace：那是输入框里删字的键
            item("menu-delete", m.edit_delete, None),
            N(SelectAll, m.edit_select_all),
            Sep,
            // 对齐与分布：id 的后缀就是前端 `AlignMode`，参照与属性页、多选浮动栏
            // 同一套（`arrangeStore.alignRefFor`）。菜单感知不到选区，选得不够时由前端说出口。
            Sub(
                m.edit_arrange,
                vec![
                    item("menu-align-left", m.align_left, None),
                    item("menu-align-hcenter", m.align_hcenter, None),
                    item("menu-align-right", m.align_right, None),
                    Sep,
                    item("menu-align-top", m.align_top, None),
                    item("menu-align-vcenter", m.align_vcenter, None),
                    item("menu-align-bottom", m.align_bottom, None),
                    Sep,
                    item("menu-align-hdist", m.align_hdist, None),
                    item("menu-align-vdist", m.align_vdist, None),
                ],
            ),
        ],
    ));

    let mut view = vec![
        item("menu-zoom-in", m.view_zoom_in, Some("CmdOrCtrl+Equal")),
        item("menu-zoom-out", m.view_zoom_out, Some("CmdOrCtrl+Minus")),
        item("menu-zoom-actual", m.view_actual_size, Some("CmdOrCtrl+0")),
        item("menu-zoom-fit", m.view_fit, Some("CmdOrCtrl+1")),
        Sep,
        item("menu-toggle-left", m.view_toggle_left, None),
        item("menu-toggle-right", m.view_toggle_right, None),
    ];
    if macos {
        // 全屏的预定义角色只有 macOS 有（muda：Windows / Linux 不支持）
        view.extend([Sep, N(Fullscreen, m.view_fullscreen)]);
    }
    menus.push(Sub(m.view, view));

    // 「窗口」是 macOS 的标准菜单；Windows 的最小化 / 最大化在页面右上角（window_chrome.rs），不另开一栏。
    if macos {
        menus.push(Sub(
            m.window,
            vec![
                N(Minimize, m.window_minimize),
                N(Maximize, m.window_zoom),
                Sep,
                N(BringAllToFront, m.window_bring_all),
            ],
        ));
    }

    let mut help = vec![
        item("menu-shortcut-help", m.help_shortcuts, None),
        item("help-docs", m.help_docs, None),
        item("menu-contact-author", m.help_report_issue, None),
        Sep,
        item("menu-diagnostics", m.help_diagnostics, None),
    ];
    // macOS 的「关于」与「检查更新」在应用菜单里，帮助菜单不再重复一份
    if !macos {
        help.extend([Sep, check_updates(), N(About, m.app_about)]);
    }
    menus.push(Sub(m.help, help));
    menus
}

/// opener 插件：`open_js_links_on_click` 必须关（原因见 `run()` 注册处与
/// `the_opener_plugin_never_swallows_link_clicks`）。注册只许经这个函数。
fn opener_plugin<R: tauri::Runtime>() -> impl tauri::plugin::Plugin<R> {
    tauri_plugin_opener::Builder::new()
        .open_js_links_on_click(false)
        .build()
}

fn build_native<R: tauri::Runtime>(
    handle: &tauri::AppHandle<R>,
    kind: Native,
    text: &str,
    about: &AboutMetadata<'static>,
) -> tauri::Result<PredefinedMenuItem<R>> {
    let t = Some(text);
    match kind {
        Native::About => PredefinedMenuItem::about(handle, t, Some(about.clone())),
        Native::Hide => PredefinedMenuItem::hide(handle, t),
        Native::HideOthers => PredefinedMenuItem::hide_others(handle, t),
        Native::ShowAll => PredefinedMenuItem::show_all(handle, t),
        Native::CloseWindow => PredefinedMenuItem::close_window(handle, t),
        Native::Cut => PredefinedMenuItem::cut(handle, t),
        Native::Copy => PredefinedMenuItem::copy(handle, t),
        Native::Paste => PredefinedMenuItem::paste(handle, t),
        Native::SelectAll => PredefinedMenuItem::select_all(handle, t),
        Native::Fullscreen => PredefinedMenuItem::fullscreen(handle, t),
        Native::Minimize => PredefinedMenuItem::minimize(handle, t),
        Native::Maximize => PredefinedMenuItem::maximize(handle, t),
        Native::BringAllToFront => PredefinedMenuItem::bring_all_to_front(handle, t),
    }
}

fn build_submenu<R: tauri::Runtime>(
    handle: &tauri::AppHandle<R>,
    text: &str,
    entries: &[Entry],
    about: &AboutMetadata<'static>,
) -> tauri::Result<Submenu<R>> {
    let sub = Submenu::new(handle, text, true)?;
    for entry in entries {
        match entry {
            Entry::Item { id, text, accel } => {
                let b = MenuItemBuilder::with_id(*id, *text);
                let b = match accel {
                    Some(a) => b.accelerator(*a),
                    None => b,
                };
                sub.append(&b.build(handle)?)?;
            }
            Entry::Native(kind, text) => sub.append(&build_native(handle, *kind, text, about)?)?,
            Entry::Separator => sub.append(&PredefinedMenuItem::separator(handle)?)?,
            Entry::Submenu(text, children) => {
                sub.append(&build_submenu(handle, text, children, about)?)?
            }
        }
    }
    Ok(sub)
}

/// 照 `menu_spec` 建菜单；结构与 id / 加速键的判据全在 `menu_spec` 与它的单测里。
fn build_menu_in<R: tauri::Runtime>(
    handle: &tauri::AppHandle<R>,
    locale: i18n::Locale,
) -> tauri::Result<Menu<R>> {
    let m = i18n::text(locale);
    let about = AboutMetadataBuilder::new()
        .name(Some(env!("TAVOTTO_DISPLAY_NAME")))
        .version(Some(env!("TAVOTTO_APP_VERSION")))
        .website(Some(REPO_URL))
        .comments(Some(m.about_comments))
        .build();

    let menu = Menu::new(handle)?;
    for top in menu_spec(m, cfg!(target_os = "macos")) {
        let Entry::Submenu(text, entries) = top else {
            unreachable!("菜单栏顶层只放子菜单");
        };
        menu.append(&build_submenu(handle, text, &entries, &about)?)?;
    }
    Ok(menu)
}

/// `.menu()` 那次：**只能用默认语言建**。
///
/// 这个闭包跑在 `Builder::build()` 里、Tauri 把 `PathResolver` manage 进去
/// **之前**，此时 `handle.path()` 会直接 panic：
///
///     state() called before manage() for tauri::path::desktop::PathResolver<…>
///
/// 而壳是 windows 子系统的可执行文件，panic 写到一个无效的 stderr 句柄上，
/// 用户看到的只是「双击图标什么都没发生」——2026-08-18 起 Windows 桌面版
/// 每次启动都是这么死的（退出码 101），nightly 的壳探针红了一整晚而唯一的
/// 线索是「壳退了」。
///
/// 上次记下的语言在 `setup()` 里读（那时 PathResolver 已经就位），读到不一样
/// 就地重建一次——重建发生在窗口显示之前，用户看不到中间态。
fn build_menu<R: tauri::Runtime>(handle: &tauri::AppHandle<R>) -> tauri::Result<Menu<R>> {
    build_menu_in(handle, i18n::DEFAULT_LOCALE)
}

/// 前端切了界面语言 → 重建原生菜单，并把选择记下来给下次启动用。
///
/// 前端在 i18n 就绪时（还没挂 React）就会调一次，用户在设置里换语言时再调。
/// 语言认不出来一律忽略：菜单保持现状比换成一堆空词条好。
#[tauri::command]
fn set_menu_locale(
    app: tauri::AppHandle,
    locale: String,
    // 用户亲手选的（设置里换语言），还是只是「当前生效」的汇报（i18n 就绪）。
    // 桌面模式下这是**最可靠**的那份「手动选择 > 系统语言」：sidecar 优先绑上次
    // 记住的端口（ADR 0108），但端口被占时本次仍会换一个，前端 localStorage 的
    // 偏好就活不过那一次重启（端口是 Web Storage origin 的一部分）。
    explicit: Option<bool>,
) -> Result<(), String> {
    let Some(next) = i18n::normalize(&locale) else {
        return Err(format!("不支持的语言：{locale}"));
    };
    let explicit = explicit.unwrap_or(false);
    let changed = {
        let state = app.state::<AppState>();
        let mut cur = state.menu_locale.lock().unwrap();
        let changed = *cur != next;
        *cur = next;
        changed
    };
    // 显式选择即使「和现在一样」也要落盘：上一次可能只是跟随系统的汇报，
    // 那时文件里没有 explicit 标记，重启后就又退回系统语言了。
    if changed || explicit {
        i18n::write_locale(
            i18n::locale_file(app.path().app_config_dir().ok()),
            next,
            explicit,
        );
    }
    if !changed {
        return Ok(());
    }
    let menu = build_menu_in(&app, next).map_err(|e| e.to_string())?;
    app.set_menu(menu).map_err(|e| e.to_string())?;
    hide_main_menu_bar(&app);
    Ok(())
}

/// window-state 插件与主窗口手动恢复共用的状态位：不管窗框（Windows 主窗口没有系统标题栏，
/// 恢复旧版本存下的 `decorated: true` 会让系统标题栏与页面窗口按钮并存，#1279 真机）与可见性
/// （非 macOS 主窗口建时不显示，由壳在藏好菜单后亮出来）。不管窗框也就不往状态文件写 false，
/// 退回旧版本时不会恢复出一个没有关闭按钮的窗口。
fn window_state_flags() -> tauri_plugin_window_state::StateFlags {
    tauri_plugin_window_state::StateFlags::all()
        - tauri_plugin_window_state::StateFlags::DECORATIONS
        - tauri_plugin_window_state::StateFlags::VISIBLE
}

/// 主窗口建好后手动恢复上次的位置 / 大小 / 最大化（插件在建窗时跳过了这一步）。
fn restore_main_window_state(win: &tauri::WebviewWindow) {
    use tauri_plugin_window_state::WindowExt;
    if let Err(e) = win.restore_state(window_state_flags()) {
        eprintln!("restore main window state: {e}");
    }
    // 插件把保存过的物理尺寸原样设回、不看工作区：换了屏幕 / 缩放后可能比屏幕还大（window_fit.rs）
    window_fit::clamp_restored_window(win, MAIN_MIN_SIZE);
}

/// Windows：主窗口的菜单栏藏起来（窗框形态见 `window_chrome`）。菜单仍挂在窗口上——加速键
/// 照旧由它截获——只是不占一行。`app.set_menu` 会把菜单重新挂上**并显示**，所以每次换菜单
/// 之后都要再藏一次。远程实例窗口不藏：那里是服务器那一版前端，未必有「菜单」按钮。
fn hide_main_menu_bar(app: &tauri::AppHandle) {
    #[cfg(not(target_os = "macos"))]
    if let Some(win) = app.get_webview_window(MAIN_WINDOW) {
        if let Err(e) = win.hide_menu() {
            eprintln!("hide main menu bar: {e}");
        }
    }
    #[cfg(target_os = "macos")]
    let _ = app;
}

/// 页面顶栏的「菜单」按钮（Windows）：在按钮下方弹出应用菜单——就是藏起来的那一份，
/// 项、id 与加速键一个不差，选中后照旧经 `on_menu_event` 转发。坐标是页面 CSS 像素，
/// 即窗口客户区的逻辑像素。ACL 只给主窗口。
#[tauri::command]
fn show_app_menu(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    x: f64,
    y: f64,
) -> Result<(), String> {
    if !(x.is_finite() && y.is_finite()) {
        return Err("菜单位置无效".into());
    }
    let menu = app.menu().ok_or_else(|| "应用菜单还没建好".to_string())?;
    window
        .popup_menu_at(&menu, tauri::LogicalPosition::new(x, y))
        .map_err(|e| e.to_string())
}

/// 引擎意外退出时发给主窗口的事件（载荷 `{kind}`，闭集 signal / nonzero / zero）。
/// 与 `web/src/lib/desktop.ts` 的 `ENGINE_EXITED_EVENT` 严格同源（`tests/test_desktop_engine_exit.py`）。
const ENGINE_EXITED_EVENT: &str = "tavotto:engine-exited";
/// 引擎监视线程的轮询间隔。
const ENGINE_POLL: Duration = Duration::from_secs(1);

/// 进程握手和主窗口创建可以并行。setup 线程只发一次信号，绝不在 UI 线程等握手。
fn spawn_sidecar_and_navigate(app: tauri::AppHandle) -> mpsc::Sender<()> {
    let (ready, window) = mpsc::channel();
    std::thread::spawn(move || {
        boot_engine(&app, Some(window));
    });
    ready
}

/// 首开必须等窗口初始化完毕才能导航或报错。setup 提前返回时发送端随之释放，
/// 走与用户在握手期间关窗相同的收尾路径。重启时没有要等的 setup。
fn main_after_setup<T>(
    window: Option<mpsc::Receiver<()>>,
    lookup: impl FnOnce() -> Option<T>,
    started: Option<&sidecar::Sidecar>,
) -> Option<T> {
    let ready = window.is_none_or(|signal| signal.recv().is_ok());
    let win = if ready { lookup() } else { None };
    if win.is_none() {
        if let Some(sc) = started {
            sc.shutdown();
        }
    }
    win
}

/// Progress may precede setup. Consume only a positive signal and let
/// main_after_setup observe any outstanding setup failure or closed window.
#[cfg(any(windows, test))]
fn splash_ready(window: &mut Option<mpsc::Receiver<()>>) -> bool {
    if let Some(signal) = window {
        if signal.try_recv().is_err() {
            return false;
        }
        *window = None;
    }
    true
}

/// 启动（或重启）本机引擎并把主窗口导向它；成功后挂上监视线程。**同步阻塞**（握手最长 60 s），
/// 只在后台线程里调。返回是否成功。启动与重启走这同一份，没有第二份导航。
///
/// `window`：只有进程首次启动才等建窗、带交接请求（`--open` 的项目与落地 `?open=`）；重启引擎时页面
/// 回到主页，不把一次性的交接再放一遍。每次都换新的 nonce。
fn boot_engine(app: &tauri::AppHandle, window: Option<mpsc::Receiver<()>>) -> bool {
    let first = window.is_some();
    let state = app.state::<AppState>();
    let nonce = random_nonce();
    *state.nonce.lock().unwrap() = nonce.clone();
    let port_cell = state.port.clone();
    let open = if first { state.open.clone() } else { None };
    // 起 sidecar 这段跑在前端加载之前，语言只能取记下来的那个偏好
    let menu_locale = *state.menu_locale.lock().unwrap();
    // 记下来的那份是不是「用户亲手选的」——只有它才该盖过前端的系统语言探测
    let chosen_locale = i18n::read_stored(i18n::locale_file(app.path().app_config_dir().ok()))
        .filter(|s| s.explicit)
        .map(|s| s.locale);

    let resource_dir = app.path().resource_dir().ok();
    let log_dir = app
        .path()
        .app_log_dir()
        .unwrap_or_else(|_| std::env::temp_dir().join("tavotto-logs"));

    let config_dir = app.path().app_config_dir().ok();
    // 握手超时后救援页「重新启动」留下的一次性标记：读到即删，这一次启动不恢复上次项目（sidecar/safe_start.rs）。
    // 只有进程首次启动读（`first`）；引擎崩溃后的 `restart_engine` 不是那条路径
    let safe = first
        && sidecar::safe_start::take(
            sidecar::safe_start::path(config_dir.as_deref()).as_deref(),
            sidecar::safe_start::now_secs(),
        );
    #[cfg(windows)]
    let mut window = window;
    let result = sidecar::Sidecar::start(
        resource_dir,
        &log_dir,
        &nonce,
        open.as_ref(),
        config_dir.as_deref(),
        menu_locale,
        safe,
        #[cfg(windows)]
        |waiting| {
            if first && splash_ready(&mut window) {
                if let Some(win) = app.get_webview_window(MAIN_WINDOW) {
                    let _ = win.eval(format!("window.setInstallWait?.({waiting})"));
                }
            }
        },
    );
    let started = result.as_ref().ok().map(|(sc, _)| sc);
    let Some(win) = main_after_setup(window, || app.get_webview_window("main"), started) else {
        return false;
    };
    match result {
        Ok((sc, port)) => {
            let log_path = sc.log_path.clone();
            *state.sidecar.lock().unwrap() = Some(sc);
            *port_cell.lock().unwrap() = Some(port);
            spawn_engine_monitor(app.clone());
            // fragment 携带一次性 nonce：不进 HTTP 请求行，也就不进任何访问日志。
            // `?open=<stem>` 是首启交接的落点（前端 lib/openRequest.ts 消费），
            // 与浏览器模式共用同一份语义——桌面首启不必再多发一次事件。
            // `lang=` 只在用户**亲手选过**语言时带（见 `set_menu_locale`
            // 的 explicit 参数）。桌面模式下 sidecar 优先绑上次记住的端口
            // （ADR 0108），但被占时本次会换一个，而端口是 Web Storage origin
            // 的一部分——那一次前端存在 localStorage 的语言偏好就读不到，`detectLocale()`
            // 会退回系统语言，再把那个退回值报给壳，把用户真正的选择
            // **覆盖掉**。壳记的这份不随 origin 走，所以由它带过去。
            let lang = chosen_locale.is_some().then(|| menu_locale.tag());
            let landing = page_failure::Landing {
                port,
                nonce,
                query: landing_query(open.as_ref(), lang),
                plain_query: landing_query(None, lang),
            };
            let url = landing.url(true);
            // 页面没加载出来 / 页面进程没了时，壳按这一份重新加载（page_failure.rs）
            app.state::<page_failure::PageState>().aim(landing);
            // 导航**之前**置位：主窗口一旦被指向应用页就可能进入编辑态，救援能力从此永久关闭（rescue.rs，
            // 置位后不复位）。先置位再导航，不留「页面已在加载、旗标还没立」的窗口
            app.state::<rescue::RescueState>().mark_entered();
            // 只通知首次打开的 splash。引擎重启时旧页面可能仍有编辑，不在那里装计时器。
            let opening = if first { "window.showOpening?.();" } else { "" };
            if win
                .eval(format!(
                    "{opening}window.location.replace({})",
                    js_string(&url)
                ))
                .is_err()
            {
                show_error(
                    &win,
                    rescue::FailureInfo::new(
                        rescue::stage::NAVIGATE,
                        rescue::code::WINDOW_INIT_FAILED,
                    ),
                    i18n::text(menu_locale).window_init_failed,
                    &log_path.display().to_string(),
                    menu_locale,
                );
                return false;
            }
            true
        }
        Err(e) => {
            let log = log_dir.join("sidecar.log");
            show_error(
                &win,
                *e.info,
                &e.message,
                &log.display().to_string(),
                menu_locale,
            );
            false
        }
    }
}

/// 引擎监视线程：握手成功后每 [`ENGINE_POLL`] 看一次引擎还在不在。
///
/// 只认「壳没让它退、它自己退了」——`shutdown` / 重启都先把句柄从 `AppState` 里取走，
/// 之后这里看到的是 `None`（线程退出），不会把正常关闭当崩溃。发现意外退出：写退出标记
/// （闭集类型）、记在内存里供前端回读、向主窗口发事件，然后线程结束；重启引擎会挂新的一条。
fn spawn_engine_monitor(app: tauri::AppHandle) {
    let generation = app
        .state::<AppState>()
        .engine_gen
        .fetch_add(1, Ordering::SeqCst)
        + 1;
    std::thread::spawn(move || loop {
        std::thread::sleep(ENGINE_POLL);
        let state = app.state::<AppState>();
        if state.engine_gen.load(Ordering::SeqCst) != generation {
            return;
        }
        // 变量名不叫 `exit`：退出看护（exit_guard_tests）把任何末段是 exit 的路径都当出口
        let polled = match state.sidecar.lock().unwrap().as_ref() {
            Some(sc) => sc.poll_exit(),
            None => return,
        };
        if let Some(kind) = polled {
            on_engine_exited(&app, kind);
            return;
        }
    });
}

fn on_engine_exited(app: &tauri::AppHandle, kind: exit_marker::EngineExit) {
    let state = app.state::<AppState>();
    if let Some(m) = state.marker.get() {
        m.mark_engine_exit(kind);
    }
    *state.engine_exit.lock().unwrap() = Some(kind);
    // 引擎重启、页面重载之后，新页面经 `take_previous_exit` 取到它 → 「发送问题反馈」卡
    *state.previous_exit.lock().unwrap() = Some(exit_marker::Previous::EngineExited);
    let _ = app.emit_to(
        MAIN_WINDOW,
        ENGINE_EXITED_EVENT,
        serde_json::json!({ "kind": kind.as_str() }),
    );
}

fn only_main_window(window: &tauri::WebviewWindow) -> Result<(), String> {
    if window.label() == MAIN_WINDOW {
        Ok(())
    } else {
        Err("main_window_only".into())
    }
}

/// 取走「上次没有正常退出」的结局（`app_unclean` / `engine_exited`）：读一次即清空，
/// 页面重载不会重复提示。`None` = 上次正常，或本次已取过。
#[tauri::command]
fn take_previous_exit(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
) -> Result<Option<&'static str>, String> {
    only_main_window(&window)?;
    let state = app.state::<AppState>();
    let taken = state.previous_exit.lock().unwrap().take();
    Ok(taken.map(exit_marker::Previous::as_str))
}

/// 前端收到「有激活码在等」的提醒事件（**不带载荷**——码不进事件，只经 `take_pending_activate` 交出一次）。
/// 与 `web/src/lib/desktop.ts` 的 `ACTIVATE_PENDING_EVENT` 严格同源。
const ACTIVATE_PENDING_EVENT: &str = "tavotto:activate-pending";

/// 激活链接带来的码入槽，聚焦主窗口，提醒前端来取（ADR 0242）。码已由 `activate_link` 校验过。
fn stash_activate_code(app: &tauri::AppHandle, code: String) {
    if let Some(state) = app.try_state::<AppState>() {
        *state.pending_activate.lock().unwrap() = Some(code);
    }
    if let Some(w) = app.get_webview_window(MAIN_WINDOW) {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
    let _ = app.emit_to(MAIN_WINDOW, ACTIVATE_PENDING_EVENT, ());
}

/// 取走激活链接留下的码：读一次即清空（页面重载 / 引擎重启不会重复预填）。`None` = 没有，或已取过。
#[tauri::command]
fn take_pending_activate(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
) -> Result<Option<String>, String> {
    only_main_window(&window)?;
    let state = app.state::<AppState>();
    let taken = state.pending_activate.lock().unwrap().take();
    Ok(taken)
}

/// 本次会话里引擎是否已意外退出（回读，防事件早于前端监听）。重启成功后复位。
#[tauri::command]
fn current_engine_exit(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
) -> Result<Option<&'static str>, String> {
    only_main_window(&window)?;
    let state = app.state::<AppState>();
    let kind = *state.engine_exit.lock().unwrap();
    Ok(kind.map(exit_marker::EngineExit::as_str))
}

/// 主窗口此刻是否全屏（回读，防事件早于前端监听）。只有 macOS 有意义——别处恒 `false`，
/// 因为只有 macOS 的红绿灯会随全屏收起、页面才需要知道。
#[tauri::command]
fn current_fullscreen(window: tauri::WebviewWindow) -> Result<bool, String> {
    only_main_window(&window)?;
    // 回读的是去重底账（按阶段算：观察者在位时 did-enter 才置 true），**不是** `is_fullscreen()`——
    // 后者在进入动画期间就已是切换目标 true，那时红绿灯还在屏上，收回占位会压上去。底账与事件
    // 同一出处，页面拿到的初值与之后的事件也就不会对不上（否则第一次退出的 false 会被当「没变」吞掉）。
    Ok(cfg!(target_os = "macos")
        && window
            .app_handle()
            .try_state::<AppState>()
            .is_some_and(|state| state.fullscreen.get()))
}

/// 主窗口所在屏幕的物理 ppi（回读，防事件早于前端监听）。`None` = 读不到，页面按缩放倍数取整。
/// 只读缓存：真正去读屏幕的是主线程上的 [`announce_screen_ppi`]。
#[tauri::command]
fn screen_ppi(window: tauri::WebviewWindow) -> Result<Option<f64>, String> {
    only_main_window(&window)?;
    Ok(window
        .app_handle()
        .try_state::<AppState>()
        .and_then(|state| state.screen_ppi.get()))
}

/// 界面大小：主窗口整页缩放到 `percent`（闭集见 [`ui_scale::UI_SCALES`]）。倍率跨导航保留，
/// 不落盘——偏好归页面，页面每次开机来要一次。
#[tauri::command]
fn set_ui_scale(window: tauri::WebviewWindow, percent: u32) -> Result<(), String> {
    only_main_window(&window)?;
    let factor = ui_scale::factor(percent).ok_or_else(|| "不支持的界面大小".to_string())?;
    window.set_zoom(factor).map_err(|e| e.to_string())
}

/// 重读主窗口所在屏幕的 ppi；真变了（含第一次）才发 `tavotto:screen-ppi`。只在主线程调
/// （窗口建好时、`Moved` / `ScaleFactorChanged`）。
fn announce_screen_ppi(window: &tauri::Window) {
    if window.label() != MAIN_WINDOW {
        return;
    }
    let Some(state) = window.app_handle().try_state::<AppState>() else {
        return;
    };
    let now = screen_ppi::read(window);
    if state.screen_ppi.update(now) {
        let _ = window.app_handle().emit_to(
            MAIN_WINDOW,
            screen_ppi::SCREEN_PPI_EVENT,
            serde_json::json!({ "ppi": now }),
        );
    }
}

/// 告诉主窗口的页面全屏状态；`FullscreenTracker` 去重，真变了才发 `tavotto:fullscreen`。
#[cfg(target_os = "macos")]
fn announce_fullscreen(app: &tauri::AppHandle, now: bool) {
    let Some(state) = app.try_state::<AppState>() else {
        return;
    };
    if state.fullscreen.update(now) {
        let _ = app.emit_to(
            MAIN_WINDOW,
            window_chrome::FULLSCREEN_EVENT,
            serde_json::json!({ "fullscreen": now }),
        );
    }
}

/// 原生全屏通知（`fullscreen_observer`）到了：按 `phase_verdict` 该发就发。
#[cfg(target_os = "macos")]
pub(crate) fn on_fullscreen_phase(app: &tauri::AppHandle, phase: window_chrome::FullscreenPhase) {
    if let Some(now) = window_chrome::phase_verdict(phase) {
        announce_fullscreen(app, now);
    }
}

/// `Resized` 兜底：与 `is_fullscreen()` 对账（观察者在位时只许报 false，见 `resize_may_report`）。
#[cfg(target_os = "macos")]
fn reconcile_fullscreen(window: &tauri::Window) {
    let now = window.is_fullscreen().unwrap_or(false);
    if window_chrome::resize_may_report(fullscreen_observer::installed(), now) {
        announce_fullscreen(window.app_handle(), now);
    }
}

/// 重新启动本机引擎：关旧句柄 → 重新 `Sidecar::start`（端口记忆）→ 新 nonce → 导航。
/// 只在引擎确已意外退出时才动手；重复点击 / 正在重启时直接返回 `false`（幂等）。
#[tauri::command]
async fn restart_engine(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
) -> Result<bool, String> {
    only_main_window(&window)?;
    let state = app.state::<AppState>();
    if state.engine_exit.lock().unwrap().is_none() {
        return Ok(false);
    }
    if state.restarting.swap(true, Ordering::SeqCst) {
        return Ok(false);
    }
    let worker = app.clone();
    let joined = tauri::async_runtime::spawn_blocking(move || {
        let ok = restart_engine_blocking(&worker);
        worker
            .state::<AppState>()
            .restarting
            .store(false, Ordering::SeqCst);
        ok
    })
    .await;
    joined.map_err(|e| e.to_string())
}

fn restart_engine_blocking(app: &tauri::AppHandle) -> bool {
    let state = app.state::<AppState>();
    // 先让旧监视线程失效，再取走旧句柄（取走之后监视线程看到 None 也会退出）
    state.engine_gen.fetch_add(1, Ordering::SeqCst);
    let old = state.sidecar.lock().unwrap().take();
    if let Some(sc) = old {
        sc.shutdown();
    }
    // 按代次清持久化的 engine_exit（ADR 0129）：重启开始只**记下**当前代次、不清——重启期间用户正常退出，旧崩溃仍会被提示；
    // 成功后只清「这一代」，成功分支跑完前新一代若又崩了（代次已变）就保留它。
    // 内存里的 previous_exit 不动——它正是「先重启再发」的那张卡，由新页面取走
    let generation = state.marker.get().map(|m| m.engine_exit_generation());
    // 内存里的退出状态属于刚收掉的旧引擎：在新引擎（与它的监视线程）起来**之前**清。成功后再清会把
    // boot_engine 返回前新引擎就报上来的退出一并抹掉，新页面读 current_engine_exit 拿到 None、没有修复卡
    let previous = state.engine_exit.lock().unwrap().take();
    let ok = boot_engine(app, None);
    if !ok {
        // 重启失败：旧页面还在、修复卡要能再点（restart_engine 以 engine_exit 非空为前提）——写回旧状态；
        // 这期间新引擎若已报了自己的退出，以新的为准
        let mut cur = state.engine_exit.lock().unwrap();
        if cur.is_none() {
            *cur = previous;
        }
    }
    if ok {
        if let (Some(m), Some(g)) = (state.marker.get(), generation) {
            m.clear_engine_exit_if(g);
        }
    }
    ok
}

/// 所有应用内更新的 `UpdaterBuilder` 都从这里拿。Windows 上插件装包前会 `std::process::exit(0)`，
/// 不走 `RunEvent::Exit`——`on_before_exit` 是它留的唯一钩子，在这里写 `clean`（ADR 0129）。
fn updater_builder(app: &tauri::AppHandle) -> tauri_plugin_updater::UpdaterBuilder {
    use tauri_plugin_updater::UpdaterExt;
    let builder = app.updater_builder();
    match app.state::<AppState>().marker.get().cloned() {
        Some(marker) => builder.on_before_exit(move || marker.mark_clean()),
        None => builder,
    }
}

/// 绕过 `RunEvent::Exit` 的退出之前必须先写 `clean`；这一句就是那个「先」。
fn mark_clean_exit(app: &tauri::AppHandle) {
    if let Some(m) = app.state::<AppState>().marker.get() {
        m.mark_clean();
    }
}

/// e2e 更新口的失败退出（`std::process::exit` 不走 `RunEvent::Exit`）：先写 `clean` 再退。
fn e2e_exit(app: &tauri::AppHandle, code: i32) -> ! {
    mark_clean_exit(app);
    std::process::exit(code)
}

fn js_string(s: &str) -> String {
    serde_json::to_string(s).unwrap_or_else(|_| "''".into())
}

/// 启动失败页。**语言由壳带过去**：这张页面在 `tauri://` 源下，读不到
/// sidecar 那个源的 localStorage，也没有 i18next——不带 lang 的话，选了英文
/// 的用户在最需要看懂的时候看到的是中文。
fn show_error(
    win: &tauri::WebviewWindow,
    info: rescue::FailureInfo,
    msg: &str,
    log_path: &str,
    locale: i18n::Locale,
) {
    // 结构化事实（阶段 / 稳定码 / 退出码）存进壳的状态，shell 最小报告只读这里——不读下面的 query 原文
    win.app_handle()
        .state::<rescue::RescueState>()
        .set_failure(info);
    // 从这里起是救援页的事，页面失败的状态机不再管这个窗口
    win.app_handle().state::<page_failure::PageState>().idle();
    let q = format!(
        "error.html?msg={}&log={}&lang={}",
        utf8_percent_encode(msg, NON_ALPHANUMERIC),
        utf8_percent_encode(log_path, NON_ALPHANUMERIC),
        locale.tag()
    );
    let _ = win.eval(format!("window.location.replace({})", js_string(&q)));
}

/// 仅测试用的 headless 更新触发口：`TAVOTTO_E2E_RUN_UPDATE=1`（只认字面
/// `"1"`，生产路径不认其它取值）时启动即执行一次 check → download →
/// install——CI 在 Windows runner 上装好 N-1 官方安装包后用它驱动**真实的**
/// 应用内更新（release.yml 的 `n1_update_windows`），不必去自动化 WebView2
/// 里的更新按钮。与 `--insecure-no-auth` 同一套纪律：默认关死、触发时打
/// 警告、有专门用例看护。
///
/// **endpoint / 公钥 / 插件一个字节不改，来源编排也是同一份代码**：走的就是用户按按钮那条链路
/// （`app_update::check` / `install`，ADR 0121），所以它验的是真链路，不是一条为测试另开的旁门。
/// `TAVOTTO_E2E_UPDATE_SOURCE=mirror|github` 把来源**钉死成单个**（不回退——否则坏掉的镜像
/// 会被 GitHub 悄悄兜住、CI 假绿），让 CI 能分别验两条来源；不设 / 其它值 = 与用户同样的自动顺序。
/// Windows 上 NSIS passive 装完由插件重启应用，
/// 旧进程 `std::process::exit(0)` 不走 `RunEvent::Exit`（sidecar 靠
/// stdin EOF 自杀链收摊）——验收方要等**新进程出现**，别等旧进程优雅退出。
///
/// 退出码（CI 按它分诊）：40 = updater 不可用；41 = check 失败；
/// 42 = 下载/安装失败。「已是最新」不退出——更新装完重启回来的那个新进程
/// 会再走一次这里，查到没有更新、照常跑下去，正是期望的收敛态。
fn spawn_e2e_update_if_requested(handle: tauri::AppHandle) {
    if std::env::var("TAVOTTO_E2E_RUN_UPDATE").as_deref() != Ok("1") {
        return;
    }
    eprintln!(
        "[e2e-update] ⚠ TAVOTTO_E2E_RUN_UPDATE=1：启动即执行应用内更新（仅测试用，勿在生产设置）"
    );
    tauri::async_runtime::spawn(async move {
        let endpoints = match app_update::endpoints(&handle) {
            Ok(e) => e,
            Err(e) => {
                eprintln!("[e2e-update] updater 不可用: {}", e.code);
                e2e_exit(&handle, 40);
            }
        };
        let allowed = app_update::update_order(None);
        let order = match std::env::var("TAVOTTO_E2E_UPDATE_SOURCE")
            .ok()
            .and_then(|v| app_update::Source::parse(&v))
            // 测试版没有镜像来源：钉一个本应用不许问的来源不生效
            .filter(|s| allowed.contains(s))
        {
            Some(only) => {
                eprintln!("[e2e-update] 来源钉死为 {only:?}（不回退）");
                vec![only]
            }
            None => allowed,
        };
        let limits = app_update::Limits::default();
        let make = || updater_builder(&handle);
        let state = app_update::UpdateState::default();
        match app_update::run_check(&make, &endpoints, &state, &order, &limits).await {
            Ok(Some(found)) => {
                eprintln!(
                    "[e2e-update] 发现新版本 {}（来源 {:?}），开始下载安装",
                    found.version, found.source
                );
                match app_update::run_install(&make, &endpoints, &state, &limits, &|_| {}).await {
                    Ok(used) => {
                        // Windows 上装到这里进程通常已被插件替换/退出；
                        // 其余平台显式重启到新版本。
                        eprintln!("[e2e-update] 安装完成（来源 {used:?}），重启到新版本");
                        mark_clean_exit(&handle);
                        handle.restart();
                    }
                    Err(e) => {
                        eprintln!("[e2e-update] 下载/安装失败: {} {:?}", e.code, e.attempts);
                        e2e_exit(&handle, 42);
                    }
                }
            }
            Ok(None) => {
                eprintln!("[e2e-update] 已是最新版本，照常启动");
            }
            Err(e) => {
                eprintln!("[e2e-update] 检查更新失败: {} {:?}", e.code, e.attempts);
                e2e_exit(&handle, 41);
            }
        }
    });
}

/// 应用内更新·查的实现（`desktop_update_check` 与救援页的 `rescue_update_check` 共用：同一个 `UpdateState`，
/// 同一把 `try_lock`，同一个候选句柄）。
async fn update_check(
    app: &tauri::AppHandle,
    state: &app_update::UpdateState,
    ui_lang: Option<&str>,
) -> Result<Option<app_update::CheckedUpdate>, app_update::Failure> {
    let endpoints = app_update::endpoints(app)?;
    let order = app_update::update_order(ui_lang);
    app_update::run_check(
        &|| updater_builder(app),
        &endpoints,
        state,
        &order,
        &app_update::Limits::default(),
    )
    .await
}

/// 应用内更新·装的实现（同上，两个入口共用）。`expect` 非空时核对候选身份（`candidate_changed`）。
async fn update_install(
    app: &tauri::AppHandle,
    state: &app_update::UpdateState,
    expect: Option<&str>,
    emit: app_update::Emit<'_>,
) -> Result<app_update::Source, app_update::Failure> {
    let endpoints = app_update::endpoints(app)?;
    app_update::run_install_expecting(
        &|| updater_builder(app),
        &endpoints,
        state,
        &app_update::Limits::default(),
        expect,
        emit,
    )
    .await
}

/// 应用内更新·后台下载的实现：只下载 + 验签，放进 `UpdateState::ready`，不安装。
async fn update_download(
    app: &tauri::AppHandle,
    state: &app_update::UpdateState,
    emit: app_update::Emit<'_>,
) -> Result<app_update::Downloaded, app_update::Failure> {
    let endpoints = app_update::endpoints(app)?;
    // 大陆环境后台先 GitHub / 改镜像的跨重启记忆，放 app_config_dir（读写失败静默）
    state.memory.bind(
        app.path()
            .app_config_dir()
            .ok()
            .map(|d| update_source_memory::path(&d)),
    );
    if update_delta::ENABLED {
        if let Some(mut place) = update_delta::Place::of_this_app(app.path().app_cache_dir().ok()) {
            place.tried = app
                .path()
                .app_config_dir()
                .ok()
                .map(|d| update_swap::tried_file(&d));
            let _ = state.delta.set(place);
        }
    }
    app_update::run_download(
        &|| updater_builder(app),
        &endpoints,
        state,
        &app_update::Limits::default(),
        emit,
    )
    .await
}

/// 救援页「重新安装」的实现：查 + 装一气呵成，允许同版本（`app_update::run_reinstall`）。
/// 只有 `rescue::rescue_reinstall` 调它（先过 `gate_reinstall`）。
async fn update_reinstall(
    app: &tauri::AppHandle,
    state: &app_update::UpdateState,
    ui_lang: Option<&str>,
) -> Result<app_update::Source, app_update::Failure> {
    let endpoints = app_update::endpoints(app)?;
    let order = app_update::update_order(ui_lang);
    app_update::run_reinstall(
        &|| updater_builder(app),
        &endpoints,
        state,
        &order,
        &app_update::Limits::default(),
        &|_| {},
    )
    .await
}

/// 应用内更新·查（前端 `checkDesktopUpdate` 的唯一入口，ADR 0121）。来源顺序由本机时区 / 系统语言 /
/// 界面语言决定（`app_update::source_order`）；第一个答上来的来源说了算。绝不静默下载。
/// 只许主窗口调（远程实例窗口的 capability 里本来就没有它，这里再查一道）。
#[tauri::command]
async fn desktop_update_check(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    state: tauri::State<'_, app_update::UpdateState>,
    ui_lang: Option<String>,
) -> Result<Option<app_update::CheckedUpdate>, app_update::Failure> {
    only_main_window(&window).map_err(|_| app_update::Failure::code("main_window_only"))?;
    update_check(&app, &state, ui_lang.as_deref()).await
}

/// 应用内更新·下载并安装上一次查到的那一版（用户按下按钮的结果）。当前来源下载失败就换另一个
/// 来源重新查 + 下，回退来源必须报同一个版本；验签始终用内置公钥。返回实际用的来源。
#[tauri::command]
async fn desktop_update_install(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    state: tauri::State<'_, app_update::UpdateState>,
    on_event: tauri::ipc::Channel<app_update::DownloadEvent>,
) -> Result<app_update::Source, app_update::Failure> {
    only_main_window(&window).map_err(|_| app_update::Failure::code("main_window_only"))?;
    update_install(&app, &state, None, &|ev| {
        let _ = on_event.send(ev);
    })
    .await
}

/// 应用内更新·后台下载上一次查到的那一版（「后台自动下载」开着时，前端在启动查到新版后调）。
/// 只下载 + 用内置公钥验签，包放进内存里的 `ready` 槽，**不安装**——装上去只发生在
/// `desktop_update_install`（用户点「现在重启」，用槽里的包，不再下载）或退出应用时（`RunEvent::Exit`）。
/// 与 check / install 同一把锁：下载期间它们回 `busy`。只许主窗口调。
#[tauri::command]
async fn desktop_update_download(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    state: tauri::State<'_, app_update::UpdateState>,
    on_event: tauri::ipc::Channel<app_update::DownloadEvent>,
) -> Result<app_update::Downloaded, app_update::Failure> {
    only_main_window(&window).map_err(|_| app_update::Failure::code("main_window_only"))?;
    update_download(&app, &state, &|ev| {
        let _ = on_event.send(ev);
    })
    .await
}

/// 应用内更新·取结构化更新日志（ADR 0232 §四）：本机版本（不含）到 `target`（含）之间各版的 notes.json，
/// 新的在前、最多 5 版。只是显示用的文字，与安装、验签无关；来源顺序与检查更新相同。失败回稳定 code，
/// 前端静默退回显示 latest.json 的双语摘要。只许主窗口调。
#[tauri::command]
async fn desktop_update_notes(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    ui_lang: Option<String>,
    target: String,
) -> Result<update_notes::NotesBundle, app_update::Failure> {
    only_main_window(&window).map_err(|_| app_update::Failure::code("main_window_only"))?;
    let endpoints = app_update::endpoints(&app)?;
    let order = app_update::update_order(ui_lang.as_deref());
    // 当前版本取壳自己的（与 updater 比版本用的是同一个），不信前端传的
    let current = app.package_info().version.to_string();
    update_notes::fetch(&endpoints, &order, &current, &target).await
}

fn main() {
    // 最先：越早装，启动早期的崩溃越有转储可收（仅 Windows 生效，见 crash_dump.rs）
    crash_dump::install();
    // 带 MSIX 包身份（从 Codex 桌面版等拉起）就脱离包重新拉起自己后退出——在建任何窗口 / 写任何配置之前（#1574）
    msix_breakaway::relaunch_outside_package_if_needed();
    // 提权复制助手（ADR 0173）：命令行是 `--elevated-copy <源> <目标>` 就只做这一次复制并退出——
    // 不进 Builder、不开窗口、不起 sidecar、不读写任何配置
    elevated_copy::run_if_requested();
    // 上次差异更新换到一半（断电、进程被结束）：接着装，装完由安装程序把应用拉起来（ADR 0258）
    update_swap::resume_if_interrupted();
    let state = AppState {
        sidecar: Mutex::new(None),
        port: Arc::new(Mutex::new(None)),
        nonce: Mutex::new(String::new()),
        marker: OnceLock::new(),
        previous_exit: Mutex::new(None),
        engine_exit: Mutex::new(None),
        engine_gen: AtomicU64::new(0),
        restarting: AtomicBool::new(false),
        fullscreen: window_chrome::FullscreenTracker::default(),
        screen_ppi: screen_ppi::PpiCache::default(),
        open: parse_open_args(&std::env::args().skip(1).collect::<Vec<_>>()),
        // 冷启动：Windows 把链接作为 argv 交给进程（macOS 走 `RunEvent::Opened`，见 `app.run`）
        pending_activate: Mutex::new(activate_link::code_from_args(
            &std::env::args().skip(1).collect::<Vec<_>>(),
        )),
        // 真正的初值在 build_menu 里按配置目录读；这里先摆默认档，
        // 免得 set_menu_locale 把「和现在一样」误判成需要重建。
        menu_locale: Mutex::new(i18n::DEFAULT_LOCALE),
        // 默认**不拦**：前端注册好监听器后自己来 arm（那时才为那个窗口建闸）。
        close_gates: Mutex::new(HashMap::new()),
        quit_gate: Mutex::new(QuitGate::default()),
        remote: Arc::new(Mutex::new(remote::RemoteSlot::default())),
    };

    let builder = tauri::Builder::default();
    // WebKit 的内容进程没了。这个回调是整个应用一份，装上就顶掉 Tauri 默认的「自动重新加载」：
    // 只有主窗口的应用页交给失败页，其余（远程实例窗口、壳自带页面）照旧重新加载。
    #[cfg(target_os = "macos")]
    let builder = builder.on_web_content_process_terminate(|webview| {
        let handled = webview.label() == MAIN_WINDOW
            && page_failure::on_process_gone(
                webview.app_handle(),
                "web_content_process_terminated",
            );
        if !handled {
            let _ = webview.reload();
        }
    });
    let app = builder
        // 单实例必须最先注册：第二次启动只聚焦已有窗口，绝不再起一套后端。
        // 「已经开着 Tavotto 再交接一张图」走的正是这条——argv 转发过来，
        // 前端换项目 / 定位面板，后端一套进程不动。
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.show();
                let _ = w.set_focus();
            }
            if let Some(req) = parse_open_args(argv.get(1..).unwrap_or(&[])) {
                let _ = app.emit_to("main", "tavotto:open", req);
            }
            // 已经开着时点了激活链接：单实例转发的 argv 里带着它（ADR 0242）
            if let Some(code) = activate_link::code_from_args(argv.get(1..).unwrap_or(&[])) {
                stash_activate_code(app, code);
            }
        }))
        // 记住窗口位置 / 大小 / 最大化，状态位见 `window_state_flags`（不管窗框与可见性）。
        // 主窗口跳过插件在建窗钩子里的那次恢复（`skip_initial_state`）：上次以最大化关闭时，那次恢复会在
        // `.build()` 返回之前就把 HWND 显示出来，藏菜单 / 换底色赶不上第一帧，启动闪烁照旧。改由壳在藏好
        // 菜单栏、铺好底色之后自己 `restore_state`（同一组状态位），再 `show()`。退出时的保存照常；远程实例窗口不受影响。
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(window_state_flags())
                .skip_initial_state(MAIN_WINDOW)
                .build(),
        )
        .plugin(tauri_plugin_dialog::init())
        // opener 插件：**必须**关掉 `open_js_links_on_click`。开着时插件往每个页面注入一个
        // window 级 click 监听，对 `<a target="_blank">` 先 `preventDefault` 再走 IPC
        // `plugin:opener|open_url`——而 capability 不开放任意 opener（见 `capabilities/main.json`），
        // IPC 被 ACL 静默拒绝，链接于是「点了没反应」，WebKit 的导航策略 / 新窗口请求也永远等不到
        // （`on_navigation` / `on_new_window` 全被抢先吞了）。关掉之后 `<a target=_blank>` 回到
        // 原生路径（`navigation_allowed` → `OpenExternal`），`window.open` 走 `on_new_window`，
        // 两条都由壳在 Rust 侧调 `open_external`，不需要给页面任何 opener 权限。
        .plugin(opener_plugin())
        // 应用内更新：前端经自有命令 desktop_update_check / desktop_update_install（来源编排见
        // app_update.rs，ADR 0121）检查/下载/安装，装完用 process 的 restart 重启。升级永不静默
        // 进行——什么时候换版本是用户按下按钮的结果（与 Python updater 同一条纪律）。
        // 插件本身只提供 UpdaterBuilder / 验签；前端不再直接调它（capabilities 里没有 updater:*）。
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .manage(state)
        .manage(app_update::UpdateState::default())
        .manage(rescue::RescueState::default())
        .manage(page_failure::PageState::default())
        .invoke_handler(tauri::generate_handler![
            reveal_export,
            reveal_project_dir,
            set_menu_locale,
            codex_integration,
            host_integration,
            arm_close_guard,
            resolve_close_request,
            arm_quit_guard,
            resolve_quit_request,
            native_file_drop,
            connect_remote,
            desktop_update_check,
            desktop_update_install,
            desktop_update_download,
            desktop_update_notes,
            show_app_menu,
            take_previous_exit,
            take_pending_activate,
            current_engine_exit,
            current_fullscreen,
            screen_ppi,
            set_ui_scale,
            restart_engine,
            rescue::rescue_status,
            rescue::rescue_retry,
            rescue::rescue_update_check,
            rescue::rescue_update_install,
            rescue::rescue_reinstall,
            rescue::rescue_diag_preview,
            rescue::rescue_diag_send,
            rescue::rescue_diag_save,
            page_failure::page_failed_reload,
            page_failure::page_failed_restart
        ])
        .on_window_event(|window, event| {
            // 主窗口换屏 / 换缩放：重读屏幕 ppi（点阵进度条按它选点径，ADR 0168）
            if matches!(
                event,
                tauri::WindowEvent::Moved(_) | tauri::WindowEvent::ScaleFactorChanged { .. }
            ) {
                announce_screen_ppi(window);
            }
            // macOS 全屏：主信号是原生的 will / did 通知（`fullscreen_observer`），这里只做对账兜底；
            // 主窗口没了就摘掉观察者。
            #[cfg(target_os = "macos")]
            if window.label() == MAIN_WINDOW {
                match event {
                    tauri::WindowEvent::Resized(_) => reconcile_fullscreen(window),
                    tauri::WindowEvent::Destroyed => fullscreen_observer::remove(),
                    _ => {}
                }
            }
            // 事件回调是全局的：只看有关窗询问闸的那两个窗口。
            if !guarded_window(window.label()) {
                return;
            }
            // 窗口没了：退出冲刷闸不再等它（正在等的话当它冲完了）。锁在这条语句结束就还回去。
            if matches!(event, tauri::WindowEvent::Destroyed) {
                let app = window.app_handle();
                let code = app
                    .try_state::<AppState>()
                    .and_then(|s| s.quit_gate.lock().unwrap().window_gone(window.label()));
                if let Some(code) = code {
                    request_app_exit(app, code);
                }
            }
            match event {
                #[cfg(windows)]
                tauri::WindowEvent::Resized(_) if window.label() == MAIN_WINDOW => {
                    window_fit::enforce_minimum(window, MAIN_MIN_SIZE);
                }
                tauri::WindowEvent::CloseRequested { api, .. } => on_close_requested(window, api),
                // 远程实例窗口没了：它的闸与放行的端口一起收掉，下次再开是新的一代。
                // 闸**不删**只复位：代号接着往上数，上一代还在睡的看门狗醒来对不上号，
                // 不会把同名的新窗口关掉。
                tauri::WindowEvent::Destroyed if window.label() == REMOTE_WINDOW => {
                    if let Some(state) = window.app_handle().try_state::<AppState>() {
                        if let Some(gate) = state.close_gates.lock().unwrap().get_mut(REMOTE_WINDOW)
                        {
                            gate.window_gone();
                        }
                        state.remote.lock().unwrap().window_gone();
                    }
                }
                _ => {}
            }
        })
        .menu(build_menu)
        .on_menu_event(|app, event| on_menu_event(app, event.id().as_ref()))
        .setup(|app| {
            let handle = app.handle().clone();
            let port_cell = app.state::<AppState>().port.clone();
            let nav_handle = handle.clone();
            let new_window_handle = handle.clone();
            // 上次记下的语言。菜单与启动画面都用它——「装完第一次打开」之外
            // 每一次启动，用户看到的第一屏就已经是他选的语言。
            // 这里才是第一个能安全用 `handle.path()` 的地方（见 build_menu）
            let boot_locale =
                i18n::read_locale(i18n::locale_file(handle.path().app_config_dir().ok()));
            *app.state::<AppState>().menu_locale.lock().unwrap() = boot_locale;
            if boot_locale != i18n::DEFAULT_LOCALE {
                // `.menu()` 那次只能建默认档，这里补上真正的语言。
                // 失败不拦启动：菜单文案不对总好过应用起不来。
                match build_menu_in(&handle, boot_locale) {
                    Ok(menu) => {
                        let _ = app.set_menu(menu);
                    }
                    Err(e) => eprintln!("rebuild menu for {}: {e}", boot_locale.tag()),
                }
            }
            // 退出标记（ADR 0129）：先读上次的结局存进内存，再立刻写本次的 running。
            // 单实例插件在更早注册——第二个实例到不了这里，不会冲掉第一个实例的标记。
            {
                let state = app.state::<AppState>();
                let marker = exit_marker::Marker::new(
                    handle.path().app_config_dir().ok().as_deref(),
                    &app.package_info().version.to_string(),
                );
                *state.previous_exit.lock().unwrap() = marker.read_previous();
                marker.mark_running();
                let _ = state.marker.set(marker);
            }
            // 用不着的差异更新暂存清掉。排在单实例之后：第二个实例不许动第一个正在用的
            if let Some(place) =
                update_delta::Place::of_this_app(handle.path().app_cache_dir().ok())
            {
                update_swap::tidy(place.work);
            }
            // 单实例、语言和退出标记已经就绪。先启动引擎，建窗完成之后才交出导航权。
            let window_ready = spawn_sidecar_and_navigate(handle.clone());
            // 小屏 / 高缩放下窗口不得大于工作区（window_fit.rs）
            let (main_size, main_min) =
                window_fit::fit_to_primary(&handle, (1280.0, 860.0), MAIN_MIN_SIZE);
            let win = tauri::WebviewWindowBuilder::new(
                app,
                MAIN_WINDOW,
                // 启动画面同样带上语言：它比前端先出现，读不到 i18next
                tauri::WebviewUrl::App(format!("splash.html?lang={}", boot_locale.tag()).into()),
            )
            .title(env!("TAVOTTO_DISPLAY_NAME"))
            .inner_size(main_size.0, main_size.1)
            // 三栏工作台的断点下限：再窄左右栏会互相挤压（见 CLAUDE.md 视觉纪律）；
            // 屏幕装不下时由 window_fit 收到工作区以内
            .min_inner_size(main_min.0, main_min.1)
            // 窗框与页面顶栏融成一片（window_chrome.rs）：macOS 标题栏叠在页面上、红绿灯进顶栏，
            // Windows 去掉系统窗框、窗口按钮由页面画；并注入窗框标记，页面据它让出红绿灯 /
            // 摆出「菜单」与窗口按钮
            .main_window_chrome()
            // Tauri 默认接管窗口的拖放事件（tauri://drag-drop），代价是 webview 里
            // 的 HTML5 drag&drop 整个失效——「素材拖入画布」在桌面壳里就是这么坏的。
            // 关掉它把 DnD 还给页面。主页要的 OS 文件路径不靠它：macOS 上由 native_drop
            // 只旁听 performDragOperation 拿（ADR 0092），页面的 HTML5 拖放一个字节不变。
            .disable_drag_drop_handler()
            .on_navigation(
                move |url| match navigation_allowed(url, *port_cell.lock().unwrap()) {
                    NavDecision::Allow => true,
                    NavDecision::Deny => false,
                    NavDecision::OpenExternal => {
                        open_external(&nav_handle, url);
                        false
                    }
                },
            )
            // target=_blank / window.open 不经 on_navigation（见 new_window_decision）
            .on_new_window(move |url, _features| handle_new_window(&new_window_handle, &url))
            .build()?;
            hide_main_menu_bar(&handle);
            // 非 macOS 的主窗口建时不显示（window_chrome.rs）：菜单栏藏好、底色换好、位置 / 大小 / 最大化
            // 恢复好才亮出来。恢复失败不阻止显示。
            #[cfg(not(target_os = "macos"))]
            window_chrome::reveal_main_window(&win, || restore_main_window_state(&win));
            // macOS 主窗口本来就是显示的，但插件已跳过建窗时的恢复：这里补上，否则记不住位置与大小
            #[cfg(target_os = "macos")]
            restore_main_window_state(&win);
            // 屏幕 ppi 的初值（之后由 Moved / ScaleFactorChanged 更新）
            announce_screen_ppi(&win.as_ref().window());
            // 主页拖放拿真实路径（Windows）：页面在 drop 里把 File 经 postMessageWithAdditionalObjects
            // 交过来，这里读 ICoreWebView2File 的路径。同样不装 Tauri 的拖放处理器。见 native_drop_win.rs。
            #[cfg(windows)]
            {
                let drop_handle = handle.clone();
                let page_handle = handle.clone();
                let _ = win.with_webview(move |pw| {
                    native_drop_win::install(pw.controller(), drop_handle);
                    page_failure_win::install(pw.controller(), page_handle);
                });
            }
            // 主页拖放拿真实路径：只旁听 performDragOperation，不装 Tauri 的拖放处理器
            // （上面那条注释说的 HTML5 拖放照旧归页面）。见 native_drop.rs 与 ADR 0092。
            #[cfg(target_os = "macos")]
            {
                let drop_handle = handle.clone();
                let _ = win.with_webview(move |pw| native_drop::install(pw.inner(), drop_handle));
                // 全屏的原生信号（红绿灯回来之前就要恢复占位）；装不上则 Resized 兜底全权负责
                if let Ok(ns_window) = win.ns_window() {
                    fullscreen_observer::install(ns_window, handle.clone());
                }
                // 观察者没装上时，底账由 `Resized` 兜底维护：按此刻的真实状态起步（窗口状态插件可能已把它
                // 恢复成全屏）。观察者在位时**不**按 `is_fullscreen()` 起步——那可能是进入动画中的切换目标，
                // 红绿灯还在；宁可等 did-enter（最坏是全屏里多留 88px 空位，不会压住红绿灯）。
                if !fullscreen_observer::installed() {
                    if let Some(state) = handle.try_state::<AppState>() {
                        state
                            .fullscreen
                            .update(win.is_fullscreen().unwrap_or(false));
                    }
                }
            }
            let _ = win.set_focus();
            spawn_e2e_update_if_requested(handle.clone());
            let _ = window_ready.send(());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Tavotto 桌面壳初始化失败");

    app.run(|app_handle, event| {
        // macOS：系统把 `tavotto://` 链接交给应用（冷启动与已运行都走这里，ADR 0242）
        #[cfg(target_os = "macos")]
        {
            if let tauri::RunEvent::Opened { urls } = &event {
                if let Some(code) = urls
                    .iter()
                    .find_map(|u| activate_link::parse_activate_url(u.as_str()))
                {
                    stash_activate_code(app_handle, code);
                }
            }
        }
        // 应用级退出（⌘Q / 「退出」菜单 / app.exit）：先让前端冲刷防抖窗口里的编辑，两条看门狗兜底
        if let tauri::RunEvent::ExitRequested { code, api, .. } = &event {
            on_exit_requested(app_handle, *code, api);
        }
        if let tauri::RunEvent::Exit = event {
            // 无论怎么退出（关窗、⌘Q、系统注销）都同步收掉 sidecar 与其子进程
            if let Some(state) = app_handle.try_state::<AppState>() {
                state.shutdown_sidecar();
                // sidecar 收掉之后才写 clean：中途被杀就该下次提示
                if let Some(m) = state.marker.get() {
                    m.mark_clean();
                }
            }
            // 最后：后台已下好的更新包在退出时装上（下次打开就是新版）。必须排在 sidecar 收掉与 clean 之后——
            // Windows 上插件 install 会起安装器并自行退出进程（`updater_builder` 的 on_before_exit 也会写 clean）
            if let Some(updates) = app_handle.try_state::<app_update::UpdateState>() {
                app_update::install_ready_on_exit(&updates);
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn install_progress_never_skips_window_setup() {
        let (sender, receiver) = mpsc::channel();
        let mut window = Some(receiver);
        assert!(!splash_ready(&mut window));
        sender.send(()).unwrap();
        assert!(splash_ready(&mut window));
        assert!(splash_ready(&mut window));
        assert_eq!(main_after_setup(window, || Some(1), None), Some(1));

        let (sender, receiver) = mpsc::channel();
        let mut window = Some(receiver);
        drop(sender);
        assert!(!splash_ready(&mut window));
        assert_eq!(
            main_after_setup::<usize>(window, || panic!("setup failed"), None),
            None
        );
    }

    #[test]
    fn first_boot_requires_setup_success_and_a_still_open_window() {
        let (ready, window) = mpsc::channel();
        drop(ready);
        assert_eq!(
            main_after_setup::<usize>(Some(window), || panic!("setup failed"), None),
            None
        );

        let (ready, window) = mpsc::channel();
        ready.send(()).unwrap();
        assert_eq!(main_after_setup::<usize>(Some(window), || None, None), None);

        let (ready, window) = mpsc::channel();
        ready.send(()).unwrap();
        assert_eq!(main_after_setup(Some(window), || Some(1), None), Some(1));
        assert_eq!(main_after_setup(None, || Some(2), None), Some(2));
    }

    /// 退出标记的看护（ADR 0129）：**绕过 `RunEvent::Exit` 的退出路径必须先写 `clean`**。
    /// 「全部生产模块里只有允许名单上的出口」由 `exit_guard_tests.rs` 用 AST 扫描钉住；
    /// 这里只钉 `main.rs` 里那几个出口函数**内部**的先后顺序。
    fn production_sources() -> Vec<(&'static str, String)> {
        let cut = |s: &'static str| {
            let end = s.find("#[cfg(test)]\nmod tests").unwrap_or(s.len());
            s[..end].to_string()
        };
        vec![
            ("main.rs", cut(include_str!("main.rs"))),
            ("app_update.rs", cut(include_str!("app_update.rs"))),
            ("remote.rs", cut(include_str!("remote.rs"))),
            ("rescue.rs", cut(include_str!("rescue.rs"))),
            ("page_failure.rs", cut(include_str!("page_failure.rs"))),
            ("shell_report.rs", cut(include_str!("shell_report.rs"))),
            ("sidecar.rs", cut(include_str!("sidecar.rs"))),
        ]
    }

    fn body_of<'a>(src: &'a str, signature: &str) -> &'a str {
        let at = src
            .find(signature)
            .unwrap_or_else(|| panic!("找不到 {signature}"));
        let rest = &src[at..];
        // 函数体到下一个顶格 `}` 为止
        &rest[..rest.find("\n}\n").expect("函数没有收尾")]
    }

    #[test]
    fn every_exit_that_skips_run_event_exit_writes_clean_first() {
        let main = &production_sources()[0].1;
        // 唯一的 process::exit 在 e2e_exit 里，且先写 clean
        let e2e = body_of(main, "fn e2e_exit(");
        assert!(e2e.find("mark_clean_exit(").unwrap() < e2e.find("process::exit(").unwrap());
        // 唯一的 updater_builder() 在助手里，并挂了 on_before_exit → mark_clean
        let helper = body_of(main, "fn updater_builder(");
        assert!(helper.contains(".updater_builder()"));
        assert!(helper.contains("on_before_exit(") && helper.contains("mark_clean()"));
        // 每个 handle.restart() 之前（同一函数里）都有 mark_clean_exit
        let restart_sites = main.matches("handle.restart()").count();
        assert_eq!(restart_sites, 1, "新增了 restart() 调用：先加看护再放行");
        let at = main.find("handle.restart()").unwrap();
        assert!(main[..at].rfind("mark_clean_exit(&handle)").unwrap() + 80 > at);
        // 允许名单里 rescue.rs 的那一处 restart（原生救援页「重新尝试」，ADR 0130）：同一函数里 mark_clean_exit 在 restart 之前
        let rescue = &production_sources()
            .into_iter()
            .find(|(n, _)| *n == "rescue.rs")
            .expect("rescue.rs")
            .1;
        let retry = body_of(rescue, "fn rescue_retry(");
        assert_eq!(retry.matches(".restart()").count(), 1);
        assert!(
            retry
                .find("crate::mark_clean_exit(")
                .expect("rescue_retry 要先写 clean")
                < retry.find(".restart()").unwrap()
        );
        // 所有 UpdaterBuilder 都经助手
        assert!(!main.contains("|| handle.updater_builder()"));
        assert!(!main.contains("|| app.updater_builder()"));
    }

    /// 救援能力的闸（rescue.rs）：主窗口被指向应用页**之前**必须先置位 `entered`——先导航后置位会留下
    /// 「页面已在加载、旗标还没立」的窗口；`window_init_failed` 与启动失败都经 `show_error` 登记结构化事实。
    #[test]
    fn boot_engine_marks_the_app_entered_before_navigating_to_it() {
        let main = &production_sources()[0].1;
        let body = body_of(main, "fn boot_engine(");
        let mark = body
            .find("mark_entered()")
            .expect("boot_engine 没有置位 entered");
        let nav = body.find("window.location.replace").expect("找不到导航");
        assert!(mark < nav, "必须先置位再导航");
        assert_eq!(body.matches("mark_entered()").count(), 1);
        // 只有 boot_engine 能置位，别处不许（置位后永不复位，随手加一处就关掉了救援）
        assert_eq!(main.matches("mark_entered()").count(), 1);
        // 每条失败路径都经 show_error，show_error 先登记结构化事实再导航
        let show = body_of(main, "fn show_error(");
        assert!(show.find("set_failure(").unwrap() < show.find("window.location.replace").unwrap());
        assert_eq!(
            body.matches("show_error(").count(),
            2,
            "两条失败路径都要登记"
        );
    }

    /// 旧的更新命令也只许主窗口调；救援命令与它们共用同一对实现函数（同一个协调器）。
    #[test]
    fn update_commands_share_one_implementation_and_only_the_main_window_may_call_them() {
        let main = &production_sources()[0].1;
        for cmd in [
            "async fn desktop_update_check(",
            "async fn desktop_update_install(",
            "async fn desktop_update_download(",
            "async fn desktop_update_notes(",
        ] {
            let body = body_of(main, cmd);
            assert!(body.contains("only_main_window(&window)"), "{cmd}");
        }
        assert!(body_of(main, "async fn desktop_update_check(").contains("update_check(&app"));
        assert!(body_of(main, "async fn desktop_update_install(").contains("update_install(&app"));
        assert!(body_of(main, "async fn desktop_update_download(").contains("update_download(&app"));
        let rescue = &production_sources()[3].1;
        assert_eq!(production_sources()[3].0, "rescue.rs");
        assert!(rescue.contains("crate::update_check(&app"));
        assert!(rescue.contains("crate::update_install(&app"));
        // 实现里只有一处 run_check / run_install_expecting：没有第二套协调
        assert_eq!(main.matches("app_update::run_check(").count(), 2); // 实现 + e2e 触发口
        assert_eq!(
            main.matches("app_update::run_install_expecting(").count(),
            1
        );
    }

    #[test]
    fn engine_restart_clears_the_persisted_kind_by_generation_only_after_success() {
        let main = &production_sources()[0].1;
        let body = body_of(main, "fn restart_engine_blocking(");
        let gen_at = body
            .find("engine_exit_generation()")
            .expect("重启开始要记代次");
        let boot = body.find("boot_engine(").expect("boot_engine");
        assert!(gen_at < boot, "代次在新 sidecar / 监视线程起来之前记下");
        let ok = body.find("if ok {").expect("成功分支");
        assert!(ok > boot, "清除只在成功分支");
        assert_eq!(
            body.matches("clear_engine_exit_if(").count(),
            1,
            "只允许成功分支里一处按代次清"
        );
        assert!(
            body[ok..].contains("clear_engine_exit_if("),
            "成功后按代次清"
        );
        // 内存里旧引擎的退出状态：恰好一处、在 boot_engine 之前清（成功后再清会抹掉新引擎的退出，#1070 r4280305203）
        let mem_take = "state.engine_exit.lock().unwrap().take()";
        assert_eq!(body.matches(mem_take).count(), 1, "内存退出状态只取走一处");
        assert!(
            body.find(mem_take).unwrap() < boot,
            "内存退出状态要在 boot_engine 之前取走"
        );
        assert!(
            !body.contains("engine_exit.lock().unwrap() = None"),
            "不许无条件清内存退出状态"
        );
        // 重启失败要写回（修复卡还得能再点，#1070 r4280349114），且不覆盖新引擎已报的退出
        let fail = body.find("if !ok {").expect("失败分支");
        assert!(fail > boot);
        let fail_body = &body[fail..fail + body[fail..].find("\n    }\n").expect("失败分支结尾")];
        assert!(
            fail_body.contains("cur.is_none()") && fail_body.contains("*cur = previous"),
            "失败分支写回旧退出状态"
        );
        for banned in [
            "take_engine_exit",
            "restore_engine_exit",
            "clear_engine_exit(",
        ] {
            assert!(!body.contains(banned), "{banned}：不能提前清或无条件清");
        }
    }

    #[test]
    fn run_event_exit_writes_clean_after_the_sidecar_is_gone() {
        let main = &production_sources()[0].1;
        let at = main
            .find("tauri::RunEvent::Exit = event")
            .expect("Exit 分支");
        let tail = &main[at..];
        let shutdown = tail.find("shutdown_sidecar()").expect("先收 sidecar");
        let clean = tail.find("mark_clean()").expect("再写 clean");
        assert!(shutdown < clean, "clean 必须在 sidecar 收掉之后写");
        // 退出时装后台下好的更新包：必须在 sidecar 收掉、clean 写过之后（Windows 的安装器会让进程自行退出）
        let install = tail
            .find("install_ready_on_exit(")
            .expect("退出时要装已下好的更新包");
        assert!(clean < install, "退出时装更新包必须排在 mark_clean 之后");
        assert_eq!(
            main.matches("install_ready_on_exit(").count(),
            1,
            "退出时装包只有 RunEvent::Exit 这一处"
        );
    }

    #[test]
    fn setup_reads_the_previous_marker_before_writing_running() {
        let main = &production_sources()[0].1;
        let read = main.find("marker.read_previous()").unwrap();
        let running = main.find("marker.mark_running()").unwrap();
        assert!(read < running, "先读旧的，再写 running");
        // 单实例插件先于 setup 注册（第二实例到不了标记）
        assert!(
            main.find("tauri_plugin_single_instance::init").unwrap()
                < main.find(".setup(|app|").unwrap()
        );
        // 更新器助手、e2e 触发口都在 setup 写完标记之后才可能被调用
        assert!(
            running
                < main
                    .find("spawn_e2e_update_if_requested(handle.clone());")
                    .unwrap()
        );
    }

    fn args(v: &[&str]) -> Vec<String> {
        v.iter().map(|s| s.to_string()).collect()
    }

    /// `.menu()` 的闭包里**绝不能碰 `handle.path()`**。
    ///
    /// 它跑在 Tauri manage `PathResolver` 之前，一碰就是
    /// `state() called before manage()` 的 panic。壳是 windows 子系统的
    /// 可执行文件，panic 写到无效的 stderr 句柄上——用户看到的只是「双击
    /// 图标什么都没发生」，退出码 101。这条在 2026-08-18 到 08-19 之间让
    /// Windows 桌面版每次启动都当场死掉，而唯一的线索是 nightly 里一句
    /// 「壳退了」。要读配置目录，去 `setup()` 里读。
    #[test]
    fn the_menu_builder_never_touches_the_path_resolver() {
        let src = include_str!("main.rs");
        let start = src
            .find("fn build_menu<R: tauri::Runtime>")
            .expect("build_menu 不见了");
        let body = &src[start..];
        let end = body.find("\n}\n").expect("找不到 build_menu 的结尾");
        let body = &body[..end];
        for line in body.lines() {
            let code = line.split("//").next().unwrap_or("");
            assert!(
                !code.contains(".path()"),
                "build_menu 里碰了 path()：那时 PathResolver 还没被 manage：{code}"
            );
        }
    }

    /// `menu_spec` 里**真正会挂上去**的自定义项（id, 加速键），按出现顺序。
    fn spec_items(entries: &[Entry], out: &mut Vec<(&'static str, Option<&'static str>)>) {
        for e in entries {
            match e {
                Entry::Item { id, accel, .. } => out.push((id, *accel)),
                Entry::Submenu(_, children) => spec_items(children, out),
                Entry::Native(..) | Entry::Separator => {}
            }
        }
    }

    fn items_of(locale: i18n::Locale, macos: bool) -> Vec<(&'static str, Option<&'static str>)> {
        let mut out = Vec::new();
        spec_items(&menu_spec(i18n::text(locale), macos), &mut out);
        out
    }

    const LOCALES: [i18n::Locale; 2] = [i18n::Locale::ZhCn, i18n::Locale::EnUs];

    /// 与前端 `MENU_ACTIONS` 的严格同源对：两侧各自与这份 golden 比，不读对方源码
    /// （前端那一侧是 `web/src/lib/desktop.golden.test.ts`）。壳多一条 = 点了没反应，
    /// 前端多一条 = 死分支；`help-*` 由壳开链接，不进前端。
    #[test]
    fn menu_ids_match_the_golden_pair_on_both_platforms() {
        let golden: serde_json::Value =
            serde_json::from_str(include_str!("../../tests/golden/menu_actions.json")).unwrap();
        let set = |k: &str| -> std::collections::BTreeSet<String> {
            golden[k]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_str().unwrap().to_string())
                .collect()
        };
        let (forwarded, shell) = (set("forwarded"), set("shell"));
        assert!(!forwarded.is_empty() && !shell.is_empty());
        for macos in [true, false] {
            for locale in LOCALES {
                let mut seen = std::collections::BTreeSet::new();
                for (id, _) in items_of(locale, macos) {
                    assert!(
                        seen.insert(id.to_string()),
                        "{id} 挂了不止一次（macos={macos}）"
                    );
                }
                let got_fwd = seen
                    .iter()
                    .filter(|i| i.starts_with("menu-"))
                    .cloned()
                    .collect();
                let got_shell = seen
                    .iter()
                    .filter(|i| !i.starts_with("menu-"))
                    .cloned()
                    .collect();
                assert_eq!(
                    forwarded, got_fwd,
                    "转发给前端的 id 与 golden 不同（macos={macos}）"
                );
                assert_eq!(
                    shell, got_shell,
                    "壳自己处理的 id 与 golden 不同（macos={macos}）"
                );
                for id in &shell {
                    assert!(
                        shell_action(id, locale).is_some(),
                        "{id} 挂在菜单上壳却不处理"
                    );
                }
            }
        }
    }

    /// 切语言只换显示文案：id 与加速键逐项相同。改坏了的表现是「切成英文之后 ⌘Z
    /// 没反应」——用户不会往语言上联想。
    #[test]
    fn language_switch_does_not_touch_ids_or_accelerators() {
        for macos in [true, false] {
            assert_eq!(
                items_of(i18n::Locale::ZhCn, macos),
                items_of(i18n::Locale::EnUs, macos),
                "macos={macos}"
            );
        }
    }

    /// 自定义项的加速键全集，每条都是前端 `hooks/useKeyboard.ts` 本来就认的键
    /// （⌘, 除外：前端没有这个键），菜单转发与 keydown 的让位判据同一条
    /// （`web/src/hooks/menuActions.test.tsx` 逐键比）。**加一条就要回答它在输入框里
    /// 会不会被菜单劫持**——Delete / ? 这类不带修饰键的键因此一律不挂。
    ///
    /// ⌘Q 是唯一不转发给前端的一条（壳自己的「退出」，`QUIT_ID`）：原先由 macOS 预定义的退出
    /// 角色自带，换成自定义项后照旧只挂在 macOS 上；Windows 的预定义退出本来就不带加速键。
    #[test]
    fn accelerators_are_the_audited_set_each_once() {
        let expected: std::collections::BTreeSet<&str> = [
            "CmdOrCtrl+Comma",
            "CmdOrCtrl+O",
            "CmdOrCtrl+S",
            "CmdOrCtrl+Shift+S",
            "CmdOrCtrl+E",
            "CmdOrCtrl+Z",
            "CmdOrCtrl+Shift+Z",
            "CmdOrCtrl+D",
            "CmdOrCtrl+Equal",
            "CmdOrCtrl+Minus",
            "CmdOrCtrl+0",
            "CmdOrCtrl+1",
        ]
        .into();
        for macos in [true, false] {
            let accels: Vec<&str> = items_of(i18n::DEFAULT_LOCALE, macos)
                .into_iter()
                .filter_map(|(_, a)| a)
                .collect();
            let set: std::collections::BTreeSet<&str> = accels.iter().copied().collect();
            assert_eq!(set.len(), accels.len(), "有加速键挂了两次（macos={macos}）");
            let mut expected = expected.clone();
            if macos {
                expected.insert("CmdOrCtrl+Q");
            }
            assert_eq!(set, expected, "加速键集合变了（macos={macos}）");
        }
    }

    /// 仓库地址来自品牌常量（build.rs 注入），不是空串、不是手写的第二份。
    #[test]
    fn repo_url_is_injected_from_the_brand_source() {
        let brand = include_str!("../../web/src/lib/brand.ts");
        assert!(brand.contains(&format!("export const REPO_URL = '{REPO_URL}'")));
    }

    /// 「使用文档」按菜单语言打开官网支持页（与 `brand.ts` 的 `supportPageUrl` 同一条路径规则，
    /// 两侧都不手写域名）；「报告问题」不再是链接，而是转发给前端的 `menu-contact-author`。
    /// 别的 id 一律不当链接（否则 `menu-*` 会被吞掉、前端收不到）。
    #[test]
    fn help_docs_opens_the_website_support_page_in_the_menu_language() {
        let brand = include_str!("../../web/src/lib/brand.ts");
        assert!(brand.contains(&format!("export const WEBSITE_URL = '{WEBSITE_URL}'")));
        assert!(
            brand.contains("locale === 'zh-CN' ? '/zh/support/' : '/support/'"),
            "brand.ts 的 supportPageUrl 路径规则变了，壳这边要跟着改"
        );
        assert_eq!(
            help_link("help-docs", i18n::Locale::ZhCn).as_deref(),
            Some(format!("{WEBSITE_URL}/zh/support/").as_str())
        );
        assert_eq!(
            help_link("help-docs", i18n::Locale::EnUs).as_deref(),
            Some(format!("{WEBSITE_URL}/support/").as_str())
        );
        for locale in LOCALES {
            let docs = help_link("help-docs", locale).unwrap();
            assert!(
                !docs.starts_with(REPO_URL),
                "使用文档不该再开 GitHub：{docs}"
            );
            for id in [
                "menu-export",
                "menu-settings",
                "menu-contact-author",
                "help-report-issue",
                "help",
                "",
                "help-docs-x",
            ] {
                assert_eq!(help_link(id, locale), None, "{id} 不该被当成帮助链接");
            }
            // 「报告问题」交给前端开应用内「联系作者」，壳自己不处理
            assert_eq!(shell_action("menu-contact-author", locale), None);
        }
    }

    /// 「连接远程实例…」由壳自己开窗口，不当链接、也不转发给前端。
    #[test]
    fn connect_remote_is_a_shell_action_not_a_link() {
        assert_eq!(
            shell_action(CONNECT_REMOTE_ID, i18n::DEFAULT_LOCALE),
            Some(ShellAction::ConnectRemote)
        );
        assert_eq!(help_link(CONNECT_REMOTE_ID, i18n::DEFAULT_LOCALE), None);
        assert!(!CONNECT_REMOTE_ID.starts_with("menu-"));
        assert_eq!(
            shell_action("menu-open-project", i18n::DEFAULT_LOCALE),
            None
        );
    }

    /// 菜单动作跟着焦点走：远程实例窗口在前台时 ⌘S 存的是远程的排版，
    /// 不是躲在后面的主窗口。
    #[test]
    fn menu_actions_go_to_the_focused_window() {
        assert_eq!(menu_target(&[REMOTE_WINDOW]), REMOTE_WINDOW);
        assert_eq!(menu_target(&[MAIN_WINDOW]), MAIN_WINDOW);
        // 菜单栏脱离窗口被点（macOS）或焦点在别处：给主窗口
        assert_eq!(menu_target(&[]), MAIN_WINDOW);
        assert_eq!(menu_target(&["something-else"]), MAIN_WINDOW);
    }

    /// 每个窗口只许停在**自己的**引擎端口的根路径上；别的回环端口、非根路径一律拒。
    #[test]
    fn navigation_is_pinned_to_the_windows_own_engine_port() {
        let u = |s: &str| url::Url::parse(s).unwrap();
        let allow =
            |s: &str, p: Option<u16>| matches!(navigation_allowed(&u(s), p), NavDecision::Allow);
        assert!(allow("http://127.0.0.1:5089/", Some(5089)));
        assert!(allow("http://127.0.0.1:5089/?lang=en-US", Some(5089)));
        assert!(allow("tauri://localhost/connect.html", None));
        // 远程窗口还没连上：引擎源一个都不放
        assert!(!allow("http://127.0.0.1:5089/", None));
        // 别人的端口（例如主窗口的 sidecar）不放
        assert!(!allow("http://127.0.0.1:5089/", Some(5189)));
        assert!(!allow("http://127.0.0.1:5089/exports/a.pdf", Some(5089)));
        // 回信信纸的 iframe（macOS 会来问）：只放这一个地址
        assert!(allow("about:srcdoc", Some(5089)));
        for denied in [
            "about:blank",
            "about:srcdoc?x",
            "data:text/html,hi",
            "file:///etc/passwd",
        ] {
            assert!(!allow(denied, Some(5089)), "{denied}");
        }
        assert!(matches!(
            navigation_allowed(&u("https://example.com/"), Some(5089)),
            NavDecision::OpenExternal
        ));
    }

    /// `target=_blank` / `window.open` 的新窗口请求：只有外链交给系统浏览器，
    /// 其余（含本机引擎同源、壳自带页面、file:/javascript:/data:）一律拒，绝不新开窗口。
    #[test]
    fn new_window_requests_only_open_external_links() {
        let d = |s: &str| new_window_decision(&url::Url::parse(s).unwrap());
        let ext = |s: &str| matches!(d(s), NavDecision::OpenExternal);
        assert!(ext("https://example.com/support"));
        assert!(ext("http://example.com/"));
        assert!(ext("mailto:a@example.com"));
        for denied in [
            "http://127.0.0.1:5089/",
            "http://127.0.0.1:5089/?pj=x",
            "tauri://localhost/index.html",
            "http://tauri.localhost/",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "data:text/html,hi",
            "about:srcdoc",
        ] {
            assert!(matches!(d(denied), NavDecision::Deny), "{denied}");
        }
    }

    /// 外链「点了没反应」的根因看护（beta 0.19.0b2）：opener 插件默认注入的 click 监听会
    /// 吞掉 `<a target=_blank>` 再走被 ACL 拒绝的 IPC，原生路径（`on_navigation` /
    /// `on_new_window`）永远等不到。插件必须经 `opener_plugin()` 关掉它，且 capability
    /// 不给页面任何 opener 权限（外链全由壳在 Rust 侧打开）。
    #[test]
    fn the_opener_plugin_never_swallows_link_clicks() {
        let src = include_str!("main.rs");
        let prod = &src[..src.find("#[cfg(test)]\nmod tests").expect("找不到测试模块")];
        let code: String = strip_rust_comments(prod)
            .chars()
            .filter(|c| !c.is_whitespace())
            .collect();
        // 生效的注册：恰好一处 `.plugin(opener_plugin())`，且没有别的 opener 注册方式。
        assert_eq!(code.matches(".plugin(opener_plugin())").count(), 1);
        assert_eq!(code.matches("opener_plugin()").count(), 1);
        assert!(!code.contains("tauri_plugin_opener::init"));
        assert!(!code.contains("open_js_links_on_click(true)"));
        assert_eq!(code.matches("tauri_plugin_opener::Builder").count(), 1);
        // 函数体：Builder::new() 链上先关注入、再 build。
        assert!(
            code.contains(
                "fnopener_plugin<R:tauri::Runtime>()->impltauri::plugin::Plugin<R>\
                 {tauri_plugin_opener::Builder::new().open_js_links_on_click(false).build()}"
            ),
            "opener_plugin() 必须是 Builder::new().open_js_links_on_click(false).build()"
        );

        // 全部 capability 文件（含 rescue-page / remote-connect 等）都不得给页面 opener 权限。
        let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("capabilities");
        let mut seen = 0;
        for entry in std::fs::read_dir(&dir).unwrap() {
            let path = entry.unwrap().path();
            if path.extension().and_then(|e| e.to_str()) != Some("json") {
                continue;
            }
            seen += 1;
            let v: serde_json::Value =
                serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
            for perm in v["permissions"].as_array().expect("permissions 应为数组") {
                let id = perm
                    .as_str()
                    .or_else(|| perm["identifier"].as_str())
                    .unwrap_or_else(|| panic!("{path:?} 出现无法识别的权限项 {perm}"));
                assert!(
                    !id.starts_with("opener:"),
                    "{path:?} 页面不得持有 opener 权限：{id}"
                );
            }
        }
        assert!(
            seen >= 4,
            "capabilities/ 只枚举到 {seen} 个文件，疑似空目录假绿"
        );
    }

    /// 去掉 `//` 行注释与 `/* */` 块注释（块注释可嵌套）；字符串 / 原始字符串 / 字符字面量原样保留。
    fn strip_rust_comments(src: &str) -> String {
        let b: Vec<char> = src.chars().collect();
        let mut out = String::new();
        let mut i = 0;
        while i < b.len() {
            let c = b[i];
            let n = b.get(i + 1).copied();
            if c == '/' && n == Some('/') {
                while i < b.len() && b[i] != '\n' {
                    i += 1;
                }
            } else if c == '/' && n == Some('*') {
                let mut depth = 1;
                i += 2;
                while i < b.len() && depth > 0 {
                    if b[i] == '/' && b.get(i + 1) == Some(&'*') {
                        depth += 1;
                        i += 2;
                    } else if b[i] == '*' && b.get(i + 1) == Some(&'/') {
                        depth -= 1;
                        i += 2;
                    } else {
                        i += 1;
                    }
                }
                out.push(' ');
            } else if c == 'r' && matches!(n, Some('"') | Some('#')) {
                // 原始字符串 r#"..."#
                let mut j = i + 1;
                let mut hashes = 0;
                while b.get(j) == Some(&'#') {
                    hashes += 1;
                    j += 1;
                }
                if b.get(j) == Some(&'"') {
                    j += 1;
                    let close: Vec<char> = std::iter::once('"')
                        .chain(std::iter::repeat_n('#', hashes))
                        .collect();
                    while j < b.len()
                        && b[j..].len() >= close.len()
                        && b[j..j + close.len()] != close[..]
                    {
                        j += 1;
                    }
                    j = (j + close.len()).min(b.len());
                    out.extend(&b[i..j]);
                    i = j;
                } else {
                    out.push(c);
                    i += 1;
                }
            } else if c == '"' {
                out.push(c);
                i += 1;
                while i < b.len() {
                    out.push(b[i]);
                    if b[i] == '\\' {
                        i += 1;
                        if i < b.len() {
                            out.push(b[i]);
                        }
                    } else if b[i] == '"' {
                        i += 1;
                        break;
                    }
                    i += 1;
                }
            } else if c == '\'' && (n == Some('\\') || b.get(i + 2) == Some(&'\'')) {
                // 字符字面量（生命周期 'a 不会命中）
                let mut j = i + 1;
                if b[j] == '\\' {
                    j += 1;
                }
                j += 1;
                while j < b.len() && b[j] != '\'' {
                    j += 1;
                }
                j = (j + 1).min(b.len());
                out.extend(&b[i..j]);
                i = j;
            } else {
                out.push(c);
                i += 1;
            }
        }
        out
    }

    /// 远程实例窗口的标记与前端读的全局名是同一个（Python 侧再比一次两侧源码）。
    #[test]
    fn the_remote_marker_sets_the_global_the_frontend_reads() {
        assert!(REMOTE_WINDOW_MARKER.contains("__TAVOTTO_REMOTE_ENGINE__"));
        assert!(REMOTE_WINDOW_MARKER.contains("= true"));
        assert!(guarded_window(MAIN_WINDOW) && guarded_window(REMOTE_WINDOW));
        assert!(!guarded_window("splash"));
    }

    /// 工作区右键 reveal 只收「此刻存在的绝对目录」：文件、相对路径、不存在的路径一律拒。
    #[test]
    fn reveal_project_dir_accepts_only_existing_absolute_dirs() {
        let tmp = std::env::temp_dir().join(format!("tavotto-reveal-{}", std::process::id()));
        std::fs::create_dir_all(&tmp).unwrap();
        let file = tmp.join("plot.py");
        std::fs::write(&file, b"").unwrap();

        let ok = checked_project_dir(tmp.to_str().unwrap()).unwrap();
        assert_eq!(ok, std::fs::canonicalize(&tmp).unwrap());
        assert_eq!(
            checked_project_dir(file.to_str().unwrap()).unwrap_err(),
            "not_a_directory"
        );
        assert_eq!(
            checked_project_dir(tmp.join("gone").to_str().unwrap()).unwrap_err(),
            "not_found"
        );
        assert_eq!(checked_project_dir("figs").unwrap_err(), "not_absolute");
        assert_eq!(checked_project_dir("").unwrap_err(), "not_absolute");

        std::fs::remove_dir_all(&tmp).unwrap();
    }

    /// 有脚本选中按名字排第一的顶层 `.py`（隐藏文件、子目录里的、别的扩展名都不算）；
    /// 没有就选中项目文件夹本身。
    #[test]
    fn reveal_target_prefers_the_first_top_level_script() {
        let tmp = std::env::temp_dir().join(format!("tavotto-reveal-t-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(tmp.join("aaa")).unwrap();
        std::fs::write(tmp.join("aaa").join("0.py"), b"").unwrap();
        std::fs::write(tmp.join(".hidden.py"), b"").unwrap();
        std::fs::write(tmp.join("a.txt"), b"").unwrap();
        assert_eq!(reveal_target(&tmp), tmp);

        std::fs::write(tmp.join("plot_b.py"), b"").unwrap();
        std::fs::write(tmp.join("Fig1.PY"), b"").unwrap();
        assert_eq!(reveal_target(&tmp), tmp.join("Fig1.PY"));

        std::fs::remove_dir_all(&tmp).unwrap();
    }

    #[test]
    fn parses_the_handoff_contract() {
        let req = parse_open_args(&args(&["--open", "/p/figures", "--stem", "Fig1"])).unwrap();
        assert_eq!(req.project, "/p/figures");
        assert_eq!(req.stem.as_deref(), Some("Fig1"));
        assert_eq!(req.pick, None);
    }

    #[test]
    fn parses_the_multi_figure_pick() {
        // 多 Figure 交接：`--pick-script` 原样透传给前端选择器
        let req = parse_open_args(&args(&[
            "--open",
            "/p/figures",
            "--pick-script",
            "sub/plot.py",
        ]))
        .unwrap();
        assert_eq!(req.stem, None);
        assert_eq!(req.pick.as_deref(), Some("sub/plot.py"));
    }

    #[test]
    fn stem_wins_over_pick() {
        // 生产侧互斥；两个都来了以 stem 为准（定得下来一张就不需要选择器）
        let req = parse_open_args(&args(&[
            "--open",
            "/p",
            "--stem",
            "Fig1",
            "--pick-script",
            "plot.py",
        ]))
        .unwrap();
        assert_eq!(req.stem.as_deref(), Some("Fig1"));
        assert_eq!(req.pick, None);
    }

    #[test]
    fn parses_the_native_session_handoff() {
        // ADR 0021：`tavotto run` 的交接。**与 handoff.desktop_argv() 严格同源**
        // （两侧各有一条用例，改一处必须改两处）。
        let id = "0123456789abcdef0123456789abcdef";
        let req = parse_open_args(&args(&["--open", "/p", "--native-session", id])).unwrap();
        assert_eq!(req.native.as_deref(), Some(id));
        assert_eq!(req.stem, None);
    }

    #[test]
    fn native_session_coexists_with_stem() {
        // 这两个**不互斥**：一次交接完全可以既打开某张图、又带一条待确认的
        // native 会话。把它写成互斥（照抄 stem/pick 那条）会让 UI 二选一。
        let id = "0123456789abcdef0123456789abcdef";
        let req = parse_open_args(&args(&[
            "--open",
            "/p",
            "--stem",
            "Fig1",
            "--native-session",
            id,
        ]))
        .unwrap();
        assert_eq!(req.stem.as_deref(), Some("Fig1"));
        assert_eq!(req.native.as_deref(), Some(id));
    }

    #[test]
    fn a_malformed_native_session_id_is_dropped_not_forwarded() {
        // 这个串下一步会被拼进落地 URL。含 `&` / `#` 的"ID"会把后面的查询
        // 参数整个改掉，而它来自 argv——任何人都能往一个正在跑的实例转发。
        for bad in [
            "",
            "  ",
            "0123456789abcdef0123456789abcde",   // 31 位
            "0123456789abcdef0123456789abcdefa", // 33 位
            "0123456789ABCDEF0123456789abcdef",  // 大写
            "0123456789abcdef0123456789abcde&",  // 有 `&`
            "../../etc/passwd0000000000000000",
        ] {
            let req = parse_open_args(&args(&["--open", "/p", "--native-session", bad])).unwrap();
            assert_eq!(req.native, None, "不该被转发: {bad:?}");
        }
    }

    #[test]
    fn stem_is_optional() {
        let req = parse_open_args(&args(&["--open", "/p/figures"])).unwrap();
        assert_eq!(req.stem, None);
    }

    /// 首启这条路曾经把 `native` 丢掉：解析出来了、事件里也有，只有落地 URL
    /// 没带——`tavotto run` 在 Tavotto 没开着时唤起界面，窗口起来了但确认
    /// 界面永远不出现，CLI 挂到 attach 超时，两边都不报错。
    #[test]
    fn the_landing_url_carries_the_native_session() {
        let id = "0123456789abcdef0123456789abcdef";
        let req = parse_open_args(&args(&["--open", "/p", "--native-session", id])).unwrap();
        let q = landing_query(Some(&req), None);
        assert_eq!(q, format!("?native={id}"));
    }

    #[test]
    fn the_landing_url_carries_a_figure_and_a_native_session_together() {
        // 两者不互斥：这一次交接既要打开 Fig1，又有一条会话在等确认。
        let id = "0123456789abcdef0123456789abcdef";
        let req = parse_open_args(&args(&[
            "--open",
            "/p",
            "--stem",
            "Fig1",
            "--native-session",
            id,
        ]))
        .unwrap();
        let q = landing_query(Some(&req), Some("zh-CN"));
        assert_eq!(q, format!("?open=Fig1&native={id}&lang=zh-CN"));
    }

    #[test]
    fn the_connect_page_carries_the_brand_from_the_injected_constants() {
        // 页面里没有手写的产品名，全靠这两个参数：丢了就是满屏空白的「在服务器上运行 ，…」
        for locale in LOCALES {
            let url = connect_page_url(locale);
            let q = url.strip_prefix("connect.html?").expect(&url);
            let pairs: Vec<(String, String)> = q
                .split('&')
                .map(|kv| {
                    let (k, v) = kv.split_once('=').expect(kv);
                    let v = percent_encoding::percent_decode_str(v)
                        .decode_utf8()
                        .unwrap();
                    (k.to_string(), v.into_owned())
                })
                .collect();
            let want = [
                ("lang", locale.tag()),
                ("product", env!("TAVOTTO_PRODUCT_NAME")),
                ("dist", env!("TAVOTTO_DIST_NAME")),
            ]
            .map(|(k, v)| (k.to_string(), v.to_string()));
            assert_eq!(pairs, want);
        }
        assert!(!env!("TAVOTTO_PRODUCT_NAME").is_empty() && !env!("TAVOTTO_DIST_NAME").is_empty());
    }

    #[test]
    fn the_landing_url_percent_encodes_the_pick_script() {
        // 脚本相对路径里有 `/`，原样拼进查询串会被前端解成另一个参数边界。
        let req =
            parse_open_args(&args(&["--open", "/p", "--pick-script", "sub/plot.py"])).unwrap();
        assert_eq!(landing_query(Some(&req), None), "?pick=sub%2Fplot%2Epy");
    }

    #[test]
    fn a_plain_launch_has_no_query_at_all() {
        // 没有交接、也没亲手选过语言时不该冒出一个空的 `?`——那会让
        // 「地址栏里有没有参数」这个判据在正常启动上就已经是真的。
        assert_eq!(landing_query(None, None), "");
        let req = parse_open_args(&args(&["--open", "/p"])).unwrap();
        assert_eq!(landing_query(Some(&req), None), "");
        assert_eq!(landing_query(Some(&req), Some("en-US")), "?lang=en-US");
    }

    #[test]
    fn ignores_unknown_arguments() {
        // macOS 从 Finder / Dock 启动会塞 -psn_0_12345；漏掉这条，
        // 双击图标启动会被当成一次「参数不认识」的失败。
        let req = parse_open_args(&args(&["-psn_0_12345", "--open", "/p", "--verbose"]));
        assert_eq!(req.unwrap().project, "/p");
    }

    #[test]
    fn no_open_flag_means_normal_launch() {
        assert!(parse_open_args(&args(&[])).is_none());
        assert!(parse_open_args(&args(&["--stem", "Fig1"])).is_none());
        assert!(parse_open_args(&args(&["--open"])).is_none()); // 值缺失
        assert!(parse_open_args(&args(&["--open", "  "])).is_none()); // 空白路径
    }

    #[test]
    fn blank_stem_is_dropped_not_forwarded() {
        // 空 stem 拼进 URL 就是 `?open=`，前端会去找一个叫空串的面板。
        let req = parse_open_args(&args(&["--open", "/p", "--stem", " "])).unwrap();
        assert_eq!(req.stem, None);
    }

    #[test]
    fn paths_with_spaces_and_cjk_survive() {
        let req = parse_open_args(&args(&["--open", "/用户/我的 图库", "--stem", "图 1"])).unwrap();
        assert_eq!(req.project, "/用户/我的 图库");
        assert_eq!(req.stem.as_deref(), Some("图 1"));
    }

    /* ---------------------------------------------------------------- */
    /*  关窗询问闸（issue #223）                                          */
    /* ---------------------------------------------------------------- */

    fn armed_gate() -> CloseGate {
        CloseGate {
            armed: true,
            ..Default::default()
        }
    }

    /// 起一次询问，返回它的代号。
    fn ask(gate: &mut CloseGate) -> u64 {
        match gate.on_close_requested() {
            CloseVerdict::Ask(g) => g,
            CloseVerdict::Close => panic!("armed 的闸该问一句"),
        }
    }

    #[test]
    fn an_unarmed_gate_never_holds_the_window() {
        // splash / error 页在 `tauri://` 源下，没有那个监听器。在它们上面
        // 拦一下等于让关闭按钮「按了没反应」两秒——那比不问更坏。
        let mut gate = CloseGate::default();
        assert_eq!(gate.on_close_requested(), CloseVerdict::Close);
        // 而且不该留下待决的一代：看门狗没起，代号也就不该往前走。
        assert_eq!(gate.ask, CloseAsk::Idle);
        assert_eq!(gate.next_generation, 0);
    }

    #[test]
    fn an_armed_gate_asks_the_frontend_first() {
        let mut gate = armed_gate();
        assert_eq!(gate.on_close_requested(), CloseVerdict::Ask(1));
        assert_eq!(gate.ask, CloseAsk::Waiting(1));
    }

    #[test]
    fn the_confirmed_close_is_let_through_on_the_second_pass() {
        // `resolve("close")` 之后壳自己调 `window.close()`，那一下会**再**触发
        // 一次 CloseRequested。这一次必须放行，否则就是一个关不掉的窗口。
        let mut gate = armed_gate();
        ask(&mut gate);
        assert!(gate.resolve(CloseDecision::Close));
        assert_eq!(gate.on_close_requested(), CloseVerdict::Close);
    }

    #[test]
    fn cancel_keeps_the_window_and_the_next_press_asks_again() {
        let mut gate = armed_gate();
        assert_eq!(ask(&mut gate), 1);
        assert!(!gate.resolve(CloseDecision::Hold));
        assert!(!gate.resolve(CloseDecision::Cancel));
        // 取消不是「以后都别问了」
        assert_eq!(ask(&mut gate), 2);
    }

    /* --- 看门狗必须分得出三件事：没人接手 / 说继续关 / 说取消 --- */

    #[test]
    fn the_watchdog_forces_a_close_when_nobody_answers() {
        // webview 卡死 / JS 崩了：没人会 hold，也没人会 close。兜底必须存在，
        // 否则窗口关不掉，用户只能杀进程——那连防抖窗口内的编辑都保不住。
        let mut gate = armed_gate();
        let g = ask(&mut gate);
        assert!(gate.watchdog_fires(g));
        // 强关也走「已确认」那条路：随后的 close() 会再触发一次 CloseRequested。
        assert_eq!(gate.on_close_requested(), CloseVerdict::Close);
    }

    #[test]
    fn the_watchdog_does_not_close_a_window_the_user_is_still_deciding_on() {
        // 超时的主语是**「前端有没有接手」**，不是「用户有没有回答」。量错了
        // 主语，用户读对话框读到第三秒，窗口就在他面前关掉了。
        let mut gate = armed_gate();
        let g = ask(&mut gate);
        assert!(!gate.resolve(CloseDecision::Hold));
        assert!(!gate.watchdog_fires(g));
    }

    #[test]
    fn a_cancelled_request_is_never_closed_by_its_own_sleeping_watchdog() {
        // **取消也是一种接手：用户表了态。** 这一位曾经是错的——`acknowledged`
        // 被 Cancel 重置成 false，而那次请求的看门狗还在睡，醒来看到 false 就
        // 按「没人接手」放行：用户明明点了取消，窗口两秒后自己关掉。
        let mut gate = armed_gate();
        let g = ask(&mut gate);
        assert!(!gate.resolve(CloseDecision::Hold));
        assert!(!gate.resolve(CloseDecision::Cancel));
        assert!(
            !gate.watchdog_fires(g),
            "取消掉的那一代不该被自己的看门狗关掉"
        );
        assert_eq!(gate.ask, CloseAsk::Idle);
    }

    #[test]
    fn cancelling_before_the_hold_also_settles_the_generation() {
        // 前端有可能一步到位（没有 hold 直接 cancel）。那一代同样该结掉。
        let mut gate = armed_gate();
        let g = ask(&mut gate);
        assert!(!gate.resolve(CloseDecision::Cancel));
        assert!(!gate.watchdog_fires(g));
    }

    #[test]
    fn a_late_hold_after_a_cancel_does_not_revive_the_request() {
        // 迟到的答复不该把一次已经取消的询问重新挂起来——挂起来之后
        // 那一代又变成「有人在问用户」，而其实没有任何对话框在。
        let mut gate = armed_gate();
        ask(&mut gate);
        assert!(!gate.resolve(CloseDecision::Cancel));
        assert!(!gate.resolve(CloseDecision::Hold));
        assert_eq!(gate.ask, CloseAsk::Idle);
    }

    #[test]
    fn a_stale_watchdog_never_closes_a_later_generation() {
        // 取消之后再点一次关闭：上一代的看门狗还在睡，醒来时不该把
        // 这一代（用户可能正在读对话框）的窗口关掉。
        let mut gate = armed_gate();
        let first = ask(&mut gate);
        assert!(!gate.resolve(CloseDecision::Cancel));
        let second = ask(&mut gate);
        assert_ne!(first, second);
        assert!(!gate.watchdog_fires(first));
        assert_eq!(gate.ask, CloseAsk::Waiting(second));
    }

    #[test]
    fn a_reopened_window_is_not_closed_by_the_previous_windows_watchdog() {
        // 远程实例窗口的 label 可复用：上一个窗口的看门狗还在睡，同名的新窗口已经
        // arm 过、正在问用户——醒来的旧看门狗不能把它关掉（代号不许随窗口归零）。
        let mut gate = armed_gate();
        let old = ask(&mut gate);
        gate.window_gone();
        // 新窗口还停在连接页（没 arm）：点关闭当场就关
        assert_eq!(gate.on_close_requested(), CloseVerdict::Close);
        gate.armed = true; // 新窗口的前端 arm（`arm_close_guard` 就是这一行）
        let new = ask(&mut gate);
        assert_ne!(old, new);
        assert!(!gate.watchdog_fires(old));
        assert_eq!(gate.ask, CloseAsk::Waiting(new));
    }

    #[test]
    fn the_decision_vocabulary_is_a_closed_set() {
        // 前端拼错一个词不该被当成「关吧」。
        assert_eq!(CloseDecision::parse("hold"), Some(CloseDecision::Hold));
        assert_eq!(CloseDecision::parse("close"), Some(CloseDecision::Close));
        assert_eq!(CloseDecision::parse("cancel"), Some(CloseDecision::Cancel));
        for bad in ["", "Close", "closed", "ok", "true", "discard"] {
            assert_eq!(CloseDecision::parse(bad), None, "{bad} 不该被认下来");
        }
    }

    /* --- 拦窗口这件事本身：**行为**判据，不是源码里搜 token --- */

    #[derive(Default)]
    struct RecordingHold {
        acts: std::cell::RefCell<Vec<String>>,
    }

    impl CloseHold for RecordingHold {
        fn prevent_close(&self) {
            self.acts.borrow_mut().push("prevent".into());
        }
        fn ask_frontend(&self) {
            self.acts.borrow_mut().push("ask".into());
        }
        fn arm_watchdog(&self, generation: u64) {
            self.acts
                .borrow_mut()
                .push(format!("watchdog:{generation}"));
        }
    }

    #[test]
    fn holding_a_window_always_arms_a_watchdog_for_the_same_generation() {
        // 这条替掉了原先「在 main.rs 文本里搜 `spawn_close_watchdog(`」那条判据。
        // 那是个空门禁：`if false { spawn_close_watchdog(…) }` 照样含那个 token，
        // 剥掉注释也拦不住——而它守的正是「没有看门狗 = 关不掉的窗口」。
        // 现在录的是**真的发生了什么**：少一项、或者代号对不上，当场红。
        let hold = RecordingHold::default();
        hold_window(&hold, 7);
        assert_eq!(
            *hold.acts.borrow(),
            vec![
                "prevent".to_string(),
                "ask".to_string(),
                "watchdog:7".to_string()
            ],
            "拦窗口必须是「拦 + 问 + 起看门狗」三件事，且看门狗认的是同一代"
        );
    }

    #[test]
    fn the_watchdog_is_armed_for_the_generation_the_gate_handed_out() {
        // 代号错位的表现最隐蔽：看门狗永远开不了火（守着一个不存在的代），
        // 于是「有兜底」这件事在真机上是假的，而上面那条 vec 断言里的
        // 数字若被写死成常量也发现不了——所以这里的代号取自闸本身。
        let mut gate = armed_gate();
        let g = ask(&mut gate);
        let hold = RecordingHold::default();
        hold_window(&hold, g);
        assert!(hold.acts.borrow().contains(&format!("watchdog:{g}")));
        // 而这个代号确实是看门狗开得了火的那一个
        assert!(gate.watchdog_fires(g));
    }

    /* ---------------------------------------------------------------- */
    /*  应用级退出前冲刷（2026-12-04）                                    */
    /* ---------------------------------------------------------------- */

    fn quit_gate(labels: &[&str]) -> QuitGate {
        let mut gate = QuitGate::default();
        for l in labels {
            gate.arm(l);
        }
        gate
    }

    /// 起一次退出冲刷，返回它的代号。
    fn ask_quit(gate: &mut QuitGate, code: i32) -> u64 {
        match gate.on_exit_requested(Some(code)) {
            QuitVerdict::Ask { generation, .. } => generation,
            other => panic!("armed 的闸该拦下来冲刷，得到 {other:?}"),
        }
    }

    #[test]
    fn quit_with_no_armed_frontend_exits_at_once() {
        // splash / error / 救援页、老前端：没人会冲刷，拦一下只是白等两秒
        let mut gate = QuitGate::default();
        assert_eq!(gate.on_exit_requested(Some(0)), QuitVerdict::Exit);
        assert_eq!(gate.next_generation, 0, "不该起新的一代");
        // 放行之后 Tauri 再问（不会发生，但别拦）也照样过
        assert_eq!(gate.on_exit_requested(Some(0)), QuitVerdict::Exit);
    }

    #[test]
    fn quit_waits_for_every_armed_window_then_exits_with_the_original_code() {
        let mut gate = quit_gate(&[MAIN_WINDOW, REMOTE_WINDOW]);
        let g = match gate.on_exit_requested(Some(3)) {
            QuitVerdict::Ask { generation, labels } => {
                assert_eq!(
                    labels,
                    vec![MAIN_WINDOW.to_string(), REMOTE_WINDOW.to_string()]
                );
                generation
            }
            other => panic!("{other:?}"),
        };
        assert_eq!(gate.resolve(MAIN_WINDOW, QuitDecision::Hold), None);
        assert_eq!(
            gate.resolve(MAIN_WINDOW, QuitDecision::Done),
            None,
            "远程窗口还没冲完"
        );
        assert_eq!(gate.resolve(REMOTE_WINDOW, QuitDecision::Done), Some(3));
        // 放行后 `app.exit(3)` 再进一次 ExitRequested：直接过，不再拦
        assert_eq!(gate.on_exit_requested(Some(3)), QuitVerdict::Exit);
        // 迟到的看门狗什么都不做
        assert_eq!(gate.ack_watchdog_fires(g), None);
        assert_eq!(gate.deadline_fires(g), None);
    }

    #[test]
    fn quit_ack_watchdog_releases_a_frontend_that_never_answers() {
        // webview 卡死 / 前端没加载完：两秒后照常退出，不是「退不掉的应用」
        let mut gate = quit_gate(&[MAIN_WINDOW]);
        let g = ask_quit(&mut gate, 0);
        assert_eq!(gate.ack_watchdog_fires(g), Some(0));
        assert_eq!(gate.on_exit_requested(Some(0)), QuitVerdict::Exit);
    }

    #[test]
    fn quit_ack_watchdog_spares_a_frontend_that_is_flushing_but_the_deadline_does_not() {
        // 接手了、磁盘那笔还在路上：接手看门狗不放行；但退出没有用户在场，总时限照样到点放行
        let mut gate = quit_gate(&[MAIN_WINDOW]);
        let g = ask_quit(&mut gate, 0);
        assert_eq!(gate.resolve(MAIN_WINDOW, QuitDecision::Hold), None);
        assert_eq!(gate.ack_watchdog_fires(g), None);
        assert_eq!(gate.deadline_fires(g), Some(0));
        assert_eq!(gate.on_exit_requested(Some(0)), QuitVerdict::Exit);
    }

    #[test]
    fn quit_ack_watchdog_fires_when_only_one_of_two_windows_answered() {
        let mut gate = quit_gate(&[MAIN_WINDOW, REMOTE_WINDOW]);
        let g = ask_quit(&mut gate, 0);
        assert_eq!(gate.resolve(MAIN_WINDOW, QuitDecision::Hold), None);
        assert_eq!(gate.ack_watchdog_fires(g), Some(0), "远程窗口一句话都没说");
    }

    #[test]
    fn repeated_quit_does_not_stack_generations_or_push_the_deadline() {
        let mut gate = quit_gate(&[MAIN_WINDOW]);
        let g = ask_quit(&mut gate, 0);
        // 第二、三次 ⌘Q：只再拦一次，不起新的一代（新一代 = 新的看门狗 = 总时限被往后推）
        assert_eq!(gate.on_exit_requested(Some(0)), QuitVerdict::Hold);
        assert_eq!(gate.on_exit_requested(Some(0)), QuitVerdict::Hold);
        assert_eq!(gate.next_generation, g);
        // 第一代的看门狗照样认得出这一代
        assert_eq!(gate.deadline_fires(g), Some(0));
    }

    #[test]
    fn last_window_gone_and_restart_are_never_held() {
        let mut gate = quit_gate(&[MAIN_WINDOW]);
        // 最后一个窗口已销毁（code: None）：再拦就是没有窗口也退不掉的进程
        assert_eq!(gate.on_exit_requested(None), QuitVerdict::Exit);
        // 重启（更新装好 / 救援页重试）：Tauri 本来就不许拦，这里也不起一代
        assert_eq!(
            gate.on_exit_requested(Some(tauri::RESTART_EXIT_CODE)),
            QuitVerdict::Exit
        );
        assert_eq!(gate.next_generation, 0);
        assert_eq!(gate.phase, QuitPhase::Idle);
    }

    #[test]
    fn a_window_gone_mid_quit_counts_as_done() {
        let mut gate = quit_gate(&[MAIN_WINDOW, REMOTE_WINDOW]);
        let _ = ask_quit(&mut gate, 0);
        assert_eq!(gate.resolve(MAIN_WINDOW, QuitDecision::Done), None);
        assert_eq!(gate.window_gone(REMOTE_WINDOW), Some(0));
        // 平时窗口没了只是不再 arm
        let mut gate = quit_gate(&[MAIN_WINDOW, REMOTE_WINDOW]);
        assert_eq!(gate.window_gone(REMOTE_WINDOW), None);
        assert!(matches!(
            gate.on_exit_requested(Some(0)),
            QuitVerdict::Ask { labels, .. } if labels == vec![MAIN_WINDOW.to_string()]
        ));
    }

    #[test]
    fn stray_quit_answers_are_ignored() {
        // 没有在冲刷时的答复、没被问到的窗口的答复：都不许放行
        let mut gate = quit_gate(&[MAIN_WINDOW]);
        assert_eq!(gate.resolve(MAIN_WINDOW, QuitDecision::Done), None);
        let g = ask_quit(&mut gate, 0);
        assert_eq!(gate.resolve("other", QuitDecision::Done), None);
        assert_eq!(gate.deadline_fires(g + 1), None, "别的一代的看门狗不认");
        assert_eq!(QuitDecision::parse("cancel"), None, "退出没有取消");
        assert_eq!(QuitDecision::parse("close"), None);
    }

    #[derive(Default)]
    struct RecordingQuitHold {
        acts: std::cell::RefCell<Vec<String>>,
    }

    impl QuitHold for RecordingQuitHold {
        fn prevent_exit(&self) {
            self.acts.borrow_mut().push("prevent".into());
        }
        fn ask_frontends(&self) {
            self.acts.borrow_mut().push("ask".into());
        }
        fn arm_watchdogs(&self, generation: u64) {
            self.acts
                .borrow_mut()
                .push(format!("watchdogs:{generation}"));
        }
    }

    #[test]
    fn holding_the_app_always_arms_both_watchdogs_for_the_same_generation() {
        // 「拦了退出就一定起了看门狗」是行为断言（同 `hold_window` 那条的理由）
        let mut gate = quit_gate(&[MAIN_WINDOW]);
        let g = ask_quit(&mut gate, 0);
        let hold = RecordingQuitHold::default();
        hold_app(&hold, g);
        assert_eq!(
            *hold.acts.borrow(),
            vec![
                "prevent".to_string(),
                "ask".to_string(),
                format!("watchdogs:{g}")
            ]
        );
        assert!(gate.deadline_fires(g).is_some());
    }

    #[test]
    fn quit_timeouts_are_bounded() {
        // 接手时限与关窗闸同一个数；总时限必须比它长（否则接手就没有意义）、又不能长到像卡死
        assert_eq!(QUIT_ACK_TIMEOUT, CLOSE_ACK_TIMEOUT);
        assert!(QUIT_FLUSH_TIMEOUT > QUIT_ACK_TIMEOUT);
        assert!(QUIT_FLUSH_TIMEOUT <= Duration::from_secs(5));
    }

    #[test]
    fn the_quit_menu_item_is_the_shells_own_not_the_predefined_role() {
        // 预定义退出角色（macOS `terminate:` / Windows `PostQuitMessage`）直达 `RunEvent::Exit`，
        // 不经 `ExitRequested`，退出冲刷闸就拦不住它
        for macos in [true, false] {
            for locale in LOCALES {
                let items = items_of(locale, macos);
                let quit: Vec<_> = items.iter().filter(|(id, _)| *id == QUIT_ID).collect();
                assert_eq!(quit.len(), 1, "macos={macos}");
                let want = macos.then_some("CmdOrCtrl+Q");
                assert_eq!(quit[0].1, want, "macos={macos}");
            }
        }
        assert_eq!(
            shell_action(QUIT_ID, i18n::DEFAULT_LOCALE),
            Some(ShellAction::Quit)
        );
        assert!(!QUIT_ID.starts_with("menu-"), "退出不转发给前端");
    }
}
