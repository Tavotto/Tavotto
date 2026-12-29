//! 已验签的更新包**自己**是哪一版（ADR 0121 §十一）。
//!
//! 验签只证明「这个包是我们签的」，不证明「它就是清单说的那一版」：清单本身没有签名，来源被攻破时
//! 可以声称 9.9.9、却给一个旧版本的真包 + 它的真签名，把用户降级。所以装之前要从**签名覆盖到的内容**里
//! 读出版本，与清单声明的比对。两种包各有一处：
//! * Windows `<产品名>_<version>_x64-setup.nsis.zip`：minisign 的 trusted comment 里有签名时的文件名（全局签名覆盖它）；
//! * macOS `*.app.tar.gz`：文件名不带版本，读包内 `<名>.app/Contents/Info.plist`（包字节本身被签名覆盖）。
//!
//! 清单里的 `version` 与 `url`（含 URL 里的文件名）都不可信，不许拿来当依据。
//! 发版侧的同一判据在 `scripts/make_updater_manifest.py::packaged_version`：两边命名约定要一起改。

use std::io::Read;
use std::path::Component;

use base64::Engine as _;

/// 本应用自己：Windows 包名的开头（`Tavotto` / `Tavotto-Beta`，由 [`file_stem`] 从应用名得出）与 macOS 的应用标识。
/// 正式版与测试版用同一把钥匙签名（ADR 0234），只核版本的话，一个测试版的真包能把正式版换掉，反过来也一样。
pub struct Identity<'a> {
    pub display_name: &'a str,
    pub bundle_id: &'a str,
}

pub const SELF: Identity<'static> = Identity {
    display_name: env!("TAVOTTO_DISPLAY_NAME"),
    bundle_id: env!("TAVOTTO_BUNDLE_ID"),
};

/// 发版链给 Windows 更新包起名时用的开头：应用名里的空格换成 `-`。
pub fn file_stem(display_name: &str) -> String {
    display_name.replace(' ', "-")
}

const MAC_SUFFIX: &str = ".app.tar.gz";
const WINDOWS_SUFFIX: &str = "_x64-setup.nsis.zip";
/// Info.plist 只有 1 KB 多；上限只防读进一个离谱的条目
const PLIST_MAX: u64 = 1024 * 1024;

/// 从签名覆盖的内容里读包的版本；读不出、或不是 `me` 这个应用的包 = `None`，调用方必须按「版本对不上」处理，不能放行。
/// **只能在验签通过之后调用**：`signature` 与 `bytes` 的可信度全来自那次验签。
pub fn packaged_version(signature: &str, bytes: &[u8], me: &Identity) -> Option<String> {
    let name = signed_file_name(signature)?;
    if name.ends_with(MAC_SUFFIX) {
        return bundle_version(bytes, me.bundle_id);
    }
    let (stem, version) = name.strip_suffix(WINDOWS_SUFFIX)?.rsplit_once('_')?;
    (stem == file_stem(me.display_name)).then(|| version.to_string())
}

/// 签名时的文件名（minisign trusted comment，全局签名覆盖它）。同样**只能在验签通过之后**拿来当依据。
pub fn signed_file_name(signature: &str) -> Option<String> {
    let raw = base64::engine::general_purpose::STANDARD
        .decode(signature)
        .ok()?;
    // 与插件验签用同一个解析器：不会出现「验的是这一行、读的是那一行」
    let sig = minisign_verify::Signature::decode(std::str::from_utf8(&raw).ok()?).ok()?;
    sig.trusted_comment()
        .split('\t')
        .find_map(|field| field.strip_prefix("file:"))
        .map(str::to_string)
}

fn bundle_version(bytes: &[u8], bundle_id: &str) -> Option<String> {
    let mut archive = tar::Archive::new(flate2::read::GzDecoder::new(bytes));
    for entry in archive.entries().ok()? {
        let entry = entry.ok()?;
        if !is_bundle_plist(&entry.path().ok()?) {
            continue;
        }
        let mut raw = Vec::new();
        entry.take(PLIST_MAX).read_to_end(&mut raw).ok()?;
        let info: plist::Dictionary = plist::from_bytes(&raw).ok()?;
        if info.get("CFBundleIdentifier")?.as_string()? != bundle_id {
            return None;
        }
        return Some(
            info.get("CFBundleShortVersionString")?
                .as_string()?
                .to_string(),
        );
    }
    None
}

/// 顶层 `.app` 自己的 Info.plist；内嵌的 framework / helper 也有 Info.plist，不能认错。
fn is_bundle_plist(path: &std::path::Path) -> bool {
    let parts: Vec<_> = path
        .components()
        .filter(|c| *c != Component::CurDir)
        .filter_map(|c| c.as_os_str().to_str())
        .collect();
    matches!(parts.as_slice(), [app, "Contents", "Info.plist"] if app.ends_with(".app"))
}

#[cfg(test)]
pub mod tests {
    use super::*;

    const STABLE: Identity = Identity {
        display_name: "Tavotto",
        bundle_id: "com.tavotto.tavotto",
    };
    const BETA: Identity = Identity {
        display_name: "Tavotto Beta",
        bundle_id: "com.tavotto.tavotto.beta",
    };

