use super::*;
fn run(rows: &str, per: usize, memory: usize) -> Vec<(usize, usize)> {
    let data = format!("[20,{per},{memory},1024,512,{rows}]");
    plan(&parse(&data).unwrap()).unwrap()
}

#[test]
fn reassign_flexible_task_to_leave_scarce_pool_free() {
    let rows = "[[0,[],[[0,0],[1,0]]],[0,[],[[0,0]]]]";
    assert_eq!(run(rows, 2, 8192), vec![(0, 1), (1, 0)]);
    assert_eq!(run(rows, 1, 8192).len(), 1);
    assert_eq!(run(rows, 2, 1535).len(), 0);
    assert_eq!(run(rows, 2, 1536).len(), 1);
}

#[test]
fn critical_path_and_free_route() {
    let rows = "[[0,[],[[0,0]]],[1,[],[[0,1],[1,0]]],[1,[1],[]]]";
    assert_eq!(run(rows, 2, 1536), vec![(1, 1)]);
    assert!(run("[[0,[],[]]]", 1, 8192).is_empty());
}

#[test]
fn compact_routes_match_legacy_and_reject_bad_data() {
    assert_eq!(std::mem::size_of::<Edge>(), 8);
    assert_eq!(
        run(r#"[[0,[],"0001ff"],[1,[],"000"]]"#, 2, 8192),
        vec![(0, 255), (1, 0)]
    );
    for text in ["0", "-ff", "2ff", "1gg", "中文"] {
        assert!(choices(&J::Str(text.into())).is_none());
    }
}

#[test]
fn occupied_seats_leave_room_for_other_departments() {
    let rows = r#"[[0,[],"000"],[0,[],"001"],[1,[],"001"]]"#;
    let solve = |caps: &str| plan(&parse(&format!("[2,{caps},8192,1024,512,{rows}]")).unwrap());
    assert_eq!(solve("[1,1]").unwrap(), vec![(0, 0), (2, 1)]);
    assert_eq!(solve("[0,1]").unwrap(), vec![(2, 1)]);
    assert!(solve("[0,0]").unwrap().is_empty());
    for bad in ["[1]", "[1,1,1]", "[1,-1]", "[true,1]", "[51,2]", "0"] {
        assert!(solve(bad).is_none());
    }
}

#[test]
fn reject_cycle_and_out_of_range() {
    for rows in ["[[0,[0],[]]]", "[[0,[1],[]]]", "[[0,[],[[0,2]]]]"] {
        assert!(plan(&parse(&format!("[1,1,8192,1024,512,{rows}]")).unwrap()).is_none());
    }
}

#[test]
fn wave_respects_live_workers_memory_and_contenders() {
    let solve = |s, m| wave(&parse(s).unwrap(), m).map(|(limit, _)| limit);
    assert_eq!(solve("[10,10,2,2]", 10), Some(4));
    assert_eq!(solve("[10,10,2,2]", 4), Some(2));
    assert_eq!(solve("[10,10,2,3]", 1), Some(1));
    assert_eq!(solve("[10,10,2,3]", 0), Some(0));
    assert_eq!(solve("[10,1,2,1]", 10), Some(0));
    assert_eq!(solve("[10,10,0,1]", 10), Some(10));
    for invalid in [
        "[]",
        "[20,1,1,0]",
        "[1,51,0,1]",
        "[1,1,-1,2]",
        "[1,1,1,true]",
    ] {
        assert_eq!(solve(invalid, 10), None);
    }
}

fn budgeted(rows: &str, extra: &str) -> Option<Vec<(usize, usize)>> {
    let input = format!(r#"[20,20,65536,1024,512,{rows},{extra}]"#);
    read_plan(input.as_bytes())
}

#[test]
fn rerouting_refunds_the_exact_price_across_multiple_pools() {
    let rows = r#"[[0,[],"000001"],[0,[],"001002"],[0,[],"000"]]"#;
    let solve = |amount| {
        let budget = format!(r#"["{amount}",[["1","4"],["1","4"],["2"]]]"#);
        budgeted(rows, &budget).unwrap()
    };
    assert!(solve(0).is_empty());
    assert_eq!(solve(1).len(), 1);
    assert_eq!(solve(2), vec![(0, 0), (1, 1)]);
    assert_eq!(solve(9), solve(2));
    // The third path displaces two prior choices (cost 2). Its new edges
    // cost 10 in total, so it needs only the 8 units still available.
    assert_eq!(solve(10), vec![(0, 1), (1, 2), (2, 0)]);
}

#[test]
fn price_precedes_subscription_then_depth_and_uses_full_precision() {
    let rows = r#"[[0,[],[[0,0],[1,1]]]]"#;
    let extra = r#"["1000000000000000",[["1000000000000000","999999999999999"]]]"#;
    // Only one micro-unit apart near the protocol maximum.
    assert_eq!(budgeted(rows, extra).unwrap(), vec![(0, 1)]);
    let equal = r#"["1000000000000000",[["1000000000000000","1000000000000000"]]]"#;
    assert_eq!(budgeted(rows, equal).unwrap(), vec![(0, 0)]);
    let rows = r#"[[0,[],"000"],[1,[],"001"],[1,[1],""]]"#;
    assert_eq!(
        budgeted(rows, r#"["3",[["3"],["3"],[]]]"#).unwrap(),
        vec![(1, 1)]
    );
    assert_eq!(
        budgeted(rows, r#"["5",[["3"],["3"],[]]]"#).unwrap(),
        vec![(1, 1)]
    );
    assert_eq!(
        budgeted(rows, r#"["6",[["3"],["3"],[]]]"#).unwrap().len(),
        2
    );
}

#[test]
fn invalid_prices_or_ambiguous_routes_reject_the_entire_input() {
    let rows = r#"[[0,[],"000"]]"#;
    for value in [
        "",
        "-1",
        "+1",
        " 1",
        "1 ",
        "1.0",
        "1e1",
        "01",
        "00",
        "１",
        "1000000000000001",
        "18446744073709551616",
    ] {
        assert!(budgeted(rows, &format!(r#"["{value}",[["1"]]]"#)).is_none());
        assert!(budgeted(rows, &format!(r#"["1",[["{value}"]]]"#)).is_none());
    }
    for bad in [
        r#"["0",[["0"]]]"#,
        r#"["0",[[1]]]"#,
        r#"[1,[["1"]]]"#,
        r#"[true,[["1"]]]"#,
        r#"["0",[[null]]]"#,
        r#"["0",[]]"#,
        r#"["0",["1"]]"#,
        r#"["0",[["1"],[]]]"#,
        r#"["0",[[]]]"#,
        r#"["0",[["1","2"]]]"#,
        r#"["0",[["1"]],2]"#,
        r#"["0",[["1"]]],2"#,
        "null",
        "false",
        "{}",
    ] {
        assert!(budgeted(rows, bad).is_none(), "{bad}");
    }
    assert!(budgeted(r#"[[0,[],"000100"]]"#, r#"["9",[["1","2"]]]"#).is_none());
    assert!(budgeted(r#"[[0,[],""]]"#, r#"["0",[[]]]"#)
        .unwrap()
        .is_empty());
}

#[test]
fn bounded_input_accepts_dense_quotes_only_on_the_extended_protocol() {
    let routes: String = (0..256).map(|i| format!("0{i:02x}")).collect();
    let row = format!(r#"[0,[],"{routes}"]"#);
    let prices = format!("[{}]", vec![r#""1000000000000000""#; 256].join(","));
    let input = format!(
        r#"[20,20,65536,1024,512,[{}],["1000000000000000",[{}]]]"#,
        vec![row; 100].join(","),
        vec![prices; 100].join(",")
    );
    assert!(input.len() > 512 * 1024 && input.len() < 768 * 1024);
    assert_eq!(read_plan(input.as_bytes()).unwrap().len(), 1);
    let extended = r#"[1,1,2048,1024,512,[[0,[],"000"]],["1",[["1"]]]]"#;
    let original = r#"[1,1,2048,1024,512,[[0,[],"000"]]]"#;
    for (value, size) in [(original, 512 * 1024), (extended, 768 * 1024)] {
        let mut padded = value.to_string() + &" ".repeat(size - value.len());
        assert_eq!(read_plan(padded.as_bytes()).unwrap(), vec![(0, 0)]);
        padded.push(' ');
        assert!(read_plan(padded.as_bytes()).is_none());
    }
}

// Independent exhaustive oracle. Each of six potential task/pool edges
// has four states. Enumerate every placement (including unassigned tasks),
// reject pool/seat conflicts, then rank feasible placements lexicographically.
#[test]
fn all_tiny_graphs_match_the_budget_oracle() {
    use std::cmp::Reverse;
    for mut code in 0..4_usize.pow(6) {
        let graph = code;
        let mut edges = [[(0, 0); 2]; 3];
        let mut rows = Vec::new();
        let mut prices = Vec::new();
        for (i, task) in edges.iter_mut().enumerate() {
            let mut routes = String::new();
            let mut quotes = Vec::new();
            for (pool, cell) in task.iter_mut().enumerate() {
                let (price, tier) = [(0, 0), (1, 1), (2, 0), (1, 0)][code % 4];
                code /= 4;
                if price > 0 {
                    *cell = (price, tier);
                    routes.push_str(&format!("{tier}{pool:02x}"));
                    quotes.push(format!(r#""{price}""#));
                }
            }
            let deps = ["[]", "[0]", "[1]"][i];
            rows.push(format!(r#"[{},{deps},"{routes}"]"#, i / 2));
            prices.push(format!("[{}]", quotes.join(",")));
        }
        let score = |pairs: &[(usize, usize)]| {
            let (mut used, mut seats) = (0, 0);
            let (mut sum, mut subscriptions, mut depth) = (0, 0, 0);
            for &(task, pool) in pairs {
                let (price, tier) = edges[task][pool];
                let seat = task / 2;
                if price == 0 || used & (1 << pool) != 0 || seats & (1 << seat) != 0 {
                    return None;
                }
                seats |= 1 << seat;
                used |= 1 << pool;
                sum += price;
                subscriptions += tier;
                depth += 2 - task;
            }
            Some((Reverse(pairs.len()), sum, subscriptions, Reverse(depth)))
        };
        let mut valid = Vec::new();
        for mut choices in 0..27 {
            let mut placement = Vec::new();
            for task in 0..3 {
                let option = choices % 3;
                choices /= 3;
                if option != 2 {
                    placement.push((task, option));
                }
            }
            if let Some(key) = score(&placement) {
                valid.push(key);
            }
        }
        for balance in 0..=4 {
            let best = valid.iter().filter(|key| key.1 <= balance).min().unwrap();
            let text = format!(
                r#"[[2,4,0,2],[1,1],4096,1024,512,[{}],["{balance}",[{}]]]"#,
                rows.join(","),
                prices.join(",")
            );
            let chosen = read_plan(text.as_bytes()).unwrap();
            assert_eq!(
                score(&chosen).as_ref(),
                Some(best),
                "graph {graph} balance {balance} {chosen:?}"
            );
        }
    }
}

#[test]
fn explicit_fifty_lane_pool_preserves_budget_priority() {
    let rows = (0..50)
        .map(|i| format!("[0,[],[[{i},1]]]"))
        .collect::<Vec<_>>()
        .join(",");
    let prices = vec![r#"["1"]"#; 50].join(",");
    let solve = |cap| {
        let raw = format!(r#"[[50,50,0,1],50,8192,1024,128,[{rows}],["{cap}",[{prices}]]]"#);
        read_plan(raw.as_bytes()).unwrap().len()
    };
    assert_eq!(solve(50), 50);
    assert_eq!(solve(49), 49);
    assert_eq!(wave(&parse("[51,50,0,1]").unwrap(), 51), None);
}

#[test]
fn same_pool_can_expand_only_with_explicit_slots() {
    let rows = vec![r#"[0,[],"000"]"#; 64].join(",");
    let solve = |wave: &str, per, available| {
        let raw = format!("[{wave},{per},{available},1024,128,[{rows}]]");
        read_plan(raw.as_bytes()).unwrap()
    };
    for cap in [0, 1, 16, 32, 50] {
        let result = solve(&format!("[50,50,0,1,[{cap}]]"), 50, 8192);
        assert_eq!(result.len(), cap);
        assert!(result.iter().all(|&(_, pool)| pool == 0));
        assert!(result.windows(2).all(|pair| pair[0].0 < pair[1].0));
    }
    for old in ["50", "[50,50,0,1]"] {
        assert_eq!(solve(old, 50, 8192).len(), 1);
    }
    assert_eq!(solve("[50,50,0,1,[32]]", 7, 8192).len(), 7);
    assert_eq!(solve("[50,50,0,1,[32]]", 50, 2048).len(), 8);
    assert_eq!(solve("[50,50,18,2,[32]]", 50, 8192).len(), 16);
}

#[test]
fn pool_capacity_shape_is_bounded_and_matches_dense_ids() {
    let solve = |pool: &str, slots: &str| {
        let raw = format!(r#"[[1,1,0,1,{slots}],1,2048,1024,128,[[0,[],"{pool}"]]]"#);
        read_plan(raw.as_bytes())
    };
    for invalid in [
        "null", "true", "1", "[]", "[0,0]", "[51]", "[-1]", "[true]", "[0.5]", r#"["1"]"#,
        "[1],[1]", "[[]]",
    ] {
        assert!(solve("000", invalid).is_none(), "{invalid}");
    }
    assert!(solve("", "[]").unwrap().is_empty());
    assert!(solve("", "[1]").is_none());
    assert!(solve("001", "[1]").is_none());
    assert!(solve("001", "[1,0]").unwrap().is_empty());
    assert_eq!(solve("001", "[0,1]").unwrap(), vec![(0, 1)]);
    let slots = |count| format!("[{}]", vec!["1"; count].join(","));
    assert_eq!(solve("0ff", &slots(256)).unwrap(), vec![(0, 255)]);
    assert!(solve("0ff", &slots(257)).is_none());
}

#[test]
fn shared_pool_reassigns_the_cheaper_route_and_refunds_the_original_bid() {
    // Pool 0 initially serves A and B. C only has pool 0. For a fourth
    // task, move B (not A) to pool 1, evict D to pool 2, and charge both
    // differences. A task with a cheaper quote at zero-capacity pool 3 waits.
    let rows = r#"[[0,[],"000001"],[0,[],"000001"],[0,[],"000"],[0,[],"001002"],[0,[],"003"]]"#;
    let prices = r#"[["1","9"],["2","4"],["3"],["1","5"],["1"]]"#;
    let solve = |balance| {
        let raw = format!(r#"[[5,5,0,1,[2,1,1,0]],5,8192,1024,128,{rows},["{balance}",{prices}]]"#);
        read_plan(raw.as_bytes()).unwrap()
    };
    assert_eq!(solve(4), vec![(0, 0), (1, 0), (3, 1)]);
    assert_eq!(solve(12), solve(4));
    assert_eq!(solve(13), vec![(0, 0), (1, 1), (2, 0), (3, 2)]);
    assert_eq!(solve(100), solve(13));
}
