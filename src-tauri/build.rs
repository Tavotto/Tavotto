/// 品牌常量的唯一出处是 `web/src/lib/brand.ts`（与 `engine/brand.py` 同源）。壳要在
/// webview 起来之前建菜单、给窗口起标题，运行时读不到它，于是在这里编译期读出来注入
/// `TAVOTTO_REPO_URL` / `TAVOTTO_WEBSITE_URL` / `TAVOTTO_PRODUCT_NAME`——壳里不再有第二处手写的地址与产品名。
/// `TAVOTTO_DIST_NAME`（PyPI 包名 = 命令行名，`pip install -U …` / `… --no-browser`）
/// 只在 `engine/brand.py` 里有，从那里读。读不到就让构建失败：一个空的地址或产品名比
/// 编译不过更难发现。
fn brand_const(path: &str, decl: &str, quote: char) -> String {
    println!("cargo:rerun-if-changed={path}");
    let src = std::fs::read_to_string(path).unwrap_or_else(|e| panic!("读不到 {path}：{e}"));
    let value = src
        .lines()
        .find_map(|l| l.strip_prefix(decl)?.split(quote).next())
        .unwrap_or_else(|| panic!("{path} 里没有 `{decl}…{quote}` 这一行"));
    assert!(!value.trim().is_empty(), "{path} 的 `{decl}` 是空的");
    value.to_string()
}

// Discover only the interpreter actually shipped with the Windows service.
// The optional worker runtime has its own Python. The two can be different.
fn packaged_python_dll(dir: &std::path::Path) -> Option<String> {
    let mut names = std::fs::read_dir(dir).ok()?.flatten().filter_map(|entry| {
        let name = entry.file_name().to_str()?.to_ascii_lowercase();
        let version = name.strip_prefix("python3")?.strip_suffix(".dll")?;
        let minor = version.strip_suffix('t').unwrap_or(version);
        (!minor.is_empty() && minor.bytes().all(|c| c.is_ascii_digit())).then_some(name)
    });
    let first = names.next()?;
    names.next().is_none().then_some(first)
}

/// 产品通道（ADR 0234）：看 Tauri CLI 合并好的配置里的应用标识（`TAURI_CONFIG`，由 `--config tauri.beta.conf.json` 带来），
/// 它就是装到用户机器上的那个标识，不另立开关。只有与 `engine/brand.py` 的测试版标识逐字相同才算测试版；
/// 没叠配置（`cargo test`、正式构建）一律正式版。通道从此编进二进制，运行时没有任何办法切换。
fn is_beta(beta_id: &str) -> bool {
    overlay("identifier").as_deref() == Some(beta_id)
}

/// Tauri CLI 合并好的叠加配置里的一个顶层字符串；没叠配置 / 没有这一项 = `None`。
fn overlay(key: &str) -> Option<String> {
    println!("cargo:rerun-if-env-changed=TAURI_CONFIG");
    let raw = std::env::var("TAURI_CONFIG").ok()?;
    let conf: serde_json::Value =
        serde_json::from_str(&raw).unwrap_or_else(|e| panic!("TAURI_CONFIG 不是 JSON：{e}"));
    conf.get(key)?.as_str().map(str::to_string)
}

