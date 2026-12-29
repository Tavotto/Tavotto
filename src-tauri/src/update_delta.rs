//! 差异包（ADR 0258）：本机已装的文件 + 差异包 = 逐字节相同的完整新版，再换成更新插件能装的形状。
//!
//! 差异包只是省流量的捷径。这里任何一步不对都返回 `Err`，调用方静默改下整包；**不许**让它挡住更新。
//! 格式与生成在 `scripts/make_update_delta.py`，两边一起改；`testdata/delta/` 是它产出的样本，两边都读。
//!
//! 信任：调用方已用内置公钥验过签，并核对过签名里的文件名（`expected_name`）。这里再核包内的四项身份与逐文件 sha256。

use std::collections::BTreeMap;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

use serde::Deserialize;
use sha2::{Digest, Sha256};
use tauri_plugin_updater::Update;

/// 编译时开关，默认关。打开前须做完 ADR 0258 第八节并由维护者另行批准。
/// 只认 `1`：工作流传来的空值不算打开。
pub const ENABLED: bool = match option_env!("TAVOTTO_DELTA_UPDATE") {
    Some(v) => matches!(v.as_bytes(), b"1"),
    None => false,
};

const FORMAT: u32 = 1;
const MANIFEST: &str = "delta.json";
pub const SETUP: &str = "setup.exe";
/// Windows 的工作目录名（在安装目录里）；`windows/installer.nsi` 用同一个名字
pub const WORK_DIR: &str = ".tu";
/// 只防一个离谱的清单；真实的约 1.5 MB
const MANIFEST_MAX: u64 = 32 * 1024 * 1024;
const THREADS: usize = 4;

#[derive(Deserialize)]
struct Head {
    format: u32,
    from: String,
    to: String,
    platform: String,
    setup_sha256: Option<String>,
    files: BTreeMap<String, Entry>,
}

#[derive(Deserialize, Default)]
struct Entry {
    #[serde(default)]
    dir: bool,
    link: Option<String>,
    #[serde(default)]
    sha256: String,
    #[serde(default)]
    size: u64,
    #[serde(default)]
    mode: u32,
    #[serde(default)]
    mtime: u64,
    copy: Option<String>,
    blob: Option<String>,
    base: Option<String>,
}

/// 这次更新的身份：差异包必须正好是「从本机版本、到清单声明的新版、本平台」。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Identity {
    pub from: String,
    pub to: String,
    pub platform: String,
}

impl Identity {
    /// 签名的 trusted comment 里应有的文件名
    pub fn file_name(&self) -> String {
        format!(
            "{}_{}_to_{}_{}.delta",
            crate::update_package::file_stem(crate::update_package::SELF.display_name),
            self.from,
            self.to,
            self.platform
        )
    }
}

/// 把整包的更新句柄换成差异包的：清单里没有「本机版本」这一项、或名字不对 = `None`。
/// 地址取同一来源整包地址的最后一段换掉，所以镜像不必改写清单；那里没有这个文件就是 404。
pub fn retarget(full: &Update, id: &Identity) -> Option<Update> {
    let offer = full
        .raw_json
        .get("deltas")?
        .get(&id.platform)?
        .get(&id.from)?;
    let name = id.file_name();
    if offer.get("name")?.as_str()? != name {
        return None;
    }
    let mut u = full.clone();
    u.signature = offer.get("signature")?.as_str()?.to_string();
    u.download_url.path_segments_mut().ok()?.pop().push(&name);
    u.download_url.set_query(None);
    Some(u)
}

/// 在哪里还原。
#[derive(Debug, Clone)]
pub struct Place {
    /// 已装的那棵树：Windows 是安装目录，macOS 是 `.app`
    pub installed: PathBuf,
    /// 工作目录，整个归这里管：开工前清空，失败时删掉
    pub work: PathBuf,
    /// 记着「已交给安装程序的是哪一版」的文件（`update_swap`）。还在提示更新到那一版 = 没换成，改走整包
    pub tried: Option<PathBuf>,
}

impl Place {
    /// 本机的位置。Windows 的工作目录必须与安装目录同盘（之后靠改名换上），名字要短（路径上限 260）。
    pub fn of_this_app(cache: Option<PathBuf>) -> Option<Self> {
        let exe = std::env::current_exe().ok()?;
        if cfg!(windows) {
            let installed = exe.parent()?.to_path_buf();
            Some(Self {
                work: installed.join(WORK_DIR),
                tried: None,
                installed,
            })
        } else {
            let installed = exe.ancestors().nth(3)?.to_path_buf();
            (installed.extension()? == "app").then_some(())?;
            Some(Self {
                installed,
                work: cache?.join("update-delta"),
                tried: None,
            })
        }
    }
}

