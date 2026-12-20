//! 桌面壳自己那点用户可见文案（原生菜单 + 启动失败），以及壳认得的界面语言。
//!
//! 为什么这些字符串不复用前端的 JSON：原生菜单由 Rust 在 webview 起来**之前**
//! 就建好了（macOS 的菜单栏一直在那儿），那时既没有 i18next 实例也没有页面。
//! 把翻译文件读进来解析属于把整套 i18n 运行时搬进壳里，而这里一共十几条词。
//! 代价写在这儿：**改菜单文案要改两处**——本文件与 `web/src/i18n/locales/`。
//! `tests/test_desktop_i18n.py` 看护两侧对得上：撤销/重做/导出这几条菜单与
//! 界面必须说同一个词，英文表里不许残留中文。
//!
//! 语言与文案是两回事：
//!   - **语言**（`Locale`）与前端同一份名单，十一门：一档 zh-CN / en-US，二档 ja-JP / ko-KR /
//!     zh-TW / es-ES / fr-FR / de-DE / pt-BR / ru-RU / it-IT（`web/src/i18n/locale.ts`）。壳必须
//!     认得每一门：`set_menu_locale` 认不出就报错、不写 `menu-locale`，下次启动落地 URL 就带不上
//!     `?lang=`，端口一换（ADR 0108）用户选的语言就丢了。
//!   - **文案**（`ShellText`）目前只有中、英两张表。二档第一期原生菜单与失败文案先用英文表
//!     （`text`），但选择照样记下、照样经 `?lang=` 交给前端和 splash / error 页。
//!
//! 语言从哪儿来（见 `read_locale`）：
//!   ① 上次前端报上来的那个，落在应用配置目录里的 `menu-locale`；
//!   ② 读不到（首启）就按**系统语言**——认得的十一门之一就用它（ja → ja-JP，菜单暂为英文、
//!     界面是日文），认不出的第三门语言 → en-US（与前端 `detectLocale` 同一条规则，审计 P1-02：
//!     非中文系统的第一屏菜单不该是简体中文）；
//!   ③ 连系统语言都取不到才落回 zh-CN。
//! 前端每次 i18n 就绪或用户切语言都会 invoke `set_menu_locale`，Rust 重建菜单
//! 并把新值写回文件，所以此后每一次启动都是用户实际用的那门语言。

use std::path::PathBuf;

/// 与 `web/src/i18n/locale.ts` 的 `SUPPORTED_LOCALES` 同一集合（一档两门 + 二档九门）。
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Locale {
    ZhCn,
    EnUs,
    JaJp,
    KoKr,
    ZhTw,
    EsEs,
    FrFr,
    DeDe,
    PtBr,
    RuRu,
    ItIt,
}

pub const DEFAULT_LOCALE: Locale = Locale::ZhCn;

impl Locale {
    /// BCP-47 标签，与前端 `Locale` 的字面量逐字相同（`menu-locale` 文件、`?lang=` 都写它）。
    pub fn tag(self) -> &'static str {
        match self {
            Locale::ZhCn => "zh-CN",
            Locale::EnUs => "en-US",
            Locale::JaJp => "ja-JP",
            Locale::KoKr => "ko-KR",
            Locale::ZhTw => "zh-TW",
            Locale::EsEs => "es-ES",
            Locale::FrFr => "fr-FR",
            Locale::DeDe => "de-DE",
            Locale::PtBr => "pt-BR",
            Locale::RuRu => "ru-RU",
            Locale::ItIt => "it-IT",
        }
    }
}

