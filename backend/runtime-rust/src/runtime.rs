//! gen-runtime 核心：统一能力抽象 + 真实本地执行
use crate::json::{self, Json};
use std::collections::BTreeMap;
use std::fs;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub const CONTRACT_VERSION: &str = "gen-runtime/1";

extern "C" {
    fn kill(pid: i32, sig: i32) -> i32;
    fn getpid() -> i32;
}
const SIGKILL: i32 = 9;

// ---------------------------------------------------------------- tiers

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Tier {
    Function,
    Module,
    Command,
    Service,
    Container,
    Vm,
}

impl Tier {
    pub fn parse(s: &str) -> Option<Tier> {
        Some(match s {
            "function" => Tier::Function,
            "module" => Tier::Module,
            "command" => Tier::Command,
            "service" => Tier::Service,
            "container" => Tier::Container,
            "vm" => Tier::Vm,
            _ => return None,
        })
    }
    pub fn name(self) -> &'static str {
        match self {
            Tier::Function => "function",
            Tier::Module => "module",
            Tier::Command => "command",
            Tier::Service => "service",
            Tier::Container => "container",
            Tier::Vm => "vm",
        }
    }
}

// ---------------------------------------------------------- descriptors

#[derive(Debug, Clone)]
pub enum Binding {
    /// 进程内函数（零启动成本）
    Builtin(String),
    /// 本地模块文件，经解释器执行：interpreter + 相对工作区的模块路径
    Module { interpreter: String, path: String },
    /// 本地命令：固定 argv 前缀（调用方只能追加 args，不能换程序）
    Command { argv: Vec<String> },
    /// 本地 HTTP 服务：启动 argv（{port} 占位），就绪后按 steps 顺序请求
    Service { argv: Vec<String>, ready_path: String },
    /// 容器/虚拟机：交给 Provider
    Provider { provider: String },
}

#[derive(Debug, Clone)]
pub struct Descriptor {
    pub id: String,
    pub tier: Tier,
    pub summary: String,
    pub binding: Binding,
    /// 副作用等级 read < write < exec
    pub effect: String,
    pub needs_network: bool,
    pub timeout_ms: u64,
    pub memory_limit_mb: u64,
}

impl Descriptor {
    pub fn to_json(&self, registry: &Registry) -> Json {
        let mut j = Json::obj();
        j.set("id", Json::s(&self.id));
        j.set("tier", Json::s(self.tier.name()));
        j.set("summary", Json::s(&self.summary));
        j.set("effect", Json::s(&self.effect));
        j.set("needsNetwork", Json::Bool(self.needs_network));
        j.set("timeoutMs", Json::n(self.timeout_ms as f64));
        j.set("memoryLimitMb", Json::n(self.memory_limit_mb as f64));
        let (avail, why) = registry.availability(self);
        j.set("available", Json::Bool(avail));
        j.set("availability", Json::s(why));
        let b = match &self.binding {
            Binding::Builtin(n) => format!("builtin:{n}"),
            Binding::Module { interpreter, path } => format!("module:{interpreter}:{path}"),
            Binding::Command { argv } => format!("command:{}", argv.join(" ")),
            Binding::Service { argv, .. } => format!("service:{}", argv.join(" ")),
            Binding::Provider { provider } => format!("provider:{provider}"),
        };
        j.set("binding", Json::s(b));
        j
    }
}

// ------------------------------------------------------------- providers

pub struct ProviderRequest<'a> {
    pub descriptor: &'a Descriptor,
    pub input: &'a Json,
}

/// 容器 / 虚拟机等更重载体的可插拔接口。当前没有任何 Provider 被实装为可执行；
/// 探测到引擎只代表"宿主有引擎"，不代表本运行时已能驱动它。
pub trait TierProvider: Send + Sync {
    fn name(&self) -> &str;
    fn tier(&self) -> Tier;
    /// (可执行?, 说明)
    fn probe(&self) -> (bool, String);
    fn execute(&self, req: &ProviderRequest) -> Result<Json, String>;
}

pub struct UnimplementedProvider {
    pub name: String,
    pub tier: Tier,
    pub engine_bins: Vec<String>,
}

impl TierProvider for UnimplementedProvider {
    fn name(&self) -> &str {
        &self.name
    }
    fn tier(&self) -> Tier {
        self.tier
    }
    fn probe(&self) -> (bool, String) {
        let found: Vec<&String> = self.engine_bins.iter().filter(|b| which(b).is_some()).collect();
        let engine = if found.is_empty() {
            format!("宿主未发现引擎 {:?}", self.engine_bins)
        } else {
            format!("宿主存在引擎 {:?}，但本运行时尚未实装该 Provider 驱动", found)
        };
        (false, format!("not_implemented: {engine}"))
    }
    fn execute(&self, _req: &ProviderRequest) -> Result<Json, String> {
        Err(format!("provider {} ({}) not implemented", self.name, self.tier.name()))
    }
}

// -------------------------------------------------------------- registry

pub struct Registry {
    pub caps: BTreeMap<String, Descriptor>,
    pub providers: Vec<Box<dyn TierProvider>>,
}

fn which(bin: &str) -> Option<PathBuf> {
    if bin.contains('/') {
        let p = PathBuf::from(bin);
        return if p.is_file() { Some(p) } else { None };
    }
    let path = std::env::var_os("PATH")?;
    std::env::split_paths(&path).map(|d| d.join(bin)).find(|p| p.is_file())
}

impl Registry {
    pub fn new() -> Registry {
        Registry { caps: BTreeMap::new(), providers: Vec::new() }
    }

