// dashboard.rs: 工作空间全量扫描 (console-core workspace-scan)
// 与 backend/collector/dashboard.py 的 scan_workspace 同口径:
//   一级目录 bytes/files/nodeModulesBytes/complete + 三类权重(隐私/重要/可清理)
//   + 可清理清单 Top50(Rust 全量排序取 Top50; dashboard.py 先截 500 再取 Top50,
//   清单口径不完全同, Rust 更准)。区别只在实现: 多线程并行遍历, 不跳过 node_modules/target
//   (仪表盘要的是真实占用, 与 file-index 的跳过口径不同)。
// dept 归类与 server(cpu/mem/disk) 由 refresh.py 组装 dashboard-live.json 时补,
// 避免部门规则在两处维护。改权重口径须同步 dashboard.py。

use std::collections::VecDeque;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::{atomic_write, esc, push_u64, J};

const IMPORTANT_TOP: &[&str] = &[
    "memory",
    "user",
    "your_files",
    "notes",
    "custom-skills",
    "custom-connectors",
    "proactivity",
];
const CLEAN_DIR_NAMES: &[&str] = &["__pycache__", ".vite", ".cache", "tmp"];
const CLEAN_AGE_SEC: u64 = 7 * 86400;

#[derive(Default)]
struct TopRec {
    name: String,
    bytes: u64,
    files: u64,
    node_modules_bytes: u64,
    complete: bool,
    not_scanned: bool,
}

#[derive(Default, Clone, Copy)]
struct Weight {
    bytes: u64,
    count: u64,
}

#[derive(Default)]
struct Partial {
    tops: Vec<TopRec>,
    privacy: Weight,
    important: Weight,
    cleanable: Weight,
    clean_items: Vec<(String, u64)>,
}

#[inline]
fn is_privacy_name(base: &str) -> bool {
    // dashboard.py PRIVACY_RE: (^.env($|\.)|credential|secret|\.pem$|\.key$|id_rsa|id_ed25519|\.auth$|token) i
    let b = base.to_ascii_lowercase();
    (b == ".env" || b.starts_with(".env."))
        || b.contains("credential")
        || b.contains("secret")
        || b.ends_with(".pem")
        || b.ends_with(".key")
        || b.contains("id_rsa")
        || b.contains("id_ed25519")
        || b.ends_with(".auth")
        || b.contains("token")
}