fn inject_brand() {
    const BRAND_TS: &str = "../web/src/lib/brand.ts";
    const BRAND_PY: &str = "../src/tavotto/engine/brand.py";
    let url = brand_const(BRAND_TS, "export const REPO_URL = '", '\'');
    assert!(
        url.starts_with("https://"),
        "{BRAND_TS} 的 REPO_URL 不像地址：{url}"
    );
    println!("cargo:rustc-env=TAVOTTO_REPO_URL={url}");
    let site = brand_const(BRAND_TS, "export const WEBSITE_URL = '", '\'');
    assert!(
        site.starts_with("https://"),
        "{BRAND_TS} 的 WEBSITE_URL 不像地址：{site}"
    );
    println!("cargo:rustc-env=TAVOTTO_WEBSITE_URL={site}");
    let product = brand_const(BRAND_TS, "export const PRODUCT_NAME = '", '\'');
    println!("cargo:rustc-env=TAVOTTO_PRODUCT_NAME={product}");
    let beta = is_beta(&brand_const(BRAND_PY, "DESKTOP_BUNDLE_ID_BETA = \"", '"'));
    let channel = if beta { "beta" } else { "stable" };
    println!("cargo:rustc-env=TAVOTTO_CHANNEL={channel}");
    // 应用自己的版本：测试版构建把 `X.Y.Z-beta.N` 写进叠加配置（scripts/ci/beta_release.py），引擎靠它显示
    let version = overlay("version").unwrap_or_else(|| std::env::var("CARGO_PKG_VERSION").unwrap());
    println!("cargo:rustc-env=TAVOTTO_APP_VERSION={version}");
    let id_key = if beta {
        "DESKTOP_BUNDLE_ID_BETA = \""
    } else {
        "DESKTOP_BUNDLE_ID_STABLE = \""
    };
    println!(
        "cargo:rustc-env=TAVOTTO_BUNDLE_ID={}",
        brand_const(BRAND_PY, id_key, '"')
    );
    // 应用自己的名字（菜单、关于、窗口标题、可执行文件名）；文案里的产品名仍用 TAVOTTO_PRODUCT_NAME
    let display = if beta {
        brand_const(BRAND_PY, "DISPLAY_NAME_BETA = \"", '"')
    } else {
        product.clone()
    };
    println!("cargo:rustc-env=TAVOTTO_DISPLAY_NAME={display}");
    // Re-evaluate when PyInstaller replaces the bundle. Source-only builds
    // need no DLL. Never make a user's startup enumerate the install tree.
    let mut dll = None;
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        let bundle = std::path::Path::new("../dist").join(&product);
        println!(
            "cargo:rerun-if-changed={}",
            bundle.join("install-files.txt").display()
        );
        dll = packaged_python_dll(&bundle.join("_internal"));
    }
    println!(
        "cargo:rustc-env=TAVOTTO_SERVICE_PYTHON_DLL={}",
        dll.unwrap_or_default()
    );
    let dist = brand_const(BRAND_PY, "DIST_NAME = \"", '"');
    println!("cargo:rustc-env=TAVOTTO_DIST_NAME={dist}");
}

fn main() {
    inject_brand();
    // Tauri 2 的 ACL 对**应用自定义命令**同样生效：不在这里声明，build 就不会
    // 生成 `allow-reveal-export` 权限，capability 也就无从允许它——前端 invoke
    // 会被静默拒绝（导出对话框「在文件管理器中显示」点了没反应就是这么来的）。
    // 新增 #[tauri::command] 时必须同步三处：这里、capabilities/ 里给它的那个窗口（main.json = 主窗口，remote*.json = 远程实例窗口）、
    // main.rs 的 generate_handler。
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&[
            "reveal_export",
            "reveal_project_dir",
            "set_menu_locale",
            "codex_integration",
            "host_integration",
            "arm_close_guard",
            "resolve_close_request",
            "arm_quit_guard",
            "resolve_quit_request",
            "native_file_drop",
            "connect_remote",
            "desktop_update_check",
            "desktop_update_install",
            "desktop_update_download",
            "desktop_update_notes",
            "show_app_menu",
            "take_previous_exit",
            "take_pending_activate",
            "current_engine_exit",
            "current_fullscreen",
            "screen_ppi",
            "set_ui_scale",
            "restart_engine",
            "rescue_status",
            "rescue_retry",
            "rescue_update_check",
            "rescue_update_install",
            "rescue_reinstall",
            "rescue_diag_preview",
            "rescue_diag_send",
            "rescue_diag_save",
            "page_failed_reload",
            "page_failed_restart",
        ]),
    ))
    .expect("failed to run tauri-build");
}