    pub fn register(&mut self, d: Descriptor) -> Result<(), String> {
        if d.id.is_empty() || d.id.len() > 128 || !d.id.chars().all(|c| c.is_ascii_alphanumeric() || "._-/".contains(c)) {
            return Err(format!("invalid capability id {:?}", d.id));
        }
        if !matches!(d.effect.as_str(), "read" | "write" | "exec") {
            return Err(format!("invalid effect {:?} for {}", d.effect, d.id));
        }
        if let Binding::Provider { provider } = &d.binding {
            if !self.providers.iter().any(|p| p.name() == provider) {
                return Err(format!("unknown provider {provider}"));
            }
        }
        self.caps.insert(d.id.clone(), d);
        Ok(())
    }

    pub fn availability(&self, d: &Descriptor) -> (bool, String) {
        match &d.binding {
            Binding::Builtin(_) => (true, "implemented:in_process".into()),
            Binding::Module { interpreter, .. } => {
                if which(interpreter).is_some() {
                    (true, "implemented:local_process".into())
                } else {
                    (false, format!("interpreter {interpreter} not found"))
                }
            }
            Binding::Command { argv } | Binding::Service { argv, .. } => {
                if argv.first().map(|a| which(a).is_some()).unwrap_or(false) {
                    (true, "implemented:local_process".into())
                } else {
                    (false, format!("program {:?} not found", argv.first()))
                }
            }
            Binding::Provider { provider } => self
                .providers
                .iter()
                .find(|p| p.name() == provider)
                .map(|p| p.probe())
                .unwrap_or((false, "provider missing".into())),
        }
    }

    pub fn catalog_json(&self) -> Json {
        let mut root = Json::obj();
        root.set("contract", Json::s(CONTRACT_VERSION));
        root.set("capabilities", Json::Arr(self.caps.values().map(|d| d.to_json(self)).collect()));
        let mut tiers = Json::obj();
        for t in [Tier::Function, Tier::Module, Tier::Command, Tier::Service, Tier::Container, Tier::Vm] {
            let implemented = self.caps.values().any(|d| d.tier == t && self.availability(d).0);
            tiers.set(t.name(), Json::s(if implemented { "implemented" } else { "provider_interface_only" }));
        }
        root.set("tiers", tiers);
        root
    }

    /// 内置真实本地能力 + 从注册文件加载声明式能力
    pub fn with_builtins() -> Registry {
        let mut r = Registry::new();
        r.providers.push(Box::new(UnimplementedProvider {
            name: "container".into(),
            tier: Tier::Container,
            engine_bins: vec!["docker".into(), "podman".into()],
        }));
        r.providers.push(Box::new(UnimplementedProvider {
            name: "vm".into(),
            tier: Tier::Vm,
            engine_bins: vec!["qemu-system-x86_64".into(), "firecracker".into()],
        }));
        let mk = |id: &str, tier: Tier, summary: &str, binding: Binding, effect: &str| Descriptor {
            id: id.into(),
            tier,
            summary: summary.into(),
            binding,
            effect: effect.into(),
            needs_network: false,
            timeout_ms: 30_000,
            memory_limit_mb: 1024,
        };
        let builtins = vec![
            mk("fn.echo", Tier::Function, "原样返回 input（连通性/契约自检）", Binding::Builtin("echo".into()), "read"),
            mk("fn.text.stats", Tier::Function, "统计 input.text 或工作区内 input.path 的行/词/字符/字节数", Binding::Builtin("text_stats".into()), "read"),
            mk("fn.fs.list", Tier::Function, "列出工作区内目录（input.path，默认 .）", Binding::Builtin("fs_list".into()), "read"),
            mk("fn.fs.read", Tier::Function, "读取工作区内文本文件（input.path）", Binding::Builtin("fs_read".into()), "read"),
            mk("fn.fs.write", Tier::Function, "写入工作区内文本文件（input.path, input.content）", Binding::Builtin("fs_write".into()), "write"),
            mk("fn.sha256", Tier::Function, "计算 input.text 或工作区内 input.path 的 SHA-256", Binding::Builtin("sha256".into()), "read"),
            mk("cmd.python3", Tier::Command, "运行 python3，input.args 追加参数", Binding::Command { argv: vec!["python3".into()] }, "exec"),
            mk("cmd.node", Tier::Command, "运行 node，input.args 追加参数", Binding::Command { argv: vec!["node".into()] }, "exec"),
            mk("cmd.sh-script", Tier::Command, "用 bash 运行工作区内脚本：input.script + input.args", Binding::Command { argv: vec!["bash".into()] }, "exec"),
            mk("svc.python-http", Tier::Service, "启动 python3 -m http.server 提供工作区静态文件，按 input.steps 发 HTTP 请求后回收", Binding::Service { argv: vec!["python3".into(), "-m".into(), "http.server".into(), "{port}".into(), "--bind".into(), "127.0.0.1".into()], ready_path: "/".into() }, "read"),
        ];
        for b in builtins {
            r.register(b).expect("builtin descriptor valid");
        }
        r
    }

