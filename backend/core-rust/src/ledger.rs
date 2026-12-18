// ledger.rs: 任务账本与双账本统一对账 (console-core ledger)
// 与 backend/collector/ledger_unify.py 完全同口径:
//   - ledgerKey = "<task_id>|<seat>"
//   - RESULT_TO_TASK_STATES / TERMINAL_STATES
//   - flags: ledger_unavailable / task_not_in_ledger / state_mismatch
//   - unreconciledTasks + unreconciledCount + byState / byOwner 聚合
// 三期优化: 并行读盘解析 + HashMap/HashSet O(1) 查找 + 单遍字段索引 + 零克隆转移 + 单次序列化

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::path::Path;
use std::time::Instant;

use crate::{atomic_write, iso_utc_from_secs, now_ms, obj, parse, s, to_string_with_cap, J};

#[inline]
fn ledger_key(task_id: &str, seat: &str) -> String {
    let tid = task_id.trim();
    let st = seat.trim();
    let mut out = String::with_capacity(tid.len() + 1 + st.len());
    out.push_str(tid);
    out.push('|');
    out.push_str(st);
    out
}

#[inline]
fn is_terminal_state(state: &str) -> bool {
    matches!(state, "completed" | "failed" | "cancelled")
}

#[inline]
fn is_acceptable_state(result: &str, task_state: &str) -> Option<bool> {
    match result {
        "done" => Some(task_state == "completed"),
        "partial" => Some(matches!(
            task_state,
            "running" | "waiting" | "paused" | "completed"
        )),
        "failed" => Some(matches!(task_state, "failed" | "cancelled")),
        "rejected" => Some(matches!(
            task_state,
            "running" | "waiting" | "paused" | "failed"
        )),
        _ => None,
    }
}

#[inline]
fn push_flag_at(pairs: &mut Vec<(String, J)>, flags_idx: Option<usize>, flag: &str) {
    if let Some(idx) = flags_idx {
        if let J::Arr(ref mut arr) = pairs[idx].1 {
            if !arr.iter().any(|x| x.as_str() == flag) {
                arr.push(s(flag));
            }
            return;
        }
    }
    pairs.push(("flags".into(), J::Arr(vec![s(flag)])));
}

fn load_tasks(
    tasks_path: Option<&Path>,
) -> (
    Option<HashMap<String, (String, String)>>,
    BTreeMap<String, usize>,
    BTreeMap<String, usize>,
    String,
) {
    let mut by_state: BTreeMap<String, usize> = BTreeMap::new();
    let mut by_owner: BTreeMap<String, usize> = BTreeMap::new();
    let Some(tp) = tasks_path else {
        return (None, by_state, by_owner, "任务记录未连接".into());
    };
    let text = match fs::read_to_string(tp) {
        Ok(t) => t,
        Err(e) => return (None, by_state, by_owner, format!("任务记录不存在或不可读：{e}")),
    };
    let doc = match parse(&text) {
        Ok(d) => d,
        Err(e) => return (None, by_state, by_owner, format!("任务记录读不了：{e}")),
    };
    let J::Obj(top_pairs) = doc else {
        return (None, by_state, by_owner, "任务记录格式不对".into());
    };
    for (k, v) in top_pairs {
        if k == "tasks" {
            if let J::Obj(pairs) = v {
                let mut map = HashMap::with_capacity(pairs.len());
                for (tid, tval) in pairs {
                    let mut state = String::new();
                    let mut owner = String::new();
                    if let J::Obj(tpairs) = tval {
                        for (tk, tv) in tpairs {
                            if tk == "state" {
                                if let J::Str(sv) = tv {
                                    state = sv;
                                }
                            } else if tk == "owner" {
                                if let J::Str(sv) = tv {
                                    owner = sv;
                                }
                            }
                        }
                    }
                    if let Some(cnt) = by_state.get_mut(&state) {
                        *cnt += 1;
                    } else {
                        by_state.insert(state.clone(), 1);
                    }
                    if !owner.is_empty() {
                        if let Some(cnt) = by_owner.get_mut(&owner) {
                            *cnt += 1;
                        } else {
                            by_owner.insert(owner.clone(), 1);
                        }
                    }
                    map.insert(tid, (state, owner));
                }
                return (Some(map), by_state, by_owner, String::new());
            }
        }
    }
    (None, by_state, by_owner, "任务记录格式不对".into())
}

fn load_score_entries(score_path: Option<&Path>) -> Vec<J> {
    let Some(sp) = score_path else {
        return Vec::new();
    };
    let Ok(text) = fs::read_to_string(sp) else {
        return Vec::new();
    };
    let Ok(doc) = parse(&text) else {
        return Vec::new();
    };
    match doc {
        J::Arr(a) => a,
        J::Obj(pairs) => {
            for (k, v) in pairs {
                if k == "entries" {
                    if let J::Arr(a) = v {
                        return a;
                    }
                }
            }
            Vec::new()
        }
        _ => Vec::new(),
    }
}

