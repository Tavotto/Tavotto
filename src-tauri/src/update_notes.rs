//! 结构化更新日志（ADR 0232 §四）：查到新版后，取这一版（跨版本时连同中间几版）的 `notes.json`，
//! 交给前端按界面语言分组显示。
//!
//! 只是**显示用的文字**：不参与安装、不影响验签（安装包仍由 updater 内置公钥验签）。所以这里的纪律是
//! 「取不到就算了」——任何一步失败都回一个稳定 code，前端静默退回显示 `latest.json` 的双语摘要。
//!
//! 来源与检查更新同一顺序（`app_update::detect_order`）：国内镜像 `{镜像根}/releases/<版本>/notes.json`，
//! GitHub `https://github.com/<owner>/<repo>/releases/download/v<版本>/notes.json`（同目录还有
//! `notes-index.json`，列出截至该版有结构化日志的版本）。节点（up.tavotto.cn）不放这两个文件，不问它。
//! 不带任何新的标识信息：与取 `latest.json` 一样，只是对同一主机多几次 GET。

use std::time::Duration;

use serde::Serialize;
use serde_json::Value;
use url::Url;

use crate::app_update::{Endpoints, Failure, Source};

/// 单个文件的上限（ADR 0232：超过就当取不到）
pub const MAX_BYTES: usize = 256 * 1024;
/// 跨版本最多合并几版（再多给完整日志链接）
pub const MAX_VERSIONS: usize = 5;
pub const SCHEMA: u64 = 1;
const TIMEOUT: Duration = Duration::from_secs(10);
const USER_AGENT: &str = concat!("Tavotto/", env!("CARGO_PKG_VERSION"));

/// 交给前端的那一份：新的在前；`truncated` = 中间还有更早的版本没合并进来（超过 5 版或那几版取不到）。
#[derive(Debug, Clone, Serialize)]
pub struct NotesBundle {
    pub docs: Vec<Value>,
    pub truncated: bool,
}

type Ver = (u64, u64, u64);

pub fn parse_version(s: &str) -> Option<Ver> {
    let mut it = s.split('.').map(|p| p.parse::<u64>().ok());
    let v = (it.next()??, it.next()??, it.next()??);
    it.next().is_none().then_some(v)
}

/// GitHub 侧的下载根：`tauri.conf.json` 的 endpoint 是 `…/<owner>/<repo>/releases/latest/download/latest.json`。
pub fn github_download_base(github_manifest: &Url) -> Option<String> {
    let s = github_manifest.as_str();
    let base = s.strip_suffix("/releases/latest/download/latest.json")?;
    Some(format!("{base}/releases/download"))
}

pub fn url_for(source: Source, endpoints: &Endpoints, version: &str, file: &str) -> Option<String> {
    match source {
        Source::Mirror => Some(format!(
            "{}/releases/{version}/{file}",
            endpoints.mirror_root
        )),
        Source::Github => {
            github_download_base(&endpoints.github).map(|b| format!("{b}/v{version}/{file}"))
        }
        Source::Edge => None,
    }
}

/// 从 notes-index.json 挑出要显示的版本：`current < v <= target`，新的在前，最多 [`MAX_VERSIONS`] 版。
/// 目标版本不在索引里 = 这份索引不对（或不是这一版的），整体作废。
pub fn pick_versions(
    index: &Value,
    current: &str,
    target: &str,
) -> Result<(Vec<String>, bool), &'static str> {
    if index.get("schema").and_then(Value::as_u64) != Some(SCHEMA) {
        return Err("bad_schema");
    }
    let cur = parse_version(current).ok_or("bad_version")?;
    let tgt = parse_version(target).ok_or("bad_version")?;
    let mut found: Vec<(Ver, String)> = index
        .get("versions")
        .and_then(Value::as_array)
        .ok_or("bad_index")?
        .iter()
        .filter_map(|e| e.get("version").and_then(Value::as_str))
        .filter_map(|s| parse_version(s).map(|v| (v, s.to_string())))
        .filter(|(v, _)| *v > cur && *v <= tgt)
        .collect();
    found.sort_by_key(|f| std::cmp::Reverse(f.0));
    found.dedup_by(|a, b| a.0 == b.0);
    if found.first().map(|(v, _)| *v) != Some(tgt) {
        return Err("target_not_in_index");
    }
    let truncated = found.len() > MAX_VERSIONS;
    found.truncate(MAX_VERSIONS);
    Ok((found.into_iter().map(|(_, s)| s).collect(), truncated))
}

