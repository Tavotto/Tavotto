//! `RawValue` 透传路径的协议等价性验收与性能基准。
//!
//! 守住一条硬红线：外部 JSON-lines 线格式（字段集合、类型、转义、精度、错误信封、
//! 畸形输入处置）必须与旧的 `serde_json::Value` DOM 解析 + 二次深克隆路径完全等价，
//! 同时把 1 / 8 / 16 MiB 内联 SVG 与大型 manifest 的转发耗时压到最低。

use std::io::{BufRead, BufReader, Read, Write};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use tavotto_workerd::protocol::{
    ProtoError, Response, ResponseBody, SUPERVISOR_PROTOCOL_VERSION, WORKER_PROTOCOL_VERSION,
};
use tavotto_workerd::session::finalize_worker_response;
use tavotto_workerd::worker::{parse_worker_line, WorkerJson};

/// 旧实现（对照基线）：完整解析成 `Value` DOM → 过滤并克隆进 `session` Map →
/// 再次克隆进 `protocol::Response` Map → `serde_json::to_string` 重转义输出。
fn legacy_forward_line(
    worker_line: &str,
    client_request_id: &str,
    session_id: &str,
    generation: u64,
    patch_hash: Option<&str>,
    child_pid: u32,
    queue_wait_ms: f64,
) -> String {
    let response: Value = serde_json::from_str(worker_line).expect("合法 worker JSON");
    let mut result = Map::new();
    if let Some(fields) = response.as_object() {
        for (key, value) in fields {
            if matches!(
                key.as_str(),
                "ok" | "protocol_version" | "request_id" | "worker_generation" | "render_revision"
            ) {
                continue;
            }
            result.insert(key.clone(), value.clone());
        }
    }
    if let Some(hash) = patch_hash {
        result.insert("canonical_patch_hash".into(), json!(hash));
    }
    result.remove("supervisor_child_pid");
    if result.contains_key("captured_inputs") {
        result.insert("supervisor_child_pid".into(), json!(child_pid));
    }
    result.insert("queue_wait_ms".into(), json!(queue_wait_ms));

    let mut out = json!({
        "supervisor_protocol_version": SUPERVISOR_PROTOCOL_VERSION,
        "request_id": client_request_id,
        "session_id": session_id,
        "generation": generation,
        "ok": true,
    });
    let map = out.as_object_mut().unwrap();
    for (key, value) in &result {
        map.insert(key.clone(), value.clone());
    }
    serde_json::to_string(&out).unwrap()
}

/// 新实现（`RawValue` 透传）：仅拆顶层键 + 原地删信封键 + 直接按原始 JSON 切片写出。
fn raw_forward_line(
    worker_line: &str,
    client_request_id: &str,
    session_id: &str,
    generation: u64,
    patch_hash: Option<&str>,
    child_pid: u32,
    queue_wait_ms: f64,
) -> String {
    let WorkerJson::Object(fields) = parse_worker_line(worker_line).expect("合法 worker JSON")
    else {
        panic!("期望 JSON 对象");
    };
    let finalized = finalize_worker_response(fields, patch_hash.map(str::to_string), child_pid);
    let mut body = ResponseBody::Raw(finalized);
    body.insert_field("queue_wait_ms", json!(queue_wait_ms));
    Response::ok_body(client_request_id, body)
        .with_session(session_id, generation)
        .to_line()
}

/// 新实现的流式写出（对应 `lib.rs` 里 `stdout` 写线程的真实路径：零整行 `String` 中间分配）。
fn raw_forward_stream(
    worker_line: &str,
    client_request_id: &str,
    session_id: &str,
    generation: u64,
    patch_hash: Option<&str>,
    child_pid: u32,
    queue_wait_ms: f64,
) -> Vec<u8> {
    let WorkerJson::Object(fields) = parse_worker_line(worker_line).expect("合法 worker JSON")
    else {
        panic!("期望 JSON 对象");
    };
    let finalized = finalize_worker_response(fields, patch_hash.map(str::to_string), child_pid);
    let mut body = ResponseBody::Raw(finalized);
    body.insert_field("queue_wait_ms", json!(queue_wait_ms));
    let resp = Response::ok_body(client_request_id, body).with_session(session_id, generation);
    let mut buf = Vec::with_capacity(worker_line.len() + 256);
    resp.write_line(&mut buf).unwrap();
    buf
}