pub fn reconcile_ledger(
    tasks_path: Option<&Path>,
    score_path: Option<&Path>,
    out_path: Option<&Path>,
) -> (J, bool) {
    let (doc, ok, _text) = reconcile_ledger_inner(tasks_path, score_path, out_path, false);
    (doc, ok)
}

pub fn reconcile_ledger_json(
    tasks_path: Option<&Path>,
    score_path: Option<&Path>,
    out_path: Option<&Path>,
) -> (String, bool) {
    let (_doc, ok, text) = reconcile_ledger_inner(tasks_path, score_path, out_path, true);
    (text, ok)
}

// all 回填 snapshot 摘要用: 直接回传摘要+顶层计数, 免得 all 再解析整份子文档
pub fn reconcile_ledger_json_summary(
    tasks_path: Option<&Path>,
    score_path: Option<&Path>,
    out_path: Option<&Path>,
) -> (String, bool, J, J) {
    let (doc, ok, text) = reconcile_ledger_inner(tasks_path, score_path, out_path, true);
    let mut summary = crate::summary_ledger(&doc);
    if let J::Obj(ref mut pairs) = summary {
        pairs.insert(0, ("schema".into(), s("console-task-ledger/v1")));
        if let Some(bm) = doc.get("buildMs") {
            pairs.push(("buildMs".into(), bm.clone()));
        }
    }
    let counts = crate::top_counts(&doc);
    (text, ok, summary, counts)
}

