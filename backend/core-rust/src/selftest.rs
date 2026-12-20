// selftest 一期 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::core_util::{iso_utc_from_secs, now_ms};
use crate::json::J;
use crate::json_parse::{parse, validate_and_count_top_level};
use crate::json_write::to_string;
use crate::live_proc::classify_agent_proc;
use crate::secret_shape::has_secret_shape;
use crate::snapshot_core::snapshot;
use crate::translate::translate;
use crate::{claim, health, scan};
use std::env;
use std::fs;
use std::path::PathBuf;

pub(crate) fn selftest_part1() -> (bool, PathBuf) {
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
    check("json-surrogate-invalid-lo", parse(r#""\ud800\u0000""#).map(|v| v == J::Str("\u{fffd}".into())).unwrap_or(false)
        && parse(r#""\ud800\ud800""#).map(|v| v == J::Str("\u{fffd}".into())).unwrap_or(false));
    check("secret-sk", has_secret_shape(&format!("key {}-abcdefghijklmnop1234", "sk")));
    check("secret-task-no-fp", !has_secret_shape(r#"{"title":"TASK-gemini-creation-beauty-20261218"}"#));
    check("secret-clean", !has_secret_shape(r#"{"task":"改按钮","n":3}"#));
    check("health-stale-unknown", health::assess_simple(Some("worker_running"), Some(999)).blocked);
    check("health-process-not-started", { let v=health::assess_simple(Some("worker_running"), Some(10)); v.blocked && format!("{:?}",v.level)=="Unknown" });
    check("claim-unknown-rejected", { let mut st=claim::ClaimState::new(claim::Status::Unknown); st.claim("a","t",1000,600).is_err() });
    check("scan-read-fail-rejected", scan::scan_file(std::path::Path::new("/nonexistent-rust-full-xyz")).is_err());
    check("scan-hit", !scan::scan_text(&format!("{} = \"hunter2-hunter2\"", "password")).is_empty());
    check("claim-dup-rejected", { let mut st = claim::ClaimState::new(claim::Status::PendingDispatch); st.claim("a","t1",1000,600).is_ok() && st.claim("b","t2",1001,600).is_err() });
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
    // 水位夹具: 一条真读数 + 一条 null 无读数 (带 unknownReason 与下限估算)
    fs::write(
        dir.join("context-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","policy":{"autoCompact":true},"counts":{"sessions":2,"unknownContext":1},"sessions":[{"agent":"opencode","sessionId":"s1","title":"t","model":"m","state":"idle","lastActivityAt":"1970-01-01T00:00:00Z","contextTokens":123456,"cumulativeTokens":999999,"windowTokens":200000,"usedPct":61.7,"overLine":false,"action":"none"},{"agent":"muse-activity","sessionId":"s2","title":null,"model":null,"state":"active","contextTokens":null,"windowTokens":null,"usedPct":null,"action":"none","unknownReason":"unsupported-agent","fallbackEstimate":{"tokensLowerBound":6378}}],"seats":[{"seatId":"gongbu-2","name":"Sonnet","fn":"工部二席","channel":"GLM-5.3连接","contextTokens":null,"windowTokens":null,"usedPct":null,"unknownReason":"api-shell-no-session","reasonText":"没有持久会话记录"},{"seatId":"muse","name":"Muse","fn":"总指挥","channel":"Muse本体","contextTokens":50000,"windowTokens":200000,"usedPct":25.0,"lastActivityAt":"1970-01-01T00:00:00Z","source":"归属会话真读"}],"approvals":[],"log":[]}"#,
    )
    .unwrap();
    fs::write(
        dir.join("ledger-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","taskLedgerAvailable":true,"entriesCount":3,"reconcile":{"matched":2,"stateMismatch":1,"unreconciledTasks":[{"task_id":"T9"}]}}"#,
    )
    .unwrap();
    fs::write(
        dir.join("file-index-live.json"),
        r#"{"generatedAt":"1970-01-01T00:00:00Z","totalFiles":42,"totalBytes":1000,"hash":"abc","byExt":{"rs":2},"recent":[],"largest":[],"files":[{"path":"x.rs"}]}"#,
    )
    .unwrap();
    let outp = dir.join("console-snapshot.json");
    let (snap, sok) = snapshot(&dir, &outp);
    check("iso-utc", iso_utc_from_secs(0) == "1970-01-01T00:00:00Z");
    // 外审修复8: 深嵌套 JSON 解析拒绝不栈溢出; 合法浅嵌套照常
    check(
        "json-depth-limit",
        parse(&format!("{}1{}", "[".repeat(600), "]".repeat(600))).is_err()
            && parse("[[[[1]]]]").is_ok()
            && validate_and_count_top_level(&format!(
                "{{\"a\":{}1{}}}",
                "[".repeat(600),
                "]".repeat(600)
            ))
            .is_err(),
    );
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
    check("snapshot-count", snap.get("fileCount") == Some(&J::Num(5.0)));
    // 水位行进首屏: 真读数保留, null 归一 -1 不假 0, 原因/下限透传
    let fs_ctx = snap.get("firstScreen").and_then(|f| f.get("contextLive"));
    let ctx_sess = fs_ctx.and_then(|c| c.get("sessions"));
    check(
        "snapshot-context-sessions",
        matches!(ctx_sess, Some(J::Arr(a)) if a.len() == 2
            && a[0].get("contextTokens") == Some(&J::Num(123456.0))
            && a[0].get("usedPct") == Some(&J::Num(61.7))
            && a[1].get("contextTokens") == Some(&J::Num(-1.0))
            && a[1].get("usedPct") == Some(&J::Num(-1.0))
            && a[1].get("title") == Some(&J::Str(String::new()))
            && a[1].get("unknownReason").map(|v| v.as_str()) == Some("unsupported-agent")
            && a[1].get("fallbackLowerBound") == Some(&J::Num(6378.0)))
            && fs_ctx.and_then(|c| c.get("sessionsTotal")) == Some(&J::Num(2.0))
            && fs_ctx.and_then(|c| c.get("sessionsTruncated")) == Some(&J::Num(0.0)),
    );
    // 逐席水位进首屏: 无读数 -1+原因透传, 有读数真值保留
    let ctx_seats = fs_ctx.and_then(|c| c.get("seats"));
    check(
        "snapshot-context-seats",
        matches!(ctx_seats, Some(J::Arr(a)) if a.len() == 2
            && a[0].get("contextTokens") == Some(&J::Num(-1.0))
            && a[0].get("unknownReason").map(|v| v.as_str()) == Some("api-shell-no-session")
            && a[0].get("reasonText").map(|v| v.as_str()) == Some("没有持久会话记录")
            && a[1].get("contextTokens") == Some(&J::Num(50000.0))
            && a[1].get("usedPct") == Some(&J::Num(25.0))),
    );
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
    let fs_ledger = snap.get("firstScreen").and_then(|f| f.get("ledgerLive"));
    check(
        "snapshot-ledger-summary",
        fs_ledger.and_then(|l| l.get("entriesCount")) == Some(&J::Num(3.0))
            && fs_ledger
                .and_then(|l| l.get("reconcile"))
                .map(|r| r.get("unreconciledTasks").is_none())
                == Some(true),
    );
    let fs_index = snap.get("firstScreen").and_then(|f| f.get("fileIndexLive"));
    check(
        "snapshot-file-index-summary",
        fs_index.and_then(|l| l.get("totalFiles")) == Some(&J::Num(42.0))
            && fs_index.map(|l| l.get("files").is_none()) == Some(true),
    );

    // 二期自测: ISO 解析 / quota-sync / ledger / file-index
    (ok, dir)
}

pub(crate) fn selftest() -> bool {
    let (ok1, dir) = selftest_part1();
    let ok2 = crate::selftest2::selftest_part2(&dir);
    ok1 && ok2
}
