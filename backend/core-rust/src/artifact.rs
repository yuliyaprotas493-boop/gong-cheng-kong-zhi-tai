// artifact.rs: 附件文件名策略纯判定 (console-core artifact-check --stdin,
// 加速并行路2-A, 零依赖, 不碰文件/时钟/网络)。
//
// 生产单判定: Python artifact_policy.py 只做事实提取 (读
// shared/orca-artifact-policy.json 并 json 解析、组装待判文件名),
// 策略 schema/取值/必需格式校验与 valid_attachment_name 判定唯一
// 来源本模块; Python 判定仅供 ARTIFACT_RUST_CHECK=0 回滚
// (与 Rust 共读同一冻结码点表, 文件名判定等价, 仍明标降级)
// 与矩阵对照。二进制缺失/超时/畸形时 Python
// 侧 fail-closed: 导入期抛错、判定一律 False, 不回落造绿。
//
// 判定口径与 Python 原实现逐条一致:
//   - 策略须为对象且键集恰 {attachmentExtensions,
//     textPreviewExtensions}; 每项非空数组、元素全为
//     [a-z0-9]{1,16} 字符串、无重复;
//   - textPreviewExtensions ⊆ attachmentExtensions,
//     {pdf,png,jpg,jpeg,md,txt} ⊆ attachmentExtensions,
//     {md,txt} ⊆ textPreviewExtensions;
//   - 文件名全串匹配 [\w-]{1,80}\.([A-Za-z0-9]{1,16})
//     (长度按 Unicode 字符数; 此处 \w 为冻结码点白名单
//     shared/orca-artifact-word-ranges.json: Python 3.12
//     re \w / Unicode 15.0 全码点扫描一次冻结, 748 区间 /
//     137936 码点, 本模块 include_str! 内嵌、Python 回滚/
//     矩阵读同一文件, 两侧均不依赖运行时 Unicode 分类表,
//     任意 Python/Rust 版本判定一致; 高端审查 F4 修复,
//     矩阵 scripts/matrix-artifact-policy.py 全码点对照),
//     扩展名小写后须在 attachmentExtensions 内。
// 非字符串文件名由 Python 薄壳按原 isinstance 口径直接判 False
// (事实类型提取), 本模块对非字符串元素同样判 False 兜底。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

pub const ERR_SCHEMA: &str = "artifact extension policy has an invalid schema";
pub const ERR_VALUES: &str = "artifact extension policy contains invalid values";
pub const ERR_FORMATS: &str = "artifact extension policy violates required formats";

fn valid_extension_token(v: &str) -> bool {
    !v.is_empty()
        && v.chars().count() <= 16
        && v.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
}

/// 策略校验: Ok((attachmentExtensions, textPreviewExtensions)) 原序返回;
/// Err 为与 Python 原 RuntimeError 逐字一致的错误串。
pub fn validate_policy(policy: &J) -> Result<(Vec<String>, Vec<String>), &'static str> {
    let J::Obj(entries) = policy else {
        return Err(ERR_SCHEMA);
    };
    // 键集恰为两项; 重复键 (Python dict 已折叠, 直连 stdin 才可能出现)
    // 按 schema 不合法 fail-closed, 不取首/末值猜测。
    let mut attachments: Option<&J> = None;
    let mut previews: Option<&J> = None;
    for (k, v) in entries {
        match k.as_str() {
            "attachmentExtensions" if attachments.is_none() => attachments = Some(v),
            "textPreviewExtensions" if previews.is_none() => previews = Some(v),
            _ => return Err(ERR_SCHEMA),
        }
    }
    let (Some(attachments), Some(previews)) = (attachments, previews) else {
        return Err(ERR_SCHEMA);
    };
    let parse_list = |v: &J| -> Result<Vec<String>, &'static str> {
        let J::Arr(items) = v else {
            return Err(ERR_VALUES);
        };
        if items.is_empty() {
            return Err(ERR_VALUES);
        }
        let mut out: Vec<String> = Vec::with_capacity(items.len());
        for item in items {
            let J::Str(text) = item else {
                return Err(ERR_VALUES);
            };
            if !valid_extension_token(text) || out.contains(text) {
                return Err(ERR_VALUES);
            }
            out.push(text.clone());
        }
        Ok(out)
    };
    let attachments = parse_list(attachments)?;
    let previews = parse_list(previews)?;
    let has = |list: &[String], ext: &str| list.iter().any(|x| x == ext);
    if !previews.iter().all(|x| has(&attachments, x))
        || !["pdf", "png", "jpg", "jpeg", "md", "txt"]
            .iter()
            .all(|x| has(&attachments, x))
        || !["md", "txt"].iter().all(|x| has(&previews, x))
    {
        return Err(ERR_FORMATS);
    }
    Ok((attachments, previews))
}

