//! 主窗口 WebView2 的导航与进程事件，接到 `page_failure` 的状态机。
//!
//! 只旁听，不改 wry 自己的处理器。`NavigationStarting` / `NavigationCompleted` 只报主框架（子框架另有
//! `FrameNavigation*`）；完成事件不带地址，所以在开始事件里认出应用页、记下导航号，完成时按号对。

use tauri::Manager;
use webview2_com::Microsoft::Web::WebView2::Win32::*;
use webview2_com::{
    take_pwstr, NavigationCompletedEventHandler, NavigationStartingEventHandler,
    ProcessFailedEventHandler,
};
use windows::core::{BOOL, PWSTR};

use crate::page_failure::{self, PageState};

/// `COREWEBVIEW2_WEB_ERROR_STATUS` 的稳定名字（写日志用的闭集）。
fn web_error(status: COREWEBVIEW2_WEB_ERROR_STATUS) -> &'static str {
    match status {
        COREWEBVIEW2_WEB_ERROR_STATUS_CERTIFICATE_COMMON_NAME_IS_INCORRECT => {
            "certificate_common_name_is_incorrect"
        }
        COREWEBVIEW2_WEB_ERROR_STATUS_CERTIFICATE_EXPIRED => "certificate_expired",
        COREWEBVIEW2_WEB_ERROR_STATUS_CLIENT_CERTIFICATE_CONTAINS_ERRORS => {
            "client_certificate_contains_errors"
        }
        COREWEBVIEW2_WEB_ERROR_STATUS_CERTIFICATE_REVOKED => "certificate_revoked",
        COREWEBVIEW2_WEB_ERROR_STATUS_CERTIFICATE_IS_INVALID => "certificate_is_invalid",
        COREWEBVIEW2_WEB_ERROR_STATUS_SERVER_UNREACHABLE => "server_unreachable",
        COREWEBVIEW2_WEB_ERROR_STATUS_TIMEOUT => "timeout",
        COREWEBVIEW2_WEB_ERROR_STATUS_ERROR_HTTP_INVALID_SERVER_RESPONSE => {
            "error_http_invalid_server_response"
        }
        COREWEBVIEW2_WEB_ERROR_STATUS_CONNECTION_ABORTED => "connection_aborted",
        COREWEBVIEW2_WEB_ERROR_STATUS_CONNECTION_RESET => "connection_reset",
        COREWEBVIEW2_WEB_ERROR_STATUS_DISCONNECTED => "disconnected",
        COREWEBVIEW2_WEB_ERROR_STATUS_CANNOT_CONNECT => "cannot_connect",
        COREWEBVIEW2_WEB_ERROR_STATUS_HOST_NAME_NOT_RESOLVED => "host_name_not_resolved",
        COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED => "operation_canceled",
        COREWEBVIEW2_WEB_ERROR_STATUS_REDIRECT_FAILED => "redirect_failed",
        COREWEBVIEW2_WEB_ERROR_STATUS_UNEXPECTED_ERROR => "unexpected_error",
        COREWEBVIEW2_WEB_ERROR_STATUS_VALID_AUTHENTICATION_CREDENTIALS_REQUIRED => {
            "valid_authentication_credentials_required"
        }
        COREWEBVIEW2_WEB_ERROR_STATUS_VALID_PROXY_AUTHENTICATION_REQUIRED => {
            "valid_proxy_authentication_required"
        }
        _ => "unknown",
    }
}

/// 装上三个旁听。`controller` 是 `PlatformWebview::controller()`；拿不到 CoreWebView2 或注册失败就不装，
/// 行为退回没有这一页的时候。每个窗口建成时调一次。
pub fn install(controller: ICoreWebView2Controller, app: tauri::AppHandle) {
    unsafe {
        let Ok(webview) = controller.CoreWebView2() else {
            return;
        };
        let mut token = 0i64;
        let handle = app.clone();
        let _ = webview.add_NavigationStarting(
            &NavigationStartingEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut uri = PWSTR::null();
                args.Uri(&mut uri)?;
                let state = handle.state::<PageState>();
                if state.is_app_page(&take_pwstr(uri)) {
                    let mut id = 0u64;
                    args.NavigationId(&mut id)?;
                    state.started(id);
                }
                Ok(())
            })),
            &mut token,
        );
        let handle = app.clone();
        let _ = webview.add_NavigationCompleted(
            &NavigationCompletedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut id = 0u64;
                args.NavigationId(&mut id)?;
                let mut ok = BOOL::default();
                args.IsSuccess(&mut ok)?;
                let mut status = COREWEBVIEW2_WEB_ERROR_STATUS_UNKNOWN;
                args.WebErrorStatus(&mut status)?;
                let failed = (!ok.as_bool())
                    .then_some(status == COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED);
                page_failure::on_completed(&handle, id, failed, web_error(status));
                Ok(())
            })),
            &mut token,
        );
        let _ = webview.add_ProcessFailed(
            &ProcessFailedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else { return Ok(()) };
                let mut kind = COREWEBVIEW2_PROCESS_FAILED_KIND::default();
                args.ProcessFailedKind(&mut kind)?;
                // 无响应不是退出（会自己恢复，也会反复报）；GPU / 工具进程由 WebView2 自己重建
                match kind {
                    COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED => {
                        page_failure::on_process_gone(&app, "render_process_exited");
                    }
                    COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED => {
                        page_failure::on_browser_gone(&app);
                    }
                    _ => {}
                }
                Ok(())
            })),
            &mut token,
        );
    }
}