/// BCP-47 → 支持的语言。
///
/// **严格同源**：与 `web/src/i18n/locale.ts` 的 `normalizeLocale`、`src-tauri/shell/{splash,error,connect}.html`
/// 的 `pick()`、`engine/locales.py` 的 `normalize_ui_locale` 逐分支一致；向量表
/// `tests/golden/ui_locale_vectors.json` 两侧各读一遍（本文件单测 + `tests/test_desktop_i18n.py`）。
/// 规则：去首尾空白、小写、`_` → `-`、按 `-` 切开；主子标签 `zh`：任一段是 `hans` → zh-CN，
/// 否则任一段是 `hant` 或 `tw` / `hk` / `mo` → zh-TW，其余 zh-CN；`en` / `ja` / `ko` / `es` / `fr` /
/// `de` / `pt` / `ru` / `it` 各归一门（es-MX → es-ES、pt-PT → pt-BR），其余认不出（None）。
pub fn normalize(tag: &str) -> Option<Locale> {
    // `to_lowercase` 而不是 `to_ascii_lowercase`：与 JS `toLowerCase` / Python `lower` 同一套大小写映射
    let lower = tag.trim().to_lowercase().replace('_', "-");
    if lower.is_empty() {
        return None;
    }
    let parts: Vec<&str> = lower.split('-').collect();
    match parts[0] {
        "zh" => {
            if parts.contains(&"hans") {
                Some(Locale::ZhCn)
            } else if parts
                .iter()
                .any(|p| matches!(*p, "hant" | "tw" | "hk" | "mo"))
            {
                Some(Locale::ZhTw)
            } else {
                Some(Locale::ZhCn)
            }
        }
        "en" => Some(Locale::EnUs),
        "ja" => Some(Locale::JaJp),
        "ko" => Some(Locale::KoKr),
        "es" => Some(Locale::EsEs),
        "fr" => Some(Locale::FrFr),
        "de" => Some(Locale::DeDe),
        "pt" => Some(Locale::PtBr),
        "ru" => Some(Locale::RuRu),
        "it" => Some(Locale::ItIt),
        _ => None,
    }
}

/// 壳自己要说的话：原生菜单 + 起不来时那张页面。
/// 界面里的一切文案都在前端，这里只有「前端还没起来 / 根本起不来」的部分。
pub struct ShellText {
    pub app_about: &'static str,
    /// macOS 才有的应用菜单三项（隐藏 / 隐藏其他 / 退出 Tavotto）；别的平台上
    /// 退出在「文件」菜单里，这三条用不上。
    ///
    /// 与下面的 `quit` 是**同一条判据的两条边**：那一边早就标了
    /// `cfg_attr(target_os = "macos", allow(dead_code))`，这一边一直没标——
    /// 因为 `src-tauri` 的 clippy 在这个仓库里从来没跑过（`desktop-tauri.yml`
    /// 的 fmt/clippy 三连属于它的 `workerd` job，src-tauri 那条腿只有
    /// `cargo test`）。issue #275 把 clippy 接进 PR 档，第一次跑就撞上它。
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub app_hide: &'static str,
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub app_hide_others: &'static str,
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub app_show_all: &'static str,
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub app_quit: &'static str,
    /// 设置 / 检查更新：macOS 在应用菜单，别的平台分别在「文件」与「帮助」
    pub app_settings: &'static str,
    pub app_check_updates: &'static str,
    pub file: &'static str,
    pub file_open_project: &'static str,
    /// 「文件 → 连接远程实例…」与那个窗口的标题（ADR 0105）。`{port}` = 转发的本机端口
    pub file_connect_remote: &'static str,
    pub remote_window_title: &'static str,
    pub remote_window_connected_title: &'static str,
    pub file_save: &'static str,
    pub file_save_layout: &'static str,
    pub file_export: &'static str,
    pub file_close_window: &'static str,
    /// 非 macOS 才有的「文件 → 退出」；macOS 上退出在应用菜单里，这条用不上。
    #[cfg_attr(target_os = "macos", allow(dead_code))]
    pub quit: &'static str,
    pub edit: &'static str,
    pub edit_undo: &'static str,
    pub edit_redo: &'static str,
    pub edit_cut: &'static str,
    pub edit_copy: &'static str,
    pub edit_paste: &'static str,
    pub edit_select_all: &'static str,
    pub edit_duplicate: &'static str,
    pub edit_delete: &'static str,
    /// 「对齐与分布」子菜单；下面八条的措辞与属性页 `inspector:alignMode.*` 同一套
    pub edit_arrange: &'static str,
    pub align_left: &'static str,
    pub align_hcenter: &'static str,
    pub align_right: &'static str,
    pub align_top: &'static str,
    pub align_vcenter: &'static str,
    pub align_bottom: &'static str,
    pub align_hdist: &'static str,
    pub align_vdist: &'static str,
    pub view: &'static str,
    pub view_zoom_in: &'static str,
    pub view_zoom_out: &'static str,
    pub view_actual_size: &'static str,
    pub view_fit: &'static str,
    pub view_toggle_left: &'static str,
    pub view_toggle_right: &'static str,
    /// 全屏与「窗口」菜单只有 macOS 有（预定义角色在别的平台不支持 / 不合惯例）
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub view_fullscreen: &'static str,
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub window: &'static str,
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub window_minimize: &'static str,
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub window_zoom: &'static str,
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))]
    pub window_bring_all: &'static str,
    pub help: &'static str,
    pub help_shortcuts: &'static str,
    pub help_docs: &'static str,
    pub help_report_issue: &'static str,
    pub help_diagnostics: &'static str,
    pub about_comments: &'static str,
    /// 起窗口本身就失败时的那行字（比 sidecar 的报错更早）
    pub window_init_failed: &'static str,

    /* --- sidecar 起不来的几种说法。都会显示在 error.html 的报错框里 --- */
    /// `{path}` = 环境变量指到的路径
    /// 起 sidecar 之前那几步的失败（日志目录/日志文件/句柄/spawn/stdin）。
    /// 这些同样会显示在启动失败页上——最需要看懂的时候，不能是另一门语言。
    pub sidecar_log_dir_failed: &'static str,
    pub sidecar_log_open_failed: &'static str,
    pub sidecar_log_clone_failed: &'static str,
    pub sidecar_spawn_failed: &'static str,
    pub sidecar_stdin_missing: &'static str,
    pub sidecar_stdin_write_failed: &'static str,
    pub sidecar_exe_missing: &'static str,
    pub sidecar_not_found: &'static str,
    pub sidecar_handshake_no_port: &'static str,
    pub sidecar_start_failed: &'static str,
    /// `{status}` = 退出码，`{tail}` = 日志末尾（两者都是诊断信息，不翻译）
    pub sidecar_exited: &'static str,
    pub sidecar_timeout: &'static str,
}

