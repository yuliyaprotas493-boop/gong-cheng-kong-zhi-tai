// index.rs: 工作区文件索引 (console-core file-index)
// 零依赖并行遍历目录, 跳过 .git/node_modules/target/__pycache__/dist/.venv 等产物目录,
// 输出紧凑索引(总数/总字节/按扩展名统计/最近修改/最大文件/可选关键词过滤), 毫秒级冷启动。
// 四期优化: 并行阈值下调至 >=4 顶层目录 + 目录 mtime 增量索引缓存 (--cache) + O(N) Top-20 + 零分配流式 FNV-1a

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;
use std::time::{Instant, UNIX_EPOCH};

use crate::{atomic_write, iso_utc_from_secs, now_ms, obj, s, to_string_with_cap, Fnv1a, J};

#[derive(Debug, Clone)]
struct FileRec {
    rel: String,
    bytes: u64,
    mtime_sec: u64,
    mtime_nsec: u32,
    ext: String,
}

#[derive(Debug, Clone)]
struct DirCacheEntry {
    mtime_sec: u64,
    mtime_nsec: u32,
    subdirs: Vec<String>,
    files: Vec<FileRec>,
}

fn dir_mtime(path: &Path) -> Option<(u64, u32)> {
    let meta = fs::metadata(path).ok()?;
    let dur = meta.modified().ok()?.duration_since(UNIX_EPOCH).ok()?;
    Some((dur.as_secs(), dur.subsec_nanos()))
}

// 缓存行转义: 文件名含 tab/换行/反斜杠不破坏 V2 缓存格式(刑部审Rust4附带项)
fn cache_escape(s: &str, out: &mut String) {
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            _ => out.push(c),
        }
    }
}
fn cache_unescape(s: &str) -> String {
    if !s.contains('\\') {
        return s.to_string();
    }
    let mut out = String::with_capacity(s.len());
    let mut chars = s.chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            match chars.next() {
                Some('t') => out.push('\t'),
                Some('n') => out.push('\n'),
                Some('r') => out.push('\r'),
                Some(other) => out.push(other),
                None => out.push('\\'),
            }
        } else {
            out.push(c);
        }
    }
    out
}

// 增量缓存命中校验(刑部审Rust4反例): 目录 mtime 不变只证明无增删改名,
// 原地编辑文件不改目录 mtime。命中后仍须逐文件 stat 比 size+mtime(sec+nsec),
// 任一不一致整目录重扫。418 文件量级 stat 成本在报告中实测。
fn cached_files_still_valid(dir: &Path, files: &[FileRec]) -> bool {
    for f in files {
        let name = f.rel.rsplit('/').next().unwrap_or(&f.rel);
        let Ok(meta) = fs::metadata(dir.join(name)) else {
            return false;
        };
        if !meta.is_file() || meta.len() != f.bytes {
            return false;
        }
        let Ok(dur) = meta
            .modified()
            .and_then(|t| t.duration_since(UNIX_EPOCH).map_err(|_| std::io::Error::new(std::io::ErrorKind::Other, "mtime")))
        else {
            return false;
        };
        if dur.as_secs() != f.mtime_sec || dur.subsec_nanos() != f.mtime_nsec {
            return false;
        }
    }
    true
}