/// 冻结 \w 码点白名单 (高端审查 F4): shared/orca-artifact-
/// word-ranges.json 为 Python 3.12 re \w (Unicode 15.0.0)
/// 全码点扫描一次冻结的区间表 (748 区间 / 137936 码点,
/// rangesSha256 由矩阵脚本核对); 本模块编译期 include_str!
/// 内嵌同一文件, Python _valid_python 运行时读同一文件,
/// 两侧都不再用运行时 Unicode 分类 (Rust is_alphanumeric /
/// Python re \w 均已停用), 版本差 (如 U+319CC/U+31A31 在
/// Unicode 14 未分配) 不再分叉。表损坏属构建缺陷: 严格校验
/// 失败即 panic, Python 薄壳见子进程异常 fail-closed 不造绿;
/// 改表须同步改下方计数锚并重跑矩阵全量, 不得手改区间。
const WORD_RANGES_JSON: &str =
    include_str!("../../../shared/orca-artifact-word-ranges.json");
const WORD_RANGE_COUNT: usize = 748;
const WORD_CODEPOINT_COUNT: u64 = 137936;

fn parse_word_ranges() -> Result<Vec<(u32, u32)>, String> {
    let doc = parse(WORD_RANGES_JSON).map_err(|e| format!("JSON 解析失败: {e}"))?;
    let J::Obj(entries) = &doc else {
        return Err("顶层须为对象".into());
    };
    const KEYS: [&str; 7] = [
        "format",
        "source",
        "unicodeVersion",
        "rangeCount",
        "codepointCount",
        "rangesSha256",
        "ranges",
    ];
    if entries.len() != KEYS.len()
        || entries
            .iter()
            .any(|(k, _)| !KEYS.contains(&k.as_str()))
        || KEYS
            .iter()
            .any(|k| entries.iter().filter(|(ek, _)| ek == k).count() != 1)
    {
        return Err("键集须恰为冻结表 schema 七项".into());
    }
    if doc.get("format").map(J::as_str) != Some("orca-artifact-word-ranges/v1")
        || doc.get("unicodeVersion").map(J::as_str) != Some("15.0.0")
    {
        return Err("format/unicodeVersion 锚不符".into());
    }
    let num = |k: &str| -> Option<u64> {
        match doc.get(k) {
            Some(J::Num(n)) if *n >= 0.0 && n.fract() == 0.0 && *n <= 0x10_FFFF as f64 * 2.0 => {
                Some(*n as u64)
            }
            _ => None,
        }
    };
    if num("rangeCount") != Some(WORD_RANGE_COUNT as u64)
        || num("codepointCount") != Some(WORD_CODEPOINT_COUNT)
    {
        return Err("rangeCount/codepointCount 锚不符".into());
    }
    let sha = doc.get("rangesSha256").map(J::as_str).unwrap_or("");
    if sha.len() != 64 || !sha.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err("rangesSha256 须为 64 位十六进制".into());
    }
    let Some(J::Arr(items)) = doc.get("ranges") else {
        return Err("ranges 须为数组".into());
    };
    if items.len() != WORD_RANGE_COUNT {
        return Err("ranges 区间数与锚不符".into());
    }
    let mut out: Vec<(u32, u32)> = Vec::with_capacity(items.len());
    let mut total: u64 = 0;
    for item in items {
        let J::Arr(pair) = item else {
            return Err("区间须为 [lo,hi] 数组".into());
        };
        let (Some(J::Num(lo)), Some(J::Num(hi))) = (pair.first(), pair.get(1)) else {
            return Err("区间端点须为数字".into());
        };
        if pair.len() != 2
            || lo.fract() != 0.0
            || hi.fract() != 0.0
            || *lo < 0.0
            || *hi > 0x10_FFFF as f64
            || lo > hi
        {
            return Err("区间端点非法".into());
        }
        let (lo, hi) = (*lo as u32, *hi as u32);
        if lo <= 0xDFFF && hi >= 0xD800 {
            return Err("区间不得含孤代理区".into());
        }
        if let Some(&(_, prev_hi)) = out.last() {
            // 严格升序、不重叠、不相邻 (相邻须已合并)
            if lo <= prev_hi + 1 {
                return Err("区间须严格升序且不相邻".into());
            }
        }
        total += (hi - lo + 1) as u64;
        out.push((lo, hi));
    }
    if total != WORD_CODEPOINT_COUNT {
        return Err("区间码点总数与锚不符".into());
    }
    Ok(out)
}