const ZH: ShellText = ShellText {
    app_about: concat!("关于 ", env!("TAVOTTO_PRODUCT_NAME")),
    app_hide: concat!("隐藏 ", env!("TAVOTTO_PRODUCT_NAME")),
    app_hide_others: "隐藏其他",
    app_show_all: "全部显示",
    app_quit: concat!("退出 ", env!("TAVOTTO_PRODUCT_NAME")),
    app_settings: "设置…",
    app_check_updates: "检查更新…",
    file: "文件",
    file_open_project: "打开项目…",
    file_connect_remote: "连接远程实例…",
    remote_window_title: concat!(env!("TAVOTTO_PRODUCT_NAME"), " — 连接远程实例"),
    remote_window_connected_title: concat!(
        env!("TAVOTTO_PRODUCT_NAME"),
        " — 远程实例（127.0.0.1:{port}）"
    ),
    file_save: "给这一版起名字…",
    file_save_layout: "另存为新排版…",
    file_export: "导出…",
    file_close_window: "关闭窗口",
    quit: "退出",
    edit: "编辑",
    edit_undo: "撤销",
    edit_redo: "重做",
    edit_cut: "剪切",
    edit_copy: "复制",
    edit_paste: "粘贴",
    edit_select_all: "全选",
    edit_duplicate: "创建副本",
    edit_delete: "删除",
    edit_arrange: "对齐与分布",
    align_left: "左对齐",
    align_hcenter: "水平居中",
    align_right: "右对齐",
    align_top: "顶对齐",
    align_vcenter: "垂直居中",
    align_bottom: "底对齐",
    align_hdist: "水平等距",
    align_vdist: "垂直等距",
    view: "显示",
    view_zoom_in: "放大",
    view_zoom_out: "缩小",
    view_actual_size: "实际大小",
    view_fit: "适应画布",
    view_toggle_left: "显示/隐藏左栏",
    view_toggle_right: "显示/隐藏右栏",
    view_fullscreen: "进入全屏幕",
    window: "窗口",
    window_minimize: "最小化",
    window_zoom: "缩放",
    window_bring_all: "前置全部窗口",
    help: "帮助",
    help_shortcuts: "快捷键帮助",
    help_docs: "使用文档",
    help_report_issue: "报告问题…",
    help_diagnostics: "导出诊断包…",
    about_comments: "论文 Figure 排版 + 参数化图表编辑",
    window_init_failed: "无法初始化窗口",
    sidecar_log_dir_failed: "无法创建日志目录 {path}：{err}",
    sidecar_log_open_failed: "无法打开日志文件 {path}：{err}",
    sidecar_log_clone_failed: "无法复制日志句柄：{err}",
    sidecar_spawn_failed: "无法启动渲染服务 {path}：{err}",
    sidecar_stdin_missing: "无法获取 sidecar stdin",
    sidecar_stdin_write_failed: "无法写入启动凭据：{err}",
    sidecar_exe_missing: "TAVOTTO_SIDECAR_EXE 指向的文件不存在：{path}",
    sidecar_not_found: concat!(
        "找不到 ",
        env!("TAVOTTO_PRODUCT_NAME"),
        " 渲染服务，请重新安装。"
    ),
    sidecar_handshake_no_port: "握手数据缺少端口",
    sidecar_start_failed: "无法启动渲染服务",
    sidecar_exited: "渲染服务提前退出（{status}）。日志末尾：\n{tail}",
    sidecar_timeout: "渲染服务 60 秒内未就绪",
};