    pub fn load_file(&mut self, path: &Path) -> Result<usize, String> {
        let text = fs::read_to_string(path).map_err(|e| format!("read registry {}: {e}", path.display()))?;
        let v = json::parse(&text)?;
        let list = v.get("capabilities").and_then(|c| c.as_arr()).ok_or("registry file needs capabilities[]")?;
        let mut n = 0;
        for c in list {
            let id = c.get("id").and_then(|x| x.as_str()).ok_or("capability.id required")?.to_string();
            let tier_s = c.get("tier").and_then(|x| x.as_str()).ok_or("capability.tier required")?;
            let tier = Tier::parse(tier_s).ok_or(format!("unknown tier {tier_s}"))?;
            let b = c.get("binding").ok_or("capability.binding required")?;
            let kind = b.get("kind").and_then(|x| x.as_str()).ok_or("binding.kind required")?;
            let argv = || b.str_list("argv").filter(|a| !a.is_empty()).ok_or("binding.argv required".to_string());
            let binding = match (kind, tier) {
                ("builtin", Tier::Function) => Binding::Builtin(b.get("name").and_then(|x| x.as_str()).ok_or("binding.name required")?.into()),
                ("module", Tier::Module) => Binding::Module {
                    interpreter: b.get("interpreter").and_then(|x| x.as_str()).ok_or("binding.interpreter required")?.into(),
                    path: b.get("path").and_then(|x| x.as_str()).ok_or("binding.path required")?.into(),
                },
                ("command", Tier::Command) => Binding::Command { argv: argv()? },
                ("service", Tier::Service) => Binding::Service {
                    argv: argv()?,
                    ready_path: b.get("readyPath").and_then(|x| x.as_str()).unwrap_or("/").into(),
                },
                ("provider", Tier::Container) | ("provider", Tier::Vm) => Binding::Provider {
                    provider: b.get("provider").and_then(|x| x.as_str()).ok_or("binding.provider required")?.into(),
                },
                _ => return Err(format!("binding kind {kind} not valid for tier {tier_s} ({id})")),
            };
            // 声明式模块/命令不得借注册文件偷偷绑定 shell 解释任意字符串：argv 是数组，逐项传递。
            let d = Descriptor {
                id,
                tier,
                summary: c.get("summary").and_then(|x| x.as_str()).unwrap_or("").into(),
                binding,
                effect: c.get("effect").and_then(|x| x.as_str()).unwrap_or("exec").into(),
                needs_network: c.get("needsNetwork").and_then(|x| x.as_bool()).unwrap_or(false),
                timeout_ms: c.get("timeoutMs").and_then(|x| x.as_u64()).unwrap_or(30_000),
                memory_limit_mb: c.get("memoryLimitMb").and_then(|x| x.as_u64()).unwrap_or(1024),
            };
            self.register(d)?;
            n += 1;
        }
        Ok(n)
    }
}

// ---------------------------------------------------------------- /proc

fn read_proc_table() -> Vec<(u32, u32, u32)> {
    // (pid, ppid, pgid)
    let mut out = Vec::new();
    if let Ok(rd) = fs::read_dir("/proc") {
        for e in rd.flatten() {
            let name = e.file_name();
            let Some(pid) = name.to_str().and_then(|s| s.parse::<u32>().ok()) else { continue };
            let Ok(stat) = fs::read_to_string(format!("/proc/{pid}/stat")) else { continue };
            let Some(close) = stat.rfind(')') else { continue };
            let f: Vec<&str> = stat[close + 1..].split_whitespace().collect();
            if f.len() < 3 {
                continue;
            }
            let ppid = f[1].parse().unwrap_or(0);
            let pgid = f[2].parse().unwrap_or(0);
            out.push((pid, ppid, pgid));
        }
    }
    out
}

fn rss_kb(pid: u32) -> u64 {
    fs::read_to_string(format!("/proc/{pid}/status"))
        .ok()
        .and_then(|s| {
            s.lines()
                .find(|l| l.starts_with("VmRSS:"))
                .and_then(|l| l.split_whitespace().nth(1))
                .and_then(|n| n.parse().ok())
        })
        .unwrap_or(0)
}

/// 执行树 = 根进程的全部后代 ∪ 与根同进程组的进程（bwrap 会 setsid 出新会话）
fn tree_pids(root: u32) -> Vec<u32> {
    let table = read_proc_table();
    let root_pgid = table.iter().find(|t| t.0 == root).map(|t| t.2);
    let mut set: Vec<u32> = vec![root];
    let mut changed = true;
    while changed {
        changed = false;
        for (pid, ppid, pgid) in &table {
            if !set.contains(pid) && (set.contains(ppid) || Some(*pgid) == root_pgid) {
                set.push(*pid);
                changed = true;
            }
        }
    }
    set
}

fn tree_rss_kb(root: u32) -> u64 {
    tree_pids(root).iter().map(|p| rss_kb(*p)).sum()
}

fn kill_tree(root: u32) {
    let pids = tree_pids(root);
    for p in &pids {
        unsafe {
            kill(*p as i32, SIGKILL);
        }
    }
    unsafe {
        kill(-(root as i32), SIGKILL);
    }
}

#[derive(Debug, Clone, Default)]
pub struct HostResources {
    pub mem_total_kb: u64,
    pub mem_available_kb: u64,
    pub process_count: u64,
    pub load1: f64,
    pub self_rss_kb: u64,
}

pub fn host_resources() -> HostResources {
    let mut h = HostResources::default();
    if let Ok(s) = fs::read_to_string("/proc/meminfo") {
        for l in s.lines() {
            let mut it = l.split_whitespace();
            match (it.next(), it.next()) {
                (Some("MemTotal:"), Some(v)) => h.mem_total_kb = v.parse().unwrap_or(0),
                (Some("MemAvailable:"), Some(v)) => h.mem_available_kb = v.parse().unwrap_or(0),
                _ => {}
            }
        }
    }
    h.process_count = read_proc_table().len() as u64;
    h.load1 = fs::read_to_string("/proc/loadavg").ok().and_then(|s| s.split_whitespace().next()?.parse().ok()).unwrap_or(0.0);
    h.self_rss_kb = rss_kb(unsafe { getpid() } as u32);
    h
}

impl HostResources {
    pub fn to_json(&self) -> Json {
        let mut j = Json::obj();
        j.set("memTotalKb", Json::n(self.mem_total_kb as f64));
        j.set("memAvailableKb", Json::n(self.mem_available_kb as f64));
        j.set("processCount", Json::n(self.process_count as f64));
        j.set("load1", Json::Num((self.load1 * 100.0).round() / 100.0));
        j.set("runtimeRssKb", Json::n(self.self_rss_kb as f64));
        j
    }
}

