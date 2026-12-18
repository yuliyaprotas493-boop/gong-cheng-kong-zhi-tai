// console-core: 控制台核心(Rust, 零依赖, 单二进制)
// 职责(不容易出错、要快的核心):
//   1. snapshot: 校验各 *-live.json 可解析/无密钥形状, 原子写一份紧凑总快照
//      console-snapshot.json(计数+新鲜度+哈希), 前端一次读取, 不再逐份等。
//   2. translate: 把执行者上报的审批原文转译成绽能看懂的卡:
//      一句话标题/这事干嘛/为什么要你定/选项(每个选项写清点了会怎样)。
//      原文只进 detail 折叠区, 不上卡面。无选项的卡不许产出。
// 用法:
//   console-core snapshot <data_dir> [out_path]
//   console-core translate <cards.json> [out_path]   // 输入: 数组或 {cards:[...]}
//   console-core selftest
// 退出码: 0 全过; 1 有校验失败(细节在输出 JSON); 2 用法错误。
use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

// ---------- 最小 JSON(解析+紧凑序列化), 零依赖 ----------
#[derive(Debug, Clone, PartialEq)]
enum J {
    Null,
    Bool(bool),
    Num(f64),
    Str(String),
    Arr(Vec<J>),
    Obj(Vec<(String, J)>),
}
impl J {
    fn get(&self, k: &str) -> Option<&J> {
        match self {
            J::Obj(m) => m.iter().find(|(a, _)| a == k).map(|(_, v)| v),
            _ => None,
        }
    }
    fn as_str(&self) -> &str {
        match self {
            J::Str(s) => s,
            _ => "",
        }
    }
    fn count(&self) -> usize {
        match self {
            J::Arr(a) => a.len(),
            J::Obj(m) => m.len(),
            _ => 0,
        }
    }
}
struct P<'a> {
    b: &'a [u8],
    i: usize,
}
impl<'a> P<'a> {
    fn ws(&mut self) {
        while self.i < self.b.len() && matches!(self.b[self.i], b' ' | b'\t' | b'\n' | b'\r') {
            self.i += 1;
        }
    }
    fn val(&mut self) -> Result<J, String> {
        self.ws();
        match self.b.get(self.i) {
            Some(b'{') => {
                self.i += 1;
                let mut m = Vec::new();
                self.ws();
                if self.b.get(self.i) == Some(&b'}') {
                    self.i += 1;
                    return Ok(J::Obj(m));
                }
                loop {
                    self.ws();
                    let k = match self.val()? {
                        J::Str(s) => s,
                        _ => return Err(format!("对象键不是字符串 @{}", self.i)),
                    };
                    self.ws();
                    if self.b.get(self.i) != Some(&b':') {
                        return Err(format!("缺冒号 @{}", self.i));
                    }
                    self.i += 1;
                    let v = self.val()?;
                    m.push((k, v));
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b'}') => {
                            self.i += 1;
                            return Ok(J::Obj(m));
                        }
                        _ => return Err(format!("对象未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'[') => {
                self.i += 1;
                let mut a = Vec::new();
                self.ws();
                if self.b.get(self.i) == Some(&b']') {
                    self.i += 1;
                    return Ok(J::Arr(a));
                }
                loop {
                    a.push(self.val()?);
                    self.ws();
                    match self.b.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b']') => {
                            self.i += 1;
                            return Ok(J::Arr(a));
                        }
                        _ => return Err(format!("数组未闭合 @{}", self.i)),
                    }
                }
            }
            Some(b'"') => Ok(J::Str(self.string()?)),
            Some(b't') => self.lit("true", J::Bool(true)),
            Some(b'f') => self.lit("false", J::Bool(false)),
            Some(b'n') => self.lit("null", J::Null),
            Some(c) if *c == b'-' || c.is_ascii_digit() => self.num(),
            _ => Err(format!("意外字符 @{}", self.i)),
        }
    }
    fn lit(&mut self, s: &str, v: J) -> Result<J, String> {
        if self.b[self.i..].starts_with(s.as_bytes()) {
            self.i += s.len();
            Ok(v)
        } else {
            Err(format!("字面量错误 @{}", self.i))
        }
    }
    fn num(&mut self) -> Result<J, String> {
        let st = self.i;
        while self.i < self.b.len()
            && matches!(self.b[self.i], b'0'..=b'9' | b'-' | b'+' | b'.' | b'e' | b'E')
        {
            self.i += 1;
        }
        std::str::from_utf8(&self.b[st..self.i])
            .map_err(|_| "数字编码错误".to_string())?
            .parse::<f64>()
            .map(J::Num)
            .map_err(|_| format!("数字错误 @{st}"))
    }
    fn string(&mut self) -> Result<String, String> {
        self.i += 1; // 开引号
        let mut out = String::new();
        loop {
            let c = *self.b.get(self.i).ok_or("字符串未闭合")?;
            match c {
                b'"' => {
                    self.i += 1;
                    return Ok(out);
                }
                b'\\' => {
                    self.i += 1;
                    let e = *self.b.get(self.i).ok_or("转义未闭合")?;
                    self.i += 1;
                    match e {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{8}'),
                        b'f' => out.push('\u{c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let h = |p: &mut P| -> Result<u32, String> {
                                let s = p
                                    .b
                                    .get(p.i..p.i + 4)
                                    .ok_or("unicode 转义太短")?;
                                p.i += 4;
                                u32::from_str_radix(
                                    std::str::from_utf8(s).map_err(|_| "unicode 编码")?,
                                    16,
                                )
                                .map_err(|_| "unicode 十六进制".to_string())
                            };
                            let mut cp = h(self)?;
                            if (0xD800..0xDC00).contains(&cp)
                                && self.b.get(self.i) == Some(&b'\\')
                                && self.b.get(self.i + 1) == Some(&b'u')
                            {
                                self.i += 2;
                                let lo = h(self)?;
                                cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                            }
                            out.push(char::from_u32(cp).unwrap_or('\u{fffd}'));
                        }
                        _ => return Err("未知转义".into()),
                    }
                }
                _ => {
                    // 只解码一个字符(按首字节定长), 不校验整个剩余切片
                    let len = if c < 0x80 {
                        1
                    } else if c >> 5 == 0b110 {
                        2
                    } else if c >> 4 == 0b1110 {
                        3
                    } else if c >> 3 == 0b11110 {
                        4
                    } else {
                        return Err("UTF-8 首字节错误".into());
                    };
                    let s = self
                        .b
                        .get(self.i..self.i + len)
                        .ok_or("UTF-8 截断")?;
                    let ch = std::str::from_utf8(s)
                        .map_err(|_| "UTF-8 错误".to_string())?
                        .chars()
                        .next()
                        .ok_or("空字符")?;
                    out.push(ch);
                    self.i += len;
                }
            }
        }
    }
}
fn parse(s: &str) -> Result<J, String> {
    let mut p = P { b: s.as_bytes(), i: 0 };
    let v = p.val()?;
    p.ws();
    if p.i != p.b.len() {
        return Err(format!("尾部多余内容 @{}", p.i));
    }
    Ok(v)
}
fn esc(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}
fn dump(v: &J, out: &mut String) {
    match v {
        J::Null => out.push_str("null"),
        J::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        J::Num(n) => {
            if n.fract() == 0.0 && n.abs() < 9e15 {
                out.push_str(&format!("{}", *n as i64));
            } else {
                out.push_str(&format!("{n}"));
            }
        }
        J::Str(s) => esc(s, out),
        J::Arr(a) => {
            out.push('[');
            for (i, x) in a.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                dump(x, out);
            }
            out.push(']');
        }
        J::Obj(m) => {
            out.push('{');
            for (i, (k, x)) in m.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                esc(k, out);
                out.push(':');
                dump(x, out);
            }
            out.push('}');
        }
    }
}
fn to_string(v: &J) -> String {
    let mut s = String::new();
    dump(v, &mut s);
    s
}
fn obj(pairs: Vec<(&str, J)>) -> J {
    J::Obj(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
}
fn s(v: &str) -> J {
    J::Str(v.to_string())
}

// ---------- 密钥形状扫描(与 refresh.py 同口径, 只报有无不回显) ----------
fn has_secret_shape(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    if lower.contains("enc:v2:") {
        return true;
    }
    let lbytes = lower.as_bytes();
    for pat in ["sk-", "bearer "] {
        let mut from = 0;
        while let Some(pos) = lower[from..].find(pat) {
            let abs = from + pos;
            let boundary_ok = abs == 0 || !lbytes[abs - 1].is_ascii_alphanumeric();
            if boundary_ok {
                let tail = &text[abs + pat.len()..];
                let run = tail
                    .chars()
                    .take_while(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.'))
                    .count();
                if run >= 16 {
                    return true;
                }
            }
            from = abs + pat.len();
        }
    }
    for key in ["api_key", "api-key", "apikey", "secret", "password", "access_token"] {
        let mut from = 0;
        while let Some(pos) = lower[from..].find(key) {
            let tail = &lower[from + pos + key.len()..];
            let t = tail.trim_start_matches([' ', '\t', '"', '\'']);
            if let Some(rest) = t.strip_prefix([':', '=']) {
                let rest = rest.trim_start();
                if (rest.starts_with('"') || rest.starts_with('\''))
                    && rest[1..].chars().take_while(|c| *c != '"' && *c != '\'').count() >= 8
                {
                    return true;
                }
            }
            from += pos + key.len();
        }
    }
    false
}

fn fnv1a(bytes: &[u8]) -> String {
    let mut h: u64 = 0xcbf29ce484222325;
    for b in bytes {
        h ^= *b as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    format!("{h:016x}")
}
fn now_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0)
}
fn iso_utc_from_secs(secs: u64) -> String {
    // Civil-from-days algorithm (Howard Hinnant), zero dependencies
    let z = (secs / 86400) as i64 + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = (z - era * 146097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    let rem = secs % 86400;
    let hh = rem / 3600;
    let mm = (rem % 3600) / 60;
    let ss = rem % 60;
    format!("{y:04}-{m:02}-{d:02}T{hh:02}:{mm:02}:{ss:02}Z")
}
fn atomic_write(path: &Path, text: &str) -> Result<(), String> {
    let tmp = PathBuf::from(format!("{}.tmp", path.display()));
    fs::write(&tmp, text).map_err(|e| format!("写临时文件失败: {e}"))?;
    fs::rename(&tmp, path).map_err(|e| format!("原子落盘失败: {e}"))
}

// ---------- 实时进程扫描 (/proc, 零依赖, 毫秒级) ----------
#[derive(Debug, Clone)]
struct LiveProc {
    pid: u32,
    agent: String,
    kind: String, // "worker" | "daemon"
    comm: String,
}

fn classify_agent_proc(comm: &str, cmdline_parts: &[String]) -> Option<(&'static str, &'static str)> {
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

fn scan_live_processes() -> Vec<LiveProc> {
    let mut out = Vec::new();
    let rd = match fs::read_dir("/proc") {
        Ok(r) => r,
        Err(_) => return out,
    };
    let my_pid = std::process::id();
    for entry in rd.flatten() {
        let name = entry.file_name();
        let pid: u32 = match name.to_string_lossy().parse() {
            Ok(p) if p != my_pid => p,
            _ => continue,
        };
        let p = entry.path();
        let comm = match fs::read_to_string(p.join("comm")) {
            Ok(s) => s.trim().to_string(),
            Err(_) => continue,
        };
        let cmd_bytes = fs::read(p.join("cmdline")).unwrap_or_default();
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

// ---------- snapshot: 一次读全, 校验, 接真实运行态, 出紧凑总快照 ----------
fn snapshot(dir: &Path, out: &Path) -> (J, bool) {
    let t0 = std::time::Instant::now();
    let gen_ms = now_ms();
    let gen_iso = iso_utc_from_secs((gen_ms / 1000) as u64);

    let mut files: Vec<PathBuf> = Vec::new();
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            let name = p.file_name().unwrap_or_default().to_string_lossy().to_string();
            if name.ends_with("-live.json") || name == "sansheng-live.json" {
                files.push(p);
            }
        }
    }
    files.sort();
    let mut sections = Vec::new();
    let mut all_ok = true;
    let mut total_bytes: u64 = 0;

    let mut sessions_doc: Option<J> = None;
    let mut context_doc: Option<J> = None;
    let mut cost_doc: Option<J> = None;

    for p in &files {
        let name = p.file_name().unwrap_or_default().to_string_lossy().to_string();
        let meta = fs::metadata(p).ok();
        let bytes = meta.as_ref().map(|m| m.len()).unwrap_or(0);
        total_bytes += bytes;
        let age_sec = meta
            .and_then(|m| m.modified().ok())
            .and_then(|t| t.elapsed().ok())
            .map(|d| d.as_secs() as f64)
            .unwrap_or(-1.0);
        let (ok, counts, err) = match fs::read_to_string(p) {
            Ok(text) => {
                if has_secret_shape(&text) {
                    (false, BTreeMap::new(), "疑似密钥形状, 拒绝进快照".to_string())
                } else {
                    match parse(&text) {
                        Ok(v) => {
                            let mut c = BTreeMap::new();
                            if let J::Obj(m) = &v {
                                for (k, x) in m {
                                    let n = x.count();
                                    if n > 0 {
                                        c.insert(k.clone(), n);
                                    }
                                }
                            }
                            if name == "sessions-live.json" {
                                sessions_doc = Some(v);
                            } else if name == "context-live.json" {
                                context_doc = Some(v);
                            } else if name == "cost-live.json" {
                                cost_doc = Some(v);
                            }
                            (true, c, String::new())
                        }
                        Err(e) => (false, BTreeMap::new(), format!("JSON 解析失败: {e}")),
                    }
                }
            }
            Err(e) => (false, BTreeMap::new(), format!("读不到: {e}")),
        };
        if !ok {
            all_ok = false;
        }
        let counts_j = J::Obj(
            counts
                .into_iter()
                .map(|(k, n)| (k, J::Num(n as f64)))
                .collect(),
        );
        sections.push(obj(vec![
            ("file", s(&name)),
            ("ok", J::Bool(ok)),
            ("bytes", J::Num(bytes as f64)),
            ("ageSec", J::Num(age_sec)),
            ("counts", counts_j),
            ("error", s(&err)),
        ]));
    }

    // 实时进程扫描 + sessions-live 聚合 => 真实正在干活计数
    let live_procs = scan_live_processes();
    let mut live_workers_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    let mut live_workers = 0usize;
    let mut live_daemons = 0usize;
    for lp in &live_procs {
        if lp.kind == "worker" {
            live_workers += 1;
            *live_workers_by_agent.entry(lp.agent.clone()).or_insert(0) += 1;
        } else {
            live_daemons += 1;
        }
    }

    let mut sessions_total = 0usize;
    let mut sessions_running = 0usize;
    let mut sessions_waiting = 0usize;
    let mut sessions_idle = 0usize;
    let mut sessions_error = 0usize;
    let mut sessions_running_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    let mut sessions_by_agent: BTreeMap<String, usize> = BTreeMap::new();
    let mut compact_sessions: Vec<J> = Vec::new();
    let mut waiting_for_you: Vec<J> = Vec::new();
    let mut sessions_gen_at = String::new();

    if let Some(ref sd) = sessions_doc {
        sessions_gen_at = sd.get("generatedAt").map(|v| v.as_str().to_string()).unwrap_or_default();
        if let Some(J::Arr(wfy)) = sd.get("waitingForYou") {
            waiting_for_you = wfy.clone();
        }
        if let Some(J::Arr(arr)) = sd.get("sessions") {
            sessions_total = arr.len();
            for item in arr {
                let agent = item.get("agent").map(|v| v.as_str()).unwrap_or("unknown");
                let state = item.get("state").map(|v| v.as_str()).unwrap_or("idle");
                *sessions_by_agent.entry(agent.to_string()).or_insert(0) += 1;
                match state {
                    "running" => {
                        sessions_running += 1;
                        *sessions_running_by_agent.entry(agent.to_string()).or_insert(0) += 1;
                    }
                    "waiting" => sessions_waiting += 1,
                    "error" => sessions_error += 1,
                    _ => sessions_idle += 1,
                }
                // 紧凑投影供前端首屏直读（丢弃 sessionId / sourceFile）
                if compact_sessions.len() < 40 {
                    compact_sessions.push(obj(vec![
                        ("agent", s(agent)),
                        ("title", item.get("title").cloned().unwrap_or(J::Null)),
                        ("model", item.get("model").cloned().unwrap_or(J::Null)),
                        ("state", s(state)),
                        ("lastActivityAt", item.get("lastActivityAt").cloned().unwrap_or(J::Null)),
                        ("tokens", item.get("tokens").cloned().unwrap_or(J::Null)),
                    ]));
                }
            }
        }
    }
    if sessions_waiting == 0 && !waiting_for_you.is_empty() {
        sessions_waiting = waiting_for_you.len();
    }

    // 合并口径：按 agent 取 max(会话running, /proc 活worker)，不重复计也不漏计
    let mut all_agents: BTreeMap<String, usize> = BTreeMap::new();
    for (a, n) in &sessions_running_by_agent {
        all_agents.insert(a.clone(), *n);
    }
    for (a, n) in &live_workers_by_agent {
        let entry = all_agents.entry(a.clone()).or_insert(0);
        if *n > *entry {
            *entry = *n;
        }
    }
    let active_working: usize = all_agents.values().sum();

    // 把 /proc 里正在干活但 sessions-live 没覆盖到的 worker 补进首屏 sessions 列表顶部
    let mut live_session_rows: Vec<J> = Vec::new();
    for lp in &live_procs {
        if lp.kind == "worker" {
            live_session_rows.push(obj(vec![
                ("agent", s(&lp.agent)),
                ("title", s(&format!("实时进程 {} (pid {})", lp.comm, lp.pid))),
                ("model", s("")),
                ("state", s("running")),
                ("lastActivityAt", s(&gen_iso)),
                ("tokens", obj(vec![("total", J::Num(0.0))])),
            ]));
        }
    }
    live_session_rows.extend(compact_sessions);

    let mut by_agent_arr: Vec<J> = Vec::new();
    for (a, n) in &sessions_by_agent {
        by_agent_arr.push(obj(vec![("agent", s(a)), ("count", J::Num(*n as f64))]));
    }
    for (a, n) in &live_workers_by_agent {
        if !sessions_by_agent.contains_key(a) {
            by_agent_arr.push(obj(vec![("agent", s(a)), ("count", J::Num(*n as f64))]));
        }
    }

    let procs_j: Vec<J> = live_procs
        .iter()
        .map(|lp| {
            obj(vec![
                ("pid", J::Num(lp.pid as f64)),
                ("agent", s(&lp.agent)),
                ("kind", s(&lp.kind)),
                ("comm", s(&lp.comm)),
            ])
        })
        .collect();

    let working_j = obj(vec![
        ("activeWorking", J::Num(active_working as f64)),
        ("sessionsRunning", J::Num(sessions_running as f64)),
        ("sessionsWaiting", J::Num(sessions_waiting as f64)),
        ("sessionsIdle", J::Num(sessions_idle as f64)),
        ("sessionsError", J::Num(sessions_error as f64)),
        ("sessionsTotal", J::Num(sessions_total as f64)),
        ("liveWorkers", J::Num(live_workers as f64)),
        ("liveDaemons", J::Num(live_daemons as f64)),
        ("liveProcesses", J::Arr(procs_j)),
        ("measuredAt", s(&gen_iso)),
    ]);

    let first_screen_sessions = obj(vec![
        ("generatedAt", s(if sessions_gen_at.is_empty() { &gen_iso } else { &sessions_gen_at })),
        ("counts", obj(vec![
            ("sessions", J::Num((sessions_total + live_workers) as f64)),
            ("running", J::Num(active_working as f64)),
            ("waiting", J::Num(sessions_waiting as f64)),
        ])),
        ("byAgent", J::Arr(by_agent_arr)),
        ("waitingForYou", J::Arr(waiting_for_you)),
        ("sessions", J::Arr(live_session_rows)),
    ]);

    let first_screen_context = match &context_doc {
        Some(cd) => obj(vec![
            ("generatedAt", cd.get("generatedAt").cloned().unwrap_or_else(|| s(&gen_iso))),
            ("counts", cd.get("counts").cloned().unwrap_or(J::Null)),
            ("policy", cd.get("policy").cloned().unwrap_or(J::Null)),
            ("approvals", cd.get("approvals").cloned().unwrap_or_else(|| J::Arr(vec![]))),
            ("log", cd.get("log").cloned().unwrap_or_else(|| J::Arr(vec![]))),
        ]),
        None => J::Null,
    };

    let first_screen_cost = match &cost_doc {
        Some(cd) => obj(vec![
            ("generatedAt", cd.get("generatedAt").cloned().unwrap_or_else(|| s(&gen_iso))),
            ("verdict", cd.get("verdict").cloned().unwrap_or_else(|| s(""))),
            ("ledgerRows", cd.get("ledgerRows").cloned().unwrap_or(J::Num(0.0))),
            ("unknownCostUsd", cd.get("unknownCostUsd").cloned().unwrap_or(J::Num(0.0))),
            ("byPersonCostUsd", cd.get("byPersonCostUsd").cloned().unwrap_or(J::Null)),
        ]),
        None => J::Null,
    };

    let snap = obj(vec![
        ("schema", s("console-snapshot/v2")),
        ("generatedAt", s(&gen_iso)),
        ("generatedAtMs", J::Num(gen_ms as f64)),
        ("engine", s("console-core-rust")),
        ("ok", J::Bool(all_ok)),
        ("fileCount", J::Num(files.len() as f64)),
        ("totalBytes", J::Num(total_bytes as f64)),
        ("working", working_j),
        ("firstScreen", obj(vec![
            ("sessionsLive", first_screen_sessions),
            ("contextLive", first_screen_context),
            ("costLive", first_screen_cost),
        ])),
        ("sections", J::Arr(sections)),
    ]);
    let text = to_string(&snap);
    let hash = fnv1a(text.as_bytes());
    let mut with_hash = match snap {
        J::Obj(mut m) => {
            m.push(("hash".into(), s(&hash)));
            m.push(("buildMs".into(), J::Num(t0.elapsed().as_secs_f64() * 1000.0)));
            J::Obj(m)
        }
        _ => unreachable!(),
    };
    let final_text = to_string(&with_hash);
    if let Err(e) = atomic_write(out, &final_text) {
        all_ok = false;
        if let J::Obj(m) = &mut with_hash {
            m.push(("writeError".into(), s(&e)));
        }
    }
    (with_hash, all_ok)
}

// ---------- translate: 审批原文 -> 直观卡(制度: 无选项不许上屏) ----------
struct Plain {
    title: String,
    what: String,
    why: String,
    options: Vec<(String, String, String)>, // (label, effect, action)
}
fn plain_card(agent: &str, kind: &str, tool: &str, text: &str) -> Plain {
    let who = if agent.is_empty() { "一个执行者" } else { agent };
    let hay = format!("{} {} {}", tool, text, kind).to_ascii_lowercase();
    let has = |pats: &[&str]| pats.iter().any(|p| hay.contains(p));
    if has(&["web search", "websearch", "search the web", "联网搜索", "上网查"]) {
        return Plain {
            title: format!("{who}想上网查资料"),
            what: "他要联网搜索最新信息, 才能接着干手里的活。".into(),
            why: "联网是对外动作, 按制度要你或负责人点头; 不批他就只能凭已有知识干。".into(),
            options: vec![
                ("准他上网查".into(), "他立刻能搜, 活继续往下走".into(), "allow".into()),
                ("不准, 凭现有知识干".into(), "不联网, 结果可能不是最新".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总按制度处置".into(), "delegate".into()),
            ],
        };
    }
    if has(&["shell", "bash", "command", "terminal", "跑命令", "执行命令"]) {
        return Plain {
            title: format!("{who}想在电脑上跑一条命令"),
            what: "他要执行一条系统命令来推进手里的活(原文在下面折叠区)。".into(),
            why: "跑命令可能改动文件或环境, 按制度要你或负责人点头。".into(),
            options: vec![
                ("准他跑".into(), "命令立刻执行, 活继续".into(), "allow".into()),
                ("不准跑".into(), "他换别的办法, 可能慢一点".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总核对后再处置".into(), "delegate".into()),
            ],
        };
    }
    if has(&["edit", "write", "改文件", "写文件", "修改"]) {
        return Plain {
            title: format!("{who}想改一个文件"),
            what: "他要修改工作区里的文件(改哪、改什么在下面折叠区)。".into(),
            why: "改文件是落盘动作, 按制度要你或负责人点头。".into(),
            options: vec![
                ("准他改".into(), "文件立刻改, 活继续".into(), "allow".into()),
                ("不准改".into(), "文件不动, 他另想办法".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总核对后再处置".into(), "delegate".into()),
            ],
        };
    }
    if kind == "question" || has(&["question", "提问", "请问"]) {
        return Plain {
            title: format!("{who}有件事拿不准, 问你一句"),
            what: "问题和他的备选在下面, 点一个就行, 不用打字。".into(),
            why: "这一步他不敢替你做主, 定了才能往下走。".into(),
            options: vec![
                ("按他的备选来".into(), "用他给的第一个方案继续".into(), "answer".into()),
                ("交给小总定".into(), "你不用管, 小总替你答".into(), "delegate".into()),
                ("先放着".into(), "这件事暂停, 其他活不受影响".into(), "hold".into()),
            ],
        };
    }
    if kind == "plan" || has(&["plan", "计划"]) {
        return Plain {
            title: format!("{who}交了个计划, 等你点头"),
            what: "计划全文在下面折叠区, 卡面只说结论。".into(),
            why: "大活先定方向再动手, 免得做完才发现不是你要的。".into(),
            options: vec![
                ("就按这个计划干".into(), "他立刻开工".into(), "approve_plan".into()),
                ("退回再想想".into(), "他改计划, 不开工".into(), "keep_planning".into()),
                ("交给小总定".into(), "你不用管, 小总审完处置".into(), "delegate".into()),
            ],
        };
    }
    Plain {
        title: format!("{who}有件事等你拿主意"),
        what: "事情原文在下面折叠区; 卡面先说清: 这是他干活中途必须有人点头的一步。".into(),
        why: "没人点头他就停在这一步; 你点一个选项, 或交给小总, 都能往下走。".into(),
        options: vec![
            ("准了, 继续干".into(), "他立刻接着干".into(), "allow".into()),
            ("不准".into(), "他停下这一步, 换办法或等指示".into(), "deny".into()),
            ("交给小总定".into(), "你不用管, 小总按制度处置".into(), "delegate".into()),
        ],
    }
}
fn translate(input: &J) -> J {
    let cards: Vec<J> = match input {
        J::Arr(a) => a.clone(),
        J::Obj(_) => match input.get("cards") {
            Some(J::Arr(a)) => a.clone(),
            _ => vec![input.clone()],
        },
        _ => vec![],
    };
    let out: Vec<J> = cards
        .iter()
        .map(|c| {
            let agent = c.get("agent").map(|v| v.as_str()).unwrap_or("");
            let kind = c.get("kind").map(|v| v.as_str()).unwrap_or("");
            let tool = c.get("toolName").map(|v| v.as_str()).unwrap_or("");
            let text = [
                c.get("summary").map(|v| v.as_str()).unwrap_or(""),
                c.get("title").map(|v| v.as_str()).unwrap_or(""),
                c.get("text").map(|v| v.as_str()).unwrap_or(""),
            ]
            .join(" ");
            let p = plain_card(agent, kind, tool, &text);
            // 执行者自带备选时并入选项(转译后仍是可点的)
            let mut opts: Vec<J> = Vec::new();
            if let Some(J::Arr(qs)) = c.get("questions") {
                for q in qs {
                    if let Some(J::Arr(os)) = q.get("options") {
                        for o in os {
                            let label = o.as_str();
                            if !label.is_empty() {
                                opts.push(obj(vec![
                                    ("label", s(label)),
                                    ("effect", s("选这个, 他就按这个走")),
                                    ("action", s("answer")),
                                ]));
                            }
                        }
                    }
                }
            }
            for (label, effect, action) in &p.options {
                opts.push(obj(vec![
                    ("label", s(label)),
                    ("effect", s(effect)),
                    ("action", s(action)),
                ]));
            }
            assert!(!opts.is_empty(), "无选项的卡不许产出");
            obj(vec![
                ("id", c.get("id").cloned().unwrap_or(J::Null)),
                ("title", s(&p.title)),
                ("what", s(&p.what)),
                ("why", s(&p.why)),
                ("options", J::Arr(opts)),
                ("detail", s(text.trim())),
            ])
        })
        .collect();
    obj(vec![("cards", J::Arr(out))])
}

fn selftest() -> bool {
    let mut ok = true;
    let mut check = |name: &str, cond: bool| {
        println!("{} {}", if cond { "PASS" } else { "FAIL" }, name);
        if !cond {
            ok = false;
        }
    };
    let v = parse(r#"{"a":[1,2.5,"x\n中文",true,null],"b":{"c":"\ud83d\ude00"}}"#).unwrap();
    check("json-parse", v.get("a").map(|a| a.count()) == Some(5));
    check("json-roundtrip", parse(&to_string(&v)).unwrap() == v);
    check("json-reject", parse("{bad").is_err());
    check("secret-sk", has_secret_shape("key sk-abcdefghijklmnop1234"));
    check("secret-task-no-fp", !has_secret_shape(r#"{"title":"TASK-gemini-creation-beauty-20261218"}"#));
    check("secret-clean", !has_secret_shape(r#"{"task":"改按钮","n":3}"#));
    let cards = parse(
        r#"[{"id":"1","agent":"OpenCode","kind":"permission","toolName":"shell","summary":"shell"},
            {"id":"2","agent":"OpenCode","kind":"question","summary":"Web Search Allow OpenCode to search the web?"},
            {"id":"3","agent":"OpenCode","kind":"permission","toolName":"edit","summary":"edit"}]"#,
    )
    .unwrap();
    let out = translate(&cards);
    let arr = match out.get("cards") {
        Some(J::Arr(a)) => a.clone(),
        _ => vec![],
    };
    check("translate-count", arr.len() == 3);
    check(
        "translate-options",
        arr.iter().all(|c| matches!(c.get("options"), Some(J::Arr(o)) if o.len() >= 3)),
    );
    check(
        "translate-plain",
        arr[1].get("title").map(|t| t.as_str().contains("上网查")) == Some(true),
    );
    // snapshot: 临时目录真跑
    let dir = env::temp_dir().join(format!("console-core-test-{}", now_ms()));
    let _ = fs::create_dir_all(&dir);
    fs::write(
        dir.join("sessions-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","sessions":[{"agent":"claude-code","state":"running","title":"t1"},{"agent":"codex","state":"idle","title":"t2"}],"waitingForYou":[]}"#,
    )
    .unwrap();
    fs::write(dir.join("cost-live.json"), r#"{"rows":[],"verdict":"ok"}"#).unwrap();
    let outp = dir.join("console-snapshot.json");
    let (snap, sok) = snapshot(&dir, &outp);
    check("iso-utc", iso_utc_from_secs(0) == "1970-01-01T00:00:00Z");
    check(
        "proc-classify-worker",
        classify_agent_proc("agy", &["/usr/local/bin/agy".into(), "-p".into()])
            == Some(("agy", "worker")),
    );
    check(
        "proc-classify-daemon",
        classify_agent_proc("opencode", &["opencode".into(), "serve".into(), "--service".into()])
            == Some(("opencode", "daemon")),
    );
    check(
        "proc-classify-ignore",
        classify_agent_proc("grep", &["grep".into(), "agy".into()]).is_none(),
    );
    check("snapshot-ok", sok && outp.exists());
    check("snapshot-count", snap.get("fileCount") == Some(&J::Num(2.0)));
    check(
        "snapshot-schema",
        snap.get("schema").map(|v| v.as_str()) == Some("console-snapshot/v2"),
    );
    let sess_running = snap
        .get("working")
        .and_then(|w| w.get("sessionsRunning"))
        .and_then(|n| match n {
            J::Num(x) => Some(*x as usize),
            _ => None,
        });
    check("snapshot-working-sessions", sess_running == Some(1));
    let _ = fs::remove_dir_all(&dir);
    ok
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    match args.get(1).map(|x| x.as_str()) {
        Some("selftest") => {
            if selftest() {
                ExitCode::from(0)
            } else {
                ExitCode::from(1)
            }
        }
        Some("snapshot") => {
            let dir = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core snapshot <data_dir> [out_path]");
                    return ExitCode::from(2);
                }
            };
            let out = args
                .get(3)
                .map(PathBuf::from)
                .unwrap_or_else(|| dir.join("console-snapshot.json"));
            let (snap, ok) = snapshot(&dir, &out);
            println!("{}", to_string(&snap));
            ExitCode::from(if ok { 0 } else { 1 })
        }
        Some("translate") => {
            let inp = match args.get(2) {
                Some(d) => PathBuf::from(d),
                None => {
                    eprintln!("用法: console-core translate <cards.json> [out_path]");
                    return ExitCode::from(2);
                }
            };
            let text = match fs::read_to_string(&inp) {
                Ok(t) => t,
                Err(e) => {
                    eprintln!("读不到输入: {e}");
                    return ExitCode::from(1);
                }
            };
            let v = match parse(&text) {
                Ok(v) => v,
                Err(e) => {
                    eprintln!("输入 JSON 解析失败: {e}");
                    return ExitCode::from(1);
                }
            };
            let out_text = to_string(&translate(&v));
            match args.get(3) {
                Some(o) => {
                    if let Err(e) = atomic_write(Path::new(o), &out_text) {
                        eprintln!("{e}");
                        return ExitCode::from(1);
                    }
                }
                None => println!("{out_text}"),
            }
            ExitCode::from(0)
        }
        _ => {
            eprintln!("用法: console-core <snapshot|translate|selftest> ...");
            ExitCode::from(2)
        }
    }
}