/// 一份 notes.json 能不能用：schema 认识、版本对得上、有 items 数组。内容的细节由前端再按字段取（缺了按缺处理）。
pub fn check_doc(doc: &Value, version: &str) -> Result<(), &'static str> {
    if doc.get("schema").and_then(Value::as_u64) != Some(SCHEMA) {
        return Err("bad_schema");
    }
    if doc.get("version").and_then(Value::as_str) != Some(version) {
        return Err("version_mismatch");
    }
    if !doc.get("items").is_some_and(Value::is_array) {
        return Err("bad_doc");
    }
    Ok(())
}

fn client(source: Source, endpoints: &Endpoints) -> Result<reqwest::Client, Failure> {
    crate::shell_report::ensure_crypto_provider();
    // 镜像不许把我们重定向到别的主机（与取 latest.json 同一条，契约 §6.2 #5）；GitHub 的附件会重定向到
    // 它自己的下载主机，只许 https、最多 5 跳
    let policy = match source {
        Source::Mirror => {
            let host = Url::parse(&endpoints.mirror_root)
                .ok()
                .and_then(|u| u.host_str().map(str::to_string));
            reqwest::redirect::Policy::custom(move |a| {
                if host.is_some() && a.url().host_str() == host.as_deref() && a.previous().len() < 5
                {
                    a.follow()
                } else {
                    a.stop()
                }
            })
        }
        _ => reqwest::redirect::Policy::custom(|a| {
            if a.url().scheme() == "https" && a.previous().len() < 5 {
                a.follow()
            } else {
                a.stop()
            }
        }),
    };
    reqwest::Client::builder()
        .redirect(policy)
        .connect_timeout(TIMEOUT)
        .timeout(TIMEOUT)
        .user_agent(USER_AGENT)
        .build()
        .map_err(|_| Failure::code("internal"))
}

async fn get_json(client: &reqwest::Client, url: &str) -> Result<Value, &'static str> {
    let mut resp = client.get(url).send().await.map_err(|_| "network")?;
    if !resp.status().is_success() {
        return Err("http_status");
    }
    if resp
        .content_length()
        .is_some_and(|n| n as usize > MAX_BYTES)
    {
        return Err("too_large");
    }
    let mut body = Vec::new();
    while let Some(chunk) = resp.chunk().await.map_err(|_| "network")? {
        body.extend_from_slice(&chunk);
        if body.len() > MAX_BYTES {
            return Err("too_large");
        }
    }
    serde_json::from_slice(&body).map_err(|_| "bad_json")
}

/// 按来源顺序取一个文件，第一个拿到且过了 `accept` 的为准。
async fn first_ok(
    order: &[Source],
    endpoints: &Endpoints,
    version: &str,
    file: &str,
    accept: impl Fn(&Value) -> Result<(), &'static str>,
) -> Result<Value, &'static str> {
    let mut last = "no_source";
    for &source in order {
        let Some(url) = url_for(source, endpoints, version, file) else {
            continue;
        };
        let Ok(c) = client(source, endpoints) else {
            continue;
        };
        match get_json(&c, &url)
            .await
            .and_then(|v| accept(&v).map(|()| v))
        {
            Ok(v) => return Ok(v),
            Err(e) => {
                eprintln!("[update-notes] {source:?} {file}@{version}: {e}");
                last = e;
            }
        }
    }
    Err(last)
}

