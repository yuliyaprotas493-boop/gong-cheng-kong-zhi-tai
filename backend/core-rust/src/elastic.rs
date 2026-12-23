// One bounded min-cost flow per goal snapshot. Inputs are dense local indices,
// never prompts, credentials, task ids or paths. No threads, clock or disk.
use crate::{parse, J};
use std::collections::VecDeque;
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

// Graph bounds: <=458 vertices, <=25,601 reverse edges per vertex,
// capacity <=20 and edge cost in [-2048,2048]. Accumulate distances in i32.
struct Edge {
    to: u16,
    rev: u16,
    capacity: u8,
    cost: i16,
}
type Graph = Vec<Vec<Edge>>;

fn connect(g: &mut Graph, from: usize, to: usize, capacity: usize, cost: i16) {
    let (a, b) = (g[from].len(), g[to].len());
    g[from].push(Edge {
        to: to as u16,
        rev: b as u16,
        capacity: capacity as u8,
        cost,
    });
    g[to].push(Edge {
        to: from as u16,
        rev: a as u16,
        capacity: 0,
        cost: -cost,
    });
}

// Revisit only vertices whose distance improved. Reverse edges are negative,
// so a simple greedy assignment or unweighted BFS would lose valid routes.
fn allocate(g: &mut Graph, sink: usize, limit: usize) {
    let mut dist = vec![0i32; g.len()];
    let mut prev = vec![(0, 0); g.len()];
    let mut queued = vec![false; g.len()];
    let mut queue = VecDeque::with_capacity(g.len());
    for _ in 0..limit {
        dist.fill(i32::MAX);
        dist[0] = 0;
        queue.push_back(0);
        while let Some(i) = queue.pop_front() {
            queued[i] = false;
            if i == sink {
                continue;
            }
            for (k, e) in g[i].iter().enumerate() {
                let to = usize::from(e.to);
                let candidate = dist[i] + i32::from(e.cost);
                if e.capacity > 0 && candidate < dist[to] {
                    dist[to] = candidate;
                    prev[to] = (i, k);
                    if !queued[to] {
                        queued[to] = true;
                        queue.push_back(to);
                    }
                }
            }
        }
        if dist[sink] == i32::MAX {
            break;
        }
        let mut v = sink;
        while v != 0 {
            let (u, k) = prev[v];
            let rev = usize::from(g[u][k].rev);
            g[u][k].capacity -= 1;
            g[v][rev].capacity += 1;
            v = u;
        }
    }
}

// A compact route is three hex digits: tier (0 or 1), then an 8-bit pool.
// Keep accepting the original [[pool,tier],...] for older hosts.
fn choices(data: &J) -> Option<Vec<(u8, u8)>> {
    match data {
        J::Str(s) if s.len() <= 768 && s.len() % 3 == 0 && s.is_ascii() => s
            .as_bytes()
            .chunks_exact(3)
            .map(|part| {
                let tier = match part[0] {
                    b'0' => 0,
                    b'1' => 1,
                    _ => return None,
                };
                let hi = (part[1] as char).to_digit(16)?;
                let lo = (part[2] as char).to_digit(16)?;
                Some(((hi * 16 + lo) as u8, tier))
            })
            .collect(),
        J::Arr(a) if a.len() <= 256 => a
            .iter()
            .map(|choice| {
                let [pool, tier] = arr(choice)? else {
                    return None;
                };
                Some((num(pool, 255)? as u8, num(tier, 1)? as u8))
            })
            .collect(),
        _ => None,
    }
}

fn plan(data: &J) -> Option<Vec<(usize, usize)>> {
    let [limit, per, available, reserve, slot, steps] = arr(data)? else {
        return None;
    };
    let slot = num(slot, 65536)?;
    if slot == 0 {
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
        let [owner, parents, candidates] = arr(row)? else {
            return None;
        };
        owners.push(num(owner, n - 1)?);
        if arr(parents)?.len() > n {
            return None;
        }
        for dep in arr(parents)? {
            let d = num(dep, n - 1)?;
            deps[i].push(d);
            remaining[d] += 1;
        }
        routes.push(choices(candidates)?);
    }
    // Legacy hosts send a positive common limit. A snapshot with occupied
    // seats can instead supply remaining capacity by dense seat index.
    let seat_count = owners.iter().max().copied()? + 1;
    let capacities = match per {
        J::Arr(values) if values.len() == seat_count => values
            .iter()
            .map(|value| num(value, 20))
            .collect::<Option<Vec<_>>>()?,
        _ => vec![num(per, 20).filter(|&v| v > 0)?; seat_count],
    };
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
    let tasks = 1 + seat_count;
    let base = tasks + n;
    let sink = base
        + routes
            .iter()
            .flatten()
            .map(|&(p, _)| usize::from(p) + 1)
            .max()
            .unwrap_or(0);
    let mut g: Graph = (0..=sink).map(|_| Vec::new()).collect();
    for (i, cap) in capacities.into_iter().enumerate() {
        connect(&mut g, 0, 1 + i, cap, 0);
    }
    for i in 0..n {
        connect(&mut g, 1 + owners[i], tasks + i, 1, 100 - depth[i]);
        g[tasks + i].reserve_exact(routes[i].len());
        for &(pool, tier) in &routes[i] {
            let p = usize::from(pool);
            pools = pools.max(p + 1);
            // One subscription costs more than the entire depth spread.
            connect(&mut g, tasks + i, base + p, 1, i16::from(tier) * 2048);
        }
    }
    for p in 0..pools {
        connect(&mut g, base + p, sink, 1, 0);
    }
    allocate(&mut g, sink, limit);
    let mut result = Vec::new();
    for i in 0..n {
        for e in &g[tasks + i] {
            if usize::from(e.to) >= base && e.capacity == 0 {
                result.push((i, usize::from(e.to) - base));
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
