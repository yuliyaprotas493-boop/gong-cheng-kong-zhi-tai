//! 生成式内核 · 编译阶段：依赖图：单元 id 集合、依赖存在性与参与者引用核验、Kahn 拓扑分层为执行波次、环检测。

use crate::json::*;
use super::kernel_types::*;
use super::compile_state::{issues_j, CompileState};
use std::collections::{BTreeMap, BTreeSet};

impl CompileState {
    pub(crate) fn build_graph(&mut self, _input: &J) {

    // ---------- 依赖图 ----------
    for u in &self.units {
        for d in &u.depends_on {
            if d == &u.id {
                self.errors.push(issue("self_dependency", format!("单元 {} 依赖自身", u.id)));
            } else if !self.ids.contains(d) {
                self.errors.push(issue("missing_dependency", format!("单元 {} 依赖不存在的 {}", u.id, d)));
            }
        }
        if let Some(p) = &u.participant {
            if !self.participants.contains_key(p) {
                self.errors.push(issue("unknown_participant", format!("单元 {} 引用未声明参与者 {}", u.id, p)));
            }
        }
    }
    // 拓扑分层（Kahn）。环 → 报错并给出环上节点。
    let mut indeg: BTreeMap<&str, usize> = self.units.iter().map(|u| (u.id.as_str(), 0)).collect();
    let mut succ: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    for u in &self.units {
        for d in &u.depends_on {
            if self.ids.contains(d) && d != &u.id {
                *indeg.get_mut(u.id.as_str()).unwrap() += 1;
                succ.entry(d.as_str()).or_default().push(u.id.as_str());
            }
        }
    }
    self.waves = Vec::new();
    let mut placed = 0usize;
    let mut frontier: Vec<&str> = self.units.iter().map(|u| u.id.as_str()).filter(|k| indeg[k] == 0).collect();
    let mut indeg_work = indeg.clone();
    while !frontier.is_empty() {
        let mut next = Vec::new();
        for k in &frontier {
            placed += 1;
            if let Some(ss) = succ.get(k) {
                for s in ss {
                    let e = indeg_work.get_mut(s).unwrap();
                    *e -= 1;
                    if *e == 0 {
                        next.push(*s);
                    }
                }
            }
        }
        self.waves.push(frontier.iter().map(|s| s.to_string()).collect());
        frontier = next;
    }
    self.dag_ok = placed == self.units.len();
    if !self.dag_ok && !self.units.is_empty() {
        let cyc: Vec<String> = indeg_work.iter().filter(|(_, v)| **v > 0).map(|(k, _)| k.to_string()).collect();
        self.errors.push(issue("dependency_cycle", format!("依赖成环，涉及: {}", cyc.join(", "))));
    }

    // 祖先集合（用于审查独立性与失效传播）见 CompileState::ancestors

    }
}