/// 取 `current`（不含）到 `target`（含）之间的结构化日志。目标版本那份取不到 = 失败（前端退回摘要）；
/// 中间版本取不到就跳过并标 `truncated`。
pub async fn fetch(
    endpoints: &Endpoints,
    order: &[Source],
    current: &str,
    target: &str,
) -> Result<NotesBundle, Failure> {
    let order: Vec<Source> = order
        .iter()
        .copied()
        .filter(|s| *s != Source::Edge)
        .collect();
    let index = first_ok(&order, endpoints, target, "notes-index.json", |_| Ok(()))
        .await
        .map_err(Failure::code)?;
    let (versions, mut truncated) =
        pick_versions(&index, current, target).map_err(Failure::code)?;
    let mut docs = Vec::with_capacity(versions.len());
    for v in &versions {
        match first_ok(&order, endpoints, v, "notes.json", |d| check_doc(d, v)).await {
            Ok(d) => docs.push(d),
            Err(e) if v == target => return Err(Failure::code(e)),
            Err(_) => truncated = true,
        }
    }
    Ok(NotesBundle { docs, truncated })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn index(vs: &[&str]) -> Value {
        json!({"schema": 1, "versions": vs.iter().map(|v| json!({"version": v})).collect::<Vec<_>>()})
    }

    #[test]
    fn picks_versions_after_current_up_to_target_newest_first() {
        let i = index(&["1.0.10", "1.0.9", "1.0.5", "1.0.4"]);
        assert_eq!(
            pick_versions(&i, "1.0.4", "1.0.10").unwrap(),
            (
                vec!["1.0.10".to_string(), "1.0.9".into(), "1.0.5".into()],
                false
            )
        );
        // 只差一版
        assert_eq!(
            pick_versions(&i, "1.0.9", "1.0.10").unwrap().0,
            vec!["1.0.10"]
        );
        // 当前版本早于有结构化日志的第一版：能取到的都取
        assert_eq!(
            pick_versions(&i, "1.0.3", "1.0.5").unwrap().0,
            vec!["1.0.5", "1.0.4"]
        );
    }

    #[test]
    fn more_than_five_versions_are_truncated() {
        let i = index(&["1.0.10", "1.0.9", "1.0.8", "1.0.7", "1.0.6", "1.0.5"]);
        let (vs, truncated) = pick_versions(&i, "1.0.4", "1.0.10").unwrap();
        assert_eq!(vs.len(), MAX_VERSIONS);
        assert_eq!(vs.first().unwrap(), "1.0.10");
        assert!(truncated);
    }

    #[test]
    fn an_index_without_the_target_or_with_another_schema_is_rejected() {
        assert_eq!(
            pick_versions(&index(&["1.0.5"]), "1.0.4", "1.0.6"),
            Err("target_not_in_index")
        );
        let mut i = index(&["1.0.5"]);
        i["schema"] = json!(2);
        assert_eq!(pick_versions(&i, "1.0.4", "1.0.5"), Err("bad_schema"));
        assert_eq!(
            pick_versions(&json!({"schema": 1}), "1.0.4", "1.0.5"),
            Err("bad_index")
        );
        assert_eq!(
            pick_versions(&index(&["1.0.5"]), "dev", "1.0.5"),
            Err("bad_version")
        );
    }

    #[test]
    fn doc_checks() {
        let ok = json!({"schema": 1, "version": "1.0.5", "items": []});
        assert_eq!(check_doc(&ok, "1.0.5"), Ok(()));
        assert_eq!(check_doc(&ok, "1.0.6"), Err("version_mismatch"));
        assert_eq!(
            check_doc(
                &json!({"schema": 2, "version": "1.0.5", "items": []}),
                "1.0.5"
            ),
            Err("bad_schema")
        );
        assert_eq!(
            check_doc(&json!({"schema": 1, "version": "1.0.5"}), "1.0.5"),
            Err("bad_doc")
        );
    }

    #[test]
    fn urls_follow_the_mirror_layout_and_the_github_release_assets() {
        let e = Endpoints {
            mirror: Url::parse("https://dl.tavotto.cn/updater/latest.json").unwrap(),
            mirror_root: "https://dl.tavotto.cn".into(),
            github: Url::parse(concat!(
                env!("TAVOTTO_REPO_URL"),
                "/releases/latest/download/latest.json"
            ))
            .unwrap(),
            edge: Url::parse("https://up.tavotto.cn/updater/latest.json").unwrap(),
            edge_root: "https://up.tavotto.cn".into(),
        };
        assert_eq!(
            url_for(Source::Mirror, &e, "1.0.5", "notes.json").unwrap(),
            "https://dl.tavotto.cn/releases/1.0.5/notes.json"
        );
        assert_eq!(
            url_for(Source::Github, &e, "1.0.5", "notes-index.json").unwrap(),
            concat!(
                env!("TAVOTTO_REPO_URL"),
                "/releases/download/v1.0.5/notes-index.json"
            )
        );
        assert_eq!(url_for(Source::Edge, &e, "1.0.5", "notes.json"), None);
    }

    #[test]
    fn the_real_endpoint_in_tauri_conf_yields_a_download_base() {
        let conf: Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        let ep = conf["plugins"]["updater"]["endpoints"][0].as_str().unwrap();
        assert!(
            github_download_base(&Url::parse(ep).unwrap()).is_some(),
            "{ep}"
        );
    }

    /// 网络那一段：本地假服务当镜像与 GitHub，数服务端命中。
    mod net {
        use super::*;
        use std::collections::HashMap;
        use std::sync::{Arc, Mutex};
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        use tokio::net::TcpListener;

        type Routes = HashMap<String, (u16, Vec<u8>)>;

        async fn serve(routes: Routes) -> (String, Arc<Mutex<Vec<String>>>) {
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let base = format!("http://{}", listener.local_addr().unwrap());
            let hits: Arc<Mutex<Vec<String>>> = Default::default();
            let hits2 = hits.clone();
            tokio::spawn(async move {
                while let Ok((mut sock, _)) = listener.accept().await {
                    let routes = routes.clone();
                    let hits = hits2.clone();
                    tokio::spawn(async move {
                        let mut buf = Vec::new();
                        let mut chunk = [0u8; 1024];
                        while !buf.windows(4).any(|w| w == b"\r\n\r\n") {
                            match sock.read(&mut chunk).await {
                                Ok(0) | Err(_) => return,
                                Ok(n) => buf.extend_from_slice(&chunk[..n]),
                            }
                        }
                        let head = String::from_utf8_lossy(&buf).to_string();
                        let path = head.split_whitespace().nth(1).unwrap_or("/").to_string();
                        hits.lock().unwrap().push(path.clone());
                        let (code, body) = routes.get(&path).cloned().unwrap_or((404, Vec::new()));
                        let h = format!(
                            "HTTP/1.1 {code} X\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                            body.len()
                        );
                        let _ = sock.write_all(h.as_bytes()).await;
                        let _ = sock.write_all(&body).await;
                    });
                }
            });
            (base, hits)
        }

        fn endpoints(base: &str) -> Endpoints {
            Endpoints {
                mirror: Url::parse(&format!("{base}/m/updater/latest.json")).unwrap(),
                mirror_root: format!("{base}/m"),
                github: Url::parse(&format!("{base}/O/R/releases/latest/download/latest.json"))
                    .unwrap(),
                edge: Url::parse(&format!("{base}/e/updater/latest.json")).unwrap(),
                edge_root: format!("{base}/e"),
            }
        }

        fn doc(v: &str) -> Vec<u8> {
            serde_json::to_vec(&json!({"schema": 1, "version": v, "items": []})).unwrap()
        }

        fn idx(vs: &[&str]) -> Vec<u8> {
            serde_json::to_vec(&index(vs)).unwrap()
        }

        #[tokio::test]
        async fn mirror_first_and_github_fills_in_what_the_mirror_lacks() {
            let routes: Routes = [
                (
                    "/m/releases/1.0.6/notes-index.json",
                    (200, idx(&["1.0.6", "1.0.5", "1.0.4"])),
                ),
                ("/m/releases/1.0.6/notes.json", (200, doc("1.0.6"))),
                // 镜像已 prune 掉 1.0.5：去 GitHub 拿
                (
                    "/O/R/releases/download/v1.0.5/notes.json",
                    (200, doc("1.0.5")),
                ),
            ]
            .into_iter()
            .map(|(k, v)| (k.to_string(), v))
            .collect();
            let (base, hits) = serve(routes).await;
            let b = fetch(
                &endpoints(&base),
                &[Source::Mirror, Source::Github],
                "1.0.4",
                "1.0.6",
            )
            .await
            .unwrap();
            let vs: Vec<_> = b
                .docs
                .iter()
                .map(|d| d["version"].as_str().unwrap().to_string())
                .collect();
            assert_eq!(vs, ["1.0.6", "1.0.5"]);
            assert!(!b.truncated);
            let hits = hits.lock().unwrap();
            assert_eq!(hits[0], "/m/releases/1.0.6/notes-index.json", "镜像先问");
            assert!(
                !hits.iter().any(|h| h.starts_with("/e/")),
                "节点不放 notes，不该被问到"
            );
        }

        #[tokio::test]
        async fn a_wrong_version_or_oversized_target_fails_and_an_intermediate_one_is_skipped() {
            let mut big = br#"{"schema":1,"version":"1.0.6","items":[],"pad":""#.to_vec();
            big.extend(std::iter::repeat_n(b'x', MAX_BYTES));
            big.extend(br#""}"#);
            let routes: Routes = [
                (
                    "/O/R/releases/download/v1.0.6/notes-index.json",
                    (200, idx(&["1.0.6", "1.0.5"])),
                ),
                ("/O/R/releases/download/v1.0.6/notes.json", (200, big)),
                (
                    "/O/R/releases/download/v1.0.5/notes.json",
                    (200, doc("1.0.4")),
                ),
            ]
            .into_iter()
            .map(|(k, v)| (k.to_string(), v))
            .collect();
            let (base, _) = serve(routes).await;
            let e = fetch(&endpoints(&base), &[Source::Github], "1.0.4", "1.0.6")
                .await
                .unwrap_err();
            assert_eq!(e.code, "too_large");

            let routes: Routes = [
                (
                    "/O/R/releases/download/v1.0.6/notes-index.json",
                    (200, idx(&["1.0.6", "1.0.5"])),
                ),
                (
                    "/O/R/releases/download/v1.0.6/notes.json",
                    (200, doc("1.0.6")),
                ),
                (
                    "/O/R/releases/download/v1.0.5/notes.json",
                    (200, doc("1.0.4")),
                ),
            ]
            .into_iter()
            .map(|(k, v)| (k.to_string(), v))
            .collect();
            let (base, _) = serve(routes).await;
            let b = fetch(&endpoints(&base), &[Source::Github], "1.0.4", "1.0.6")
                .await
                .unwrap();
            assert_eq!(b.docs.len(), 1);
            assert!(b.truncated, "中间那版对不上就跳过并标 truncated");
        }

        #[tokio::test]
        async fn nothing_anywhere_is_a_stable_code() {
            let (base, _) = serve(Routes::new()).await;
            let e = fetch(
                &endpoints(&base),
                &[Source::Mirror, Source::Github],
                "1.0.4",
                "1.0.6",
            )
            .await
            .unwrap_err();
            assert_eq!(e.code, "http_status");
        }
    }
}