/// 构造贴近真实渲染输出的 worker 响应行：包含指定体积的内联 SVG（带引号、反斜杠、
/// 换行、Unicode 数学/中文符号）和含大量浮点/坐标节点的 manifest。
fn build_realistic_worker_line(target_svg_bytes: usize, manifest_elements: usize) -> String {
    let chunk = "<g id=\"p_01\" transform=\"translate(12.5,34.25)\">\n\
        <path d=\"M 0 0 L 123.456 78.901 C 10.5 20.5, 30.25 40.75, 50.0 60.0 Z\" \
        style=\"fill:#1f77b4;stroke:#222;stroke-width:0.75\"/>\n\
        <text x=\"12.5\" y=\"44.0\">浓度 (µmol·L⁻¹) — α/β ± 0.05 \\ \"图1\"</text>\n\
        </g>\n";
    let mut svg = String::with_capacity(target_svg_bytes + chunk.len() + 64);
    svg.push_str("<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 800 600\">\n");
    while svg.len() < target_svg_bytes {
        svg.push_str(chunk);
    }
    svg.push_str("</svg>");

    let elements: Vec<Value> = (0..manifest_elements)
        .map(|i| {
            json!({
                "gid": format!("el_{i:05}"),
                "kind": if i % 3 == 0 { "text" } else { "path" },
                "bbox": [i as f64 * 0.25, i as f64 * 0.5, 12.3456789, 4.5e-3],
                "label": format!("样本-{i} (µm, 10⁻¹)"),
                "visible": i % 2 == 0,
                "zorder": i,
            })
        })
        .collect();

    json!({
        "ok": true,
        "protocol_version": WORKER_PROTOCOL_VERSION,
        "request_id": "r-bench-1",
        "worker_generation": 3,
        "render_revision": 12,
        "svg": svg,
        "manifest": {
            "stem": "Fig1_中文",
            "size_mm": [180.0, 120.5],
            "elements": elements,
            "big_int": 9007199254740993_u64,
        },
        "warnings": ["font fallback: \"DejaVu Sans\" → Arial"],
    })
    .to_string()
}

#[test]
fn wire_equivalence_for_large_svg_and_rich_manifest() {
    let line = build_realistic_worker_line(1024 * 1024, 500);
    let old_out = legacy_forward_line(
        &line,
        "c-42",
        "s-boot-1",
        3,
        Some("deadbeef01234567"),
        4321,
        1.25,
    );
    let new_out = raw_forward_line(
        &line,
        "c-42",
        "s-boot-1",
        3,
        Some("deadbeef01234567"),
        4321,
        1.25,
    );
    let streamed_out = String::from_utf8(raw_forward_stream(
        &line,
        "c-42",
        "s-boot-1",
        3,
        Some("deadbeef01234567"),
        4321,
        1.25,
    ))
    .unwrap();

    assert!(!new_out.contains('\n'), "输出必须严格为单行 JSON");
    assert!(!new_out.contains('\r'), "输出不得含裸 CR");
    assert_eq!(
        new_out, streamed_out,
        "to_line 与 write_line 必须逐字节一致"
    );

    let old_val: Value = serde_json::from_str(&old_out).unwrap();
    let new_val: Value = serde_json::from_str(&new_out).unwrap();
    assert_eq!(old_val, new_val);
    // 确认信封字段被正确剥离，业务字段完整保留
    assert!(new_val.get("worker_generation").is_none());
    assert!(new_val.get("render_revision").is_none());
    assert!(new_val.get("protocol_version").is_none());
    assert_eq!(new_val["request_id"], "c-42");
    assert_eq!(new_val["session_id"], "s-boot-1");
    assert_eq!(new_val["generation"], 3);
    assert_eq!(new_val["canonical_patch_hash"], "deadbeef01234567");
    assert_eq!(new_val["queue_wait_ms"], 1.25);
    assert!(new_val["svg"].as_str().unwrap().len() >= 1024 * 1024);
}

