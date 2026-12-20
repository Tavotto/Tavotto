//! `tavotto://activate?code=TVK-XXXX-XXXX-XXXX` 链接的取码（ADR 0242）。
//!
//! 纯函数、跨平台、不碰窗口：到达路径（Windows 的 argv / macOS 的 `RunEvent::Opened`）与「入槽 + 提醒前端」在 `main.rs`。
//! 规则：只认 scheme `tavotto` + host `activate` 这一个动作；`code` 必须是 `TVK-` + 三段、每段 4 位字母数字（统一转大写），
//! 其余（别的动作 / 多余路径 / 用户信息 / 端口 / 缺码 / 重复码 / 形状不对）整条丢弃；除 `code` 外的参数与片段一概忽略。
//! **与 `web/src/lib/activateLink.ts::parseActivateCode` 严格同源**，两侧同读 `tests/golden/activate_link_vectors.json`。
//! 码是凭据：本模块不记日志、不进错误信息。

use url::Url;

/// 链接 scheme。与 `windows/installer.nsi` 的注册表项、`Info.plist` 的 `CFBundleURLSchemes` 同值。
pub const SCHEME: &str = "tavotto";
/// 唯一接受的动作（URL 的 host）。
const ACTION: &str = "activate";

/// 激活码的规整形：`TVK-XXXX-XXXX-XXXX`（大写字母数字）。形状不对返回 `None`。
fn canonical_code(raw: &str) -> Option<String> {
    let up = raw.to_ascii_uppercase();
    let parts: Vec<&str> = up.split('-').collect();
    let shaped = parts.len() == 4
        && parts[0] == "TVK"
        && parts[1..].iter().all(|p| {
            p.len() == 4
                && p.bytes()
                    .all(|b| b.is_ascii_digit() || b.is_ascii_uppercase())
        });
    shaped.then_some(up)
}

/// 一条 `tavotto://activate?code=…` 链接里的激活码；任何不合规都是 `None`。
pub fn parse_activate_url(input: &str) -> Option<String> {
    let url = Url::parse(input.trim()).ok()?;
    if url.scheme() != SCHEME
        || url.host_str().map(str::to_ascii_lowercase).as_deref() != Some(ACTION)
        || !url.username().is_empty()
        || url.password().is_some()
        || url.port().is_some()
        || !matches!(url.path(), "" | "/")
    {
        return None;
    }
    let mut codes = url.query_pairs().filter(|(k, _)| k == "code");
    let code = codes.next()?.1;
    if codes.next().is_some() {
        return None;
    }
    canonical_code(&code)
}

/// 命令行参数里第一条合规的激活链接（Windows：系统把 URL 作为 argv 交给进程；冷启动与单实例转发都走它）。
pub fn code_from_args<S: AsRef<str>>(args: &[S]) -> Option<String> {
    args.iter().find_map(|a| parse_activate_url(a.as_ref()))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 与前端 `activateLink.test.ts` 同读一份向量：两侧判据一字不差。
    #[test]
    fn the_vectors_match_the_frontend_golden() {
        let golden: serde_json::Value = serde_json::from_str(include_str!(
            "../../tests/golden/activate_link_vectors.json"
        ))
        .unwrap();
        let vectors = golden["vectors"].as_array().unwrap();
        assert!(vectors.len() >= 20);
        for v in vectors {
            let name = v["name"].as_str().unwrap();
            let got = parse_activate_url(v["input"].as_str().unwrap());
            assert_eq!(got.as_deref(), v["expect"].as_str(), "向量 {name}");
        }
    }

    #[test]
    fn args_pick_the_first_valid_link_and_ignore_the_rest() {
        let args = [
            "--verbose",
            "tavotto://open?code=TVK-AAAA-BBBB-CCCC",
            "tavotto://activate?code=tvk-aaaa-bbbb-cccc",
        ];
        assert_eq!(code_from_args(&args).as_deref(), Some("TVK-AAAA-BBBB-CCCC"));
        assert_eq!(code_from_args(&["--open", "/p"]), None);
        assert_eq!(code_from_args::<&str>(&[]), None);
    }
}
