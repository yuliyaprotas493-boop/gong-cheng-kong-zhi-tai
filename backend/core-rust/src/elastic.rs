// One bounded min-cost flow per goal snapshot. Inputs are dense local indices,
// never prompts, credentials, task ids or paths. No threads, clock or disk.
use crate::{parse, J};
use std::collections::VecDeque;
use std::io::{self, Read};
use std::process::ExitCode;

#[path = "elastic_prices.rs"]
mod prices;

#[cfg(test)]
#[path = "elastic_tests.rs"]
mod tests;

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
// capacity <=50 and base priority cost in [-8192,8192].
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
fn allocate<T: Copy + Ord + Default + std::ops::Add<Output = T>>(
    g: &mut Graph,
    sink: usize,
    limit: usize,
    infinity: T,
    ceiling: T,
    cost: impl Fn(usize, usize, i16) -> T,
) {
    let mut total = T::default();
    let mut dist = vec![T::default(); g.len()];
    let mut prev = vec![(0, 0); g.len()];
    let mut queued = vec![false; g.len()];
    let mut queue = VecDeque::with_capacity(g.len());
    for _ in 0..limit {
        dist.fill(infinity);
        dist[0] = T::default();
        queue.push_back(0);
        while let Some(i) = queue.pop_front() {
            queued[i] = false;
            if i == sink {
                continue;
            }
            for (k, e) in g[i].iter().enumerate() {
                let to = usize::from(e.to);
                let candidate = dist[i] + cost(i, to, e.cost);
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
        // Each shortest residual augmentation minimizes cost at its new
        // cardinality. Removing a positive-price assignment cannot increase
        // total price, so once the minimum exceeds the ceiling, stop before
        // changing the previous feasible matching.
        if dist[sink] == infinity || total + dist[sink] > ceiling {
            break;
        }
        total = total + dist[sink];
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

// The host snapshots all cooperating slots. Reserve an equal share for
// contenders without rounding a lone remaining slot down to zero.
fn wave(limit: &J, memory: usize) -> Option<(usize, Option<Vec<usize>>)> {
    if let J::Arr(values) = limit {
        let [requested, ceiling, occupied, goals, extra @ ..] = values.as_slice() else {
            return None;
        };
        let per_pool = match extra {
            [] => None,
            [J::Arr(caps)] if caps.len() <= 256 => Some(
                caps.iter()
                    .map(|cap| num(cap, 50))
                    .collect::<Option<Vec<_>>>()?,
            ),
            _ => return None,
        };
        let free = num(ceiling, 50)?.saturating_sub(num(occupied, 50)?);
        let count = num(goals, 100).filter(|&v| v > 0)?;
        let slots = free.min(memory);
        let share = (slots / count).max(usize::from(slots > 0));
        Some((num(requested, 50)?.min(share), per_pool))
    } else {
        Some((num(limit, 50)?.min(memory), None))
    }
}

fn plan(data: &J) -> Option<Vec<(usize, usize)>> {
    let [limit, per, available, reserve, slot, steps, extra @ ..] = arr(data)? else {
        return None;
    };
    let slot = num(slot, 65536)?;
    if slot == 0 {
        return None;
    }
    let memory = num(available, 1 << 30)?.saturating_sub(num(reserve, 65536)?) / slot;
    let (limit, per_pool) = wave(limit, memory)?;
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
            .map(|value| num(value, 50))
            .collect::<Option<Vec<_>>>()?,
        _ => vec![num(per, 50).filter(|&v| v > 0)?; seat_count],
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
    let pools = routes
        .iter()
        .flatten()
        .map(|&(p, _)| usize::from(p) + 1)
        .max()
        .unwrap_or(0);
    if per_pool.as_ref().is_some_and(|caps| caps.len() != pools) {
        return None;
    }
    let sink = base + pools;
    let budget = match extra {
        [] => None,
        [prices] => Some(prices::Budget::parse(prices, &routes, tasks)?),
        _ => return None,
    };
    let mut g: Graph = (0..=sink).map(|_| Vec::new()).collect();
    for (i, cap) in capacities.into_iter().enumerate() {
        connect(&mut g, 0, 1 + i, cap, 0);
    }
    for i in 0..n {
        connect(&mut g, 1 + owners[i], tasks + i, 1, 100 - depth[i]);
        g[tasks + i].reserve_exact(routes[i].len());
        for &(pool, tier) in &routes[i] {
            let p = usize::from(pool);
            // One subscription costs more than the entire depth spread.
            connect(&mut g, tasks + i, base + p, 1, i16::from(tier) * 8192);
        }
    }
    for p in 0..pools {
        // Only an explicit host snapshot can relax the single-route default.
        // Task-to-pool edges stay unit capacity, including during reassignment.
        let slots = per_pool.as_ref().map_or(1, |caps| caps[p]);
        connect(&mut g, base + p, sink, slots, 0);
    }
    if let Some(budget) = budget {
        allocate(
            &mut g,
            sink,
            limit,
            i128::MAX,
            budget.ceiling,
            |i, j, priority| budget.cost(i, j, priority),
        );
    } else {
        allocate(&mut g, sink, limit, i32::MAX, i32::MAX, |_, _, priority| {
            i32::from(priority)
        });
    }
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

fn read_plan(reader: impl Read) -> Option<Vec<(usize, usize)>> {
    const MAX_BYTES: usize = 768 * 1024;
    let mut input = String::new();
    reader
        .take(MAX_BYTES as u64 + 1)
        .read_to_string(&mut input)
        .ok()?;
    if input.len() > MAX_BYTES {
        return None;
    }
    let value = parse(&input).ok()?;
    if input.len() > 512 * 1024 && arr(&value)?.len() != 7 {
        return None;
    }
    plan(&value)
}

pub(crate) fn cli() -> ExitCode {
    let Some(pairs) = read_plan(io::stdin()) else {
        return ExitCode::from(2);
    };
    let output: Vec<_> = pairs.iter().map(|&(i, p)| [i, p]).collect();
    println!("{output:?}");
    ExitCode::SUCCESS
}