fn word_ranges() -> &'static [(u32, u32)] {
    static RANGES: std::sync::OnceLock<Vec<(u32, u32)>> = std::sync::OnceLock::new();
    RANGES.get_or_init(|| {
        parse_word_ranges().expect("冻结 word 码点表 shared/orca-artifact-word-ranges.json 损坏")
    })
}

fn is_word_char(c: char) -> bool {
    let cp = c as u32;
    word_ranges()
        .binary_search_by(|&(lo, hi)| {
            if cp < lo {
                std::cmp::Ordering::Greater
            } else if cp > hi {
                std::cmp::Ordering::Less
            } else {
                std::cmp::Ordering::Equal
            }
        })
        .is_ok()
}

/// 文件名判定: 全串 [\w-]{1,80}\.([A-Za-z0-9]{1,16}),
/// 扩展名小写后须在 attachments 内。茎部不含 '.' 故恰一个点。
pub fn valid_attachment_name(name: &str, attachments: &[String]) -> bool {
    let mut parts = name.split('.');
    let (Some(stem), Some(ext), None) = (parts.next(), parts.next(), parts.next()) else {
        return false;
    };
    let stem_len = stem.chars().count();
    if !(1..=80).contains(&stem_len)
        || !stem.chars().all(|c| c == '-' || is_word_char(c))
    {
        return false;
    }
    let ext_len = ext.chars().count();
    if !(1..=16).contains(&ext_len) || !ext.bytes().all(|b| b.is_ascii_alphanumeric()) {
        return false;
    }
    let lowered = ext.to_ascii_lowercase();
    attachments.iter().any(|x| x == &lowered)
}

