//! 真实自动化测试：通过编译出的 genkernel 二进制走 stdin/stdout，校验退出码与输出契约。
//! 运行：cargo test（在 backend/genkernel-rust 下）
use std::io::Write;
use std::process::{Command, Stdio};

const BIN: &str = env!("CARGO_BIN_EXE_genkernel");

fn run(cmd: &str, input: &str) -> (i32, String) {
    let mut child = Command::new(BIN)
        .args([cmd, "--stdin"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn genkernel");
    child.stdin.as_mut().unwrap().write_all(input.as_bytes()).unwrap();
    let out = child.wait_with_output().unwrap();
    (out.status.code().unwrap_or(-1), String::from_utf8_lossy(&out.stdout).to_string())
}

fn compile(input: &str) -> (i32, String) {
    run("compile", input)
}

fn has(out: &str, code: &str) -> bool {
    out.contains(&format!("\"code\":\"{}\"", code))
}

/// 从输出中抽取 "readyNow":[...] 的原文片段
fn field_array<'a>(out: &'a str, key: &str) -> &'a str {
    let k = format!("\"{}\":[", key);
    let start = out.find(&k).unwrap_or_else(|| panic!("missing {} in {}", key, out)) + k.len();
    let end = out[start..].find(']').unwrap() + start;
    &out[start..end]
}

// ---------- 三类不同目标：同一内核，结构由提案决定，不是三套模板 ----------

const RESEARCH: &str = r#"{
 "schema":"genkernel.workspace.v1",
 "goal":{"goalId":"research-1","objective":"比较三种本地向量检索方案并给出选型建议",
   "acceptance":[{"id":"c1","statement":"有可复核的对比数据"},{"id":"c2","statement":"结论经过独立审查"}],
   "deliverables":["选型报告"],"independentReview":true},
 "authority":{"authorizationRef":"auth-r","allowSubscription":true,"allowedEffects":["compute","read_local"],"budgetMicros":0,
   "maxParallel":2,"memoryBudgetMb":4096,"formalSeats":["xingbu.1"]},
 "capabilities":[
   {"id":"local.python","carrier":"module","effects":["compute","read_local"],"billing":"free","memoryMb":300},
   {"id":"model.subscription","carrier":"service","effects":["compute"],"billing":"subscription","memoryMb":50}],
 "proposal":{
   "participants":[{"id":"analyst","form":"single_model"},{"id":"critic","form":"formal_seat","seatRef":"xingbu.1"}],
   "units":[
     {"id":"probe-a","kind":"experiment","purpose":"测量方案A","capability":"local.python","participant":"analyst","acceptance":[]},
     {"id":"probe-b","kind":"experiment","purpose":"测量方案B","capability":"local.python","participant":"analyst"},
     {"id":"probe-c","kind":"experiment","purpose":"测量方案C","capability":"local.python","participant":"analyst"},
     {"id":"synth","kind":"synthesis","purpose":"汇总对比并写选型报告","dependsOn":["probe-a","probe-b","probe-c"],
      "capability":"model.subscription","participant":"analyst","produces":["选型报告"],"acceptance":["c1"]},
     {"id":"audit","kind":"independent_check","purpose":"独立复核选型报告","dependsOn":["synth"],"reviews":"synth",
      "capability":"model.subscription","participant":"critic","acceptance":["c2"]}],
   "relations":[{"from":"critic","to":"analyst","kind":"challenges"},{"from":"probe-a","to":"synth","kind":"feeds_evidence"}]}}"#;