fn load_dir_cache(cache_path: &Path, root_key: &str) -> HashMap<String, DirCacheEntry> {
    let mut map: HashMap<String, DirCacheEntry> = HashMap::new();
    let Ok(text) = fs::read_to_string(cache_path) else {
        return map;
    };
    let mut lines = text.lines();
    let Some(first) = lines.next() else {
        return map;
    };
    if first != format!("V2\t{root_key}") {
        return map;
    }
    for line in lines {
        let mut parts = line.split('\t');
        match parts.next() {
            Some("D") => {
                if let (Some(rel_dir), Some(ms), Some(mn)) =
                    (parts.next(), parts.next(), parts.next())
                {
                    if let (Ok(mtime_sec), Ok(mtime_nsec)) = (ms.parse::<u64>(), mn.parse::<u32>()) {
                        map.insert(
                            cache_unescape(rel_dir),
                            DirCacheEntry {
                                mtime_sec,
                                mtime_nsec,
                                subdirs: Vec::new(),
                                files: Vec::new(),
                            },
                        );
                    }
                }
            }
            Some("S") => {
                if let (Some(rel_dir), Some(child)) = (parts.next(), parts.next()) {
                    if let Some(entry) = map.get_mut(&cache_unescape(rel_dir)) {
                        entry.subdirs.push(cache_unescape(child));
                    }
                }
            }
            Some("F") => {
                if let (Some(rel_dir), Some(rel), Some(bs), Some(ms), Some(mn), Some(ext)) = (
                    parts.next(),
                    parts.next(),
                    parts.next(),
                    parts.next(),
                    parts.next(),
                    parts.next(),
                ) {
                    if let (Ok(bytes), Ok(mtime_sec), Ok(mtime_nsec)) = (
                        bs.parse::<u64>(),
                        ms.parse::<u64>(),
                        mn.parse::<u32>(),
                    ) {
                        if let Some(entry) = map.get_mut(&cache_unescape(rel_dir)) {
                            entry.files.push(FileRec {
                                rel: cache_unescape(rel),
                                bytes,
                                mtime_sec,
                                mtime_nsec,
                                ext: cache_unescape(ext),
                            });
                        }
                    }
                }
            }
            _ => {}
        }
    }
    map
}

fn save_dir_cache(cache_path: &Path, root_key: &str, entries: &[(String, DirCacheEntry)]) {
    let mut out = String::with_capacity(entries.len() * 256 + 64);
    out.push_str("V2\t");
    out.push_str(root_key);
    out.push('\n');
    for (rel_dir, e) in entries {
        out.push_str("D\t");
        cache_escape(rel_dir, &mut out);
        out.push('\t');
        crate::push_u64(e.mtime_sec, &mut out);
        out.push('\t');
        crate::push_u64(e.mtime_nsec as u64, &mut out);
        out.push('\n');
        for sd in &e.subdirs {
            out.push_str("S\t");
            cache_escape(rel_dir, &mut out);
            out.push('\t');
            cache_escape(sd, &mut out);
            out.push('\n');
        }
        for f in &e.files {
            out.push_str("F\t");
            cache_escape(rel_dir, &mut out);
            out.push('\t');
            cache_escape(&f.rel, &mut out);
            out.push('\t');
            crate::push_u64(f.bytes, &mut out);
            out.push('\t');
            crate::push_u64(f.mtime_sec, &mut out);
            out.push('\t');
            crate::push_u64(f.mtime_nsec as u64, &mut out);
            out.push('\t');
            cache_escape(&f.ext, &mut out);
            out.push('\n');
        }
    }
    let _ = atomic_write(cache_path, &out);
}

#[inline]
fn should_skip_dir(name: &str) -> bool {
    matches!(
        name,
        ".git"
            | "node_modules"
            | "target"
            | "__pycache__"
            | "dist"
            | ".venv"
            | "venv"
            | ".pytest_cache"
            | ".mypy_cache"
            | ".next"
            | ".cache"
    )
}