/// CLI: stdin JSON {policy:<策略对象>, names:[<文件名>, ...]}
/// stdout JSON {ok:true, attachmentExtensions, textPreviewExtensions,
/// valid:[bool...]} exit 0; 策略不合法 {ok:false,code:"policy-invalid",
/// error} exit 1; 输入畸形 {ok:false,code:"malformed",error} exit 2。
pub fn artifact_check_stdin_cli() -> ExitCode {
    let malformed = |msg: &str| -> ExitCode {
        let out = obj(vec![
            ("ok", J::Bool(false)),
            ("code", s("malformed")),
            ("error", s(&format!("输入畸形: {msg}"))),
        ]);
        println!("{}", to_string(&out));
        ExitCode::from(2)
    };
    use std::io::Read as _;
    let mut text = String::new();
    if std::io::stdin().read_to_string(&mut text).is_err() {
        return malformed("stdin 不是合法 UTF-8");
    }
    let doc = match parse(&text) {
        Ok(v) => v,
        Err(e) => return malformed(&format!("JSON 解析失败: {e}")),
    };
    if !matches!(doc, J::Obj(_)) {
        return malformed("顶层须为对象");
    }
    let Some(policy) = doc.get("policy") else {
        return malformed("policy 缺失");
    };
    let names: Vec<J> = match doc.get("names") {
        Some(J::Arr(items)) => items.clone(),
        _ => return malformed("names 须为数组"),
    };
    let (attachments, previews) = match validate_policy(policy) {
        Ok(v) => v,
        Err(e) => {
            let out = obj(vec![
                ("ok", J::Bool(false)),
                ("code", s("policy-invalid")),
                ("error", s(e)),
            ]);
            println!("{}", to_string(&out));
            return ExitCode::from(1);
        }
    };
    let valid: Vec<J> = names
        .iter()
        .map(|n| match n {
            J::Str(name) => J::Bool(valid_attachment_name(name, &attachments)),
            _ => J::Bool(false),
        })
        .collect();
    let to_arr = |list: &[String]| J::Arr(list.iter().map(|x| s(x)).collect());
    let out = obj(vec![
        ("ok", J::Bool(true)),
        ("attachmentExtensions", to_arr(&attachments)),
        ("textPreviewExtensions", to_arr(&previews)),
        ("valid", J::Arr(valid)),
    ]);
    println!("{}", to_string(&out));
    ExitCode::from(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn policy() -> J {
        parse(
            r#"{"attachmentExtensions":["pdf","png","jpg","jpeg","md","txt","json"],
                "textPreviewExtensions":["md","txt","json"]}"#,
        )
        .unwrap()
    }

    #[test]
    fn policy_ok_and_name_rules() {
        let (att, prev) = validate_policy(&policy()).unwrap();
        assert_eq!(att.len(), 7);
        assert_eq!(prev.len(), 3);
        for good in ["summary.JSON", "report.PDF", "a-b_c.txt", "报告.md", "x.r"] {
            // x.r: r 不在策略内, 应为假; 单独断言防误读
            let expect = good != "x.r";
            assert_eq!(valid_attachment_name(good, &att), expect, "{good}");
        }
        for bad in [
            "payload.zip",
            "../summary.json",
            "a/b.txt",
            ".txt",
            "a.",
            "a..txt",
            "a.txt ",
            " a.txt",
            "a.t xt",
            "a.abcdefg1234567890", // 扩展名 17 字符
            "",
            "noext",
            "a.txt\n",
            "😀.txt",
            "e\u{301}.txt", // 组合记号非 \w
        ] {
            assert!(!valid_attachment_name(bad, &att), "{bad:?}");
        }
        let stem80 = format!("{}.txt", "a".repeat(80));
        let stem81 = format!("{}.txt", "a".repeat(81));
        assert!(valid_attachment_name(&stem80, &att));
        assert!(!valid_attachment_name(&stem81, &att));
        let stem80_cjk = format!("{}.txt", "报".repeat(80));
        assert!(valid_attachment_name(&stem80_cjk, &att));
    }

    #[test]
    fn frozen_word_ranges_anchor_and_probes() {
        let ranges = word_ranges();
        assert_eq!(ranges.len(), WORD_RANGE_COUNT);
        assert_eq!(
            ranges.iter().map(|&(lo, hi)| (hi - lo + 1) as u64).sum::<u64>(),
            WORD_CODEPOINT_COUNT
        );
        // 高端审查 F4 分叉探针: Unicode 15 已分配, 冻结表内两侧同放
        for cp in [0x319CC_u32, 0x31A31, 0x5F, 0x62A5] {
            assert!(is_word_char(char::from_u32(cp).unwrap()), "U+{cp:04X}");
        }
        for cp in [0x301_u32, 0x1F600, 0x2D, 0x20, 0x2E] {
            assert!(!is_word_char(char::from_u32(cp).unwrap()), "U+{cp:04X}");
        }
        let (att, _) = validate_policy(&policy()).unwrap();
        assert!(valid_attachment_name("\u{319CC}.txt", &att));
        assert!(valid_attachment_name("\u{31A31}.txt", &att));
    }

    #[test]
    fn policy_rejections_match_python_messages() {
        let cases: &[(&str, &str)] = &[
            (r#"[]"#, ERR_SCHEMA),
            (r#"{"attachmentExtensions":["pdf"]}"#, ERR_SCHEMA),
            (
                r#"{"attachmentExtensions":["pdf","png","jpg","jpeg","md","txt"],"textPreviewExtensions":["md","txt"],"extra":[]}"#,
                ERR_SCHEMA,
            ),
            (
                r#"{"attachmentExtensions":[],"textPreviewExtensions":["md","txt"]}"#,
                ERR_VALUES,
            ),
            (
                r#"{"attachmentExtensions":["pdf","pdf","png","jpg","jpeg","md","txt"],"textPreviewExtensions":["md","txt"]}"#,
                ERR_VALUES,
            ),
            (
                r#"{"attachmentExtensions":["PDF","png","jpg","jpeg","md","txt"],"textPreviewExtensions":["md","txt"]}"#,
                ERR_VALUES,
            ),
            (
                r#"{"attachmentExtensions":["pdf","png","jpg","jpeg","md","txt",1],"textPreviewExtensions":["md","txt"]}"#,
                ERR_VALUES,
            ),
            (
                r#"{"attachmentExtensions":["pdf","png","jpg","jpeg","md"],"textPreviewExtensions":["md","txt"]}"#,
                ERR_FORMATS,
            ),
            (
                r#"{"attachmentExtensions":["pdf","png","jpg","jpeg","md","txt"],"textPreviewExtensions":["md","zip"]}"#,
                ERR_FORMATS,
            ),
            (
                r#"{"attachmentExtensions":["pdf","png","jpg","jpeg","md","txt"],"textPreviewExtensions":["md"]}"#,
                ERR_FORMATS,
            ),
        ];
        for (doc, err) in cases {
            assert_eq!(validate_policy(&parse(doc).unwrap()), Err(*err), "{doc}");
        }
    }
}