#[test]
fn wire_equivalence_across_edge_cases() {
    let cases: Vec<(&str, String, Option<&str>)> = vec![
        (
            "minimal_ok_missing_optional_fields",
            r#"{"ok":true,"protocol_version":1,"request_id":"r-1"}"#.to_string(),
            None,
        ),
        (
            "escaped_quotes_slashes_newlines_tabs_control_and_unicode",
            r#"{"ok":true,"protocol_version":1,"request_id":"r-2","svg":"<svg title=\"a\\b\/c\nd\te\u000b\">中文 µm ⁻¹ 😀 \u4e2d</svg>","manifest":{"k\"1":"v\\2\n3","num":1e-12,"huge":123456789012345678901234567890}}"#.to_string(),
            Some("abc123"),
        ),
        (
            "unicode_escaped_top_level_keys",
            r#"{"\u006fk":true,"protocol_version":1,"request_id":"r-3","svg":"<svg/>"}"#.to_string(),
            None,
        ),
        (
            "duplicate_top_level_keys_last_wins",
            r#"{"ok":true,"protocol_version":1,"request_id":"r-4","svg":"first","svg":"second"}"#
                .to_string(),
            None,
        ),
        (
            "captured_inputs_replaces_forged_pid",
            r#"{"ok":true,"protocol_version":1,"request_id":"r-5","captured_inputs":{"v":1},"supervisor_child_pid":99999,"svg":"<svg/>"}"#.to_string(),
            None,
        ),
        (
            "forged_pid_without_captured_inputs_is_stripped",
            r#"{"ok":true,"protocol_version":1,"request_id":"r-6","supervisor_child_pid":99999,"svg":"<svg/>"}"#.to_string(),
            None,
        ),
        (
            "embedded_cr_in_json_whitespace_is_sanitized_to_single_line",
            "{\"ok\":true,\"protocol_version\":1,\"request_id\":\"r-7\",\"manifest\":{\r\"a\":1,\r\"b\":[1,\r2]}}"
                .to_string(),
            None,
        ),
    ];

    for (name, worker_line, hash) in cases {
        let old_out = legacy_forward_line(&worker_line, "c-1", "s-1", 2, hash, 777, 0.5);
        let new_out = raw_forward_line(&worker_line, "c-1", "s-1", 2, hash, 777, 0.5);
        assert!(
            !new_out.contains('\n') && !new_out.contains('\r'),
            "[{name}] 输出含换行或 CR"
        );
        let old_val: Value = serde_json::from_str(&old_out)
            .unwrap_or_else(|e| panic!("[{name}] old parse failed: {e}"));
        let new_val: Value = serde_json::from_str(&new_out)
            .unwrap_or_else(|e| panic!("[{name}] new parse failed: {e}\n{new_out}"));
        assert_eq!(old_val, new_val, "[{name}] 线格式不等价");
    }
}

#[test]
fn colliding_envelope_keys_never_produce_duplicate_json_keys() {
    // 复现 open_session 形状：body 和 with_session 都带 session_id，输出里只能出现一次。
    let resp = Response::ok(
        "c-open",
        json!({
            "session_id": "s-1",
            "spec_hash": "h",
            "reused": true,
            "worker_protocol_version": 1,
        }),
    )
    .with_session("s-1", 1);
    let line = resp.to_line();
    assert_eq!(
        line.matches("\"session_id\"").count(),
        1,
        "session_id 不允许重复输出: {line}"
    );
    let parsed: Value = serde_json::from_str(&line).unwrap();
    assert_eq!(parsed["session_id"], "s-1");
    assert_eq!(parsed["generation"], 1);
    assert_eq!(parsed["ok"], true);
}