fn walk_subtree_cached(
    start_dir: PathBuf,
    start_prefix: String,
    cache: Option<&HashMap<String, DirCacheEntry>>,
    dirty: &AtomicUsize,
) -> (Vec<FileRec>, u64, Vec<(String, DirCacheEntry)>) {
    let mut stack: Vec<(PathBuf, String)> = vec![(start_dir, start_prefix)];
    let mut records: Vec<FileRec> = Vec::with_capacity(64);
    let mut total_bytes: u64 = 0;
    let mut new_cache: Vec<(String, DirCacheEntry)> = Vec::new();
    let track_cache = cache.is_some();

    while let Some((dir, prefix)) = stack.pop() {
        let cur_mtime = if track_cache { dir_mtime(&dir) } else { None };
        if let (Some(c), Some((ms, mn))) = (cache, cur_mtime) {
            if let Some(hit) = c.get(&prefix) {
                if hit.mtime_sec == ms
                    && hit.mtime_nsec == mn
                    && cached_files_still_valid(&dir, &hit.files)
                {
                    for f in &hit.files {
                        total_bytes += f.bytes;
                        records.push(f.clone());
                    }
                    for sd in &hit.subdirs {
                        if prefix == "backend" && sd == "data" {
                            continue; // 旧缓存里可能记了运行时 data 目录, 同样跳过
                        }
                        let next_prefix = if prefix.is_empty() {
                            sd.clone()
                        } else {
                            let mut np = String::with_capacity(prefix.len() + 1 + sd.len());
                            np.push_str(&prefix);
                            np.push('/');
                            np.push_str(sd);
                            np
                        };
                        stack.push((dir.join(sd), next_prefix));
                    }
                    new_cache.push((prefix, hit.clone()));
                    continue;
                }
            }
            dirty.fetch_add(1, Ordering::Relaxed);
        }

        let rd = match fs::read_dir(&dir) {
            Ok(r) => r,
            Err(_) => continue,
        };
        let mut dir_subdirs: Vec<String> = Vec::new();
        let mut dir_files: Vec<FileRec> = Vec::new();
        for entry in rd.flatten() {
            let ft = match entry.file_type() {
                Ok(t) => t,
                Err(_) => continue,
            };
            if ft.is_symlink() {
                continue;
            }
            let name = entry.file_name().to_string_lossy().to_string();
            if ft.is_dir() {
                // backend/data 是 refresh 各 lane 并行写的运行时产物, 索引它会把
                // 在途文件计入致 totalFiles/hash 每轮漂移; 只跳这一处, 不跳其它 data 目录
                if should_skip_dir(&name) || (prefix == "backend" && name == "data") {
                    continue;
                }
                if track_cache {
                    dir_subdirs.push(name.clone());
                }
                let next_prefix = if prefix.is_empty() {
                    name
                } else {
                    let mut np = String::with_capacity(prefix.len() + 1 + name.len());
                    np.push_str(&prefix);
                    np.push('/');
                    np.push_str(&name);
                    np
                };
                stack.push((entry.path(), next_prefix));
            } else if ft.is_file() {
                if name.ends_with(".tmp") {
                    continue; // 原子写临时文件, 不是真文件
                }
                let meta = match entry.metadata() {
                    Ok(m) => m,
                    Err(_) => continue,
                };
                let bytes = meta.len();
                let (mtime_sec, mtime_nsec) = meta
                    .modified()
                    .ok()
                    .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                    .map(|d| (d.as_secs(), d.subsec_nanos()))
                    .unwrap_or((0, 0));
                let ext = Path::new(&name)
                    .extension()
                    .and_then(|e| e.to_str())
                    .map(|e| e.to_ascii_lowercase())
                    .unwrap_or_else(|| "(none)".to_string());
                let rel = if prefix.is_empty() {
                    name
                } else {
                    let mut r = String::with_capacity(prefix.len() + 1 + name.len());
                    r.push_str(&prefix);
                    r.push('/');
                    r.push_str(&name);
                    r
                };
                total_bytes += bytes;
                let rec = FileRec {
                    rel,
                    bytes,
                    mtime_sec,
                    mtime_nsec,
                    ext,
                };
                if track_cache {
                    dir_files.push(rec.clone());
                }
                records.push(rec);
            }
        }
        if track_cache {
            if let Some((mtime_sec, mtime_nsec)) = cur_mtime {
                new_cache.push((
                    prefix,
                    DirCacheEntry {
                        mtime_sec,
                        mtime_nsec,
                        subdirs: dir_subdirs,
                        files: dir_files,
                    },
                ));
            }
        }
    }
    (records, total_bytes, new_cache)
}

pub fn build_file_index(
    root: &Path,
    out_path: Option<&Path>,
    query: Option<&str>,
    limit: Option<usize>,
) -> (J, bool) {
    let (doc, ok, _text, _s, _c) =
        build_file_index_inner(root, out_path, query, limit, None, false, 4);
    (doc, ok)
}

#[allow(dead_code)]
pub fn build_file_index_json(
    root: &Path,
    out_path: Option<&Path>,
    query: Option<&str>,
    limit: Option<usize>,
) -> (String, bool) {
    let (_doc, ok, text, _s, _c) =
        build_file_index_inner(root, out_path, query, limit, None, true, 4);
    (text, ok)
}