/// 还原新版，返回交给更新插件 `install` 的字节：
/// Windows 是小安装程序本身（还原结果留在工作目录，等它来换），macOS 是重新打的 `.app.tar.gz`（工作目录随即清掉）。
pub fn prepare(place: &Place, delta: &[u8], id: &Identity) -> Result<Vec<u8>, String> {
    let result = prepare_inner(place, delta, id);
    if result.is_err() || !id.platform.starts_with("windows") {
        let _ = std::fs::remove_dir_all(&place.work);
    }
    result
}

fn prepare_inner(place: &Place, delta: &[u8], id: &Identity) -> Result<Vec<u8>, String> {
    match std::fs::remove_dir_all(&place.work) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => {
            return Err(format!("清工作目录: {e}"))
        }
        _ => {}
    }
    let new = place.work.join("new");
    std::fs::create_dir_all(&new).map_err(|e| format!("建工作目录: {e}"))?;
    let setup = restore(&place.installed, delta, id, &new)?;
    if id.platform.starts_with("windows") {
        let setup = setup.ok_or("差异包里没有小安装程序")?;
        // 留一份：换到一半被中断时，靠它接着装
        write_synced(&place.work.join(SETUP), setup)?;
        // 最后才写：小安装程序没看到它就什么都不动
        write_synced(&place.work.join("ready"), id.to.as_bytes())?;
        Ok(setup.to_vec())
    } else {
        let name = place.installed.file_name().ok_or("没有应用名")?;
        pack_app(&new, Path::new(name)).map_err(|e| format!("打包: {e}"))
    }
}

fn write_synced(path: &Path, body: &[u8]) -> Result<(), String> {
    std::fs::File::create(path)
        .and_then(|mut f| f.write_all(body).and_then(|()| f.sync_all()))
        .map_err(|e| format!("写 {}: {e}", path.display()))
}

fn pack_app(tree: &Path, name: &Path) -> std::io::Result<Vec<u8>> {
    let gz = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
    let mut tar = tar::Builder::new(gz);
    tar.follow_symlinks(false);
    tar.append_dir_all(name, tree)?;
    tar.into_inner()?.finish()
}

/// 清单里的路径必须老实待在树里。
fn inside(root: &Path, rel: &str) -> Result<PathBuf, String> {
    let ok = !rel.is_empty()
        && !rel.contains(['\\', ':'])
        && rel.split('/').all(|p| !matches!(p, "" | "." | ".."));
    if ok {
        Ok(root.join(rel))
    } else {
        Err(format!("路径不合法: {rel}"))
    }
}

/// 还原整棵树到空目录 `out`，逐文件核对（Windows 还要落盘）；返回包里的小安装程序（已核 sha256）。
fn restore<'a>(
    old: &Path,
    delta: &'a [u8],
    id: &Identity,
    out: &Path,
) -> Result<Option<&'a [u8]>, String> {
    let members = members(delta)?;
    let head = members.get(MANIFEST).ok_or("差异包里没有清单")?;
    if head.len() as u64 > MANIFEST_MAX {
        return Err("清单过大".into());
    }
    let head: Head = serde_json::from_slice(head).map_err(|e| format!("清单读不懂: {e}"))?;
    if head.format != FORMAT {
        return Err(format!("不认识的格式 {}", head.format));
    }
    if (&head.from, &head.to, &head.platform) != (&id.from, &id.to, &id.platform) {
        return Err(format!(
            "包是 {} → {}（{}），不是这次要的",
            head.from, head.to, head.platform
        ));
    }

    // Windows 的还原结果要留到换上为止，断电也不能只剩半个文件；macOS 随即打包清掉，逐个落盘只会慢十倍
    let durable = id.platform.starts_with("windows");
    let mut todo = Vec::new();
    for (rel, e) in &head.files {
        let target = inside(out, rel)?;
        let dir = if e.dir {
            &target
        } else {
            target.parent().ok_or("没有上级目录")?
        };
        std::fs::create_dir_all(dir).map_err(|e| format!("建目录: {e}"))?;
        if !e.dir && e.link.is_none() {
            todo.push((rel, e, target));
        }
    }
    // 大的先做，省得最后只剩一个大文件独占
    todo.sort_by_key(|(_, e, _)| std::cmp::Reverse(e.size));
    let next = AtomicUsize::new(0);
    let failed: Mutex<Option<String>> = Mutex::new(None);
    std::thread::scope(|s| {
        for _ in 0..THREADS {
            s.spawn(|| {
                while let Some((rel, e, target)) = todo.get(next.fetch_add(1, Ordering::Relaxed)) {
                    if let Err(why) = one_file(old, &members, e, target, durable) {
                        next.store(todo.len(), Ordering::Relaxed);
                        *failed.lock().unwrap_or_else(|p| p.into_inner()) =
                            Some(format!("{rel}: {why}"));
                    }
                }
            });
        }
    });
    if let Some(why) = failed.into_inner().unwrap_or_else(|p| p.into_inner()) {
        return Err(why);
    }
    // 链接最后建：先建的话，前面的写入可能顺着链接写到别处
    for (rel, e) in &head.files {
        if let Some(to) = &e.link {
            symlink(to, &inside(out, rel)?).map_err(|e| format!("{rel}: {e}"))?;
        }
    }
    match (members.get(SETUP), head.setup_sha256) {
        (Some(exe), Some(want)) if hex(&Sha256::digest(exe)) == want => Ok(Some(exe)),
        (None, None) => Ok(None),
        _ => Err("小安装程序与清单对不上".into()),
    }
}

