// snapshot 单文件扫描 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::json::J;
use crate::json_parse::validate_and_count_top_level;
use crate::json_parse::parse;
use crate::secret_shape::has_secret_shape;
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

pub(crate) struct FileScanResult {
    pub(crate) name: String,
    pub(crate) ok: bool,
    pub(crate) bytes: u64,
    pub(crate) age_sec: f64,
    pub(crate) counts: BTreeMap<String, usize>,
    pub(crate) err: String,
    pub(crate) kept_doc: Option<J>,
}

pub(crate) fn scan_one_live_file(p: &Path) -> FileScanResult {
    let name = p.file_name().unwrap_or_default().to_string_lossy().to_string();
    let meta = fs::metadata(p).ok();
    let bytes = meta.as_ref().map(|m| m.len()).unwrap_or(0);
    let age_sec = meta
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.elapsed().ok())
        .map(|d| d.as_secs() as f64)
        .unwrap_or(-1.0);
    let keep = matches!(name.as_str(), "sessions-live.json" | "context-live.json" | "cost-live.json" | "ledger-live.json" | "file-index-live.json");
    match fs::read_to_string(p) {
        Ok(text) => {
            if has_secret_shape(&text) {
                FileScanResult {
                    name,
                    ok: false,
                    bytes,
                    age_sec,
                    counts: BTreeMap::new(),
                    err: "疑似密钥形状, 拒绝进快照".to_string(),
                    kept_doc: None,
                }
            } else if !keep {
                match validate_and_count_top_level(&text) {
                    Ok(c) => FileScanResult {
                        name,
                        ok: true,
                        bytes,
                        age_sec,
                        counts: c,
                        err: String::new(),
                        kept_doc: None,
                    },
                    Err(e) => FileScanResult {
                        name,
                        ok: false,
                        bytes,
                        age_sec,
                        counts: BTreeMap::new(),
                        err: format!("JSON 解析失败: {e}"),
                        kept_doc: None,
                    },
                }
            } else {
                match parse(&text) {
                    Ok(v) => {
                        let mut c = BTreeMap::new();
                        if let J::Obj(m) = &v {
                            for (k, x) in m {
                                let n = x.count();
                                if n > 0 {
                                    c.insert(k.clone(), n);
                                }
                            }
                        }
                        FileScanResult {
                            name,
                            ok: true,
                            bytes,
                            age_sec,
                            counts: c,
                            err: String::new(),
                            kept_doc: if keep { Some(v) } else { None },
                        }
                    }
                    Err(e) => FileScanResult {
                        name,
                        ok: false,
                        bytes,
                        age_sec,
                        counts: BTreeMap::new(),
                        err: format!("JSON 解析失败: {e}"),
                        kept_doc: None,
                    },
                }
            }
        }
        Err(e) => FileScanResult {
            name,
            ok: false,
            bytes,
            age_sec,
            counts: BTreeMap::new(),
            err: format!("读不到: {e}"),
            kept_doc: None,
        },
    }
}