fn reconcile_ledger_inner(
    tasks_path: Option<&Path>,
    score_path: Option<&Path>,
    out_path: Option<&Path>,
    need_json: bool,
) -> (J, bool, String) {
    let t0 = Instant::now();
    let gen_iso = iso_utc_from_secs((now_ms() / 1000) as u64);

    // 1) 加载任务账本与记分条目（大账本并行读盘，小账本零线程开销直读）
    let use_parallel = tasks_path
        .and_then(|p| fs::metadata(p).ok())
        .map(|m| m.len() >= 131_072)
        .unwrap_or(false)
        && score_path.is_some();
    let ((tasks_map, by_state, by_owner, ledger_err), mut entries) = if use_parallel {
        std::thread::scope(|sc| {
            let h_score = sc.spawn(|| load_score_entries(score_path));
            let tasks_res = load_tasks(tasks_path);
            let entries_res = h_score.join().unwrap_or_default();
            (tasks_res, entries_res)
        })
    } else {
        (load_tasks(tasks_path), load_score_entries(score_path))
    };

    // 2) 对账（单遍扫描每个 entry 的字段索引，O(1) HashMap/HashSet）
    let mut matched = 0usize;
    let mut task_not_in_ledger = 0usize;
    let mut state_mismatch = 0usize;
    let mut receipt_task_ids: HashSet<String> = HashSet::with_capacity(entries.len());

    for e in &mut entries {
        if let J::Obj(ref mut pairs) = e {
            let mut task_id_idx: Option<usize> = None;
            let mut seat_idx: Option<usize> = None;
            let mut who_idx: Option<usize> = None;
            let mut kind_idx: Option<usize> = None;
            let mut result_idx: Option<usize> = None;
            let mut lk_idx: Option<usize> = None;
            let mut ts_idx: Option<usize> = None;
            let mut owner_idx: Option<usize> = None;
            let mut flags_idx: Option<usize> = None;

            for (idx, (k, _)) in pairs.iter().enumerate() {
                match k.as_str() {
                    "task_id" => task_id_idx = Some(idx),
                    "seat" => seat_idx = Some(idx),
                    "who" => who_idx = Some(idx),
                    "kind" => kind_idx = Some(idx),
                    "result" => result_idx = Some(idx),
                    "ledgerKey" => lk_idx = Some(idx),
                    "taskState" => ts_idx = Some(idx),
                    "owner" => owner_idx = Some(idx),
                    "flags" => flags_idx = Some(idx),
                    _ => {}
                }
            }

            let task_id = task_id_idx
                .map(|i| pairs[i].1.as_str())
                .unwrap_or("")
                .to_string();
            let seat = seat_idx
                .map(|i| pairs[i].1.as_str())
                .filter(|x| !x.is_empty())
                .or_else(|| who_idx.map(|i| pairs[i].1.as_str()))
                .unwrap_or("")
                .to_string();
            let is_receipt = kind_idx.map(|i| pairs[i].1.as_str() == "receipt").unwrap_or(false);
            let result_str = result_idx.map(|i| pairs[i].1.as_str().to_string()).unwrap_or_default();

            if !task_id.is_empty() {
                receipt_task_ids.insert(task_id.clone());
            }

            let lk = ledger_key(&task_id, &seat);
            if let Some(i) = lk_idx {
                pairs[i].1 = J::Str(lk);
            } else {
                pairs.push(("ledgerKey".into(), J::Str(lk)));
            }
            if ts_idx.is_none() {
                ts_idx = Some(pairs.len());
                pairs.push(("taskState".into(), s("")));
            }
            if owner_idx.is_none() {
                owner_idx = Some(pairs.len());
                pairs.push(("owner".into(), J::Str(seat)));
            }
            if flags_idx.is_none() {
                flags_idx = Some(pairs.len());
                pairs.push(("flags".into(), J::Arr(vec![])));
            }

            match &tasks_map {
                None => {
                    push_flag_at(pairs, flags_idx, "ledger_unavailable");
                }
                Some(tmap) => match tmap.get(&task_id) {
                    None => {
                        if is_receipt {
                            push_flag_at(pairs, flags_idx, "task_not_in_ledger");
                            task_not_in_ledger += 1;
                        }
                    }
                    Some((tstate, towner)) => {
                        matched += 1;
                        if let Some(i) = ts_idx {
                            pairs[i].1 = s(tstate);
                        }
                        if !towner.is_empty() {
                            if let Some(i) = owner_idx {
                                pairs[i].1 = s(towner);
                            }
                        }
                        if let Some(ok) = is_acceptable_state(&result_str, tstate) {
                            if !ok {
                                push_flag_at(pairs, flags_idx, "state_mismatch");
                                state_mismatch += 1;
                            }
                        }
                    }
                },
            }
        }
    }

    // 3) 终态无回执任务（按 task_id 排序保持确定性）
    let mut unreconciled_raw: Vec<(&str, &str, &str)> = Vec::new();
    if let Some(ref tmap) = tasks_map {
        for (tid, (tstate, towner)) in tmap {
            if is_terminal_state(tstate) && !receipt_task_ids.contains(tid) {
                unreconciled_raw.push((tid.as_str(), towner.as_str(), tstate.as_str()));
            }
        }
        unreconciled_raw.sort_unstable_by_key(|x| x.0);
    }
    let unreconciled: Vec<J> = unreconciled_raw
        .into_iter()
        .map(|(tid, towner, tstate)| {
            obj(vec![
                ("task_id", s(tid)),
                ("owner", s(towner)),
                ("state", s(tstate)),
                ("ledgerKey", J::Str(ledger_key(tid, towner))),
                ("why", s("任务已终态但无记录，未记分")),
            ])
        })
        .collect();

    let by_state_j = J::Obj(
        by_state
            .into_iter()
            .map(|(k, n)| (k, J::Num(n as f64)))
            .collect(),
    );
    let by_owner_j = J::Obj(
        by_owner
            .into_iter()
            .map(|(k, n)| (k, J::Num(n as f64)))
            .collect(),
    );

    let task_count = tasks_map.as_ref().map(|m| m.len()).unwrap_or(0);
    let unreconciled_count = unreconciled.len();
    let entries_len = entries.len();

    let doc = obj(vec![
        ("schema", s("console-task-ledger/v1")),
        ("engine", s("console-core-rust")),
        ("generatedAt", J::Str(gen_iso)),
        ("taskLedgerAvailable", J::Bool(tasks_map.is_some())),
        ("ledgerError", J::Str(ledger_err)),
        (
            "tasksSummary",
            obj(vec![
                ("total", J::Num(task_count as f64)),
                ("byState", by_state_j),
                ("byOwner", by_owner_j),
            ]),
        ),
        (
            "reconcile",
            obj(vec![
                ("taskLedgerAvailable", J::Bool(tasks_map.is_some())),
                ("matched", J::Num(matched as f64)),
                ("taskNotInLedger", J::Num(task_not_in_ledger as f64)),
                ("stateMismatch", J::Num(state_mismatch as f64)),
                ("unreconciledCount", J::Num(unreconciled_count as f64)),
                ("unreconciledTasks", J::Arr(unreconciled)),
            ]),
        ),
        ("entriesCount", J::Num(entries_len as f64)),
        ("entries", J::Arr(entries)),
        ("buildMs", J::Num(t0.elapsed().as_secs_f64() * 1000.0)),
    ]);

    let mut ok = true;
    let text = if out_path.is_some() || need_json {
        let cap = 2048 + entries_len * 180;
        let t = to_string_with_cap(&doc, cap);
        if let Some(out) = out_path {
            if atomic_write(out, &t).is_err() {
                ok = false;
            }
        }
        t
    } else {
        String::new()
    };
    (doc, ok, text)
}