const EN: ShellText = ShellText {
    app_about: concat!("About ", env!("TAVOTTO_PRODUCT_NAME")),
    app_hide: concat!("Hide ", env!("TAVOTTO_PRODUCT_NAME")),
    app_hide_others: "Hide Others",
    app_show_all: "Show All",
    app_quit: concat!("Quit ", env!("TAVOTTO_PRODUCT_NAME")),
    app_settings: "Settings…",
    app_check_updates: "Check for Updates…",
    file: "File",
    file_open_project: "Open Project…",
    file_connect_remote: "Connect to Remote Instance…",
    remote_window_title: concat!(
        env!("TAVOTTO_PRODUCT_NAME"),
        " — Connect to Remote Instance"
    ),
    remote_window_connected_title: concat!(
        env!("TAVOTTO_PRODUCT_NAME"),
        " — Remote Instance (127.0.0.1:{port})"
    ),
    file_save: "Name This Version…",
    file_save_layout: "Save Layout As…",
    file_export: "Export…",
    file_close_window: "Close Window",
    quit: "Quit",
    edit: "Edit",
    edit_undo: "Undo",
    edit_redo: "Redo",
    edit_cut: "Cut",
    edit_copy: "Copy",
    edit_paste: "Paste",
    edit_select_all: "Select All",
    edit_duplicate: "Duplicate",
    edit_delete: "Delete",
    edit_arrange: "Align and Distribute",
    align_left: "Align Left",
    align_hcenter: "Center Horizontally",
    align_right: "Align Right",
    align_top: "Align Top",
    align_vcenter: "Center Vertically",
    align_bottom: "Align Bottom",
    align_hdist: "Distribute Horizontally",
    align_vdist: "Distribute Vertically",
    view: "View",
    view_zoom_in: "Zoom In",
    view_zoom_out: "Zoom Out",
    view_actual_size: "Actual Size",
    view_fit: "Fit Canvas",
    view_toggle_left: "Show/Hide Left Panel",
    view_toggle_right: "Show/Hide Right Panel",
    view_fullscreen: "Enter Full Screen",
    window: "Window",
    window_minimize: "Minimize",
    window_zoom: "Zoom",
    window_bring_all: "Bring All to Front",
    help: "Help",
    help_shortcuts: "Keyboard Shortcuts",
    help_docs: "Documentation",
    help_report_issue: "Report an Issue…",
    help_diagnostics: "Export Diagnostics…",
    about_comments: "Figure layout and parametric plot editing for papers",
    window_init_failed: "Couldn't initialize the window.",
    sidecar_log_dir_failed: "Couldn't create the log directory {path}: {err}",
    sidecar_log_open_failed: "Couldn't open the log file {path}: {err}",
    sidecar_log_clone_failed: "Couldn't duplicate the log handle: {err}",
    sidecar_spawn_failed: "Couldn't start the render service {path}: {err}",
    sidecar_stdin_missing: "Couldn't get the sidecar's stdin.",
    sidecar_stdin_write_failed: "Couldn't write the startup credentials: {err}",
    sidecar_exe_missing: "TAVOTTO_SIDECAR_EXE points at a file that doesn't exist: {path}",
    sidecar_not_found: concat!(
        "Can't find the ",
        env!("TAVOTTO_PRODUCT_NAME"),
        " render service—try reinstalling ",
        env!("TAVOTTO_PRODUCT_NAME"),
        "."
    ),
    sidecar_handshake_no_port: "The handshake data has no port",
    sidecar_start_failed: "Couldn't start the render service.",
    sidecar_exited: "The render service exited early ({status}). End of the log:\n{tail}",
    sidecar_timeout: "The render service didn't become ready in 60s.",
};

