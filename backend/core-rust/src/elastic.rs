// One bounded min-cost flow per goal snapshot. Inputs are dense local indices,
// never prompts, credentials, task ids or paths. No threads, clock or disk.
use crate::{parse, J};
use std::io::{self, Read};
use std::process::ExitCode;

#[cfg(test)]
mod tests {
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
    fn reject_cycle_and_out_of_range() {
        for rows in ["[[0,[0],[]]]", "[[0,[1],[]]]", "[[0,[],[[0,2]]]]"] {
            assert!(plan(&parse(&format!("[1,1,8192,1024,512,{rows}]")).unwrap()).is_none());
        }
    }
}

fn num(j: &J, max: usize) -> Option<usize> {
    match j {
        J::Num(n) if n.fract() == 0.0 && *n >= 0.0 && *n <= max as f64 => Some(*n as usize),
        _ => None,
    }
}
fn arr(j: &J) -> Option<&[J]> {
    if let J::Arr(a) = j {
        Some(a)
    } else {
        None
    }
}

struct Edge {
    to: usize,
    rev: usize,
    capacity: usize,
    cost: i32,
}
type Graph = Vec<Vec<Edge>>;

fn connect(g: &mut Graph, from: usize, to: usize, capacity: usize, cost: i32) {
    let (a, b) = (g[from].len(), g[to].len());
    g[from].push(Edge {
        to,
        rev: b,
        capacity,
        cost,
    });
    g[to].push(Edge {
        to: from,
        rev: a,
        capacity: 0,
        cost: -cost,
    });
}

// Shortest residual paths let a flexible task yield its first choice.
// At most 20 augmentations. Reverse edges can have negative cost.
fn augment(g: &mut Graph, sink: usize) -> bool {
    let mut dist = vec![i32::MAX; g.len()];
    let mut prev = vec![(0, 0); g.len()];
    dist[0] = 0;
    for _ in 1..g.len() {
        let mut changed = false;
        for (i, edges) in g.iter().enumerate() {
            if dist[i] == i32::MAX {
                continue;
            }
            for (k, e) in edges.iter().enumerate() {
                if e.capacity > 0 && dist[i] + e.cost < dist[e.to] {
                    dist[e.to] = dist[i] + e.cost;
                    prev[e.to] = (i, k);
                    changed = true;
                }
            }
        }
        if !changed {
            break;
        }
    }
    if dist[sink] == i32::MAX {
        return false;
    }
    let mut v = sink;
    while v != 0 {
        let (u, k) = prev[v];
        let rev = g[u][k].rev;
        g[u][k].capacity -= 1;
        g[v][rev].capacity += 1;
        v = u;
    }
    true
}

fn plan(data: &J) -> Option<Vec<(usize, usize)>> {
    let [limit, per, available, reserve, slot, steps] = arr(data)? else {
        return None;
    };
    let per = num(per, 20)?;
    let slot = num(slot, 65536)?;
    if slot == 0 || per == 0 {
        return None;
    }
    let memory = num(available, 1 << 30)?.saturating_sub(num(reserve, 65536)?) / slot;
    let limit = num(limit, 20)?.min(memory);
    let rows = arr(steps)?;
    let n = rows.len();
    if n == 0 || n > 100 {
        return None;
    }
    let mut remaining = vec![0; n];
    let mut depth = vec![0; n];
    let mut deps = vec![Vec::new(); n];
    let mut owners = Vec::new();
    let mut routes = Vec::new();
    let mut pools = 0;
    for (i, row) in rows.iter().enumerate() {
        let [owner, parents, choices] = arr(row)? else {
            return None;
        };
        owners.push(num(owner, n - 1)?);
        if arr(parents)?.len() > n || arr(choices)?.len() > 256 {
            return None;
        }
        for dep in arr(parents)? {
            let d = num(dep, n - 1)?;
            deps[i].push(d);
            remaining[d] += 1;
        }
        routes.push(arr(choices)?);
    }
    // Longest downstream chain in the approved DAG, independent of input order.
    let mut leaves: Vec<_> = (0..n).filter(|&i| remaining[i] == 0).collect();
    while let Some(i) = leaves.pop() {
        for &d in &deps[i] {
            depth[d] = depth[d].max(depth[i] + 1);
            remaining[d] -= 1;
            if remaining[d] == 0 {
                leaves.push(d);
            }
        }
    }
    if remaining.iter().any(|&v| v != 0) {
        return None;
    }
    let tasks = 1 + n;
    let base = tasks + n;
    let sink = base + 256;
    let mut g: Graph = (0..=sink).map(|_| Vec::new()).collect();
    for i in 0..n {
        connect(&mut g, 0, 1 + i, per, 0);
        connect(&mut g, 1 + owners[i], tasks + i, 1, 100 - depth[i]);
        for choice in routes[i] {
            let [pool, tier] = arr(choice)? else {
                return None;
            };
            let p = num(pool, 255)?;
            pools = pools.max(p + 1);
            // One subscription costs more than the entire depth spread.
            connect(&mut g, tasks + i, base + p, 1, num(tier, 1)? as i32 * 2048);
        }
    }
    for p in 0..pools {
        connect(&mut g, base + p, sink, 1, 0);
    }
    for _ in 0..limit {
        if !augment(&mut g, sink) {
            break;
        }
    }
    let mut result = Vec::new();
    for i in 0..n {
        for e in &g[tasks + i] {
            if e.to >= base && e.capacity == 0 {
                result.push((i, e.to - base));
            }
        }
    }
    Some(result)
}

pub(crate) fn cli() -> ExitCode {
    let mut input = String::new();
    if io::stdin().take(524289).read_to_string(&mut input).is_err() || input.len() > 524288 {
        return ExitCode::from(2);
    }
    let Some(pairs) = parse(&input).ok().and_then(|v| plan(&v)) else {
        return ExitCode::from(2);
    };
    let output: Vec<_> = pairs.iter().map(|&(i, p)| [i, p]).collect();
    println!("{output:?}");
    ExitCode::SUCCESS
}