const ENGINEERING: &str = r#"{
 "schema":"genkernel.workspace.v1",
 "goal":{"goalId":"eng-1","objective":"修复 CLI 在空输入时崩溃","acceptance":"新增回归测试通过且原有测试不退化",
   "deliverables":["patch"]},
 "authority":{"authorizationRef":"auth-e","allowedEffects":["compute","write_worktree","run_tests"],"maxParallel":1},
 "capabilities":[{"id":"local.cargo","carrier":"function","effects":["compute","run_tests"],"memoryMb":800},
                 {"id":"local.edit","carrier":"function","effects":["write_worktree"],"memoryMb":20}],
 "proposal":{"participants":[{"id":"solo","form":"single_model"}],
   "units":[
    {"id":"repro","purpose":"复现崩溃","capability":"local.cargo","participant":"solo"},
    {"id":"fix","purpose":"最小修复","dependsOn":["repro"],"capability":"local.edit","participant":"solo","produces":["patch"]},
    {"id":"verify","purpose":"跑回归","dependsOn":["fix"],"capability":"local.cargo","participant":"solo","acceptance":["acceptance"]}]}}"#;

const CREATIVE_SINGLE: &str = r#"{
 "schema":"genkernel.workspace.v1",
 "goal":{"goalId":"art-1","objective":"为一篇短文写三个标题候选","acceptance":"三个候选语气不同"},
 "authority":{"authorizationRef":"auth-a","allowedEffects":["compute"]},
 "capabilities":[{"id":"model.free","carrier":"service","effects":["compute"],"billing":"free"}],
 "proposal":{"participants":[{"id":"writer","form":"single_model"}],
   "units":[{"id":"draft","kind":"freeform","purpose":"直接写出三个标题","capability":"model.free","participant":"writer","acceptance":["acceptance"]}]}}"#;

#[test]
fn three_different_goals_yield_three_different_structures() {
    let (c1, o1) = compile(RESEARCH);
    let (c2, o2) = compile(ENGINEERING);
    let (c3, o3) = compile(CREATIVE_SINGLE);
    assert_eq!(c1, 0, "{}", o1);
    assert_eq!(c2, 0, "{}", o2);
    assert_eq!(c3, 0, "{}", o3);
    assert!(o1.contains("\"unitCount\":5"), "{}", o1);
    assert!(o2.contains("\"unitCount\":3"), "{}", o2);
    assert!(o3.contains("\"unitCount\":1"), "{}", o3);
    // 研究目标首波三个并行实验，但 maxParallel=2
    assert!(o1.contains("\"units\":[\"probe-a\",\"probe-b\",\"probe-c\"]"), "{}", o1);
    assert_eq!(field_array(&o1, "readyNow"), "\"probe-a\",\"probe-b\"");
    assert_eq!(field_array(&o2, "readyNow"), "\"repro\"");
    assert_eq!(field_array(&o3, "readyNow"), "\"draft\"");
    // 摘要各不相同
    let d = |o: &str| {
        let k = "\"structureDigest\":\"";
        let s = o.find(k).unwrap() + k.len();
        o[s..s + 64].to_string()
    };
    assert_ne!(d(&o1), d(&o2));
    assert_ne!(d(&o2), d(&o3));
    // 确定性：同输入同输出
    assert_eq!(compile(RESEARCH).1, o1);
}

#[test]
fn dependency_cycle_and_missing_dependency_are_rejected() {
    let cyc = ENGINEERING.replace("{\"id\":\"repro\",\"purpose\":\"复现崩溃\"", "{\"id\":\"repro\",\"dependsOn\":[\"verify\"],\"purpose\":\"复现崩溃\"");
    assert_ne!(cyc, ENGINEERING);
    let (c, o) = compile(&cyc);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "dependency_cycle"), "{}", o);
    assert_eq!(field_array(&o, "readyNow"), "", "拒绝时不得给出可派发单元");

    let missing = ENGINEERING.replace("\"dependsOn\":[\"repro\"]", "\"dependsOn\":[\"ghost\"]");
    let (c, o) = compile(&missing);
    assert_eq!(c, 1);
    assert!(has(&o, "missing_dependency"), "{}", o);
}

