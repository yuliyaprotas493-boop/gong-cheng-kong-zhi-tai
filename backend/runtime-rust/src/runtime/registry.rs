//! gen-runtime · 能力注册表：执行层级（Tier）、绑定形态、能力描述符、层级 Provider（含 Container/VM 未实现占位）、内置能力登记与目录输出。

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

pub const CONTRACT_VERSION: &str = "gen-runtime/1";

extern "C" {
    pub(crate) fn kill(pid: i32, sig: i32) -> i32;
    pub(crate) fn getpid() -> i32;
}
pub(crate) const SIGKILL: i32 = 9;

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

pub(crate) fn which(bin: &str) -> Option<PathBuf> {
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