/// tar 里各条目的内容，直接指向 `delta`，不另占内存。
fn members(delta: &[u8]) -> Result<BTreeMap<String, &[u8]>, String> {
    let bad = |e: std::io::Error| format!("差异包读不懂: {e}");
    let mut out = BTreeMap::new();
    let mut tar = tar::Archive::new(delta);
    for entry in tar.entries().map_err(bad)? {
        let entry = entry.map_err(bad)?;
        let name = String::from_utf8_lossy(&entry.path_bytes()).into_owned();
        let at = entry.raw_file_position() as usize;
        let body = at
            .checked_add(entry.size() as usize)
            .and_then(|end| delta.get(at..end))
            .ok_or("差异包不完整")?;
        out.insert(name, body);
    }
    Ok(out)
}

fn one_file(
    old: &Path,
    members: &BTreeMap<String, &[u8]>,
    e: &Entry,
    target: &Path,
    durable: bool,
) -> Result<(), String> {
    let io = |e: std::io::Error| e.to_string();
    let base;
    let mut from: Box<dyn Read + '_> = match (&e.copy, &e.blob) {
        (Some(rel), None) => Box::new(std::fs::File::open(inside(old, rel)?).map_err(io)?),
        (None, Some(blob)) => {
            let blob: &[u8] = members.get(blob).ok_or("缺差异块")?;
            base = match &e.base {
                Some(rel) => std::fs::read(inside(old, rel)?).map_err(io)?,
                None => Vec::new(),
            };
            let mut d = zstd::stream::read::Decoder::with_ref_prefix(blob, &base).map_err(io)?;
            // 差异的窗口要盖住整个旧文件，默认上限（128 MB）不够大文件用
            d.window_log_max(31).map_err(io)?;
            Box::new(d)
        }
        _ => return Err("清单没说从哪来".into()),
    };
    let mut to = std::fs::File::create_new(target).map_err(io)?;
    let mut hash = Sha256::new();
    let mut buf = vec![0u8; 1 << 18];
    let mut size = 0u64;
    loop {
        let n = from.read(&mut buf).map_err(io)?;
        if n == 0 {
            break;
        }
        size += n as u64;
        if size > e.size {
            return Err("比清单说的长".into());
        }
        hash.update(&buf[..n]);
        to.write_all(&buf[..n]).map_err(io)?;
    }
    if hex(&hash.finalize()) != e.sha256 {
        return Err("内容不对".into());
    }
    // 时间也要写回：包里有按源文件时间判断新旧的 .pyc，时间变了 Python 会往 .app 里重写，签名就坏了
    to.set_modified(std::time::UNIX_EPOCH + std::time::Duration::from_secs(e.mtime))
        .map_err(io)?;
    set_mode(&to, e.mode).map_err(io)?;
    if durable {
        to.sync_all().map_err(io)?;
    }
    Ok(())
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

#[cfg(unix)]
fn set_mode(f: &std::fs::File, mode: u32) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    f.set_permissions(std::fs::Permissions::from_mode(mode & 0o777))
}