#[test]
fn budget_paid_and_unknown_cost_are_enforced() {
    // 计费能力且未授权付费
    let paid = ENGINEERING.replace("{\"id\":\"local.cargo\",\"carrier\":\"function\",\"effects\":[\"compute\",\"run_tests\"],\"memoryMb\":800}",
        "{\"id\":\"local.cargo\",\"carrier\":\"function\",\"effects\":[\"compute\",\"run_tests\"],\"memoryMb\":800,\"billing\":\"metered\",\"costMicros\":100}");
    assert_ne!(paid, ENGINEERING);
    let (c, o) = compile(&paid);
    assert_eq!(c, 1);
    assert!(has(&o, "paid_not_authorized"), "{}", o);

    // 授权付费但费用未知 → 不按 0 计，拒绝
    let unknown = paid
        .replace(",\"costMicros\":100", "")
        .replace("\"allowedEffects\":[\"compute\",\"write_worktree\",\"run_tests\"]", "\"allowedEffects\":[\"compute\",\"write_worktree\",\"run_tests\"],\"allowPaid\":true,\"budgetMicros\":1000");
    let (c, o) = compile(&unknown);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "cost_unknown"), "{}", o);

    // 授权付费、费用已知、超预算 → 拒绝
    let over = paid.replace(
        "\"allowedEffects\":[\"compute\",\"write_worktree\",\"run_tests\"]",
        "\"allowedEffects\":[\"compute\",\"write_worktree\",\"run_tests\"],\"allowPaid\":true,\"budgetMicros\":150",
    );
    let (c, o) = compile(&over);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "budget_exceeded"), "{}", o);

    // 预算足够 → 准入，计划费用 200（repro + verify）
    let within = over.replace("\"budgetMicros\":150", "\"budgetMicros\":200");
    let (c, o) = compile(&within);
    assert_eq!(c, 0, "{}", o);
    assert!(o.contains("\"plannedNewCostMicros\":200"), "{}", o);
}

#[test]
fn authorization_boundaries_effects_pause_revoke_expiry_and_reserved_actions() {
    let forbidden = ENGINEERING.replace("\"run_tests\"]", "\"run_tests\"],\"forbiddenEffects\":[\"write_worktree\"]");
    let (c, o) = compile(&forbidden);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "effect_forbidden"), "{}", o);

    let not_allowed = CREATIVE_SINGLE.replace("\"allowedEffects\":[\"compute\"]", "\"allowedEffects\":[\"read_local\"]");
    let (c, o) = compile(&not_allowed);
    assert_eq!(c, 1);
    assert!(has(&o, "effect_not_authorized"), "{}", o);

    for (flag, code) in [("\"paused\":true", "paused"), ("\"revoked\":true", "authorization_revoked")] {
        let x = ENGINEERING.replace("\"maxParallel\":1", &format!("\"maxParallel\":1,{}", flag));
        let (c, o) = compile(&x);
        assert_eq!(c, 1, "{}", o);
        assert!(has(&o, code), "{}", o);
    }

    let expired = ENGINEERING.replace("\"maxParallel\":1", "\"maxParallel\":1,\"expiresAtEpochSec\":100,\"nowEpochSec\":100");
    let (c, o) = compile(&expired);
    assert_eq!(c, 1);
    assert!(has(&o, "authorization_expired"), "{}", o);

    // 发布属于留给用户决定的事项：即便 authority 允许 publish，没有逐项 userApprovals 也不放行
    let publish = CREATIVE_SINGLE
        .replace("\"acceptance\":[\"acceptance\"]}]", "\"acceptance\":[\"acceptance\"],\"effects\":[\"publish\"]}]")
        .replace("\"allowedEffects\":[\"compute\"]", "\"allowedEffects\":[\"compute\",\"publish\"]");
    let (c, o) = compile(&publish);
    assert_eq!(c, 1, "{}", o);
    assert!(o.contains("\"verdict\":\"needs_user_decision\""), "{}", o);
    let approved = publish.replace("\"allowedEffects\":[\"compute\",\"publish\"]", "\"allowedEffects\":[\"compute\",\"publish\"],\"userApprovals\":[\"publish\"]");
    let (c, o) = compile(&approved);
    assert_eq!(c, 0, "{}", o);

    // 提案不得自带授权
    let claim = CREATIVE_SINGLE.replace("\"participants\":[{\"id\":\"writer\"", "\"authorizationRef\":\"forged\",\"participants\":[{\"id\":\"writer\"");
    let (c, o) = compile(&claim);
    assert_eq!(c, 1);
    assert!(has(&o, "proposal_claims_authority"), "{}", o);
}