/// 语言 → 壳的文案表。
///
/// 二档九门第一期没有自己的表，原生菜单与失败文案用英文（繁体中文也是：简体表会把繁体用户
/// 的菜单写成另一种字形，英文至少不会认错字）。**逐个列出、不写 `_`**：将来给某一门补表时，
/// 编译器会把这里点出来，而不是让它悄悄继续落英文。
pub fn text(locale: Locale) -> &'static ShellText {
    match locale {
        Locale::ZhCn => &ZH,
        Locale::EnUs
        | Locale::JaJp
        | Locale::KoKr
        | Locale::ZhTw
        | Locale::EsEs
        | Locale::FrFr
        | Locale::DeDe
        | Locale::PtBr
        | Locale::RuRu
        | Locale::ItIt => &EN,
    }
}

/// 记住上次语言的小文件。放应用配置目录（与 window-state 插件同一处），
/// **不进项目数据**：它是这台机器上这个人的偏好。
pub fn locale_file(config_dir: Option<PathBuf>) -> Option<PathBuf> {
    config_dir.map(|d| d.join("menu-locale"))
}

/// 记下来的语言，外加**它是不是用户亲手选的**。
///
/// 这个区分不是洁癖：前端在 i18n 就绪时会把**当前生效**的语言报上来给菜单
/// 用，那一次可能只是「跟随系统」的结果。桌面模式下 sidecar 优先绑上次记住的
/// 端口（ADR 0108），但端口被占时本次仍会换一个，而端口是 Web Storage origin 的
/// 一部分——那一次前端的 `localStorage` 偏好读不到，壳记的这份不随 origin 走。
/// 两种来源混在一起的话，我们没法回答「用户到底选过没有」，也就没法把
/// 「手动选择 > 系统语言」这条优先级还给桌面版。
pub struct StoredLocale {
    pub locale: Locale,
    pub explicit: bool,
}

/// 文件格式：第一行是语言标签，第二行有 `explicit` 就表示是用户亲手选的。
/// 0.7.0 写下的单行文件当成「非显式」——那是安全的一侧（顶多退回系统语言）。
pub fn read_stored(path: Option<PathBuf>) -> Option<StoredLocale> {
    let text = path.and_then(|p| std::fs::read_to_string(p).ok())?;
    let mut lines = text.lines();
    let locale = normalize(lines.next().unwrap_or(""))?;
    let explicit = lines.any(|l| l.trim() == "explicit");
    Some(StoredLocale { locale, explicit })
}

/// 首启（没有存储偏好）的档位：系统语言是十一门之一就用它（ja → ja-JP：菜单暂为英文，
/// 界面是日文）；是我们不支持的第三门语言就退英文（对 nl/sv 用户英文比简体中文近）；
/// 连系统语言都取不到（极少见）才落回 zh-CN。与 `web/src/i18n/locale.ts` 的 `detectLocale`
/// 同一条规则——两侧分叉的表现是「菜单一种语言、界面另一种」。
pub fn initial_from_tag(tag: Option<&str>) -> Locale {
    match tag {
        Some(t) if !t.trim().is_empty() => normalize(t).unwrap_or(Locale::EnUs),
        _ => DEFAULT_LOCALE,
    }
}

pub fn read_locale(path: Option<PathBuf>) -> Locale {
    read_stored(path)
        .map(|s| s.locale)
        .unwrap_or_else(|| initial_from_tag(sys_locale::get_locale().as_deref()))
}