// --------------------------------------------------------------- policy

#[derive(Debug, Clone)]
pub struct Policy {
    /// 面向 8GB 单机：低于该可用内存水位拒绝接纳新执行
    pub min_available_mb: u64,
    pub max_host_processes: u64,
    /// 同一状态目录下允许的并发执行数
    pub max_concurrent: u64,
    pub max_output_bytes: usize,
    pub breaker_failures: u32,
    pub breaker_cooldown_ms: u64,
}

impl Default for Policy {
    fn default() -> Self {
        Policy {
            min_available_mb: 768,
            max_host_processes: 4096,
            max_concurrent: 4,
            max_output_bytes: 256 * 1024,
            breaker_failures: 3,
            breaker_cooldown_ms: 30_000,
        }
    }
}

pub fn sandbox_engine() -> Option<&'static str> {
    if cfg!(target_os = "linux") && which("bwrap").is_some() {
        Some("bwrap")
    } else {
        None
    }
}

const SYSTEM_RO: [&str; 7] = ["/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc/ssl", "/etc/ca-certificates"];

fn bwrap_prefix(worktree: &Path, allow_network: bool) -> Vec<String> {
    let wt = worktree.to_string_lossy().to_string();
    let mut a: Vec<String> = vec!["bwrap".into(), "--die-with-parent".into(), "--new-session".into()];
    for p in SYSTEM_RO {
        a.push("--ro-bind-try".into());
        a.push(p.into());
        a.push(p.into());
    }
    for x in ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"] {
        a.push(x.into());
    }
    a.extend(["--bind".into(), wt.clone(), wt.clone(), "--chdir".into(), wt]);
    for x in ["--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try"] {
        a.push(x.into());
    }
    if !allow_network {
        a.push("--unshare-net".into());
    }
    a.push("--".into());
    a
}

fn scrubbed_env(worktree: &Path) -> Vec<(String, String)> {
    let mut env = Vec::new();
    for k in ["PATH", "LANG", "LC_ALL", "TERM"] {
        if let Ok(v) = std::env::var(k) {
            env.push((k.to_string(), v));
        }
    }
    env.push(("HOME".into(), worktree.to_string_lossy().into()));
    env.push(("TMPDIR".into(), "/tmp".into()));
    env.push(("PYTHONDONTWRITEBYTECODE".into(), "1".into()));
    env
}

// -------------------------------------------------------------- receipts

fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0)
}

fn safe_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 128 && id.chars().all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
}

fn atomic_write(path: &Path, data: &str) -> std::io::Result<()> {
    let tmp = path.with_extension(format!("tmp{}", unsafe { getpid() }));
    fs::write(&tmp, data)?;
    fs::rename(&tmp, path)
}

// ------------------------------------------------------------ path guard

fn confine(worktree: &Path, rel: &str) -> Result<PathBuf, String> {
    if rel.contains('\0') {
        return Err("path contains NUL".into());
    }
    let p = Path::new(rel);
    if p.is_absolute() {
        return Err(format!("absolute path not allowed: {rel}"));
    }
    if p.components().any(|c| matches!(c, std::path::Component::ParentDir)) {
        return Err(format!("parent traversal not allowed: {rel}"));
    }
    let joined = worktree.join(p);
    // 解析已存在部分的符号链接，防止经符号链接逃逸
    let mut probe = joined.clone();
    let mut tail = Vec::new();
    while !probe.exists() {
        if let Some(name) = probe.file_name() {
            tail.push(name.to_owned());
        }
        match probe.parent() {
            Some(par) => probe = par.to_path_buf(),
            None => break,
        }
    }
    let real = probe.canonicalize().map_err(|e| format!("resolve {rel}: {e}"))?;
    if !real.starts_with(worktree) {
        return Err(format!("path escapes workspace: {rel}"));
    }
    let mut full = real;
    for t in tail.iter().rev() {
        full.push(t);
    }
    Ok(full)
}

fn check_arg_paths(worktree: &Path, args: &[String]) -> Result<(), String> {
    for a in args {
        let candidate = a.split_once('=').map(|(_, v)| v).unwrap_or(a);
        if candidate.split('/').any(|seg| seg == "..") {
            return Err(format!("argument escapes workspace via '..': {a}"));
        }
        if candidate.starts_with('/') {
            let real = Path::new(candidate).canonicalize().unwrap_or_else(|_| PathBuf::from(candidate));
            let allowed = real.starts_with(worktree)
                || SYSTEM_RO.iter().any(|s| real.starts_with(s))
                || real.starts_with("/tmp")
                || real.starts_with("/dev");
            if !allowed {
                return Err(format!("absolute argument outside workspace: {a}"));
            }
        }
    }
    Ok(())
}

// ------------------------------------------------------------- execution

#[derive(Default, Debug)]
struct ProcOutcome {
    exit_code: Option<i32>,
    signal: Option<i32>,
    stdout: Vec<u8>,
    stderr: Vec<u8>,
    stdout_truncated: bool,
    stderr_truncated: bool,
    peak_rss_kb: u64,
    timed_out: bool,
    memory_exceeded: bool,
    duration_ms: u64,
    pid: u32,
}

fn drain(mut pipe: impl Read + Send + 'static, cap: usize, sink: Arc<Mutex<(Vec<u8>, bool)>>) -> std::thread::JoinHandle<()> {
    std::thread::spawn(move || {
        let mut buf = [0u8; 8192];
        loop {
            match pipe.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    let mut g = sink.lock().unwrap();
                    let room = cap.saturating_sub(g.0.len());
                    let take = room.min(n);
                    g.0.extend_from_slice(&buf[..take]);
                    if take < n {
                        g.1 = true;
                    }
                }
            }
        }
    })
}