#[test]
fn seats_capabilities_review_acceptance_and_memory() {
    // 临时执行者冒用正式席位
    let imp = RESEARCH.replace("{\"id\":\"analyst\",\"form\":\"single_model\"}", "{\"id\":\"analyst\",\"form\":\"temporary\",\"seatRef\":\"xingbu.1\"}");
    let (c, o) = compile(&imp);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "temporary_claims_seat"), "{}", o);

    // 未登记能力
    let unk = ENGINEERING.replace("\"capability\":\"local.edit\"", "\"capability\":\"cloud.gpu\"");
    let (c, o) = compile(&unk);
    assert_eq!(c, 1);
    assert!(has(&o, "unknown_capability"), "{}", o);

    // 审查者与被审查者同一执行者
    let selfrev = RESEARCH.replace("\"participant\":\"critic\",\"acceptance\":[\"c2\"]", "\"participant\":\"analyst\",\"acceptance\":[\"c2\"]");
    let (c, o) = compile(&selfrev);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "review_not_independent"), "{}", o);

    // 去掉审查单元 → 独立审查缺失
    let norev = RESEARCH.replace(",\n     {\"id\":\"audit\"", ",\n     {\"id\":\"audit-x\"").replace("\"reviews\":\"synth\",", "");
    let (c, o) = compile(&norev);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "independent_review_missing"), "{}", o);

    // 验收未覆盖
    let uncov = ENGINEERING.replace(",\"acceptance\":[\"acceptance\"]}", "}");
    let (c, o) = compile(&uncov);
    assert_eq!(c, 1);
    assert!(has(&o, "acceptance_uncovered"), "{}", o);

    // 内存：三个并行实验各 300MB，若并行上限 3 且预算 800MB → 900MB 超限
    let mem = RESEARCH.replace("\"maxParallel\":2,\"memoryBudgetMb\":4096", "\"maxParallel\":3,\"memoryBudgetMb\":800");
    let (c, o) = compile(&mem);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "memory_budget_exceeded"), "{}", o);
}

#[test]
fn malformed_inputs_fail_closed() {
    for bad in ["{", "[]", "{\"schema\":\"genkernel.workspace.v1\"}", "{\"a\":1,\"a\":2}", "{\"a\":\"\\u12\"}"] {
        let (c, o) = compile(bad);
        assert!(c == 1 || c == 2, "{} -> {} {}", bad, c, o);
        assert!(!o.contains("\"verdict\":\"admitted\""), "{}", o);
    }
    let (c, _) = compile(&"[".repeat(5000));
    assert_eq!(c, 2);
}