/// 上一条走 `Value` 体；worker 响应走的是 `Raw` 体，碰撞检测是另一条分支，要单独看护。
#[test]
fn colliding_envelope_keys_in_a_raw_body_are_written_once() {
    let line = r#"{"ok":true,"supervisor_protocol_version":7,"session_id":"w-1","generation":9,"svg":"<svg/>"}"#;
    let Ok(WorkerJson::Object(fields)) = parse_worker_line(line) else {
        panic!("合法对象必须解析成 Object");
    };
    let out = Response::ok_raw("c-raw", finalize_worker_response(fields, None, 1))
        .with_session("s-1", 1)
        .to_line();
    for key in ["supervisor_protocol_version", "session_id", "generation"] {
        assert_eq!(
            out.matches(&format!("\"{key}\":")).count(),
            1,
            "{key} 不允许重复输出: {out}"
        );
    }
    // 同名键以响应体那一份为准，与旧实现 `map.insert` 的覆盖语义一致
    let parsed: Value = serde_json::from_str(&out).unwrap();
    assert_eq!(parsed["supervisor_protocol_version"], 7);
    assert_eq!(parsed["session_id"], "w-1");
    assert_eq!(parsed["generation"], 9);
}

#[test]
fn error_responses_keep_exact_wire_shape() {
    let mut err = ProtoError::new("unknown_stem", false, "stem 不存在: X").with_traceback("tb\n2");
    err.extra = json!({"known": ["Fig1", "Fig2"], "code": "forged"});
    let resp = Response::err(Some("c-err".into()), err).with_session("s-1", 4);
    let line = resp.to_line();
    let parsed: Value = serde_json::from_str(&line).unwrap();
    assert_eq!(parsed["supervisor_protocol_version"], 1);
    assert_eq!(parsed["request_id"], "c-err");
    assert_eq!(parsed["session_id"], "s-1");
    assert_eq!(parsed["generation"], 4);
    assert_eq!(parsed["ok"], false);
    assert_eq!(parsed["error"]["code"], "unknown_stem");
    assert_eq!(parsed["error"]["retryable"], false);
    assert_eq!(parsed["error"]["message"], "stem 不存在: X");
    assert_eq!(parsed["error"]["traceback"], "tb\n2");
    assert_eq!(parsed["error"]["known"], json!(["Fig1", "Fig2"]));
}

#[test]
fn malformed_and_non_object_worker_lines_preserve_classification() {
    // 合法但非对象的 JSON → NonObject（交给 await_response 报 protocol_mismatch，不归为 Garbage）
    for valid_non_obj in ["[1,2,3]", "\"hello\"", "42", "true", "null"] {
        assert!(
            matches!(parse_worker_line(valid_non_obj), Ok(WorkerJson::NonObject)),
            "期望 NonObject: {valid_non_obj}"
        );
    }
    // 畸形 JSON → Err（归为 Garbage）
    for malformed in [
        "这不是 JSON",
        r#"{"ok":true"#,
        r#"{"ok":true} trailing"#,
        r#"{"ok":true,"svg":"\x"}"#,
        "{\"ok\":true,\"svg\":\"raw\nnewline\"}",
        "[1, 2",
    ] {
        assert!(
            parse_worker_line(malformed).is_err(),
            "畸形 JSON 必须拒绝: {malformed}"
        );
    }
}

/// 测试侧读一行响应的外部期限：workerd 自己的握手 / 请求超时管不到它的响应写端，
/// 停在那里时要靠这里判失败，而不是让 `cargo test` 一直挂着。要大于请求里的 `timeout_ms`。
const RESPONSE_DEADLINE: Duration = Duration::from_secs(30);

/// 断言失败（含到期）时收掉 workerd，不留孤儿进程；管道随之 EOF，读线程也退出。
struct KillOnDrop(Child);

