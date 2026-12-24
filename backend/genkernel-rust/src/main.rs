//! genkernel CLI（零依赖）
//!   genkernel compile [--stdin | <request.json>]   编译模型生成的工作结构提案 → 执行方案
//!   genkernel apply   [--stdin | <request.json>]   把真实执行回执应用到方案 → 可续接现场
//!   genkernel schema                               输出契约版本
//!   genkernel selftest                             内置最小自检
//! 退出码：0 准入/接受；1 拒绝或需用户决定；2 输入畸形/用法错误。
use stage_e_json::kernel as json;
mod kernel;
mod sha256;

use std::io::Read;
use std::process::ExitCode;

fn read_input(arg: Option<&String>) -> Result<String, String> {
    match arg.map(|s| s.as_str()) {
        Some("--stdin") | None => {
            let mut s = String::new();
            std::io::stdin().read_to_string(&mut s).map_err(|e| e.to_string())?;
            Ok(s)
        }
        Some(path) => std::fs::read_to_string(path).map_err(|e| format!("读取 {} 失败: {}", path, e)),
    }
}

fn run(cmd: &str, arg: Option<&String>) -> ExitCode {
    let src = match read_input(arg) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("{}", e);
            return ExitCode::from(2);
        }
    };
    let input = match kernel::parse_request(&src) {
        Ok(v) => v,
        Err(e) => {
            let doc = json::J::Obj(vec![
                ("schema".into(), json::s(kernel::SCHEMA)),
                ("verdict".into(), json::s("malformed")),
                ("error".into(), json::s(&e)),
            ]);
            println!("{}", json::to_string(&doc));
            return ExitCode::from(2);
        }
    };
    let out = if cmd == "compile" { kernel::compile(&input) } else { kernel::apply(&input) };
    println!("{}", json::to_string(&out.doc));
    if out.ok { ExitCode::SUCCESS } else { ExitCode::from(1) }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(|s| s.as_str()) {
        Some("compile") => run("compile", args.get(2)),
        Some("apply") => run("apply", args.get(2)),
        Some("schema") => {
            println!("{}", json::to_string(&json::J::Obj(vec![
                ("schema".into(), json::s(kernel::SCHEMA)),
                ("commands".into(), json::arr_str(&["compile".into(), "apply".into()])),
            ])));
            ExitCode::SUCCESS
        }
        Some("selftest") => {
            let good = r#"{"schema":"genkernel.workspace.v1","goal":{"goalId":"g","objective":"o","acceptance":"a"},
              "authority":{"authorizationRef":"auth-1","allowedEffects":["compute"]},
              "proposal":{"units":[{"id":"u1","purpose":"p","effects":["compute"],"acceptance":["acceptance"]}]}}"#;
            let cyc = good.replace("\"effects\":[\"compute\"]", "\"effects\":[\"compute\"],\"dependsOn\":[\"u1\"]");
            let g = kernel::compile(&json::parse(good).unwrap());
            let c = kernel::compile(&json::parse(&cyc).unwrap());
            if g.ok && !c.ok && sha256::sha256_hex(b"abc").starts_with("ba7816bf") {
                println!("selftest ok");
                ExitCode::SUCCESS
            } else {
                println!("selftest FAILED");
                ExitCode::from(1)
            }
        }
        _ => {
            eprintln!("用法: genkernel compile|apply [--stdin|<file>] | schema | selftest");
            ExitCode::from(2)
        }
    }
}