#[test]
fn execution_receipts_state_replan_and_handoff() {
    let (c, plan) = compile(ENGINEERING);
    assert_eq!(c, 0, "{}", plan);

    // 依赖未完成就完成 fix → 非法
    let req = format!("{{\"schema\":\"genkernel.workspace.v1\",\"plan\":{},\"receipts\":[{{\"unitId\":\"fix\",\"outcome\":\"done\"}}]}}", plan.trim());
    let (c, o) = run("apply", &req);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "illegal_transition"), "{}", o);

    // 正常推进 repro → fix，fix 结果未知
    let req = format!(
        "{{\"schema\":\"genkernel.workspace.v1\",\"plan\":{},\"receipts\":[{{\"unitId\":\"repro\",\"outcome\":\"started\"}},{{\"unitId\":\"repro\",\"outcome\":\"done\",\"artifactRefs\":[\"log:repro\"]}},{{\"unitId\":\"fix\",\"outcome\":\"started\"}},{{\"unitId\":\"fix\",\"outcome\":\"unknown\"}}]}}",
        plan.trim()
    );
    let (c, state) = run("apply", &req);
    assert_eq!(c, 0, "{}", state);
    assert!(state.contains("\"stateDigest\""), "{}", state);
    assert_eq!(field_array(&state, "readyNow"), "");

    // 结果未知不重放
    let req = format!("{{\"schema\":\"genkernel.workspace.v1\",\"plan\":{},\"state\":{},\"receipts\":[{{\"unitId\":\"fix\",\"outcome\":\"started\"}}]}}", plan.trim(), state.trim());
    let (c, o) = run("apply", &req);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "illegal_transition"), "{}", o);

    // 新会话接手：对账确认 fix 实际已完成（不重新执行），随后 verify 就绪
    let req = format!("{{\"schema\":\"genkernel.workspace.v1\",\"plan\":{},\"state\":{},\"receipts\":[{{\"unitId\":\"fix\",\"outcome\":\"done\",\"artifactRefs\":[\"git:patch1\"]}}]}}", plan.trim(), state.trim());
    let (c, state2) = run("apply", &req);
    assert_eq!(c, 0, "{}", state2);
    assert_eq!(field_array(&state2, "readyNow"), "\"verify\"");

    // 现场被篡改 → 摘要不匹配拒绝
    let tampered = state2.replace("\"spentMicros\":0", "\"spentMicros\":9");
    let req = format!("{{\"schema\":\"genkernel.workspace.v1\",\"plan\":{},\"state\":{},\"receipts\":[]}}", plan.trim(), tampered.trim());
    let (c, o) = run("apply", &req);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "state_digest_mismatch"), "{}", o);

    // 重规划：已完成 repro/fix 保留，verify 换成 verify2（新事实），结构改变
    let prior_units = {
        let k = "\"units\":[";
        let s = state2.find(k).unwrap();
        let e = state2.find("],\"readyNow\"").unwrap() + 1;
        state2[s..e].to_string()
    };
    let revised = ENGINEERING.replace(
        "{\"id\":\"verify\",\"purpose\":\"跑回归\",\"dependsOn\":[\"fix\"]",
        "{\"id\":\"verify2\",\"purpose\":\"跑回归并补充空输入边界\",\"dependsOn\":[\"fix\"]",
    );
    assert_ne!(revised, ENGINEERING);
    let with_prior = revised.replacen("\"proposal\"", &format!("\"prior\":{{\"goalId\":\"eng-1\",\"intentGeneration\":1,{}}},\"proposal\"", prior_units), 1);
    let (c, o) = compile(&with_prior);
    assert_eq!(c, 0, "{}", o);
    assert!(o.contains("\"retainedCompleted\":[\"fix\",\"repro\"]"), "{}", o);
    assert!(o.contains("\"added\":[\"verify2\"]"), "{}", o);
    assert!(o.contains("\"removed\":[\"verify\"]"), "{}", o);
    assert_eq!(field_array(&o, "readyNow"), "\"verify2\"", "{}", o);

    // 重规划丢弃已完成成果 → 拒绝
    let drop = ENGINEERING
        .replace("{\"id\":\"repro\",\"purpose\":\"复现崩溃\",\"capability\":\"local.cargo\",\"participant\":\"solo\"},", "")
        .replace("\"dependsOn\":[\"repro\"],", "");
    assert_ne!(drop, ENGINEERING);
    let drop_prior = drop.replacen("\"proposal\"", &format!("\"prior\":{{\"goalId\":\"eng-1\",{}}},\"proposal\"", prior_units), 1);
    let (c, o) = compile(&drop_prior);
    assert_eq!(c, 1, "{}", o);
    assert!(has(&o, "completed_work_dropped"), "{}", o);

    // 完成全部 → allDone
    let req = format!("{{\"schema\":\"genkernel.workspace.v1\",\"plan\":{},\"state\":{},\"receipts\":[{{\"unitId\":\"verify\",\"outcome\":\"started\"}},{{\"unitId\":\"verify\",\"outcome\":\"done\"}}]}}", plan.trim(), state2.trim());
    let (c, s3) = run("apply", &req);
    assert_eq!(c, 0, "{}", s3);
    assert!(s3.contains("\"allDone\":true"), "{}", s3);
}