fn spawn_monitored(
    argv: &[String],
    worktree: &Path,
    sandbox: bool,
    allow_network: bool,
    stdin_data: Option<&[u8]>,
    timeout: Duration,
    memory_limit_kb: u64,
    output_cap: usize,
    ready: Option<&dyn Fn(&ProcHandle) -> bool>,
) -> Result<(ProcOutcome, Option<std::process::Child>, bool), String> {
    let mut full: Vec<String> = if sandbox {
        let mut p = bwrap_prefix(worktree, allow_network);
        p.extend(argv.iter().cloned());
        p
    } else {
        argv.to_vec()
    };
    let prog = full.remove(0);
    let mut cmd = Command::new(&prog);
    cmd.args(&full)
        .current_dir(worktree)
        .env_clear()
        .envs(scrubbed_env(worktree))
        .stdin(if stdin_data.is_some() { Stdio::piped() } else { Stdio::null() })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
    let start = Instant::now();
    let mut child = cmd.spawn().map_err(|e| format!("spawn {prog}: {e}"))?;
    let pid = child.id();
    if let Some(data) = stdin_data {
        if let Some(mut si) = child.stdin.take() {
            let d = data.to_vec();
            std::thread::spawn(move || {
                let _ = si.write_all(&d);
            });
        }
    }
    let out_sink = Arc::new(Mutex::new((Vec::new(), false)));
    let err_sink = Arc::new(Mutex::new((Vec::new(), false)));
    let t_out = drain(child.stdout.take().unwrap(), output_cap, out_sink.clone());
    let t_err = drain(child.stderr.take().unwrap(), output_cap, err_sink.clone());

    let mut peak = 0u64;
    let mut timed_out = false;
    let mut mem_exceeded = false;
    let ready_ok = ready.is_none();
    let status;
    loop {
        let rss = tree_rss_kb(pid);
        if rss > peak {
            peak = rss;
        }
        if let Some(cb) = ready {
            if !ready_ok && cb(&ProcHandle { pid }) {
                // 服务：就绪后交还 child 给调用方继续请求
                let o = ProcOutcome { peak_rss_kb: peak, pid, duration_ms: start.elapsed().as_millis() as u64, ..Default::default() };
                // 输出线程继续在后台收集
                std::mem::forget(t_out);
                std::mem::forget(t_err);
                SERVICE_SINKS.lock().unwrap().insert(pid, (out_sink.clone(), err_sink.clone()));
                return Ok((o, Some(child), true));
            }
        }
        match child.try_wait() {
            Ok(Some(s)) => {
                status = Some(s);
                break;
            }
            Ok(None) => {}
            Err(e) => return Err(format!("wait: {e}")),
        }
        if start.elapsed() > timeout {
            timed_out = true;
            kill_tree(pid);
        } else if memory_limit_kb > 0 && rss > memory_limit_kb {
            mem_exceeded = true;
            kill_tree(pid);
        }
        if timed_out || mem_exceeded {
            status = child.wait().ok();
            kill_tree(pid);
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    let _ = t_out.join();
    let _ = t_err.join();
    // 清理可能残留的同组后代
    kill_tree(pid);
    use std::os::unix::process::ExitStatusExt;
    let (stdout, stdout_truncated) = out_sink.lock().unwrap().clone();
    let (stderr, stderr_truncated) = err_sink.lock().unwrap().clone();
    let o = ProcOutcome {
        exit_code: status.and_then(|s| s.code()),
        signal: status.and_then(|s| s.signal()),
        stdout,
        stderr,
        stdout_truncated,
        stderr_truncated,
        peak_rss_kb: peak,
        timed_out,
        memory_exceeded: mem_exceeded,
        duration_ms: start.elapsed().as_millis() as u64,
        pid,
    };
    if ready.is_some() && !ready_ok {
        return Ok((o, None, false));
    }
    Ok((o, None, ready_ok))
}

pub struct ProcHandle {
    pub pid: u32,
}

type Sinks = (Arc<Mutex<(Vec<u8>, bool)>>, Arc<Mutex<(Vec<u8>, bool)>>);
static SERVICE_SINKS: Mutex<BTreeMap<u32, Sinks>> = Mutex::new(BTreeMap::new());

// ------------------------------------------------------------- receipts

pub struct InvokeOutcome {
    pub receipt: Json,
    pub exit: i32,
}

fn status_exit(status: &str) -> i32 {
    match status {
        "succeeded" => 0,
        "failed" => 1,
        "denied" | "invalid" => 2,
        "timed_out" => 3,
        "unavailable" => 4,
        "circuit_open" | "resource_rejected" => 5,
        "memory_exceeded" => 6,
        "unknown" => 7,
        _ => 1,
    }
}

struct ReceiptBuilder {
    j: Json,
}

impl ReceiptBuilder {
    fn new(invocation_id: &str, cap: &str) -> Self {
        let mut j = Json::obj();
        j.set("contract", Json::s(CONTRACT_VERSION));
        j.set("invocationId", Json::s(invocation_id));
        j.set("capabilityId", Json::s(cap));
        j.set("finishedAtMs", Json::n(now_ms() as f64));
        ReceiptBuilder { j }
    }
    fn finish(mut self, status: &str, reason: Option<String>) -> InvokeOutcome {
        self.j.set("status", Json::s(status));
        if let Some(r) = reason {
            self.j.set("reason", Json::s(r));
        }
        InvokeOutcome { receipt: self.j, exit: status_exit(status) }
    }
}

fn state_paths(state: &Path, id: &str) -> (PathBuf, PathBuf) {
    (state.join("receipts").join(format!("{id}.json")), state.join("started").join(id))
}

/// 核心入口：按契约执行一次调用并返回回执。
pub fn invoke(registry: &Registry, policy: &Policy, state_dir: &Path, request: &Json) -> InvokeOutcome {
    let invocation_id = request.get("invocationId").and_then(|x| x.as_str()).unwrap_or("").to_string();
    let cap_id = request.get("capabilityId").and_then(|x| x.as_str()).unwrap_or("").to_string();
    let mut rb = ReceiptBuilder::new(&invocation_id, &cap_id);
    if !safe_id(&invocation_id) {
        return rb.finish("invalid", Some("invocationId required: [A-Za-z0-9._-]{1,128}".into()));
    }
    if fs::create_dir_all(state_dir.join("receipts")).is_err() || fs::create_dir_all(state_dir.join("started")).is_err() {
        return rb.finish("failed", Some(format!("cannot create state dir {}", state_dir.display())));
    }
    let (receipt_path, started_path) = state_paths(state_dir, &invocation_id);

    // 幂等：已有回执直接返回；只有 started 没有回执 = 结果未知，绝不重放
    if let Ok(prev) = fs::read_to_string(&receipt_path) {
        if let Ok(mut p) = json::parse(&prev) {
            let st = p.get("status").and_then(|s| s.as_str()).unwrap_or("unknown").to_string();
            p.set("replayed", Json::Bool(true));
            return InvokeOutcome { receipt: p, exit: status_exit(&st) };
        }
    }
    if started_path.exists() {
        rb.j.set("replayed", Json::Bool(false));
        return rb.finish("unknown", Some("previous attempt started without receipt; not re-executed".into()));
    }

    let deny = |rb: ReceiptBuilder, why: String| {
        let o = rb.finish("denied", Some(why));
        let _ = atomic_write(&receipt_path, &o.receipt.to_string_compact());
        o
    };

    let Some(desc) = registry.caps.get(&cap_id) else {
        return deny(rb, format!("unknown capability {cap_id}"));
    };
    rb.j.set("tier", Json::s(desc.tier.name()));

    // ---- 授权：默认拒绝
    let Some(grant) = request.get("grant") else {
        return deny(rb, "grant missing (default deny)".into());
    };
    let caps = grant.str_list("capabilities").unwrap_or_default();
    if !(caps.iter().any(|c| c == &cap_id || c == "*")) {
        return deny(rb, format!("capability {cap_id} not granted"));
    }
    if let Some(tiers) = grant.str_list("tiers") {
        if !tiers.iter().any(|t| t == desc.tier.name()) {
            return deny(rb, format!("tier {} not granted", desc.tier.name()));
        }
    }
    let max_effect = grant.get("maxEffect").and_then(|x| x.as_str()).unwrap_or("read");
    let rank = |e: &str| match e {
        "read" => 0,
        "write" => 1,
        "exec" => 2,
        _ => -1,
    };
    if rank(max_effect) < 0 || rank(&desc.effect) > rank(max_effect) {
        return deny(rb, format!("effect {} exceeds granted maxEffect {max_effect}", desc.effect));
    }
    let allow_network = grant.get("allowNetwork").and_then(|x| x.as_bool()).unwrap_or(false);
    if desc.needs_network && !allow_network {
        return deny(rb, "capability needs network but grant.allowNetwork is false".into());
    }
    let Some(ws) = grant.get("workspace").and_then(|x| x.as_str()) else {
        return deny(rb, "grant.workspace required".into());
    };
    let worktree = match Path::new(ws).canonicalize() {
        Ok(p) if p.is_dir() && p.parent().is_some() => p,
        Ok(_) => return deny(rb, "workspace must be a directory and not /".into()),
        Err(e) => return deny(rb, format!("workspace {ws}: {e}")),
    };
    rb.j.set("workspace", Json::s(worktree.to_string_lossy()));
    let sandbox_mode = grant.get("sandbox").and_then(|x| x.as_str()).unwrap_or("required");
    let engine = sandbox_engine();
    let use_sandbox = match (sandbox_mode, engine) {
        ("required", Some(_)) => true,
        ("required", None) => return deny(rb, "sandbox required but no bwrap engine (fail-closed)".into()),
        ("none", _) => {
            if grant.get("allowUnsandboxed").and_then(|x| x.as_bool()) == Some(true) {
                false
            } else {
                return deny(rb, "sandbox=none requires grant.allowUnsandboxed=true".into());
            }
        }
        (other, _) => return deny(rb, format!("unknown sandbox mode {other}")),
    };

    // ---- 可用性（容器/VM 在这里诚实返回 unavailable）
    let (avail, why) = registry.availability(desc);
    if !avail {
        let o = rb.finish("unavailable", Some(why));
        let _ = atomic_write(&receipt_path, &o.receipt.to_string_compact());
        return o;
    }

    // ---- 熔断
    let breaker_path = state_dir.join("breaker.json");
    let mut breaker = fs::read_to_string(&breaker_path).ok().and_then(|s| json::parse(&s).ok()).unwrap_or_else(Json::obj);
    if let Some(b) = breaker.get(&cap_id) {
        let fails = b.get("failures").and_then(|x| x.as_u64()).unwrap_or(0) as u32;
        let opened = b.get("openedAtMs").and_then(|x| x.as_u64()).unwrap_or(0);
        if fails >= policy.breaker_failures {
            if now_ms().saturating_sub(opened) < policy.breaker_cooldown_ms {
                return rb.finish("circuit_open", Some(format!("{fails} consecutive failures; cooling down")));
            }
        }
    }

    // ---- 资源水位接纳
    let host = host_resources();
    rb.j.set("hostBefore", host.to_json());
    if host.mem_available_kb / 1024 < policy.min_available_mb {
        return rb.finish("resource_rejected", Some(format!("MemAvailable {}MB < watermark {}MB", host.mem_available_kb / 1024, policy.min_available_mb)));
    }
    if host.process_count > policy.max_host_processes {
        return rb.finish("resource_rejected", Some(format!("process count {} > limit {}", host.process_count, policy.max_host_processes)));
    }
    let running_dir = state_dir.join("running");
    let _ = fs::create_dir_all(&running_dir);
    // 回收已死的并发标记
    let mut running = 0u64;
    if let Ok(rd) = fs::read_dir(&running_dir) {
        for e in rd.flatten() {
            let alive = fs::read_to_string(e.path()).ok().and_then(|s| s.trim().parse::<u32>().ok()).map(|p| Path::new(&format!("/proc/{p}")).exists()).unwrap_or(false);
            if alive {
                running += 1;
            } else {
                let _ = fs::remove_file(e.path());
            }
        }
    }
    if running >= policy.max_concurrent {
        return rb.finish("resource_rejected", Some(format!("concurrent executions {running} >= limit {}", policy.max_concurrent)));
    }
    let slot = running_dir.join(&invocation_id);
    let _ = fs::write(&slot, unsafe { getpid() }.to_string());

    // started 标记：崩溃后可判定"结果未知"
    let _ = fs::write(&started_path, now_ms().to_string());

    let input = request.get("input").cloned().unwrap_or_else(Json::obj);
    let timeout_ms = request
        .get("limits")
        .and_then(|l| l.get("timeoutMs"))
        .and_then(|x| x.as_u64())
        .map(|t| t.min(desc.timeout_ms))
        .unwrap_or(desc.timeout_ms)
        .max(1);
    let mem_limit_mb = request
        .get("limits")
        .and_then(|l| l.get("memoryMb"))
        .and_then(|x| x.as_u64())
        .map(|m| m.min(desc.memory_limit_mb))
        .unwrap_or(desc.memory_limit_mb);
    rb.j.set("limits", {
        let mut l = Json::obj();
        l.set("timeoutMs", Json::n(timeout_ms as f64));
        l.set("memoryMb", Json::n(mem_limit_mb as f64));
        l
    });

    let ctx = ExecCtx {
        worktree: &worktree,
        input: &input,
        sandbox: use_sandbox,
        allow_network,
        timeout: Duration::from_millis(timeout_ms),
        memory_limit_kb: mem_limit_mb * 1024,
        output_cap: policy.max_output_bytes,
    };
    let started = Instant::now();
    let result = match &desc.binding {
        Binding::Builtin(name) => run_builtin(name, &ctx),
        Binding::Module { interpreter, path } => run_module(interpreter, path, &ctx),
        Binding::Command { argv } => run_command(&cap_id, argv, &ctx),
        Binding::Service { argv, ready_path } => run_service(argv, ready_path, &ctx),
        Binding::Provider { provider } => {
            let p = registry.providers.iter().find(|p| p.name() == provider).unwrap();
            match p.execute(&ProviderRequest { descriptor: desc, input: &input }) {
                Ok(v) => ExecResult::ok_value(v),
                Err(e) => ExecResult::status("unavailable", Some(e)),
            }
        }
    };
    let _ = fs::remove_file(&slot);
    rb.j.set("durationMs", Json::n(started.elapsed().as_millis() as f64));
    rb.j.set("sandbox", Json::s(if matches!(desc.binding, Binding::Builtin(_)) { "in_process_confined" } else if use_sandbox { "bwrap" } else { "unsandboxed_explicit" }));
    rb.j.set("hostAfter", host_resources().to_json());
    for (k, v) in result.fields.clone() {
        rb.j.set(k, v);
    }

    // 熔断计数：超时/内存超限/非零退出计失败；成功清零
    let failed = matches!(result.status.as_str(), "failed" | "timed_out" | "memory_exceeded");
    let mut entry = Json::obj();
    if failed {
        let prev = breaker.get(&cap_id).and_then(|b| b.get("failures")).and_then(|x| x.as_u64()).unwrap_or(0);
        let f = prev + 1;
        entry.set("failures", Json::n(f as f64));
        if f >= policy.breaker_failures as u64 {
            entry.set("openedAtMs", Json::n(now_ms() as f64));
        }
    } else {
        entry.set("failures", Json::n(0.0));
    }
    breaker.set(&cap_id, entry);
    let _ = atomic_write(&breaker_path, &breaker.to_string_compact());

    let o = rb.finish(&result.status, result.reason.clone());
    let _ = atomic_write(&receipt_path, &o.receipt.to_string_compact());
    let _ = fs::remove_file(&started_path);
    o
}

struct ExecCtx<'a> {
    worktree: &'a Path,
    input: &'a Json,
    sandbox: bool,
    allow_network: bool,
    timeout: Duration,
    memory_limit_kb: u64,
    output_cap: usize,
}

struct ExecResult {
    status: String,
    reason: Option<String>,
    fields: Vec<(&'static str, Json)>,
}

impl ExecResult {
    fn status(s: &str, reason: Option<String>) -> ExecResult {
        ExecResult { status: s.into(), reason, fields: vec![] }
    }
    fn ok_value(v: Json) -> ExecResult {
        ExecResult { status: "succeeded".into(), reason: None, fields: vec![("output", v)] }
    }
}

fn proc_fields(o: &ProcOutcome) -> Vec<(&'static str, Json)> {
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

fn classify(o: &ProcOutcome) -> (String, Option<String>) {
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

fn input_args(input: &Json) -> Result<Vec<String>, String> {
    match input.get("args") {
        None => Ok(vec![]),
        Some(Json::Arr(a)) => a
            .iter()
            .map(|v| v.as_str().map(|s| s.to_string()).ok_or("input.args must be strings".to_string()))
            .collect(),
        Some(_) => Err("input.args must be an array".into()),
    }
}

fn run_proc(argv: &[String], ctx: &ExecCtx, stdin_data: Option<&[u8]>) -> ExecResult {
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

fn run_module(interpreter: &str, path: &str, ctx: &ExecCtx) -> ExecResult {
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

fn run_command(cap_id: &str, prefix: &[String], ctx: &ExecCtx) -> ExecResult {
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

fn http_request(port: u16, method: &str, path: &str, body: Option<&str>, timeout: Duration) -> Result<(u16, String), String> {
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

fn free_port() -> Result<u16, String> {
    let l = std::net::TcpListener::bind("127.0.0.1:0").map_err(|e| e.to_string())?;
    l.local_addr().map(|a| a.port()).map_err(|e| e.to_string())
}

fn run_service(template: &[String], ready_path: &str, ctx: &ExecCtx) -> ExecResult {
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

// -------------------------------------------------------------- builtin

fn text_source(ctx: &ExecCtx) -> Result<Vec<u8>, String> {
    if let Some(t) = ctx.input.get("text").and_then(|x| x.as_str()) {
        return Ok(t.as_bytes().to_vec());
    }
    if let Some(p) = ctx.input.get("path").and_then(|x| x.as_str()) {
        let full = confine(ctx.worktree, p)?;
        return fs::read(&full).map_err(|e| format!("read {p}: {e}"));
    }
    Err("input.text or input.path required".into())
}

fn run_builtin(name: &str, ctx: &ExecCtx) -> ExecResult {
    let start = Instant::now();
    let r: Result<Json, String> = (|| {
        match name {
            "echo" => Ok(ctx.input.clone()),
            "text_stats" => {
                let b = text_source(ctx)?;
                let t = String::from_utf8_lossy(&b);
                let mut j = Json::obj();
                j.set("lines", Json::n(t.lines().count() as f64));
                j.set("words", Json::n(t.split_whitespace().count() as f64));
                j.set("chars", Json::n(t.chars().count() as f64));
                j.set("bytes", Json::n(b.len() as f64));
                Ok(j)
            }
            "fs_list" => {
                let rel = ctx.input.get("path").and_then(|x| x.as_str()).unwrap_or(".");
                let dir = confine(ctx.worktree, rel)?;
                let mut entries = Vec::new();
                for e in fs::read_dir(&dir).map_err(|e| format!("list {rel}: {e}"))?.flatten() {
                    let md = e.metadata().ok();
                    let mut j = Json::obj();
                    j.set("name", Json::s(e.file_name().to_string_lossy()));
                    j.set("kind", Json::s(if md.as_ref().map(|m| m.is_dir()).unwrap_or(false) { "dir" } else { "file" }));
                    j.set("bytes", Json::n(md.map(|m| m.len()).unwrap_or(0) as f64));
                    entries.push(j);
                }
                entries.sort_by_key(|e| e.get("name").and_then(|n| n.as_str()).unwrap_or("").to_string());
                Ok(Json::Arr(entries))
            }
            "fs_read" => {
                let p = ctx.input.get("path").and_then(|x| x.as_str()).ok_or("input.path required")?;
                let full = confine(ctx.worktree, p)?;
                let b = fs::read(&full).map_err(|e| format!("read {p}: {e}"))?;
                let truncated = b.len() > ctx.output_cap;
                let mut j = Json::obj();
                j.set("content", Json::s(String::from_utf8_lossy(&b[..b.len().min(ctx.output_cap)])));
                j.set("bytes", Json::n(b.len() as f64));
                j.set("truncated", Json::Bool(truncated));
                Ok(j)
            }
            "fs_write" => {
                let p = ctx.input.get("path").and_then(|x| x.as_str()).ok_or("input.path required")?;
                let c = ctx.input.get("content").and_then(|x| x.as_str()).ok_or("input.content required")?;
                let full = confine(ctx.worktree, p)?;
                if let Some(par) = full.parent() {
                    fs::create_dir_all(par).map_err(|e| e.to_string())?;
                }
                atomic_write(&full, c).map_err(|e| format!("write {p}: {e}"))?;
                let mut j = Json::obj();
                j.set("path", Json::s(p));
                j.set("bytes", Json::n(c.len() as f64));
                Ok(j)
            }
            "sha256" => {
                let b = text_source(ctx)?;
                Ok(Json::s(sha256_hex(&b)))
            }
            other => Err(format!("builtin {other} not implemented")),
        }
    })();
    let rss = rss_kb(unsafe { getpid() } as u32);
    let mut res = match r {
        Ok(v) => ExecResult::ok_value(v),
        Err(e) if e.contains("not allowed") || e.contains("escapes") || e.contains("traversal") => ExecResult::status("denied", Some(e)),
        Err(e) => ExecResult::status("failed", Some(e)),
    };
    res.fields.push(("peakTreeRssKb", Json::n(rss as f64)));
    res.fields.push(("processDurationMs", Json::n(start.elapsed().as_micros() as f64 / 1000.0)));
    res
}

pub fn sha256_hex(data: &[u8]) -> String {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01,
        0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
        0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
        0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08,
        0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
        0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ];
    let mut h: [u32; 8] = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    let mut msg = data.to_vec();
    let bitlen = (data.len() as u64) * 8;
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bitlen.to_be_bytes());
    for chunk in msg.chunks(64) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([chunk[4 * i], chunk[4 * i + 1], chunk[4 * i + 2], chunk[4 * i + 3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
        }
        let (mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh) = (h[0], h[1], h[2], h[3], h[4], h[5], h[6], h[7]);
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let t1 = hh.wrapping_add(s1).wrapping_add(ch).wrapping_add(K[i]).wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (i, v) in [a, b, c, d, e, f, g, hh].iter().enumerate() {
            h[i] = h[i].wrapping_add(*v);
        }
    }
    h.iter().map(|x| format!("{x:08x}")).collect()
}
