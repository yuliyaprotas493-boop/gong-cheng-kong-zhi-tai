//! 真实集成测试：通过 CLI 驱动真实进程 / bwrap / 本地 HTTP 服务，不做模拟。
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};

static N: AtomicU32 = AtomicU32::new(0);
const BIN: &str = env!("CARGO_BIN_EXE_gen-runtime");

struct Env {
    root: PathBuf,
    ws: PathBuf,
    state: PathBuf,
    reg: PathBuf,
}

fn setup() -> Env {
    let n = N.fetch_add(1, Ordering::SeqCst);
    let root = std::env::temp_dir().join(format!("gen-runtime-it-{}-{}", std::process::id(), n));
    let _ = fs::remove_dir_all(&root);
    let ws = root.join("ws");
    fs::create_dir_all(&ws).unwrap();
    fs::write(ws.join("hello.txt"), "hello runtime\nsecond line\n").unwrap();
    fs::write(
        ws.join("mod.py"),
        "import sys, json, os\ninp = json.load(sys.stdin)\nprint(json.dumps({'args': sys.argv[1:], 'x': inp.get('x'), 'pid_in_ns': os.getpid(), 'home': os.environ.get('HOME')}))\n",
    )
    .unwrap();
    fs::write(
        ws.join("svc.py"),
        "import http.server, json, sys\nclass H(http.server.BaseHTTPRequestHandler):\n    def do_GET(self):\n        b = json.dumps({'path': self.path}).encode()\n        self.send_response(200); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)\n    def do_POST(self):\n        n = int(self.headers.get('Content-Length', 0)); d = self.rfile.read(n)\n        self.send_response(201); self.send_header('Content-Length', str(len(d))); self.end_headers(); self.wfile.write(d)\nhttp.server.ThreadingHTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n",
    )
    .unwrap();
    fs::write(ws.join("job.sh"), "echo \"script:$1\"\n").unwrap();
    let reg = root.join("registry.json");
    fs::write(
        &reg,
        r#"{"capabilities":[
          {"id":"mod.py-echo","tier":"module","binding":{"kind":"module","interpreter":"python3","path":"mod.py"},"effect":"exec"},
          {"id":"svc.json","tier":"service","binding":{"kind":"service","argv":["python3","svc.py","{port}"],"readyPath":"/health"},"effect":"exec"},
          {"id":"ctr.demo","tier":"container","binding":{"kind":"provider","provider":"container"},"effect":"exec"},
          {"id":"vm.demo","tier":"vm","binding":{"kind":"provider","provider":"vm"},"effect":"exec"},
          {"id":"cmd.fail","tier":"command","binding":{"kind":"command","argv":["python3","-c","import sys; sys.exit(3)"]},"effect":"exec"}
        ]}"#,
    )
    .unwrap();
    Env { state: root.join("state"), root, ws, reg }
}

fn run(env: &Env, req: &str, extra: &[&str]) -> (i32, gen_runtime::json::Json) {
    let path = env.root.join("req.json");
    fs::write(&path, req.replace("$WS", &env.ws.to_string_lossy())).unwrap();
    let out = Command::new(BIN)
        .arg("invoke")
        .arg("--request")
        .arg(&path)
        .arg("--state-dir")
        .arg(&env.state)
        .arg("--registry")
        .arg(&env.reg)
        .args(extra)
        .output()
        .unwrap();
    let text = String::from_utf8_lossy(&out.stdout).to_string();
    let j = gen_runtime::json::parse(&text).unwrap_or_else(|e| panic!("bad receipt {e}: {text}"));
    (out.status.code().unwrap_or(-1), j)
}

fn s<'a>(j: &'a gen_runtime::json::Json, k: &str) -> &'a str {
    j.get(k).and_then(|v| v.as_str()).unwrap_or("")
}

fn procs_matching(needle: &str) -> usize {
    fs::read_dir("/proc")
        .unwrap()
        .flatten()
        .filter(|e| e.file_name().to_str().map(|n| n.chars().all(|c| c.is_ascii_digit())).unwrap_or(false))
        .filter(|e| fs::read(e.path().join("cmdline")).map(|c| String::from_utf8_lossy(&c).contains(needle)).unwrap_or(false))
        .count()
}

