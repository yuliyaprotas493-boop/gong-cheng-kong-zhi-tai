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
    for bad in ["[1]", "[1,1,1]", "[1,-1]", "[true,1]", "[21,2]", "0"] {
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
    let solve = |s, m| wave(&parse(s).unwrap(), m);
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