impl Drop for KillOnDrop {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn spawn_line_reader(stdout: impl Read + Send + 'static) -> mpsc::Receiver<String> {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines() {
            let Ok(line) = line else { break };
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    rx
}

fn recv_line(lines: &mpsc::Receiver<String>, deadline: Duration) -> String {
    lines
        .recv_timeout(deadline)
        .unwrap_or_else(|err| panic!("{deadline:?} 内没有收到完整的一行响应: {err}"))
}

/// 反证：对端写了半行就停住（管道开着、没有换行）时，到期判失败而不是一直等。
#[test]
fn partial_response_line_fails_at_the_deadline() {
    struct StallAfterPartialLine {
        sent: bool,
        release: mpsc::Receiver<()>,
    }
    impl Read for StallAfterPartialLine {
        fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
            if self.sent {
                let _ = self.release.recv(); // 测试结束（发送端丢弃）才 EOF
                return Ok(0);
            }
            self.sent = true;
            let part = b"{\"ok\":true";
            buf[..part.len()].copy_from_slice(part);
            Ok(part.len())
        }
    }
    let (_hold, release) = mpsc::channel();
    let lines = spawn_line_reader(StallAfterPartialLine {
        sent: false,
        release,
    });
    let stalled = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        recv_line(&lines, Duration::from_millis(100))
    }));
    assert!(stalled.is_err(), "半行响应不该被当成一条完整响应");
}