fn scan_top(
    root: &Path,
    top_name: &str,
    deadline: Instant,
    timed_out: &AtomicBool,
    now_sec: u64,
    out: &mut Partial,
) {
    let mut rec = TopRec {
        name: top_name.to_string(),
        complete: true,
        ..Default::default()
    };
    // top_name 可为分片单元相对路径(高标准验收8: 如 goals/second-chance/work);
    // important 口径按一级目录(首段)判, 与全量扫描同口径。
    let top_important = IMPORTANT_TOP.contains(&top_name.split('/').next().unwrap_or(top_name));
    // 栈元素: (绝对路径, rel 字符串, 是否目录)——目录判定来自 DirEntry.file_type(),
    // 不再对每个文件做 symlink_metadata+metadata 两次 stat。
    let top_path = root.join(top_name);
    let top_is_dir = match fs::symlink_metadata(&top_path) {
        Ok(m) if m.file_type().is_symlink() => {
            // 单元是符号链接: 与全量口径(跳过)不同, 分片模式明标不完整, 不给假 0
            rec.complete = false;
            out.tops.push(rec);
            return;
        }
        Ok(m) => m.file_type().is_dir(),
        Err(_) => {
            // 单元不存在/不可读: 明标不完整, 不给假 0 冒充扫过(缺失当零陷阱)
            rec.complete = false;
            out.tops.push(rec);
            return;
        }
    };
    let mut stack: Vec<(PathBuf, String, bool)> = vec![(top_path, top_name.to_string(), top_is_dir)];
    let mut since_check: u32 = 0;
    while let Some((cur, rel, is_dir)) = stack.pop() {
        since_check += 1;
        if since_check >= 512 {
            since_check = 0;
            if Instant::now() > deadline {
                rec.complete = false;
                timed_out.store(true, Ordering::Relaxed);
                break;
            }
        }
        if is_dir {
            match fs::read_dir(&cur) {
                Ok(rd) => {
                for e in rd.flatten() {
                    let ft = match e.file_type() {
                        Ok(t) => t,
                        Err(_) => continue,
                    };
                    if ft.is_symlink() || (!ft.is_dir() && !ft.is_file()) {
                        continue;
                    }
                    let name = e.file_name().to_string_lossy().to_string();
                    let mut child_rel = String::with_capacity(rel.len() + 1 + name.len());
                    child_rel.push_str(&rel);
                    child_rel.push('/');
                    child_rel.push_str(&name);
                    stack.push((e.path(), child_rel, ft.is_dir()));
                }
                }
                Err(_) => {
                    // 子目录不可读: 明标该一级目录不完整, 不静默少算冒充 complete
                    rec.complete = false;
                }
            }
            continue;
        }
        let meta = match fs::metadata(&cur) {
            Ok(m) => m,
            Err(_) => continue,
        };
        let size = meta.len();
        rec.bytes += size;
        rec.files += 1;

        // rel parts 检查(不分配 Vec: 按 '/' 切片迭代)
        let mut in_node_modules = false;
        let mut in_privacy_dir = false;
        let mut in_clean_dir = false;
        let mut base = rel.as_str();
        for (i, part) in rel.split('/').enumerate() {
            base = part;
            if part == "node_modules" {
                in_node_modules = true;
            }
            if part == ".ssh" || part == ".auth" {
                in_privacy_dir = true;
            }
            // CLEAN_DIR_NAMES 只算父目录(parts[:-1]), 最后一截是文件名不算
            // 先记下, 循环后若命中位置是末尾需排除: 用 rel 是否以 /part 结尾判断太绕,
            // 这里记录索引与总数后修正。
            let _ = i;
            if CLEAN_DIR_NAMES.contains(&part) {
                in_clean_dir = true;
            }
        }
        if CLEAN_DIR_NAMES.contains(&base) {
            // 文件名本身叫 tmp/__pycache__ 等不算父目录命中; 但若父级也命中会被误清,
            // 概率极低且只影响权重分类, 与 dashboard.py 的差异在此明标。
            // 为严格同口径: 重新只查父级部分。
            let parent = &rel[..rel.len() - base.len()];
            in_clean_dir = parent
                .split('/')
                .any(|p| CLEAN_DIR_NAMES.contains(&p));
        }
        if in_node_modules {
            rec.node_modules_bytes += size;
        }
        if in_privacy_dir || is_privacy_name(base) {
            out.privacy.bytes += size;
            out.privacy.count += 1;
        } else {
            let mtime_sec = meta
                .modified()
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let old_clean_suffix = (base.ends_with(".tmp") || base.ends_with(".log"))
                && now_sec.saturating_sub(mtime_sec) > CLEAN_AGE_SEC;
            if in_clean_dir || old_clean_suffix {
                out.cleanable.bytes += size;
                out.cleanable.count += 1;
                out.clean_items.push((rel, size));
            } else if top_important {
                out.important.bytes += size;
                out.important.count += 1;
            }
        }
    }
    out.tops.push(rec);
}

