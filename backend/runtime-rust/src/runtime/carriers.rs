//! gen-runtime · 能力载体执行：Function/Module/Command 进程执行、Local Service 启动与 HTTP 就绪探测。

use super::*;
use crate::json::{self, Json};
use std::collections::BTreeMap;
use std::fs;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub(crate) struct ExecCtx<'a> {
    pub(crate) worktree: &'a Path,
    pub(crate) input: &'a Json,
    pub(crate) sandbox: bool,
    pub(crate) allow_network: bool,
    pub(crate) timeout: Duration,
    pub(crate) memory_limit_kb: u64,
    pub(crate) output_cap: usize,
}

pub(crate) struct ExecResult {
    pub(crate) status: String,
    pub(crate) reason: Option<String>,
    pub(crate) fields: Vec<(&'static str, Json)>,
}

impl ExecResult {
    pub(crate) fn status(s: &str, reason: Option<String>) -> ExecResult {
        ExecResult { status: s.into(), reason, fields: vec![] }
    }
    pub(crate) fn ok_value(v: Json) -> ExecResult {
        ExecResult { status: "succeeded".into(), reason: None, fields: vec![("output", v)] }
    }
}

pub(crate) fn proc_fields(o: &ProcOutcome) -> Vec<(&'static str, Json)> {
    let mut f = Vec::new();
    f.push(("exitCode", o.exit_code.map(|c| Json::n(c as f64)).unwrap_or(Json::Null)));
    if let Some(s) = o.signal {
        f.push(("signal", Json::n(s as f64)));
    }
    f.push(("stdout", Json::s(String::from_utf8_lossy(&o.stdout).to_string())));
    f.push(("stderr", Json::s(String::from_utf8_lossy(&o.stderr).to_string())));
    f.push(("stdoutTruncated", Json::Bool(o.stdout_truncated)));
    f.push(("stderrTruncated", Json::Bool(o.stderr_truncated)));
    f.push(("peakTreeRssKb", Json::n(o.peak_rss_kb as f64)));
    f.push(("processDurationMs", Json::n(o.duration_ms as f64)));
    f
}

pub(crate) fn classify(o: &ProcOutcome) -> (String, Option<String>) {
    if o.timed_out {
        ("timed_out".into(), Some("timeout: process tree killed".into()))
    } else if o.memory_exceeded {
        ("memory_exceeded".into(), Some(format!("tree RSS exceeded limit (peak {} kB): killed", o.peak_rss_kb)))
    } else if o.exit_code == Some(0) {
        ("succeeded".into(), None)
    } else {
        ("failed".into(), Some(match (o.exit_code, o.signal) {
            (Some(c), _) => format!("exit code {c}"),
            (None, Some(s)) => format!("killed by signal {s}"),
            _ => "terminated".into(),
        }))
    }
}

pub(crate) fn input_args(input: &Json) -> Result<Vec<String>, String> {
    match input.get("args") {
        None => Ok(vec![]),
        Some(Json::Arr(a)) => a
            .iter()
            .map(|v| v.as_str().map(|s| s.to_string()).ok_or("input.args must be strings".to_string()))
            .collect(),
        Some(_) => Err("input.args must be an array".into()),
    }
}

pub(crate) fn run_proc(argv: &[String], ctx: &ExecCtx, stdin_data: Option<&[u8]>) -> ExecResult {
    match spawn_monitored(argv, ctx.worktree, ctx.sandbox, ctx.allow_network, stdin_data, ctx.timeout, ctx.memory_limit_kb, ctx.output_cap, None) {
        Ok((o, _, _)) => {
            let (status, reason) = classify(&o);
            let mut r = ExecResult { status, reason, fields: proc_fields(&o) };
            // 约定：stdout 若是 JSON 则同时给出解析后的 output，便于后续工位接力
            if r.status == "succeeded" {
                if let Ok(v) = json::parse(String::from_utf8_lossy(&o.stdout).trim()) {
                    r.fields.push(("output", v));
                }
            }
            r.fields.push(("argv", Json::Arr(argv.iter().map(Json::s).collect())));
            r
        }
        Err(e) => ExecResult::status("failed", Some(e)),
    }
}

pub(crate) fn run_module(interpreter: &str, path: &str, ctx: &ExecCtx) -> ExecResult {
    let module = match confine(ctx.worktree, path) {
        Ok(p) if p.is_file() => p,
        Ok(_) => return ExecResult::status("failed", Some(format!("module not found: {path}"))),
        Err(e) => return ExecResult::status("denied", Some(e)),
    };
    let args = match input_args(ctx.input) {
        Ok(a) => a,
        Err(e) => return ExecResult::status("invalid", Some(e)),
    };
    if let Err(e) = check_arg_paths(ctx.worktree, &args) {
        return ExecResult::status("denied", Some(e));
    }
    let mut argv = vec![interpreter.to_string(), module.to_string_lossy().to_string()];
    argv.extend(args);
    // 模块约定：input 整体以 JSON 写入 stdin，模块可选择读取
    let stdin_data = ctx.input.to_string_compact();
    run_proc(&argv, ctx, Some(stdin_data.as_bytes()))
}

pub(crate) fn run_command(cap_id: &str, prefix: &[String], ctx: &ExecCtx) -> ExecResult {
    let args = match input_args(ctx.input) {
        Ok(a) => a,
        Err(e) => return ExecResult::status("invalid", Some(e)),
    };
    let mut argv = prefix.to_vec();
    if cap_id == "cmd.sh-script" {
        let Some(script) = ctx.input.get("script").and_then(|x| x.as_str()) else {
            return ExecResult::status("invalid", Some("input.script required".into()));
        };
        match confine(ctx.worktree, script) {
            Ok(p) if p.is_file() => argv.push(p.to_string_lossy().to_string()),
            Ok(_) => return ExecResult::status("failed", Some(format!("script not found: {script}"))),
            Err(e) => return ExecResult::status("denied", Some(e)),
        }
    }
    if let Err(e) = check_arg_paths(ctx.worktree, &args) {
        return ExecResult::status("denied", Some(e));
    }
    argv.extend(args);
    let stdin_data = ctx.input.get("stdin").and_then(|x| x.as_str()).map(|s| s.as_bytes().to_vec());
    run_proc(&argv, ctx, stdin_data.as_deref())
}

// -------------------------------------------------------------- service

pub(crate) fn http_request(port: u16, method: &str, path: &str, body: Option<&str>, timeout: Duration) -> Result<(u16, String), String> {
    let addr: SocketAddr = format!("127.0.0.1:{port}").parse().unwrap();
    let mut s = TcpStream::connect_timeout(&addr, timeout).map_err(|e| format!("connect: {e}"))?;
    s.set_read_timeout(Some(timeout)).ok();
    s.set_write_timeout(Some(timeout)).ok();
    let body = body.unwrap_or("");
    let req = format!(
        "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    );
    s.write_all(req.as_bytes()).map_err(|e| format!("write: {e}"))?;
    let mut raw = Vec::new();
    let _ = s.read_to_end(&mut raw);
    let text = String::from_utf8_lossy(&raw).to_string();
    let status = text.split_whitespace().nth(1).and_then(|c| c.parse().ok()).ok_or("bad HTTP response")?;
    let payload = text.split_once("\r\n\r\n").map(|(_, b)| b.to_string()).unwrap_or_default();
    Ok((status, payload))
}

pub(crate) fn free_port() -> Result<u16, String> {
    let l = std::net::TcpListener::bind("127.0.0.1:0").map_err(|e| e.to_string())?;
    l.local_addr().map(|a| a.port()).map_err(|e| e.to_string())
}

pub(crate) fn run_service(template: &[String], ready_path: &str, ctx: &ExecCtx) -> ExecResult {
    // 服务必须能从宿主回环访问：bwrap 下不能 --unshare-net。文件系统边界仍由 bwrap 保证；
    // 服务只绑定 127.0.0.1。
    let port = match free_port() {
        Ok(p) => p,
        Err(e) => return ExecResult::status("failed", Some(e)),
    };
    let argv: Vec<String> = template.iter().map(|a| a.replace("{port}", &port.to_string())).collect();
    let ready_path = ctx.input.get("readyPath").and_then(|x| x.as_str()).unwrap_or(ready_path).to_string();
    let probe_timeout = ctx.timeout;
    let checker = move |_h: &ProcHandle| http_request(port, "GET", &ready_path, None, Duration::from_millis(500)).map(|(s, _)| s < 500).unwrap_or(false);
    let spawned = spawn_monitored(&argv, ctx.worktree, ctx.sandbox, true, None, probe_timeout, ctx.memory_limit_kb, ctx.output_cap, Some(&checker));
    let (mut o, child, ready) = match spawned {
        Ok(v) => v,
        Err(e) => return ExecResult::status("failed", Some(e)),
    };
    let Some(mut child) = child else {
        let (mut st, mut why) = classify(&o);
        if st == "succeeded" || st == "failed" {
            why = Some(format!("service exited before becoming ready ({})", why.unwrap_or_default()));
            st = if o.timed_out { "timed_out".into() } else { "failed".into() };
        }
        let _ = ready;
        return ExecResult { status: st, reason: why, fields: proc_fields(&o) };
    };
    let pid = o.pid;
    let start = Instant::now();
    let mut steps_out = Vec::new();
    let mut status = "succeeded".to_string();
    let mut reason = None;
    let steps = ctx.input.get("steps").and_then(|s| s.as_arr()).cloned().unwrap_or_else(|| {
        let mut d = Json::obj();
        d.set("method", Json::s("GET"));
        d.set("path", Json::s("/"));
        vec![d]
    });
    let mut peak = o.peak_rss_kb;
    for st in &steps {
        if start.elapsed() > ctx.timeout {
            status = "timed_out".into();
            reason = Some("service call exceeded timeout".into());
            break;
        }
        let method = st.get("method").and_then(|x| x.as_str()).unwrap_or("GET").to_uppercase();
        let path = st.get("path").and_then(|x| x.as_str()).unwrap_or("/");
        if !path.starts_with('/') || path.contains("..") || !method.chars().all(|c| c.is_ascii_uppercase()) {
            status = "denied".into();
            reason = Some(format!("invalid service step {method} {path}"));
            break;
        }
        let body = st.get("body").map(|b| match b { Json::Str(s) => s.clone(), other => other.to_string_compact() });
        let remaining = ctx.timeout.saturating_sub(start.elapsed()).max(Duration::from_millis(100));
        let mut rec = Json::obj();
        rec.set("method", Json::s(&method));
        rec.set("path", Json::s(path));
        match http_request(port, &method, path, body.as_deref(), remaining) {
            Ok((code, payload)) => {
                rec.set("httpStatus", Json::n(code as f64));
                let truncated = payload.len() > ctx.output_cap;
                rec.set("body", Json::s(payload.chars().take(ctx.output_cap).collect::<String>()));
                rec.set("bodyTruncated", Json::Bool(truncated));
                if let Ok(v) = json::parse(payload.trim()) {
                    rec.set("json", v);
                }
                let expect = st.get("expectStatus").and_then(|x| x.as_u64()).unwrap_or(200) as u16;
                steps_out.push(rec);
                if code != expect {
                    status = "failed".into();
                    reason = Some(format!("{method} {path} -> HTTP {code}, expected {expect}"));
                    break;
                }
            }
            Err(e) => {
                rec.set("error", Json::s(&e));
                steps_out.push(rec);
                status = "failed".into();
                reason = Some(format!("{method} {path}: {e}"));
                break;
            }
        }
        let rss = tree_rss_kb(pid);
        peak = peak.max(rss);
        if ctx.memory_limit_kb > 0 && rss > ctx.memory_limit_kb {
            status = "memory_exceeded".into();
            reason = Some(format!("service tree RSS {rss} kB exceeded limit"));
            break;
        }
        if let Ok(Some(_)) = child.try_wait() {
            status = "failed".into();
            reason = Some("service exited during calls".into());
            break;
        }
    }
    kill_tree(pid);
    let _ = child.kill();
    let _ = child.wait();
    kill_tree(pid);
    o.peak_rss_kb = peak;
    o.duration_ms += start.elapsed().as_millis() as u64;
    if let Some((so, se)) = SERVICE_SINKS.lock().unwrap().remove(&pid) {
        let (a, at) = so.lock().unwrap().clone();
        let (b, bt) = se.lock().unwrap().clone();
        o.stdout = a;
        o.stdout_truncated = at;
        o.stderr = b;
        o.stderr_truncated = bt;
    }
    o.exit_code = None;
    let mut fields = proc_fields(&o);
    fields.retain(|(k, _)| *k != "exitCode");
    fields.push(("port", Json::n(port as f64)));
    fields.push(("steps", Json::Arr(steps_out)));
    fields.push(("recycled", Json::Bool(!tree_pids(pid).iter().any(|p| *p != pid && Path::new(&format!("/proc/{p}")).exists()))));
    fields.push(("argv", Json::Arr(argv.iter().map(Json::s).collect())));
    ExecResult { status, reason, fields }
}