#[cfg(not(unix))]
fn set_mode(_: &std::fs::File, _: u32) -> std::io::Result<()> {
    Ok(())
}

#[cfg(unix)]
fn symlink(to: &str, at: &Path) -> std::io::Result<()> {
    std::os::unix::fs::symlink(to, at)
}

#[cfg(not(unix))]
fn symlink(_: &str, _: &Path) -> std::io::Result<()> {
    Err(std::io::Error::other("这个平台的包里不该有链接"))
}

#[cfg(test)]
pub mod tests {
    use super::*;

    /// `scripts/make_update_delta.py` 产出的样本（重做方法见 `testdata/delta/README.md`）
    pub fn sample() -> (PathBuf, Vec<u8>) {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("testdata/delta");
        let delta = std::fs::read(dir.join("sample.delta")).unwrap();
        (dir.join("old"), delta)
    }

    pub fn id() -> Identity {
        Identity {
            from: "1.0.0".into(),
            to: "9.9.9".into(),
            platform: "test-x86_64".into(),
        }
    }

    /// 一个空的临时目录，用完删掉
    pub struct Tmp(pub PathBuf);
    impl Tmp {
        pub fn new() -> Self {
            let p =
                std::env::temp_dir().join(format!("tavotto-delta-{:016x}", rand::random::<u64>()));
            std::fs::create_dir_all(&p).unwrap();
            Self(p)
        }
    }
    impl Drop for Tmp {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    pub fn copy_tree(from: &Path, to: &Path) {
        std::fs::create_dir_all(to).unwrap();
        for e in std::fs::read_dir(from).unwrap() {
            let e = e.unwrap();
            let dst = to.join(e.file_name());
            if e.file_type().unwrap().is_dir() {
                copy_tree(&e.path(), &dst);
            } else {
                std::fs::copy(e.path(), dst).unwrap();
            }
        }
    }

    pub fn place(tmp: &Tmp) -> Place {
        let installed = tmp.0.join("Tavotto.app");
        copy_tree(&sample().0, &installed);
        Place {
            installed,
            work: tmp.0.join("work"),
            tried: None,
        }
    }

    /// 解开 `prepare` 交出来的 `.app.tar.gz`
    pub fn unpack(bytes: &[u8]) -> BTreeMap<String, Vec<u8>> {
        let mut out = BTreeMap::new();
        let mut tar = tar::Archive::new(flate2::read::GzDecoder::new(bytes));
        for e in tar.entries().unwrap() {
            let mut e = e.unwrap();
            if e.header().entry_type().is_file() {
                let mut body = Vec::new();
                let name = e.path().unwrap().to_string_lossy().replace('\\', "/");
                e.read_to_end(&mut body).unwrap();
                out.insert(name, body);
            }
        }
        out
    }

    /// 样本的新树：与生成脚本里写的一致
    pub fn new_tree() -> BTreeMap<String, Vec<u8>> {
        let old = std::fs::read(sample().0.join("bin/main.bin")).unwrap();
        let mut main = old.clone();
        main.splice(1000..1000, b"changed".iter().copied());
        BTreeMap::from([
            ("Tavotto.app/bin/main.bin".to_string(), main),
            (
                "Tavotto.app/moved/same.txt".to_string(),
                b"same\n".repeat(40),
            ),
            ("Tavotto.app/fresh.txt".to_string(), "全新\n".into()),
        ])
    }

    /// 改掉清单后重新打包
    fn edited(edit: impl FnOnce(&mut serde_json::Value)) -> Vec<u8> {
        let raw = sample().1;
        let m = members(&raw).unwrap();
        let mut head: serde_json::Value = serde_json::from_slice(m[MANIFEST]).unwrap();
        edit(&mut head);
        let head = serde_json::to_vec(&head).unwrap();
        let mut tar = tar::Builder::new(Vec::new());
        for (name, body) in m {
            let body = if name == MANIFEST { &head[..] } else { body };
            let mut h = tar::Header::new_ustar();
            h.set_size(body.len() as u64);
            h.set_mode(0o644);
            h.set_cksum();
            tar.append_data(&mut h, name, body).unwrap();
        }
        tar.into_inner().unwrap()
    }