pub fn build_file_index_json_cached(
    root: &Path,
    out_path: Option<&Path>,
    query: Option<&str>,
    limit: Option<usize>,
    cache_path: Option<&Path>,
) -> (String, bool) {
    let (_doc, ok, text, _s, _c) =
        build_file_index_inner(root, out_path, query, limit, cache_path, true, 4);
    (text, ok)
}

// all 回填 snapshot 摘要用: 附带摘要+顶层计数, 线程预算由调用方给(all 内防超订)
pub fn build_file_index_json_cached_summary(
    root: &Path,
    out_path: Option<&Path>,
    query: Option<&str>,
    limit: Option<usize>,
    cache_path: Option<&Path>,
    threads: usize,
) -> (String, bool, J, J) {
    let (_doc, ok, text, summary, counts) =
        build_file_index_inner(root, out_path, query, limit, cache_path, true, threads);
    (text, ok, summary, counts)
}

fn build_file_index_inner(
    root: &Path,
    out_path: Option<&Path>,
    query: Option<&str>,
    limit: Option<usize>,
    cache_path: Option<&Path>,
    need_json: bool,
    threads: usize,
) -> (J, bool, String, J, J) {
    let t0 = Instant::now();
    let gen_iso = iso_utc_from_secs((now_ms() / 1000) as u64);
    let q_lower = query.map(|q| q.to_ascii_lowercase());
    let root_key = root.display().to_string();

    let cache_map = cache_path.map(|cp| load_dir_cache(cp, &root_key));
    let dirty = AtomicUsize::new(0);
    let mut new_cache_all: Vec<(String, DirCacheEntry)> = Vec::new();

    // 顶层拆分子目录，多线程并行遍历（阈值 >=4 即启用 4 线程 work-stealing）
    let mut top_dirs: Vec<(PathBuf, String)> = Vec::new();
    let mut records: Vec<FileRec> = Vec::with_capacity(512);
    let mut total_bytes: u64 = 0;

    let root_mtime = if cache_map.is_some() { dir_mtime(root) } else { None };
    let mut root_cache_hit = false;
    if let (Some(ref c), Some((ms, mn))) = (&cache_map, root_mtime) {
        if let Some(hit) = c.get("") {
            if hit.mtime_sec == ms
                && hit.mtime_nsec == mn
                && cached_files_still_valid(root, &hit.files)
            {
                root_cache_hit = true;
                for f in &hit.files {
                    total_bytes += f.bytes;
                    records.push(f.clone());
                }
                for sd in &hit.subdirs {
                    top_dirs.push((root.join(sd), sd.clone()));
                }
                new_cache_all.push((String::new(), hit.clone()));
            }
        }
        if !root_cache_hit {
            dirty.fetch_add(1, Ordering::Relaxed);
        }
    }

    if !root_cache_hit {
        let mut root_subdirs: Vec<String> = Vec::new();
        let mut root_files: Vec<FileRec> = Vec::new();
        if let Ok(rd) = fs::read_dir(root) {
            for entry in rd.flatten() {
                let ft = match entry.file_type() {
                    Ok(t) => t,
                    Err(_) => continue,
                };
                if ft.is_symlink() {
                    continue;
                }
                let name = entry.file_name().to_string_lossy().to_string();
                if ft.is_dir() {
                    if !should_skip_dir(&name) {
                        if cache_map.is_some() {
                            root_subdirs.push(name.clone());
                        }
                        top_dirs.push((entry.path(), name));
                    }
                } else if ft.is_file() && !name.ends_with(".tmp") {
                    if let Ok(meta) = entry.metadata() {
                        let bytes = meta.len();
                        let (mtime_sec, mtime_nsec) = meta
                            .modified()
                            .ok()
                            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                            .map(|d| (d.as_secs(), d.subsec_nanos()))
                            .unwrap_or((0, 0));
                        let ext = Path::new(&name)
                            .extension()
                            .and_then(|e| e.to_str())
                            .map(|e| e.to_ascii_lowercase())
                            .unwrap_or_else(|| "(none)".to_string());
                        total_bytes += bytes;
                        let rec = FileRec {
                            rel: name,
                            bytes,
                            mtime_sec,
                            mtime_nsec,
                            ext,
                        };
                        if cache_map.is_some() {
                            root_files.push(rec.clone());
                        }
                        records.push(rec);
                    }
                }
            }
        }
        if let (Some(_), Some((mtime_sec, mtime_nsec))) = (&cache_map, root_mtime) {
            new_cache_all.push((
                String::new(),
                DirCacheEntry {
                    mtime_sec,
                    mtime_nsec,
                    subdirs: root_subdirs,
                    files: root_files,
                },
            ));
        }
    }

    if top_dirs.len() >= 4 && threads > 1 {
        let n_threads = threads.max(1).min(top_dirs.len());
        let queue = Mutex::new(top_dirs);
        let cache_ref = cache_map.as_ref();
        let dirty_ref = &dirty;
        let parts: Vec<(Vec<FileRec>, u64, Vec<(String, DirCacheEntry)>)> = std::thread::scope(|sc| {
            let mut handles = Vec::with_capacity(n_threads);
            for _ in 0..n_threads {
                handles.push(sc.spawn(|| {
                    let mut local_recs = Vec::with_capacity(128);
                    let mut local_bytes = 0u64;
                    let mut local_cache = Vec::new();
                    loop {
                        let next = {
                            // 外审修复5: 锁中毒恢复队列继续 pop, 不 panic
                            let mut q = queue.lock().unwrap_or_else(|e| e.into_inner());
                            q.pop()
                        };
                        let Some((d, p)) = next else { break };
                        let (r, b, nc) = walk_subtree_cached(d, p, cache_ref, dirty_ref);
                        local_recs.extend(r);
                        local_bytes += b;
                        local_cache.extend(nc);
                    }
                    (local_recs, local_bytes, local_cache)
                }));
            }
            handles
                .into_iter()
                .filter_map(|h| h.join().ok())
                .collect()
        });
        for (r, b, nc) in parts {
            records.extend(r);
            total_bytes += b;
            new_cache_all.extend(nc);
        }
    } else {
        for (d, p) in top_dirs {
            let (r, b, nc) = walk_subtree_cached(d, p, cache_map.as_ref(), &dirty);
            records.extend(r);
            total_bytes += b;
            new_cache_all.extend(nc);
        }
    }

    if let Some(cp) = cache_path {
        // 少量目录脏时不重写整份缓存: 旧条目下轮校验不过会重扫该目录,
        // 结果仍正确, 省一次全量写盘; 脏目录多/缓存不存在才落盘更新。
        if !cp.exists() || dirty.load(Ordering::Relaxed) >= 8 {
            save_dir_cache(cp, &root_key, &new_cache_all);
        }
    }

    records.sort_unstable_by(|a, b| a.rel.cmp(&b.rel));
    let total_files = records.len();

    let mut by_ext: BTreeMap<&str, usize> = BTreeMap::new();
    for r in &records {
        *by_ext.entry(r.ext.as_str()).or_insert(0) += 1;
    }

    // 最近修改 Top 20 (O(N) select_nth_unstable)
    let mut recent_idx: Vec<usize> = (0..total_files).collect();
    if recent_idx.len() > 20 {
        recent_idx.select_nth_unstable_by(20, |&a, &b| {
            records[b].mtime_sec.cmp(&records[a].mtime_sec)
        });
        recent_idx.truncate(20);
    }
    recent_idx.sort_unstable_by(|&a, &b| records[b].mtime_sec.cmp(&records[a].mtime_sec));
    // 最大文件 Top 20 (O(N) select_nth_unstable)
    let mut largest_idx: Vec<usize> = (0..total_files).collect();
    if largest_idx.len() > 20 {
        largest_idx.select_nth_unstable_by(20, |&a, &b| records[b].bytes.cmp(&records[a].bytes));
        largest_idx.truncate(20);
    }
    largest_idx.sort_unstable_by(|&a, &b| records[b].bytes.cmp(&records[a].bytes));

    // 零分配流式 FNV-1a
    let mut hasher = Fnv1a::new();
    for r in &records {
        hasher.update(r.rel.as_bytes());
        hasher.update(b":");
        hasher.update_u64_decimal(r.bytes);
        hasher.update(b":");
        hasher.update_u64_decimal(r.mtime_sec);
        hasher.update(b":");
        // nsec 进 hash: 同秒内等长编辑只改 nsec, 秒级 hash 会漏判变化。
        hasher.update_u64_decimal(r.mtime_nsec as u64);
        hasher.update(b"\n");
    }
    let idx_hash = hasher.finish_hex();

    // 快路径：CLI 直接流式序列化 JSON，跳过数千次中间 J 树分配
    if need_json {
        let mut matched_indices: Vec<usize> =
            Vec::with_capacity(limit.unwrap_or(total_files).min(total_files));
        for (i, r) in records.iter().enumerate() {
            if let Some(ref ql) = q_lower {
                if !r.rel.to_ascii_lowercase().contains(ql) {
                    continue;
                }
            }
            if let Some(lim) = limit {
                if matched_indices.len() >= lim {
                    break;
                }
            }
            matched_indices.push(i);
        }

        let mut out = String::with_capacity(2048 + matched_indices.len() * 88);
        out.push_str(r#"{"schema":"console-file-index/v1","engine":"console-core-rust","generatedAt":"#);
        crate::esc(&gen_iso, &mut out);
        out.push_str(r#","root":"#);
        crate::esc(&root.display().to_string(), &mut out);
        out.push_str(r#","totalFiles":"#);
        crate::push_u64(total_files as u64, &mut out);
        out.push_str(r#","totalBytes":"#);
        crate::push_u64(total_bytes, &mut out);
        out.push_str(r#","matchedFiles":"#);
        crate::push_u64(matched_indices.len() as u64, &mut out);
        out.push_str(r#","hash":""#);
        out.push_str(&idx_hash);
        out.push_str(r#"","byExt":{"#);
        for (i, (k, n)) in by_ext.iter().enumerate() {
            if i > 0 {
                out.push(',');
            }
            crate::esc(k, &mut out);
            out.push(':');
            crate::push_u64(*n as u64, &mut out);
        }
        out.push_str(r#"},"recent":["#);
        for (idx, &i) in recent_idx.iter().enumerate() {
            if idx > 0 {
                out.push(',');
            }
            let r = &records[i];
            out.push_str(r#"{"path":"#);
            crate::esc(&r.rel, &mut out);
            out.push_str(r#","bytes":"#);
            crate::push_u64(r.bytes, &mut out);
            out.push_str(r#","mtimeSec":"#);
            crate::push_u64(r.mtime_sec, &mut out);
            out.push('}');
        }
        out.push_str(r#"],"largest":["#);
        for (idx, &i) in largest_idx.iter().enumerate() {
            if idx > 0 {
                out.push(',');
            }
            let r = &records[i];
            out.push_str(r#"{"path":"#);
            crate::esc(&r.rel, &mut out);
            out.push_str(r#","bytes":"#);
            crate::push_u64(r.bytes, &mut out);
            out.push('}');
        }
        out.push_str(r#"],"files":["#);
        for (idx, &i) in matched_indices.iter().enumerate() {
            if idx > 0 {
                out.push(',');
            }
            let r = &records[i];
            out.push_str(r#"{"path":"#);
            crate::esc(&r.rel, &mut out);
            out.push_str(r#","bytes":"#);
            crate::push_u64(r.bytes, &mut out);
            out.push_str(r#","mtimeSec":"#);
            crate::push_u64(r.mtime_sec, &mut out);
            out.push_str(r#","ext":"#);
            crate::esc(&r.ext, &mut out);
            out.push('}');
        }
        let build_ms = t0.elapsed().as_secs_f64() * 1000.0;
        {
            use std::fmt::Write;
            let _ = write!(out, r#"],"buildMs":{build_ms}}}"#);
        }
        let mut ok = true;
        if let Some(op) = out_path {
            if atomic_write(op, &out).is_err() {
                ok = false;
            }
        }
        let summary = obj(vec![
            ("schema", s("console-file-index/v1")),
            ("generatedAt", s(&gen_iso)),
            ("totalFiles", J::Num(total_files as f64)),
            ("totalBytes", J::Num(total_bytes as f64)),
            ("matchedFiles", J::Num(matched_indices.len() as f64)),
            ("hash", J::Str(idx_hash.clone())),
            (
                "byExt",
                J::Obj(
                    by_ext
                        .iter()
                        .map(|(k, n)| (k.to_string(), J::Num(*n as f64)))
                        .collect(),
                ),
            ),
            (
                "recent",
                J::Arr(
                    recent_idx
                        .iter()
                        .take(5)
                        .map(|&i| {
                            let r = &records[i];
                            obj(vec![
                                ("path", s(&r.rel)),
                                ("bytes", J::Num(r.bytes as f64)),
                                ("mtimeSec", J::Num(r.mtime_sec as f64)),
                            ])
                        })
                        .collect(),
                ),
            ),
            (
                "largest",
                J::Arr(
                    largest_idx
                        .iter()
                        .take(5)
                        .map(|&i| {
                            let r = &records[i];
                            obj(vec![
                                ("path", s(&r.rel)),
                                ("bytes", J::Num(r.bytes as f64)),
                            ])
                        })
                        .collect(),
                ),
            ),
            ("buildMs", J::Num(t0.elapsed().as_secs_f64() * 1000.0)),
        ]);
        let counts = obj(vec![
            ("byExt", J::Num(by_ext.len() as f64)),
            ("recent", J::Num(recent_idx.len() as f64)),
            ("largest", J::Num(largest_idx.len() as f64)),
            ("files", J::Num(matched_indices.len() as f64)),
        ]);
        return (J::Null, ok, out, summary, counts);
    }

    let recent: Vec<J> = recent_idx
        .into_iter()
        .map(|i| {
            let r = &records[i];
            obj(vec![
                ("path", s(&r.rel)),
                ("bytes", J::Num(r.bytes as f64)),
                ("mtimeSec", J::Num(r.mtime_sec as f64)),
            ])
        })
        .collect();
    let largest: Vec<J> = largest_idx
        .into_iter()
        .map(|i| {
            let r = &records[i];
            obj(vec![
                ("path", s(&r.rel)),
                ("bytes", J::Num(r.bytes as f64)),
            ])
        })
        .collect();
    let mut matched_files: Vec<J> = Vec::with_capacity(limit.unwrap_or(total_files).min(total_files));
    for r in &records {
        if let Some(ref ql) = q_lower {
            if !r.rel.to_ascii_lowercase().contains(ql) {
                continue;
            }
        }
        if let Some(lim) = limit {
            if matched_files.len() >= lim {
                break;
            }
        }
        matched_files.push(obj(vec![
            ("path", s(&r.rel)),
            ("bytes", J::Num(r.bytes as f64)),
            ("mtimeSec", J::Num(r.mtime_sec as f64)),
            ("ext", s(&r.ext)),
        ]));
    }
    let by_ext_j = J::Obj(
        by_ext
            .into_iter()
            .map(|(k, n)| (k.to_string(), J::Num(n as f64)))
            .collect(),
    );
    let matched_len = matched_files.len();
    let doc = obj(vec![
        ("schema", s("console-file-index/v1")),
        ("engine", s("console-core-rust")),
        ("generatedAt", J::Str(gen_iso)),
        ("root", s(&root.display().to_string())),
        ("totalFiles", J::Num(total_files as f64)),
        ("totalBytes", J::Num(total_bytes as f64)),
        ("matchedFiles", J::Num(matched_len as f64)),
        ("hash", J::Str(idx_hash)),
        ("byExt", by_ext_j),
        ("recent", J::Arr(recent)),
        ("largest", J::Arr(largest)),
        ("files", J::Arr(matched_files)),
        ("buildMs", J::Num(t0.elapsed().as_secs_f64() * 1000.0)),
    ]);

    let mut ok = true;
    if let Some(out) = out_path {
        let cap = 2048 + matched_len * 96;
        if atomic_write(out, &to_string_with_cap(&doc, cap)).is_err() {
            ok = false;
        }
    }
    let summary = crate::summary_file_index(&doc);
    let counts = crate::top_counts(&doc);
    (doc, ok, String::new(), summary, counts)
}
