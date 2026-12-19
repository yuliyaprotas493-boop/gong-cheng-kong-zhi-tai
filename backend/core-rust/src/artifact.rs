// artifact.rs: 附件文件名策略纯判定 (console-core artifact-check --stdin,
// 加速并行路2-A, 零依赖, 不碰文件/时钟/网络)。
//
// 生产单判定: Python artifact_policy.py 只做事实提取 (读
// shared/orca-artifact-policy.json 并 json 解析、组装待判文件名),
// 策略 schema/取值/必需格式校验与 valid_attachment_name 判定唯一
// 来源本模块; Python 原判定仅供 ARTIFACT_RUST_CHECK=0 回滚
// (降级非等价明标) 与矩阵对照。二进制缺失/超时/畸形时 Python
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
//     (长度按 Unicode 字符数; 此处 \w = '_' 或
//     (Rust alphanumeric 减下方 NOT_PYTHON_WORD 例外表),
//     与 Python re \w 全码点矩阵对照零不一致,
//     矩阵 scripts/matrix-artifact-policy.py, 锚 Python 3.12
//     Unicode 15.0, 升级 Python/Rust 必重跑全量),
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

/// Rust is_alphanumeric 为真但 Python re \\w 为假的码点区间
/// (Other_Alphabetic 组合记号 + Unicode 版本差新分配码点; 全码点
/// 矩阵实测 24004 码点/324 区间, Python 3.12 Unicode 15.0 口径)。
/// 判定表同源: 锚 Python 3.12 / Unicode 15.0; 升级 Python 或
/// Rust 必重跑仓内矩阵 scripts/matrix-artifact-policy.py 全量
/// 复核本表 (CI 跑 --quick 抽样守卫), 不得手改。
static NOT_PYTHON_WORD: &[(u32, u32)] = &[
    (837,837), (867,879), (1368,1368), (1419,1420), (1456,1469), (1471,1471),
    (1473,1474), (1476,1477), (1479,1481), (1552,1562), (1611,1623), (1625,1631),
    (1648,1648), (1750,1756), (1761,1764), (1767,1768), (1773,1773), (1809,1809),
    (1840,1855), (1958,1968), (2070,2071), (2075,2083), (2085,2087), (2089,2092),
    (2191,2191), (2199,2199), (2260,2271), (2275,2281), (2288,2307), (2362,2363),
    (2366,2380), (2382,2383), (2389,2391), (2402,2403), (2433,2435), (2494,2500),
    (2503,2504), (2507,2508), (2519,2519), (2530,2531), (2561,2563), (2622,2626),
    (2631,2632), (2635,2636), (2641,2641), (2672,2673), (2677,2677), (2689,2691),
    (2750,2757), (2759,2761), (2763,2764), (2786,2787), (2810,2812), (2817,2819),
    (2878,2884), (2887,2888), (2891,2892), (2902,2903), (2914,2915), (2946,2946),
    (3006,3010), (3014,3016), (3018,3020), (3031,3031), (3072,3076), (3134,3140),
    (3142,3144), (3146,3148), (3157,3158), (3164,3164), (3170,3171), (3201,3203),
    (3262,3268), (3270,3272), (3274,3276), (3285,3286), (3292,3292), (3298,3299),
    (3315,3315), (3328,3331), (3390,3396), (3398,3400), (3402,3404), (3415,3415),
    (3426,3427), (3457,3459), (3535,3540), (3542,3542), (3544,3551), (3570,3571),
    (3633,3633), (3636,3642), (3661,3661), (3761,3761), (3764,3769), (3771,3772),
    (3789,3789), (3953,3971), (3981,3991), (3993,4028), (4139,4150), (4152,4152),
    (4155,4158), (4182,4185), (4190,4192), (4194,4196), (4199,4205), (4209,4212),
    (4226,4237), (4239,4239), (4250,4253), (5906,5907), (5938,5939), (5970,5971),
    (6002,6003), (6070,6088), (6277,6278), (6313,6313), (6432,6443), (6448,6456),
    (6679,6683), (6741,6750), (6753,6772), (6847,6848), (6860,6862), (6912,6916),
    (6965,6979), (7040,7042), (7073,7081), (7084,7085), (7143,7153), (7204,7222),
    (7305,7306), (7635,7668), (8335,8335), (8349,8351), (9398,9449), (11744,11775),
    (42612,42619), (42654,42655), (42955,42959), (42962,42962), (42964,42964), (42970,42973),
    (42978,42978), (42993,42993), (43010,43010), (43019,43019), (43043,43047), (43136,43137),
    (43188,43203), (43205,43205), (43263,43263), (43302,43306), (43335,43346), (43392,43395),
    (43444,43455), (43493,43493), (43561,43574), (43587,43587), (43596,43597), (43643,43645),
    (43696,43696), (43698,43700), (43703,43704), (43710,43710), (43755,43759), (43765,43765),
    (43884,43885), (44003,44010), (64286,64286), (66422,66426), (67008,67059), (67515,67519),
    (67904,67929), (68097,68099), (68101,68102), (68108,68111), (68900,68903), (68928,68965),
    (68969,68969), (68975,68997), (69291,69292), (69314,69319), (69323,69325), (69337,69358),
    (69363,69363), (69365,69365), (69367,69368), (69370,69372), (69632,69634), (69688,69701),
    (69747,69748), (69760,69762), (69808,69816), (69826,69826), (69888,69890), (69927,69938),
    (69957,69958), (70016,70018), (70067,70079), (70094,70095), (70188,70196), (70199,70199),
    (70206,70206), (70209,70209), (70367,70376), (70400,70403), (70462,70468), (70471,70472),
    (70475,70476), (70487,70487), (70498,70499), (70528,70537), (70539,70539), (70542,70542),
    (70544,70581), (70583,70592), (70594,70594), (70597,70597), (70599,70602), (70604,70605),
    (70609,70609), (70611,70611), (70709,70721), (70723,70725), (70832,70849), (71087,71093),
    (71096,71102), (71132,71133), (71216,71230), (71232,71232), (71339,71349), (71376,71395),
    (71453,71466), (71724,71736), (71984,71989), (71991,71992), (71995,71996), (72000,72000),
    (72002,72002), (72145,72151), (72154,72159), (72164,72164), (72193,72202), (72245,72249),
    (72251,72254), (72273,72283), (72330,72343), (72458,72458), (72544,72551), (72640,72672),
    (72688,72697), (72751,72758), (72760,72766), (72850,72871), (72873,72886), (73009,73014),
    (73018,73018), (73020,73021), (73023,73025), (73027,73027), (73031,73031), (73098,73102),
    (73104,73105), (73107,73110), (73136,73179), (73184,73193), (73200,73201), (73459,73462),
    (73472,73473), (73475,73475), (73524,73530), (73534,73536), (74863,74863), (74869,74879),
    (75088,75398), (78944,82938), (90368,90414), (90416,90425), (93504,93548), (93552,93561),
    (93856,93880), (93883,93907), (94031,94031), (94033,94087), (94095,94098), (94192,94198),
    (100344,100351), (101590,101594), (101631,101631), (101641,101664), (101760,101874), (101888,102801),
    (102816,102866), (110883,110888), (110952,110952), (113822,113822), (118000,118009), (120486,120486),
    (122655,122660), (122667,122753), (122768,122774), (122829,122886), (122888,122904), (122907,122913),
    (122915,122916), (122918,122922), (123023,123023), (124368,124397), (124400,124410), (124608,124638),
    (124640,124661), (124670,124671), (125255,125255), (127280,127305), (127312,127337), (127344,127369),
    (177978,177983), (178206,178206), (183970,183981), (191472,192093), (205744,210041), (249856,261183),
];

fn is_word_char(c: char) -> bool {
    if c == '_' {
        return true;
    }
    if !c.is_alphanumeric() {
        return false;
    }
    let cp = c as u32;
    NOT_PYTHON_WORD
        .binary_search_by(|&(lo, hi)| {
            if cp < lo {
                std::cmp::Ordering::Greater
            } else if cp > hi {
                std::cmp::Ordering::Less
            } else {
                std::cmp::Ordering::Equal
            }
        })
        .is_err()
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