#[test]
fn catalog_reports_tiers_honestly() {
    let out = Command::new(BIN).arg("catalog").output().unwrap();
    let j = gen_runtime::json::parse(&String::from_utf8_lossy(&out.stdout)).unwrap();
    let t = j.get("tiers").unwrap();
    assert_eq!(s(t, "function"), "implemented");
    assert_eq!(s(t, "command"), "implemented");
    assert_eq!(s(t, "service"), "implemented");
    assert_eq!(s(t, "container"), "provider_interface_only");
    assert_eq!(s(t, "vm"), "provider_interface_only");
}

#[test]
fn function_tier_real_and_confined() {
    let e = setup();
    let (rc, j) = run(&e, r#"{"invocationId":"f1","capabilityId":"fn.text.stats","input":{"path":"hello.txt"},"grant":{"capabilities":["fn.text.stats"],"workspace":"$WS"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (0, "succeeded"));
    assert_eq!(j.get("output").unwrap().get("lines").unwrap().as_u64(), Some(2));
    let (rc, j) = run(&e, r#"{"invocationId":"f2","capabilityId":"fn.sha256","input":{"text":"abc"},"grant":{"capabilities":["fn.sha256"],"workspace":"$WS"}}"#, &[]);
    assert_eq!(rc, 0);
    assert_eq!(s(&j, "output"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    let (rc, j) = run(&e, r#"{"invocationId":"f3","capabilityId":"fn.fs.write","input":{"path":"out/r.txt","content":"written"},"grant":{"capabilities":["fn.fs.write"],"workspace":"$WS","maxEffect":"write"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (0, "succeeded"));
    assert_eq!(fs::read_to_string(e.ws.join("out/r.txt")).unwrap(), "written");
    // 写能力在只读授权下被拒
    let (rc, j) = run(&e, r#"{"invocationId":"f4","capabilityId":"fn.fs.write","input":{"path":"x","content":"y"},"grant":{"capabilities":["fn.fs.write"],"workspace":"$WS","maxEffect":"read"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"));
    // 路径逃逸：.. 与符号链接
    let (rc, j) = run(&e, r#"{"invocationId":"f5","capabilityId":"fn.fs.read","input":{"path":"../../../etc/passwd"},"grant":{"capabilities":["fn.fs.read"],"workspace":"$WS"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"));
    #[cfg(unix)]
    std::os::unix::fs::symlink("/etc/passwd", e.ws.join("lnk")).unwrap();
    let (rc, j) = run(&e, r#"{"invocationId":"f6","capabilityId":"fn.fs.read","input":{"path":"lnk"},"grant":{"capabilities":["fn.fs.read"],"workspace":"$WS"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"));
}

#[test]
fn module_tier_real_process_in_bwrap() {
    let e = setup();
    let (rc, j) = run(&e, r#"{"invocationId":"m1","capabilityId":"mod.py-echo","input":{"args":["a","b"],"x":7},"grant":{"capabilities":["mod.py-echo"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (0, "succeeded"), "{j:?}");
    assert_eq!(s(&j, "sandbox"), "bwrap");
    let out = j.get("output").unwrap();
    assert_eq!(out.get("x").unwrap().as_u64(), Some(7));
    assert_eq!(out.get("pid_in_ns").unwrap().as_u64(), Some(2), "module should run inside a PID namespace");
    assert_eq!(s(out, "home"), e.ws.canonicalize().unwrap().to_string_lossy());
    assert!(j.get("peakTreeRssKb").unwrap().as_u64().unwrap() > 1000);
    assert_eq!(j.get("exitCode").unwrap().as_u64(), Some(0));
}

#[test]
fn command_tier_sandbox_boundaries() {
    let e = setup();
    let (rc, j) = run(&e, r#"{"invocationId":"c1","capabilityId":"cmd.sh-script","input":{"script":"job.sh","args":["go"]},"grant":{"capabilities":["cmd.sh-script"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (0, "succeeded"), "{j:?}");
    assert_eq!(s(&j, "stdout"), "script:go\n");
    // 宿主根目录不可见：只有系统运行目录
    let (_, j) = run(&e, r#"{"invocationId":"c2","capabilityId":"cmd.python3","input":{"args":["-c","import os;print(','.join(sorted(os.listdir('/'))))"]},"grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    let root = s(&j, "stdout");
    assert!(!root.contains("home") && !root.contains("root"), "host root leaked: {root}");
    // /etc 仅为绑定 /etc/ssl 而存在的挂载点，只有证书目录
    let (_, j) = run(&e, r#"{"invocationId":"c2b","capabilityId":"cmd.python3","input":{"args":["-c","import os;print(','.join(sorted(os.listdir('/etc'))));print(os.path.exists('/etc/passwd'))"]},"grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!(s(&j, "stdout"), "ca-certificates,ssl\nFalse\n", "{j:?}");
    // 网络默认隔离
    let (rc, j) = run(&e, r#"{"invocationId":"c3","capabilityId":"cmd.python3","input":{"args":["-c","import socket;socket.create_connection(('1.1.1.1',53),2)"]},"grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (1, "failed"));
    assert!(s(&j, "stderr").contains("Network is unreachable"), "{}", s(&j, "stderr"));
    // 只读系统目录
    let (_, j) = run(&e, r#"{"invocationId":"c4","capabilityId":"cmd.python3","input":{"args":["-c","open('/usr/gen_rt_probe','w')"]},"grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert!(s(&j, "stderr").contains("Read-only file system"));
    // 参数路径越界
    let (rc, j) = run(&e, r#"{"invocationId":"c5","capabilityId":"cmd.python3","input":{"args":["/etc/passwd"]},"grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"));
    // 非零退出码如实记录
    let (rc, j) = run(&e, r#"{"invocationId":"c6","capabilityId":"cmd.fail","grant":{"capabilities":["cmd.fail"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (1, "failed"));
    assert_eq!(j.get("exitCode").unwrap().as_u64(), Some(3));
}

#[test]
fn service_tier_real_http_and_recycled() {
    let e = setup();
    let (rc, j) = run(&e, r#"{"invocationId":"s1","capabilityId":"svc.json","input":{"steps":[{"method":"GET","path":"/alpha"},{"method":"POST","path":"/beta","body":{"k":"v"},"expectStatus":201}]},"grant":{"capabilities":["svc.json"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (0, "succeeded"), "{j:?}");
    let steps = j.get("steps").unwrap().as_arr().unwrap();
    assert_eq!(steps.len(), 2);
    assert_eq!(steps[0].get("json").unwrap().get("path").unwrap().as_str(), Some("/alpha"));
    assert_eq!(s(&steps[1], "body"), r#"{"k":"v"}"#);
    assert!(j.get("peakTreeRssKb").unwrap().as_u64().unwrap() > 1000);
    std::thread::sleep(std::time::Duration::from_millis(200));
    assert_eq!(procs_matching(&format!("svc.py")), 0, "service process leaked");
    // 期望状态不符 -> failed
    let (rc, j) = run(&e, r#"{"invocationId":"s2","capabilityId":"svc.python-http","input":{"steps":[{"method":"GET","path":"/does-not-exist.txt"}]},"grant":{"capabilities":["svc.python-http"],"workspace":"$WS","maxEffect":"read"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (1, "failed"), "{j:?}");
}

#[test]
fn timeout_kills_whole_tree() {
    let e = setup();
    let (rc, j) = run(&e, r#"{"invocationId":"t1","capabilityId":"cmd.python3","input":{"args":["-c","import subprocess,time;subprocess.Popen(['sleep','31337']);time.sleep(60)"]},"limits":{"timeoutMs":800},"grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (3, "timed_out"), "{j:?}");
    assert!(j.get("durationMs").unwrap().as_u64().unwrap() < 5000);
    std::thread::sleep(std::time::Duration::from_millis(200));
    assert_eq!(procs_matching("sleep 31337"), 0, "grandchild survived timeout");
}

#[test]
fn memory_limit_kills() {
    let e = setup();
    let (rc, j) = run(&e, r#"{"invocationId":"mm1","capabilityId":"cmd.python3","input":{"args":["-c","a=bytearray(300*1024*1024);import time;time.sleep(5)"]},"limits":{"memoryMb":100},"grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (6, "memory_exceeded"), "{j:?}");
}

#[test]
fn admission_watermarks_and_authorization() {
    let e = setup();
    let (rc, j) = run(&e, r#"{"invocationId":"w1","capabilityId":"fn.echo","grant":{"capabilities":["fn.echo"],"workspace":"$WS"}}"#, &["--min-available-mb", "99999999"]);
    assert_eq!((rc, s(&j, "status")), (5, "resource_rejected"));
    // 水位恢复后同一 invocationId 可以执行（拒绝未产生副作用，不落回执）
    let (rc, j) = run(&e, r#"{"invocationId":"w1","capabilityId":"fn.echo","input":{"a":1},"grant":{"capabilities":["fn.echo"],"workspace":"$WS"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (0, "succeeded"));
    let (rc, j) = run(&e, r#"{"invocationId":"w2","capabilityId":"fn.echo","grant":{"capabilities":["fn.echo"],"workspace":"$WS"}}"#, &["--max-processes", "1"]);
    assert_eq!((rc, s(&j, "status")), (5, "resource_rejected"));
    let (rc, j) = run(&e, r#"{"invocationId":"a1","capabilityId":"cmd.python3"}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"));
    let (rc, j) = run(&e, r#"{"invocationId":"a2","capabilityId":"cmd.python3","grant":{"capabilities":["fn.echo"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"));
    let (rc, j) = run(&e, r#"{"invocationId":"a3","capabilityId":"cmd.python3","grant":{"capabilities":["cmd.python3"],"tiers":["function"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"));
    let (rc, j) = run(&e, r#"{"invocationId":"a4","capabilityId":"nope","grant":{"capabilities":["*"],"workspace":"$WS"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"));
    let (rc, j) = run(&e, r#"{"invocationId":"a5","capabilityId":"cmd.python3","grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec","sandbox":"none"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (2, "denied"), "unsandboxed must be explicit");
}

#[test]
fn concurrency_limit() {
    let e = setup();
    fs::create_dir_all(e.state.join("running")).unwrap();
    // 用当前测试进程 pid 伪装一个仍在运行的执行
    fs::write(e.state.join("running").join("busy"), std::process::id().to_string()).unwrap();
    let (rc, j) = run(&e, r#"{"invocationId":"cc1","capabilityId":"fn.echo","grant":{"capabilities":["fn.echo"],"workspace":"$WS"}}"#, &["--max-concurrent", "1"]);
    assert_eq!((rc, s(&j, "status")), (5, "resource_rejected"), "{j:?}");
}

#[test]
fn container_and_vm_are_honestly_unavailable() {
    let e = setup();
    for (id, cap) in [("k1", "ctr.demo"), ("k2", "vm.demo")] {
        let req = format!(r#"{{"invocationId":"{id}","capabilityId":"{cap}","grant":{{"capabilities":["{cap}"],"workspace":"$WS","maxEffect":"exec"}}}}"#);
        let (rc, j) = run(&e, &req, &[]);
        assert_eq!((rc, s(&j, "status")), (4, "unavailable"), "{j:?}");
        assert!(s(&j, "reason").starts_with("not_implemented"), "{}", s(&j, "reason"));
    }
}

#[test]
fn idempotency_and_unknown_not_replayed() {
    let e = setup();
    let req = r#"{"invocationId":"i1","capabilityId":"fn.fs.write","input":{"path":"counter.txt","content":"once"},"grant":{"capabilities":["fn.fs.write"],"workspace":"$WS","maxEffect":"write"}}"#;
    let (_, j) = run(&e, req, &[]);
    assert_eq!(s(&j, "status"), "succeeded");
    fs::write(e.ws.join("counter.txt"), "changed-after").unwrap();
    let (_, j) = run(&e, req, &[]);
    assert_eq!(j.get("replayed").and_then(|v| v.as_bool()), Some(true));
    assert_eq!(fs::read_to_string(e.ws.join("counter.txt")).unwrap(), "changed-after", "replay must not re-execute");
    // started 而无回执 => unknown，不重放
    fs::create_dir_all(e.state.join("started")).unwrap();
    fs::write(e.state.join("started").join("i2"), "1").unwrap();
    let (rc, j) = run(&e, r#"{"invocationId":"i2","capabilityId":"fn.fs.write","input":{"path":"u.txt","content":"x"},"grant":{"capabilities":["fn.fs.write"],"workspace":"$WS","maxEffect":"write"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (7, "unknown"));
    assert!(!e.ws.join("u.txt").exists());
}

#[test]
fn circuit_breaker_opens_after_consecutive_failures() {
    let e = setup();
    for i in 0..3 {
        let req = format!(r#"{{"invocationId":"b{i}","capabilityId":"cmd.fail","grant":{{"capabilities":["cmd.fail"],"workspace":"$WS","maxEffect":"exec"}}}}"#);
        let (rc, _) = run(&e, &req, &[]);
        assert_eq!(rc, 1);
    }
    let (rc, j) = run(&e, r#"{"invocationId":"b9","capabilityId":"cmd.fail","grant":{"capabilities":["cmd.fail"],"workspace":"$WS","maxEffect":"exec"}}"#, &[]);
    assert_eq!((rc, s(&j, "status")), (5, "circuit_open"), "{j:?}");
    // 冷却后放行（半开）
    let (rc, j) = run(&e, r#"{"invocationId":"b10","capabilityId":"cmd.fail","grant":{"capabilities":["cmd.fail"],"workspace":"$WS","maxEffect":"exec"}}"#, &["--breaker-cooldown-ms", "0"]);
    assert_eq!((rc, s(&j, "status")), (1, "failed"), "{j:?}");
}

#[test]
fn output_is_capped() {
    let e = setup();
    let (rc, j) = run(&e, r#"{"invocationId":"o1","capabilityId":"cmd.python3","input":{"args":["-c","print('x'*100000)"]},"grant":{"capabilities":["cmd.python3"],"workspace":"$WS","maxEffect":"exec"}}"#, &["--max-output-bytes", "1000"]);
    assert_eq!(rc, 0);
    assert_eq!(s(&j, "stdout").len(), 1000);
    assert_eq!(j.get("stdoutTruncated").and_then(|v| v.as_bool()), Some(true));
}

#[test]
fn parallel_invocations_do_not_corrupt_state() {
    let e = setup();
    let mut handles = Vec::new();
    for i in 0..4 {
        let ws = e.ws.clone();
        let state = e.state.clone();
        let reg = e.reg.clone();
        let root = e.root.clone();
        handles.push(std::thread::spawn(move || {
            let p = root.join(format!("p{i}.json"));
            fs::write(&p, format!(r#"{{"invocationId":"par{i}","capabilityId":"mod.py-echo","input":{{"x":{i}}},"grant":{{"capabilities":["mod.py-echo"],"workspace":"{}"}}}}"#, ws.display()).replace("\"}}", "\",\"maxEffect\":\"exec\"}}")).unwrap();
            let out = Command::new(BIN).args(["invoke", "--request"]).arg(&p).arg("--state-dir").arg(&state).arg("--registry").arg(&reg).stderr(Stdio::inherit()).output().unwrap();
            (out.status.code(), String::from_utf8_lossy(&out.stdout).to_string())
        }));
    }
    for (i, h) in handles.into_iter().enumerate() {
        let (rc, text) = h.join().unwrap();
        let j = gen_runtime::json::parse(&text).unwrap();
        assert_eq!((rc, s(&j, "status")), (Some(0), "succeeded"), "parallel {i}: {text}");
        assert_eq!(j.get("output").unwrap().get("x").unwrap().as_u64(), Some(i as u64));
    }
    let receipts = fs::read_dir(e.state.join("receipts")).unwrap().count();
    assert_eq!(receipts, 4);
    assert!(Path::new(&e.state).join("breaker.json").exists());
}