pub fn write_locale(path: Option<PathBuf>, locale: Locale, explicit: bool) {
    let Some(path) = path else { return };
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let body = if explicit {
        format!("{}\nexplicit\n", locale.tag())
    } else {
        format!("{}\n", locale.tag())
    };
    // 写不进去只影响下次启动的头一秒（菜单先是默认语言，前端一报就换过来），
    // 不值得打断任何事情。
    let _ = std::fs::write(path, body);
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 十一门，与前端 `SUPPORTED_LOCALES` 同序。
    const ALL: [Locale; 11] = [
        Locale::ZhCn,
        Locale::EnUs,
        Locale::JaJp,
        Locale::KoKr,
        Locale::ZhTw,
        Locale::EsEs,
        Locale::FrFr,
        Locale::DeDe,
        Locale::PtBr,
        Locale::RuRu,
        Locale::ItIt,
    ];

    #[test]
    fn normalize_matches_the_frontend_rules() {
        for tag in [
            "zh",
            "zh-CN",
            "zh-Hans",
            "zh-Hans-CN",
            "zh-Hans-HK",
            "zh-SG",
            " ZH-cn ",
        ] {
            assert_eq!(normalize(tag), Some(Locale::ZhCn), "{tag}");
        }
        for tag in ["zh_TW", "zh-HK", "zh-MO", "zh-Hant", "zh-Hant-CN"] {
            assert_eq!(normalize(tag), Some(Locale::ZhTw), "{tag}");
        }
        for tag in ["en", "en-US", "en-GB", "EN_us"] {
            assert_eq!(normalize(tag), Some(Locale::EnUs), "{tag}");
        }
        assert_eq!(normalize("ja"), Some(Locale::JaJp));
        assert_eq!(normalize("es-419"), Some(Locale::EsEs));
        assert_eq!(normalize("pt-PT"), Some(Locale::PtBr));
        for tag in ["nl-NL", "sv", "", "   ", "klingon", "jp", "-ja"] {
            assert_eq!(normalize(tag), None, "{tag}");
        }
    }

    /// 与前端 / 后端 / 壳页面同一份向量（`tests/golden/ui_locale_vectors.json`）：
    /// 两侧各自与它比，不读对方源码。
    #[test]
    fn normalize_agrees_with_the_golden_vectors() {
        let golden: serde_json::Value =
            serde_json::from_str(include_str!("../../tests/golden/ui_locale_vectors.json"))
                .unwrap();
        let vectors = golden["vectors"].as_array().unwrap();
        assert!(vectors.len() > 30, "向量表被截短了");
        for v in vectors {
            let tag = v[0].as_str().unwrap();
            let want = v[1].as_str();
            assert_eq!(normalize(tag).map(Locale::tag), want, "{tag:?}");
        }
        let locales: Vec<&str> = golden["locales"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| t.as_str().unwrap())
            .collect();
        assert_eq!(
            locales,
            ALL.map(Locale::tag),
            "壳的语言名单与 golden 不一致"
        );
    }

    /// 每一门的标签都能原样认回来：`set_menu_locale(tag)` 与 `menu-locale` 文件靠它。
    /// 漏了这一条的表现：前端选了日文，壳报错、不落盘，下次启动换端口后语言丢失。
    #[test]
    fn every_locale_tag_round_trips() {
        for l in ALL {
            assert_eq!(normalize(l.tag()), Some(l), "{}", l.tag());
        }
    }

    /// 二档的选择要真的落盘，且下次启动读得回来、仍算「亲手选的」。
    #[test]
    fn second_tier_choice_is_remembered() {
        let dir = std::env::temp_dir().join(format!(
            "tavotto-i18n-test-{}-{}",
            std::process::id(),
            line!()
        ));
        let _ = std::fs::remove_dir_all(&dir);
        let file = locale_file(Some(dir.clone()));
        for l in ALL {
            write_locale(file.clone(), l, true);
            let got = read_stored(file.clone()).expect("写进去的读不回来");
            assert_eq!(got.locale, l);
            assert!(got.explicit);
            assert_eq!(read_locale(file.clone()), l);
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// 二档第一期：原生菜单与失败文案用英文表；简体中文只给 zh-CN（繁体也不拿简体表）。
    #[test]
    fn second_tier_uses_the_english_table_for_now() {
        // `ZH` / `EN` 是 const，取址不保证同一处，按文案比而不是按指针比
        for l in ALL {
            let (got, want) = (text(l), if l == Locale::ZhCn { &ZH } else { &EN });
            for (g, w) in [
                (got.file, want.file),
                (got.edit_undo, want.edit_undo),
                (got.help, want.help),
                (got.sidecar_start_failed, want.sidecar_start_failed),
            ] {
                assert_eq!(g, w, "{}", l.tag());
            }
        }
    }

    #[test]
    fn first_run_follows_the_system_language() {
        // 与前端 detectLocale 同一条规则（审计 P1-02）
        assert_eq!(initial_from_tag(Some("zh-CN")), Locale::ZhCn);
        assert_eq!(initial_from_tag(Some("zh-TW")), Locale::ZhTw);
        assert_eq!(initial_from_tag(Some("zh-Hant-HK")), Locale::ZhTw);
        assert_eq!(initial_from_tag(Some("en-GB")), Locale::EnUs);
        // 十一门里的系统语言直接用它（菜单暂为英文，界面是那门语言）
        for (sys, want) in [
            ("ja-JP", Locale::JaJp),
            ("ko_KR", Locale::KoKr),
            ("es-MX", Locale::EsEs),
            ("fr-FR", Locale::FrFr),
            ("de-DE", Locale::DeDe),
            ("pt-PT", Locale::PtBr),
            ("ru-RU", Locale::RuRu),
            ("it-IT", Locale::ItIt),
        ] {
            assert_eq!(initial_from_tag(Some(sys)), want, "{sys}");
        }
        // 认不出的第三门语言退英文
        for other in ["nl-NL", "sv-SE", "pl", "tr-TR"] {
            assert_eq!(initial_from_tag(Some(other)), Locale::EnUs, "{other}");
        }
        // 连系统语言都取不到才落回默认档
        assert_eq!(initial_from_tag(None), Locale::ZhCn);
        assert_eq!(initial_from_tag(Some("  ")), Locale::ZhCn);
        assert_eq!(DEFAULT_LOCALE, Locale::ZhCn);
    }

    /// 两套文案的字段必须都填了——漏一条的表现是菜单里出现一个空词条。
    #[test]
    fn every_menu_string_is_present_in_both_languages() {
        for t in [&ZH, &EN] {
            for s in [
                t.app_about,
                t.app_hide,
                t.app_hide_others,
                t.app_quit,
                t.file,
                t.file_open_project,
                t.file_connect_remote,
                t.remote_window_title,
                t.remote_window_connected_title,
                t.file_export,
                t.quit,
                t.edit,
                t.edit_undo,
                t.edit_redo,
                t.edit_cut,
                t.edit_copy,
                t.edit_paste,
                t.edit_select_all,
                t.help,
                t.app_show_all,
                t.app_settings,
                t.app_check_updates,
                t.file_save,
                t.file_save_layout,
                t.file_close_window,
                t.edit_duplicate,
                t.edit_delete,
                t.edit_arrange,
                t.align_left,
                t.align_hcenter,
                t.align_right,
                t.align_top,
                t.align_vcenter,
                t.align_bottom,
                t.align_hdist,
                t.align_vdist,
                t.view,
                t.view_zoom_in,
                t.view_zoom_out,
                t.view_actual_size,
                t.view_fit,
                t.view_toggle_left,
                t.view_toggle_right,
                t.view_fullscreen,
                t.window,
                t.window_minimize,
                t.window_zoom,
                t.window_bring_all,
                t.help_shortcuts,
                t.help_docs,
                t.help_report_issue,
                t.help_diagnostics,
                t.about_comments,
                t.window_init_failed,
                t.sidecar_log_dir_failed,
                t.sidecar_log_open_failed,
                t.sidecar_log_clone_failed,
                t.sidecar_spawn_failed,
                t.sidecar_stdin_missing,
                t.sidecar_stdin_write_failed,
                t.sidecar_exe_missing,
                t.sidecar_not_found,
                t.sidecar_handshake_no_port,
                t.sidecar_start_failed,
                t.sidecar_exited,
                t.sidecar_timeout,
            ] {
                assert!(!s.trim().is_empty());
            }
        }
    }

    /// `sidecar.rs` 里**一句用户可见的中文都不许有**。
    ///
    /// 逐条往 `ShellText` 里加字段这件事很容易漏：#10 把握手与超时那几条翻
    /// 了，紧挨着的日志目录、日志文件、句柄复制、spawn、stdin 五条却还在
    /// 原地 `format!("无法…")` 拼中文——而它们最终都会作为 `msg` 送到那张
    /// **已经翻成英文**的启动失败页上，于是选了英文的用户在最需要看懂的
    /// 时候读到一句中文（杀毒软件拦了可执行文件、日志目录不可写，正是这类）。
    /// 所以这里不数字段，直接扫源码。
    ///
    /// **只扫 `sidecar.rs`**：`Sidecar::start` 的 `Result<_, String>` 是唯一
    /// 一条「错误原文直接显示给用户」的链路。`main.rs` 里 `reveal_export` /
    /// `set_menu_locale` 的 `Err(String)` 全被前端 `catch { return false }`
    /// 吞掉并走回退（`web/src/lib/desktop.ts`），一个字都不会显示——把它们
    /// 也算进来只会逼人为看不见的字符串编两份文案。这条边界哪天变了
    /// （前端开始显示 invoke 的失败原文），这里要跟着扩。
    #[test]
    fn sidecar_errors_are_never_hardcoded_chinese() {
        let src = include_str!("sidecar.rs");
        for (i, line) in src.lines().enumerate() {
            let code = line.trim_start();
            if code.starts_with("//") {
                continue; // 注释里的中文是写给我们自己看的
            }
            let code = code.split("//").next().unwrap_or("");
            assert!(
                !code.chars().any(|c| ('\u{4e00}'..='\u{9fff}').contains(&c)),
                "sidecar.rs:{} 有中文字面量，用户可见文案必须收进 i18n.rs：{code}",
                i + 1
            );
        }
    }

    /// 英文菜单里不该残留汉字（漏改一条时最典型的样子）。
    #[test]
    fn english_menu_has_no_cjk() {
        for s in [
            EN.app_about,
            EN.app_hide,
            EN.app_hide_others,
            EN.app_quit,
            EN.file,
            EN.file_open_project,
            EN.file_connect_remote,
            EN.remote_window_title,
            EN.remote_window_connected_title,
            EN.file_export,
            EN.quit,
            EN.edit,
            EN.edit_undo,
            EN.edit_redo,
            EN.edit_cut,
            EN.edit_copy,
            EN.edit_paste,
            EN.edit_select_all,
            EN.help,
            EN.app_show_all,
            EN.app_settings,
            EN.app_check_updates,
            EN.file_save,
            EN.file_save_layout,
            EN.file_close_window,
            EN.edit_duplicate,
            EN.edit_delete,
            EN.edit_arrange,
            EN.align_left,
            EN.align_hcenter,
            EN.align_right,
            EN.align_top,
            EN.align_vcenter,
            EN.align_bottom,
            EN.align_hdist,
            EN.align_vdist,
            EN.view,
            EN.view_zoom_in,
            EN.view_zoom_out,
            EN.view_actual_size,
            EN.view_fit,
            EN.view_toggle_left,
            EN.view_toggle_right,
            EN.view_fullscreen,
            EN.window,
            EN.window_minimize,
            EN.window_zoom,
            EN.window_bring_all,
            EN.help_shortcuts,
            EN.help_docs,
            EN.help_report_issue,
            EN.help_diagnostics,
            EN.about_comments,
            EN.window_init_failed,
            EN.sidecar_log_dir_failed,
            EN.sidecar_log_open_failed,
            EN.sidecar_log_clone_failed,
            EN.sidecar_spawn_failed,
            EN.sidecar_stdin_missing,
            EN.sidecar_stdin_write_failed,
            EN.sidecar_exe_missing,
            EN.sidecar_not_found,
            EN.sidecar_handshake_no_port,
            EN.sidecar_start_failed,
            EN.sidecar_exited,
            EN.sidecar_timeout,
        ] {
            assert!(
                !s.chars().any(|c| ('\u{4e00}'..='\u{9fff}').contains(&c)),
                "英文菜单里还留着中文：{s}"
            );
        }
    }
}