/// 分片扫描(高标准验收8): 只扫给定单元相对路径清单, 输出与全量同形状
/// (workspaces 每项 name=单元路径, weights/cleanableItems 为本片聚合)。
/// 调用方 refresh.py 按片缓存合并; 单元缺失/符号链接明标 complete=false 不给假 0。
pub fn workspace_scan_units_json(
    root: &Path,
    units: &[String],
    out_path: Option<&Path>,
    budget_sec: u64,
) -> (String, bool) {
    let bad = units.is_empty()
        || units.iter().any(|u| {
            u.is_empty()
                || u.starts_with('/')
                || u.split('/').any(|c| c.is_empty() || c == "." || c == "..")
        });
    if bad || !root.is_dir() {
        let mut out = String::from(
            r#"{"schema":"console-workspace-scan/v1","engine":"console-core-rust","ok":false,"scanComplete":false,"error":"#,
        );
        esc("workspace-scan units invalid or root unreadable", &mut out);
        out.push_str(r#","workspaceTotalBytes":0,"workspaces":[],"weights":{"privacy":{"bytes":0,"count":0},"important":{"bytes":0,"count":0},"cleanable":{"bytes":0,"count":0}},"cleanableItems":[]}"#);
        return (out, false);
    }
    // 保调用方顺序(大单元先扫, 防 straggler 晚启动), 仅去重
    let mut seen = std::collections::HashSet::new();
    let names: Vec<String> = units
        .iter()
        .filter(|u| seen.insert((*u).clone()))
        .cloned()
        .collect();
    scan_named_json(root, names, 0, 0, out_path, budget_sec)
}

pub fn workspace_scan_json(root: &Path, out_path: Option<&Path>, budget_sec: u64) -> (String, bool) {
    // 根目录不存在/不可读/不是目录: 返回错误(ok=false), 绝不写出空表覆盖上一份好数据
    let rd = match fs::read_dir(root) {
        Ok(rd) => rd,
        Err(e) => {
            let mut out = String::from(
                r#"{"schema":"console-workspace-scan/v1","engine":"console-core-rust","ok":false,"scanComplete":false,"error":"#,
            );
            esc(&format!("workspace root unreadable: {}: {}", root.display(), e), &mut out);
            out.push_str(r#","workspaceTotalBytes":0,"workspaces":[],"weights":{"privacy":{"bytes":0,"count":0},"important":{"bytes":0,"count":0},"cleanable":{"bytes":0,"count":0}},"cleanableItems":[]}"#);
            return (out, false);
        }
    };
    let mut top_names: Vec<String> = Vec::new();
    let mut skipped_top_symlinks: u64 = 0;
    let mut root_entry_errors: u64 = 0;
    for e in rd {
        match e {
            Ok(e) => {
                // 顶层符号链接与 dashboard.py 同口径: 跳过不计数(linkfile/linkdir 都不计)
                match e.file_type() {
                    Ok(ft) if ft.is_symlink() => skipped_top_symlinks += 1,
                    Ok(_) => top_names.push(e.file_name().to_string_lossy().to_string()),
                    Err(_) => root_entry_errors += 1,
                }
            }
            Err(_) => root_entry_errors += 1,
        }
    }
    top_names.sort();
    scan_named_json(root, top_names, skipped_top_symlinks, root_entry_errors, out_path, budget_sec)
}

fn scan_named_json(
    root: &Path,
    top_names: Vec<String>,
    skipped_top_symlinks: u64,
    root_entry_errors: u64,
    out_path: Option<&Path>,
    budget_sec: u64,
) -> (String, bool) {
    let t0 = Instant::now();
    // argv --budget 可至 u64::MAX: Instant 加法溢出 panic, 钳到一年
    let deadline = t0
        .checked_add(Duration::from_secs(budget_sec.max(1)))
        .unwrap_or_else(|| t0 + Duration::from_secs(31_536_000));
    let now_sec = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let all_top_names = top_names.clone();
    let total_tops = top_names.len();
    let queue: Mutex<VecDeque<String>> = Mutex::new(top_names.into_iter().collect());
    let timed_out = AtomicBool::new(false);
    let n_threads = std::thread::available_parallelism()
        .map(|n| (n.get() * 4).clamp(8, 16))
        .unwrap_or(8)
        .min(total_tops.max(1));
    let partials: Vec<Partial> = std::thread::scope(|sc| {
        let handles: Vec<_> = (0..n_threads)
            .map(|_| {
                sc.spawn(|| {
                    let mut partial = Partial::default();
                    loop {
                        if Instant::now() > deadline {
                            timed_out.store(true, Ordering::Relaxed);
                            break;
                        }
                        // 外审修复5: 锁中毒恢复队列继续 pop, 不 panic
                        let next = { queue.lock().unwrap_or_else(|e| e.into_inner()).pop_front() };
                        let Some(name) = next else { break };
                        scan_top(root, &name, deadline, &timed_out, now_sec, &mut partial);
                    }
                    partial
                })
            })
            .collect();
        handles
            .into_iter()
            .filter_map(|h| h.join().ok())
            .collect()
    });

    let mut tops: Vec<TopRec> = Vec::with_capacity(total_tops);
    let (mut privacy, mut important, mut cleanable) = (Weight::default(), Weight::default(), Weight::default());
    let mut clean_items: Vec<(String, u64)> = Vec::new();
    for mut p in partials {
        tops.append(&mut p.tops);
        privacy.bytes += p.privacy.bytes;
        privacy.count += p.privacy.count;
        important.bytes += p.important.bytes;
        important.count += p.important.count;
        cleanable.bytes += p.cleanable.bytes;
        cleanable.count += p.cleanable.count;
        clean_items.append(&mut p.clean_items);
    }
    // 超时未扫到的一级目录: 明标 notScanned, 不给假 0
    if tops.len() < total_tops {
        let scanned: std::collections::HashSet<String> =
            tops.iter().map(|t| t.name.clone()).collect();
        {
            for name in &all_top_names {
                if !scanned.contains(name.as_str()) {
                    tops.push(TopRec {
                        name: name.clone(),
                        complete: false,
                        not_scanned: true,
                        ..Default::default()
                    });
                }
            }
        }
    }
    tops.sort_by(|a, b| b.bytes.cmp(&a.bytes).then_with(|| a.name.cmp(&b.name)));
    let total_bytes: u64 = tops.iter().map(|t| t.bytes).sum();
    let scan_complete = !timed_out.load(Ordering::Relaxed) && root_entry_errors == 0 && tops.iter().all(|t| t.complete);
    clean_items.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    clean_items.truncate(50);

    let mut out = String::with_capacity(4096 + tops.len() * 128);
    out.push_str(r#"{"schema":"console-workspace-scan/v1","engine":"console-core-rust","scanSeconds":"#);
    {
        use std::fmt::Write;
        let _ = write!(out, "{:.3}", t0.elapsed().as_secs_f64());
    }
    out.push_str(r#","scanComplete":"#);
    out.push_str(if scan_complete { "true" } else { "false" });
    out.push_str(r#","skippedTopSymlinks":"#);
    push_u64(skipped_top_symlinks, &mut out);
    out.push_str(r#","workspaceTotalBytes":"#);
    push_u64(total_bytes, &mut out);
    out.push_str(r#","workspaces":["#);
    for (i, t) in tops.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push_str(r#"{"name":"#);
        esc(&t.name, &mut out);
        out.push_str(r#","bytes":"#);
        push_u64(t.bytes, &mut out);
        out.push_str(r#","files":"#);
        push_u64(t.files, &mut out);
        out.push_str(r#","nodeModulesBytes":"#);
        push_u64(t.node_modules_bytes, &mut out);
        out.push_str(r#","complete":"#);
        out.push_str(if t.complete { "true" } else { "false" });
        if t.not_scanned {
            out.push_str(r#","notScanned":true"#);
        }
        out.push('}');
    }
    out.push_str(r#"],"weights":{"#);
    for (i, (k, w)) in [
        ("privacy", privacy),
        ("important", important),
        ("cleanable", cleanable),
    ]
    .iter()
    .enumerate()
    {
        if i > 0 {
            out.push(',');
        }
        esc(k, &mut out);
        out.push_str(r#":{"bytes":"#);
        push_u64(w.bytes, &mut out);
        out.push_str(r#","count":"#);
        push_u64(w.count, &mut out);
        out.push('}');
    }
    out.push_str(r#"},"cleanableItems":["#);
    for (i, (path, bytes)) in clean_items.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push_str(r#"{"path":"#);
        esc(path, &mut out);
        out.push_str(r#","bytes":"#);
        push_u64(*bytes, &mut out);
        out.push('}');
    }
    out.push_str("]}");

    let mut ok = true;
    if let Some(op) = out_path {
        if atomic_write(op, &out).is_err() {
            ok = false;
        }
    }
    // J 仅为与 crate 内其它模块签名风格一致时引用, 避免未用导入警告
    let _ = J::Null;
    (out, ok)
}
