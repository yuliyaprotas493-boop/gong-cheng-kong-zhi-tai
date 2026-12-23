// Only dense project indices, service turns and historical accepted costs.
// Serving any sibling moves the entire project behind older competitors.
use crate::{parse, J};
use std::io::{self, Read};
use std::process::ExitCode;

fn rank(input: &str) -> Option<Vec<usize>> {
    let J::Arr(rows) = parse(input).ok()? else { return None };
    if rows.len() > 100 { return None; }
    let mut served = [0u64; 100];
    let mut tasks = Vec::new();
    for row in rows {
        let J::Arr(fields) = row else { return None };
        let [J::Num(p), J::Str(turn), J::Str(cost)] = fields.as_slice() else { return None };
        if p.fract() != 0.0 || !(0.0..100.0).contains(p) { return None; }
        let project = *p as usize;
        let turn = turn.parse::<u64>().ok()?;
        served[project] = served[project].max(turn);
        tasks.push((turn, cost.parse::<u64>().ok()?, project));
    }
    let mut order: Vec<_> = (0..tasks.len()).collect();
    order.sort_by_key(|&i| {
        let (turn, cost, project) = tasks[i];
        (served[project], turn, cost, i)
    });
    Some(order)
}

pub(crate) fn cli() -> ExitCode {
    let mut input = String::new();
    if io::stdin().take(8193).read_to_string(&mut input).is_ok() && input.len() <= 8192 {
        if let Some(order) = rank(&input) {
            println!("{order:?}");
            return ExitCode::SUCCESS;
        }
    }
    ExitCode::from(2)
}

#[test]
fn older_project_before_cheaper_sibling() {
    assert_eq!(rank(r#"[[0,"3","0"],[0,"0","1"],[1,"2","90"]]"#), Some(vec![2,1,0]));
    assert_eq!(rank(r#"[[0,"0","8"],[1,"0","1"]]"#), Some(vec![1,0]));
    assert_eq!(rank(r#"[[100,"0","0"]]"#), None);
}
