// 实时进程扫描 (/proc) (第三刀: 自 main.rs 原文拆出, 行为不变)
use std::fs;
use std::path::Path;

// ---------- 实时进程扫描 (/proc, 零依赖, 毫秒级) ----------
#[derive(Debug, Clone)]
pub(crate) struct LiveProc {
    pub(crate) pid: u32,
    pub(crate) agent: String,
    pub(crate) kind: String, // "worker" | "daemon"
    pub(crate) comm: String,
}

pub(crate) fn classify_agent_proc(comm: &str, cmdline_parts: &[String]) -> Option<(&'static str, &'static str)> {
    let c = comm.trim().to_ascii_lowercase();
    // 排除自身及常见外壳/过滤工具
    if matches!(
        c.as_str(),
        "console-core" | "grep" | "rg" | "ps" | "timeout" | "bash" | "sh" | "zsh" | "fish"
    ) {
        return None;
    }
    let bin = cmdline_parts
        .first()
        .map(|s| {
            Path::new(s)
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or("")
                .to_ascii_lowercase()
        })
        .unwrap_or_default();
    let joined = cmdline_parts.join(" ").to_ascii_lowercase();
    let is_daemon = joined.contains(" serve") || joined.contains("--service") || joined.contains("daemon");

    if c == "agy" || bin == "agy" || c == "antigravity" || bin == "antigravity" {
        return Some(("agy", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "claude" || bin == "claude" || joined.contains("@anthropic-ai/claude-code") {
        return Some(("claude-code", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "codex" || bin == "codex" || joined.contains("@openai/codex") {
        return Some(("codex", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "opencode" || bin == "opencode" {
        return Some(("opencode", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "qoder" || bin == "qoder" {
        return Some(("qoder", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "zcode" || bin == "zcode" {
        return Some(("zcode", if is_daemon { "daemon" } else { "worker" }));
    }
    if c == "gemini" || bin == "gemini" {
        return Some(("gemini", if is_daemon { "daemon" } else { "worker" }));
    }
    None
}

#[inline]
pub(crate) fn maybe_agent_comm(comm: &str) -> bool {
    let c = comm.trim();
    c.eq_ignore_ascii_case("agy")
        || c.eq_ignore_ascii_case("antigravity")
        || c.eq_ignore_ascii_case("claude")
        || c.eq_ignore_ascii_case("codex")
        || c.eq_ignore_ascii_case("opencode")
        || c.eq_ignore_ascii_case("qoder")
        || c.eq_ignore_ascii_case("zcode")
        || c.eq_ignore_ascii_case("gemini")
        || c.eq_ignore_ascii_case("node")
        || c.eq_ignore_ascii_case("nodejs")
        || c.eq_ignore_ascii_case("bun")
        || c.eq_ignore_ascii_case("deno")
        || c.eq_ignore_ascii_case("npx")
        || c.eq_ignore_ascii_case("npm")
        || c.eq_ignore_ascii_case("python")
        || c.eq_ignore_ascii_case("python3")
        || c.eq_ignore_ascii_case("env")
}

pub(crate) fn scan_live_processes() -> Vec<LiveProc> {
    let mut out = Vec::new();
    let rd = match fs::read_dir("/proc") {
        Ok(r) => r,
        Err(_) => return out,
    };
    let my_pid = std::process::id();
    let mut path_buf = String::with_capacity(48);
    for entry in rd.flatten() {
        let name = entry.file_name();
        let Some(ns) = name.to_str() else { continue };
        if !ns.as_bytes().first().map(|b| b.is_ascii_digit()).unwrap_or(false) {
            continue;
        }
        let pid: u32 = match ns.parse() {
            Ok(p) if p != my_pid => p,
            _ => continue,
        };
        path_buf.clear();
        path_buf.push_str("/proc/");
        path_buf.push_str(ns);
        path_buf.push_str("/comm");
        let comm = match fs::read_to_string(&path_buf) {
            Ok(s) => s.trim().to_string(),
            Err(_) => continue,
        };
        if !maybe_agent_comm(&comm) {
            continue;
        }
        path_buf.truncate(path_buf.len() - 4);
        path_buf.push_str("cmdline");
        let cmd_bytes = fs::read(&path_buf).unwrap_or_default();
        if cmd_bytes.is_empty() {
            continue;
        }
        let parts: Vec<String> = cmd_bytes
            .split(|b| *b == 0)
            .filter(|s| !s.is_empty())
            .take(8)
            .map(|s| String::from_utf8_lossy(s).to_string())
            .collect();
        if let Some((agent, kind)) = classify_agent_proc(&comm, &parts) {
            out.push(LiveProc {
                pid,
                agent: agent.to_string(),
                kind: kind.to_string(),
                comm,
            });
        }
    }
    out.sort_by_key(|p| p.pid);
    out
}
