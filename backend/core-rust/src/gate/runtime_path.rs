/// 运行态路径硬规则 (刑部条件2): 命中返回规则说明。只看路径不看
/// 内容——已跟踪/进上传集的运行态文件哪怕内容干净也一律拦截,
/// .gitignore 排除对已跟踪/API 上传不生效, 必须靠本规则兜底。
/// 与 scripts/gate-push-scan.py runtime_path_rule 同表同口径,
/// 改一处必须同步另一处 (selftest 双路探针守)。
pub fn runtime_path_rule(rel: &str) -> Option<&'static str> {
    let norm = rel.replace('\\', "/");
    let norm = norm.strip_prefix("./").unwrap_or(&norm);
    if norm.starts_with("backend/data/") && norm != "backend/data/.gitkeep" {
        return Some("backend/data/* 运行态数据目录");
    }
    if norm.starts_with("public/") && norm != "public/.gitkeep" {
        return Some("public/* 同源发布位运行态拷贝");
    }
    match norm {
        "backend/hud/quota.json"
        | "backend/orca/quota.json"
        | "backend/hud/messages.jsonl"
        | "backend/platform-points/points-live.json" => {
            return Some("运行态快照文件（.gitignore 明列）");
        }
        _ => {}
    }
    let base = norm.rsplit('/').next().unwrap_or(norm);
    if base.ends_with("-live.json") {
        // 2026-12-19 稳定收口条件1: *-live.json 一律运行态快照
        // (acp-live.json 曾靠内容扫描才拦); 样例口径
        // <名>-live.example.json 不命中, live.json/live-*.js 不命中。
        return Some("*-live.json 运行态快照（样例用 -live.example.json）");
    }
    if base == ".env" || (base.starts_with(".env.") && base != ".env.example") {
        return Some(".env 凭据文件");
    }
    let low = base.to_ascii_lowercase();
    if database_file(&low) {
        return Some("本机数据库文件");
    }
    None
}

// Keep in sync with runtime_path_rule in scripts/gate-push-scan.py.
// A WAL, rollback journal or quarantined cache can contain source text.
fn database_file(name: &str) -> bool {
    let stem = ["-wal", "-shm", "-journal"]
        .into_iter()
        .find_map(|suffix| name.strip_suffix(suffix))
        .unwrap_or(name);
    let database = match stem.rsplit_once(".corrupt") {
        Some((base, number)) if number.bytes().all(|b| b.is_ascii_digit()) => base,
        _ => stem.strip_suffix(".open-lock").unwrap_or(stem),
    };
    [".db", ".sqlite", ".sqlite3"]
        .iter()
        .any(|ext| database.ends_with(ext))
}

#[cfg(test)]
mod tests {
    use super::runtime_path_rule;

    #[test]
    fn sqlite_cache_and_auxiliary_files() {
        for ext in ["db", "sqlite", "sqlite3", "SQLITE3"] {
            for state in ["", ".corrupt", ".corrupt23", ".open-lock"] {
                for suffix in ["", "-wal", "-shm", "-journal"] {
                    let path = format!("sub/repo.{ext}{state}{suffix}");
                    assert_eq!(runtime_path_rule(&path), Some("本机数据库文件"), "{path}");
                }
            }
        }
        for path in [
            "db.md",
            "schema.sqlite.sql",
            "file.db.corruption",
            "a.sqlite3.open-lock.md",
            "cache.sqlite3-wal.txt",
            "cache.sqlite3.corrupt1.json",
            "a.open-lock",
        ] {
            assert_eq!(runtime_path_rule(path), None, "{path}");
        }
    }
}