    pub fn sign(kp: &minisign::KeyPair, file: &str, data: &[u8]) -> String {
        let comment = format!("timestamp:1797692599\tfile:{file}");
        let sig = minisign::sign(
            Some(&kp.pk),
            &kp.sk,
            std::io::Cursor::new(data),
            Some(&comment),
            Some("signature from tauri secret key"),
        )
        .unwrap();
        base64::engine::general_purpose::STANDARD.encode(sig.to_string())
    }

    /// 一个最小的、属于本应用的 .app.tar.gz：`files` 是（路径，版本）的 Info.plist 列表
    pub fn mac_package(files: &[(&str, &str)]) -> Vec<u8> {
        mac_package_of(SELF.bundle_id, files)
    }

    /// 本应用这一版的 Windows 更新包名（测试版编译下就是测试版的名字，整组流程用例两种编译都跑得过）
    pub fn windows_name(version: &str) -> String {
        format!("{}_{version}{WINDOWS_SUFFIX}", file_stem(SELF.display_name))
    }

    fn mac_package_of(bundle_id: &str, files: &[(&str, &str)]) -> Vec<u8> {
        let gz = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
        let mut tar = tar::Builder::new(gz);
        for (path, version) in files {
            let mut d = plist::Dictionary::new();
            d.insert("CFBundleShortVersionString".into(), (*version).into());
            d.insert("CFBundleIdentifier".into(), bundle_id.into());
            let mut body = Vec::new();
            plist::Value::Dictionary(d)
                .to_writer_xml(&mut body)
                .unwrap();
            let mut h = tar::Header::new_gnu();
            h.set_size(body.len() as u64);
            h.set_mode(0o644);
            h.set_cksum();
            tar.append_data(&mut h, path, body.as_slice()).unwrap();
        }
        tar.into_inner().unwrap().finish().unwrap()
    }

    fn key() -> minisign::KeyPair {
        minisign::KeyPair::generate_unencrypted_keypair().unwrap()
    }

    #[test]
    fn a_windows_package_takes_its_version_from_the_signed_file_name() {
        let kp = key();
        for v in ["1.0.3", "1.2.0-beta.1"] {
            let sig = sign(&kp, &format!("Tavotto_{v}_x64-setup.nsis.zip"), b"zip");
            assert_eq!(packaged_version(&sig, b"zip", &STABLE).as_deref(), Some(v));
        }
    }

    #[test]
    fn a_mac_package_takes_its_version_from_the_top_level_info_plist() {
        let kp = key();
        for name in ["Tavotto.app.tar.gz", "Tavotto-Intel.app.tar.gz"] {
            let pkg = mac_package(&[
                (
                    "Tavotto.app/Contents/Frameworks/X.framework/Info.plist",
                    "7.7.7",
                ),
                (
                    "Tavotto.app/Contents/Helpers/H.app/Contents/Info.plist",
                    "8.8.8",
                ),
                ("Tavotto.app/Contents/Info.plist", "1.0.3"),
            ]);
            let sig = sign(&kp, name, &pkg);
            assert_eq!(
                packaged_version(&sig, &pkg, &SELF).as_deref(),
                Some("1.0.3")
            );
        }
    }

    /// 两版用同一把钥匙签名：真包、真签名、版本也对得上，仍然只许装进它自己那个应用（ADR 0234 第三期）。
    #[test]
    fn a_package_of_the_other_app_is_never_accepted() {
        let kp = key();
        let v = "1.0.4-beta.57";
        for (own, other, zip, tar) in [
            (
                &BETA,
                &STABLE,
                format!("Tavotto-Beta_{v}_x64-setup.nsis.zip"),
                format!("Tavotto-Beta-{v}.app.tar.gz"),
            ),
            (
                &STABLE,
                &BETA,
                format!("Tavotto_{v}_x64-setup.nsis.zip"),
                "Tavotto.app.tar.gz".to_string(),
            ),
        ] {
            let sig = sign(&kp, &zip, b"zip");
            assert_eq!(packaged_version(&sig, b"zip", own).as_deref(), Some(v));
            assert_eq!(packaged_version(&sig, b"zip", other), None);
            let plist = format!("{}.app/Contents/Info.plist", own.display_name);
            let pkg = mac_package_of(own.bundle_id, &[(&plist, v)]);
            let sig = sign(&kp, &tar, &pkg);
            assert_eq!(packaged_version(&sig, &pkg, own).as_deref(), Some(v));
            assert_eq!(packaged_version(&sig, &pkg, other), None);
        }
    }

    #[test]
    fn anything_whose_version_cannot_be_read_is_none() {
        let kp = key();
        let no_plist = mac_package(&[("Tavotto.app/Contents/Other.plist", "1.0.3")]);
        for (file, data) in [
            ("Tavotto.app.tar.gz", b"not a tarball".as_slice()),
            ("Tavotto.app.tar.gz", no_plist.as_slice()),
            ("Tavotto-setup.nsis.zip", b"zip"),
            ("something-else", b"zip"),
        ] {
            assert_eq!(
                packaged_version(&sign(&kp, file, data), data, &STABLE),
                None,
                "{file}"
            );
        }
        assert_eq!(packaged_version("not base64!", b"zip", &STABLE), None);
        assert_eq!(packaged_version("", b"zip", &STABLE), None);
    }
}
