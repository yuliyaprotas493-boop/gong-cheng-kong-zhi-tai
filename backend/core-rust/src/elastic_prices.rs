// Optional seventh field [availableMicros, pricesByRoute]. No floats,
// account identifiers, or historical spending enter the matcher.
use super::{arr, J};

const MAX_MICROS: i64 = 1_000_000_000_000_000;
// At most 50 selected assignments, each with an 8192 tier penalty and
// depth cost at most 100. One micro-unit dominates their entire spread.
const SCALE: i128 = 1 << 19;

fn micros(value: &J) -> Option<i64> {
    let J::Str(text) = value else {
        return None;
    };
    if text.is_empty()
        || text.len() > 16
        || (text.len() > 1 && text.starts_with('0'))
        || !text.bytes().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    text.parse().ok().filter(|&n| n <= MAX_MICROS)
}

pub(super) struct Budget {
    pub ceiling: i128,
    // Dense indices bound this side table to 200 KiB. The common
    // six-field path retains its original 8-byte edges and i32 distances.
    price: Vec<[i64; 256]>,
    tasks: usize,
    pools: usize,
}

impl Budget {
    pub fn parse(data: &J, routes: &[Vec<(u8, u8)>], tasks: usize) -> Option<Self> {
        let [available, prices] = arr(data)? else {
            return None;
        };
        let ceiling = i128::from(micros(available)?) * SCALE + SCALE - 1;
        let rows = arr(prices)?;
        if rows.len() != routes.len() {
            return None;
        }
        let mut price = vec![[0; 256]; routes.len()];
        for ((row, choices), table) in rows.iter().zip(routes).zip(&mut price) {
            let cells = arr(row)?;
            if cells.len() != choices.len() {
                return None;
            }
            for (cell, &(pool, _)) in cells.iter().zip(choices) {
                let slot = &mut table[usize::from(pool)];
                let value = micros(cell)?;
                // Output identifies a route by task/pool only. Even different
                // tiers for the same pool would make its charge ambiguous.
                if *slot != 0 || value == 0 {
                    return None;
                }
                *slot = value;
            }
        }
        Some(Self {
            ceiling,
            price,
            tasks,
            pools: tasks + routes.len(),
        })
    }

    pub fn cost(&self, from: usize, to: usize, priority: i16) -> i128 {
        // Edges between the task and pool partitions carry a price. Reverse
        // traversal refunds the exact displaced quote. With < 458 vertices
        // even a full simple path costs < 458 * 10^15 * 524288 + 10^7.
        let amount = if from < self.pools && to >= self.pools {
            self.price[from - self.tasks][to - self.pools]
        } else if from >= self.pools && to < self.pools {
            -self.price[to - self.tasks][from - self.pools]
        } else {
            0
        };
        i128::from(amount) * SCALE + i128::from(priority)
    }
}