#[test]
fn end_to_end_workerd_binary_passes_large_svg_intact() {
    // 通过真实 tavotto-workerd 二进制端到端转发 2 MiB 内联 SVG（含引号/反斜杠/换行/Unicode）
    let python = std::env::var("PYTHON").unwrap_or_else(|_| "python3".to_string());
    let inline_worker = r#"
import json, sys
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
chunk = '<g id="p"><path d="M0 0 L10 10"/><text>浓度 (µmol·L⁻¹) \\ "图1"\n</text></g>\n'
svg = '<svg xmlns="http://www.w3.org/2000/svg">' + (chunk * 26000) + '</svg>'
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    cmd = req.get("cmd")
    if cmd == "shutdown":
        break
    resp = {
        "ok": True,
        "protocol_version": 1,
        "request_id": req["request_id"],
        "worker_generation": req.get("worker_generation"),
        "render_revision": req.get("render_revision"),
    }
    if cmd == "render":
        resp["svg"] = svg
        resp["manifest"] = {"stem": req.get("stem"), "elements": [{"gid": "g0", "bbox": [0.0, 1.5, 2.25, 3.75]}]}
    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
    sys.stdout.flush()
"#;

    let mut child = KillOnDrop(
        Command::new(env!("CARGO_BIN_EXE_tavotto-workerd"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()
            .expect("起 tavotto-workerd"),
    );
    let mut stdin = child.0.stdin.take().unwrap();
    let lines = spawn_line_reader(child.0.stdout.take().unwrap());

    let mut call = |req: Value| -> Value {
        writeln!(stdin, "{req}").unwrap();
        stdin.flush().unwrap();
        let out = recv_line(&lines, RESPONSE_DEADLINE);
        serde_json::from_str(&out).expect("workerd 响应必须是合法 JSON")
    };

    let open = call(json!({
        "supervisor_protocol_version": 1,
        "request_id": "c-1",
        "op": "open_session",
        "payload": {
            "argv": [python, "-c", inline_worker],
            "handshake_timeout_ms": 15000,
        }
    }));
    assert_eq!(open["ok"], true, "open 失败: {open}");
    let sid = open["session_id"].as_str().unwrap().to_string();

    let render = call(json!({
        "supervisor_protocol_version": 1,
        "request_id": "c-2",
        "op": "render",
        "session_id": sid,
        "stem": "FigLarge",
        "payload": {"patches": [{"gid": "g0", "prop": "text", "value": "hi"}]},
        "timeout_ms": 15000,
    }));
    assert_eq!(render["ok"], true, "render 失败: {render}");
    let svg = render["svg"].as_str().unwrap();
    assert!(
        svg.len() > 2 * 1024 * 1024,
        "SVG 体积应大于 2 MiB，实际 {}",
        svg.len()
    );
    assert!(svg.starts_with("<svg xmlns=\"http://www.w3.org/2000/svg\">"));
    assert!(svg.ends_with("</svg>"));
    assert!(svg.contains("浓度 (µmol·L⁻¹) \\ \"图1\"\n"));
    assert_eq!(render["manifest"]["stem"], "FigLarge");
    assert!(render["canonical_patch_hash"].as_str().is_some());
    assert!(render["queue_wait_ms"].as_f64().is_some());
    assert!(render.get("worker_generation").is_none());

    let _ = call(json!({
        "supervisor_protocol_version": 1,
        "request_id": "c-3",
        "op": "shutdown",
        "payload": {}
    }));
    let end = Instant::now() + RESPONSE_DEADLINE;
    while child.0.try_wait().expect("查 workerd 退出状态").is_none() {
        assert!(Instant::now() < end, "workerd 收到 shutdown 后没有按时退出");
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// 性能对比基准：比较旧 `serde_json::Value` DOM 路径与新 `RawValue` 透传路径在
/// 1 MiB / 8 MiB / 16 MiB 内联 SVG 响应上的耗时，并同时断言 100% JSON 等价。
///
/// 运行方式：
/// `cargo test --release --test raw_passthrough bench_raw_passthrough_vs_value_dom -- --ignored --nocapture`
#[test]
#[ignore]
fn bench_raw_passthrough_vs_value_dom() {
    let cases = [
        ("1 MiB", 1024 * 1024, 500, 20),
        ("8 MiB", 8 * 1024 * 1024, 2000, 10),
        ("16 MiB", 16 * 1024 * 1024, 4000, 6),
    ];

    println!("\n=== tavotto-workerd RawValue 透传性能基准（release）===");
    for (label, svg_bytes, elements, iters) in cases {
        let line = build_realistic_worker_line(svg_bytes, elements);
        let line_mib = line.len() as f64 / (1024.0 * 1024.0);

        // 先做一次预热并验证 100% JSON 等价
        let old_once = legacy_forward_line(&line, "c-1", "s-1", 1, Some("abc"), 123, 0.25);
        let new_once = raw_forward_line(&line, "c-1", "s-1", 1, Some("abc"), 123, 0.25);
        let stream_once = raw_forward_stream(&line, "c-1", "s-1", 1, Some("abc"), 123, 0.25);
        assert_eq!(new_once.as_bytes(), stream_once.as_slice());
        let old_val: Value = serde_json::from_str(&old_once).unwrap();
        let new_val: Value = serde_json::from_str(&new_once).unwrap();
        assert_eq!(old_val, new_val, "[{label}] JSON 等价断言失败");

        let mut old_times = Vec::with_capacity(iters);
        for _ in 0..iters {
            let t0 = Instant::now();
            let out = legacy_forward_line(&line, "c-1", "s-1", 1, Some("abc"), 123, 0.25);
            std::hint::black_box(&out);
            old_times.push(t0.elapsed().as_secs_f64() * 1000.0);
        }

        let mut new_times = Vec::with_capacity(iters);
        for _ in 0..iters {
            let t0 = Instant::now();
            let out = raw_forward_line(&line, "c-1", "s-1", 1, Some("abc"), 123, 0.25);
            std::hint::black_box(&out);
            new_times.push(t0.elapsed().as_secs_f64() * 1000.0);
        }

        let mut stream_times = Vec::with_capacity(iters);
        for _ in 0..iters {
            let t0 = Instant::now();
            let out = raw_forward_stream(&line, "c-1", "s-1", 1, Some("abc"), 123, 0.25);
            std::hint::black_box(&out);
            stream_times.push(t0.elapsed().as_secs_f64() * 1000.0);
        }

        old_times.sort_by(|a, b| a.total_cmp(b));
        new_times.sort_by(|a, b| a.total_cmp(b));
        stream_times.sort_by(|a, b| a.total_cmp(b));

        let old_med = old_times[iters / 2];
        let new_med = new_times[iters / 2];
        let stream_med = stream_times[iters / 2];
        println!(
            "{label:>6} (line={line_mib:.2} MiB, manifest={elements} els, iters={iters}): \
             BEFORE={old_med:.2} ms | AFTER(to_line)={new_med:.2} ms ({:.2}x) | AFTER(write_line)={stream_med:.2} ms ({:.2}x) | JSON_EQ=PASS",
            old_med / new_med,
            old_med / stream_med
        );
    }
}