    #[test]
    fn a_package_made_by_the_release_script_restores_the_new_tree() {
        let tmp = Tmp::new();
        let p = place(&tmp);
        let bytes = prepare(&p, &sample().1, &id()).unwrap();
        assert_eq!(unpack(&bytes), new_tree());
        let mut tar = tar::Archive::new(flate2::read::GzDecoder::new(&bytes[..]));
        for e in tar.entries().unwrap().map(Result::unwrap) {
            if e.header().entry_type().is_file() {
                assert_eq!(
                    e.header().mtime().unwrap(),
                    1_700_000_000,
                    "修改时间要随包带过去"
                );
            }
        }
        assert!(!p.work.exists(), "还原目录要清掉，它有几百 MB");
    }

    #[test]
    fn a_wrong_package_is_refused_and_leaves_nothing_behind() {
        let set = |k: &'static str, v: &'static str| edited(move |h| h[k] = v.into());
        let mut flipped = sample().1;
        // 最后一个差异块的内容（tar 结尾是补零）
        let at = flipped.iter().rposition(|b| *b != 0).unwrap() - 4;
        let cut = flipped[..at].to_vec(); // 结尾是补零，要截到最后一个差异块里面
        flipped[at] ^= 1;
        for (why, bad) in [
            ("别的旧版", set("from", "0.9.0")),
            ("别的新版", set("to", "8.0.0")),
            ("别的平台", set("platform", "darwin-x86_64")),
            ("不认识的格式", edited(|h| h["format"] = 2.into())),
            ("截断", cut),
            ("改一个字节", flipped),
            ("不是包", b"nope".to_vec()),
            ("空", Vec::new()),
        ] {
            let tmp = Tmp::new();
            let p = place(&tmp);
            assert!(prepare(&p, &bad, &id()).is_err(), "{why}");
            assert!(!p.work.exists(), "{why}：工作目录没清");
        }
    }

    #[test]
    fn paths_that_leave_the_tree_are_refused() {
        for bad in ["../x", "/x", "a/../../x", "a//b", "./x", "C:/x", "a\\b", ""] {
            assert!(inside(Path::new("/r"), bad).is_err(), "{bad:?}");
            let tmp = Tmp::new();
            let delta = edited(|h| {
                let e = h["files"]["fresh.txt"].clone();
                h["files"][bad] = e;
            });
            assert!(prepare(&place(&tmp), &delta, &id()).is_err(), "{bad:?}");
        }
        assert!(inside(Path::new("/r"), "a/名 字.txt").is_ok());
    }

    #[test]
    fn a_changed_or_missing_installed_file_is_refused() {
        for edit in [
            (|f: &Path| std::fs::write(f, b"edited").unwrap()) as fn(&Path),
            |f| std::fs::remove_file(f).unwrap(),
        ] {
            for file in ["same.txt", "bin/main.bin"] {
                let tmp = Tmp::new();
                let p = place(&tmp);
                edit(&p.installed.join(file));
                assert!(prepare(&p, &sample().1, &id()).is_err(), "{file}");
                assert!(!p.work.exists());
            }
        }
    }

    /// Windows：还原结果留在工作目录，`ready` 在，交出去的就是小安装程序
    #[test]
    fn windows_keeps_the_restored_tree_for_the_installer() {
        let tmp = Tmp::new();
        let p = place(&tmp);
        let exe = b"MZ small";
        let win = Identity {
            platform: "windows-x86_64".into(),
            ..id()
        };
        let with_setup = |sha: String| {
            let raw = edited(|h| {
                h["platform"] = "windows-x86_64".into();
                h["setup_sha256"] = sha.into();
            });
            let mut tar = tar::Builder::new(Vec::new());
            let m = members(&raw).unwrap();
            for (name, body) in m
                .iter()
                .map(|(n, b)| (n.as_str(), *b))
                .chain([(SETUP, &exe[..])])
            {
                let mut h = tar::Header::new_ustar();
                h.set_size(body.len() as u64);
                h.set_cksum();
                tar.append_data(&mut h, name, body).unwrap();
            }
            tar.into_inner().unwrap()
        };
        assert!(prepare(&p, &with_setup("00".into()), &win).is_err());
        assert!(!p.work.exists());

        let good = with_setup(hex(&Sha256::digest(exe)));
        assert_eq!(prepare(&p, &good, &win).unwrap(), exe);
        assert_eq!(std::fs::read(p.work.join("ready")).unwrap(), b"9.9.9");
        assert_eq!(std::fs::read(p.work.join(SETUP)).unwrap(), exe);
        assert!(p.work.join("new/bin/main.bin").exists());
    }
}
