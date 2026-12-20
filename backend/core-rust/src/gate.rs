// gate.rs: 推仓闸门全量判定 (Rust接线批1, 2026-12-19 工部施工)
// 与 scripts/gate-push-scan.py 旧 Python 版同口径四类:
//   本机路径 / 真实快照 / 私人项目名 / 财政细则 (配置分层、git 清单、
//   自豁免只豁免规则字面量不豁免外接真名、显式配置坏退2 不假绿)。
// Rust 增补 (差异明标, 均为加严不放宽):
//   5. 运行态路径硬规则 (gate 防复发, 刑部条件2, 2026-12-19): 清单/
//      确切上传集含运行态路径一律命中、不看内容 (干净快照/demo 声明/
//      占位日期都不救), 与 Python 薄壳 runtime_path_rule 同表:
//      backend/data/** 与 public/** (.gitkeep 除外, 任意扩展名/子目录)、
//      backend/hud/quota.json、backend/orca/quota.json、
//      backend/hud/messages.jsonl、backend/platform-points/points-live.json、
//      *-live.json (2026-12-19 稳定收口条件1; 样例 -live.example.json 除外)、
//      *.db/*.db-wal/*.db-shm/*.sqlite/*.sqlite3、.env/.env.*
//      (.env.example 除外)。只认清单路径, 行内提及不拦
//      (scan::is_live_snapshot_path 行内规则不变)。
//   6. 密钥形状: 复用 scan::scan_line 的密钥类, 只报类别行号不回显原文。
//      刑部返工 (2026-12-19 条件1) 堵豁免三洞: 夹具 (test_*/ *_test.* /
//      *.example.* / examples/) 对高置信格式 (sk 令牌/AWS 访问键/
//      私钥头/GitHub 令牌/加密密文/Bearer 长令牌) 仍拦截, 仅命中令牌
//      本身含明显占位标记 (example/fake/dummy 等白名单词, 只查令牌
//      文本、不查整行: 同行注释/变量名含 fake/sample/example 不降
//      告警, 刑部复审二次返工) 才降告警; 通用形状只剩密码赋值夹具
//      降告警明标 (本仓夹具假口令取舍, 复审裁定可留)、非夹具拦截。
//      自豁免文件仍扫密钥+本机
//      路径, 规则字面量走精确白名单 (SELF_EXEMPT_LITERAL_WHITELIST,
//      只放行整段相等的字面量, 真路径/真密钥照拦)。大文件 (>8MB)
//      不静默跳过: 全文扫 (上限 64MB, 超限拦截明标), 二进制 lossy
//      解码照扫, 读失败拦截 (fail-closed)。
//   7. 备份文件入仓硬拦: *.bak/*.orig/*~/*.swp 在清单即拦 (旧版只扫
//      内容; 备份文件本不该入公开仓, 按 fail-closed 加严)。
//   8. 私人名单形状校验 (加速前端17, 前端16刑部条件2+条件1代码层):
//      显式层 (GATE_SCAN_PRIVATE_CONF / --config) private_names 缺键/
//      非数组/空数组/含非字符串/空字符串/首尾空白条目/模板占位条目
//      一律配置错误退2, 不再静默忽略假绿; 仓内可选层缺键/空数组仍
//      合法 (随仓发布不落真名), 但形状错同样退2 不静默丢弃。校验
//      只报条目序号与原因类别, 不回显条目内容 (防真名进日志)。
//      与 Python 回滚 load_conf 同口径, 改一处必须同步另一处。
// fail-closed: 读失败/配置坏/git 与遍历都失败 -> 非0 拒绝放行。

use crate::scan;
use crate::{parse, J};
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Debug, Clone)]
pub struct GateHit {
    pub file: String,
    pub line: usize,
    pub category: &'static str,
    pub rule: String,
    pub snippet: String,
}

pub struct Conf {
    pub private_names: Vec<String>,
    pub placeholder_path_users: Vec<String>,
    pub placeholder_bracket_words: Vec<String>,
    pub snapshot_placeholder_dates: Vec<String>,
    pub self_exempt: Vec<String>,
}

fn default_conf() -> Conf {
    Conf {
        private_names: vec!["demo_private_a".into(), "demo_private_b".into()],
        // someone/x 为通用假用户段 (夹具与文档示例惯用), 与 demo 同级占位;
        // 真用户名不等于这两词, 照拦 (同步上传准备2 gate51 处置)。
        placeholder_path_users: ["demo", "user", "example", "examples", "sample", "samples", "test", "someone", "x"]
            .iter().map(|s| s.to_string()).collect(),
        // 尖/方括号内通用占位词 (返工: 括号内非占位词=真名伪装照拦);
        // 只认括号内, 裸段同名 (如 name) 不因此放行。三处同表:
        // gate.rs 默认 / gate-push-scan.py DEFAULT_CONF / conf.json。
        placeholder_bracket_words: ["user", "username", "user-name", "user_name",
            "name", "your", "your-name", "your_name", "your-username",
            "your_username", "placeholder", "id", "slug"]
            .iter().map(|s| s.to_string()).collect(),
        snapshot_placeholder_dates: vec!["2026-01-01".into(), "1970-01-01".into()],
        self_exempt: [
            "scripts/gate-push-scan.py",
            "scripts/gate-dispatch.py",
            "scripts/gate-complete.py",
            "scripts/gate-scan.conf.json",
            "backend/core-rust/src/gate.rs",
        ].iter().map(|s| s.to_string()).collect(),
    }
}

fn str_list(v: Option<&J>) -> Option<Vec<String>> {
    match v {
        Some(J::Arr(a)) => Some(a.iter().filter_map(|x| match x {
            J::Str(s) => Some(s.clone()),
            _ => None,
        }).collect()),
        _ => None,
    }
}

/// 模板占位条目判定 (加速前端17): 只认模板占位特有的双片段组合,
/// 不抄占位原文整句; 单含「占位」/「真实」/example 等词的真名不误伤。
/// 与 Python _is_placeholder_name 同口径。
fn is_placeholder_name(s: &str) -> bool {
    (s.contains("替换为真实") && s.contains("占位"))
        || s.contains("勿原样当真实配置")
}

/// private_names 形状校验 (加速前端17, 前端16刑部条件2): 显式层
/// (required) 缺键/非数组/空数组一律 Err; 可选层缺键/空数组合法
/// 返回空。任一层条目非字符串/空字符串/首尾空白/模板占位一律 Err。
/// 错误只带序号与原因类别, 不回显条目内容。与 Python 同口径。
fn validate_private_names(data: &J, required: bool) -> Result<Vec<String>, String> {
    let arr = match data.get("private_names") {
        None if required => {
            return Err("显式配置缺 private_names 键 (私人名单未带扫)".into());
        }
        None => return Ok(Vec::new()),
        Some(J::Arr(a)) => a,
        Some(_) => {
            return Err("private_names 不是字符串数组 (写成单个字符串等形状会被静默忽略, 已改退2)".into());
        }
    };
    if required && arr.is_empty() {
        return Err("显式配置 private_names 为空数组 (等于未带扫私人名单)".into());
    }
    let mut names = Vec::with_capacity(arr.len());
    for (i, item) in arr.iter().enumerate() {
        let s = match item {
            J::Str(s) => s,
            _ => return Err(format!("private_names 第 {} 条不是字符串", i + 1)),
        };
        if s.is_empty() {
            return Err(format!("private_names 第 {} 条是空字符串 (空串会全拦)", i + 1));
        }
        if s.chars().next().is_some_and(|c| c.is_whitespace())
            || s.chars().last().is_some_and(|c| c.is_whitespace()) {
            return Err(format!(
                "private_names 第 {} 条首尾带空白 (复制粘贴残留会漏扫, 请删空白)", i + 1));
        }
        if is_placeholder_name(s) {
            return Err(format!(
                "private_names 第 {} 条仍是模板占位条目 (须替换为真实名单或删除)", i + 1));
        }
        names.push(s.clone());
    }
    Ok(names)
}

/// 配置分层合并 (并集)。required 层缺失/坏 -> Err (退2, 不假绿)。
pub fn load_conf(layers: &[(PathBuf, bool)]) -> Result<(Conf, Vec<String>, BTreeSet<String>), String> {
    let mut conf = default_conf();
    let mut loaded = Vec::new();
    let mut external = BTreeSet::new();
    for (path, required) in layers {
        if !path.is_file() {
            if *required {
                return Err(format!("指定的配置文件不存在：{}", path.display()));
            }
            continue;
        }
        let text = match std::fs::read_to_string(path) {
            Ok(t) => t,
            Err(e) => {
                if *required { return Err(format!("配置文件解析失败：{}（{e}）", path.display())); }
                continue;
            }
        };
        let data = match parse(&text) {
            Ok(d) => d,
            Err(e) => {
                if *required { return Err(format!("配置文件解析失败：{}（{e}）", path.display())); }
                continue;
            }
        };
        if !matches!(data, J::Obj(_)) {
            if *required { return Err(format!("配置文件不是 JSON 对象：{}", path.display())); }
            continue;
        }
        // private_names 先形状校验 (加速前端17): 形状错退2 不静默忽略,
        // 校验过的条目才入外接计数与名单并集 (计数不再逐字/丢弃误报)。
        let names = match validate_private_names(&data, *required) {
            Ok(n) => n,
            Err(e) => {
                return Err(format!("配置文件 private_names 形状错误：{}（{e}）", path.display()));
            }
        };
        for n in &names { external.insert(n.clone()); }
        {
            let mut set: BTreeSet<String> = conf.private_names.iter().cloned().collect();
            set.extend(names);
            conf.private_names = set.into_iter().collect();
        }
        let merge = |dst: &mut Vec<String>, key: &str| {
            if let Some(vals) = str_list(data.get(key)) {
                let mut set: BTreeSet<String> = dst.iter().cloned().collect();
                set.extend(vals);
                *dst = set.into_iter().collect();
            }
        };
        merge(&mut conf.placeholder_path_users, "placeholder_path_users");
        merge(&mut conf.placeholder_bracket_words, "placeholder_bracket_words");
        merge(&mut conf.snapshot_placeholder_dates, "snapshot_placeholder_dates");
        merge(&mut conf.self_exempt, "self_exempt");
        loaded.push(path.file_name().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default());
    }
    Ok((conf, loaded, external))
}

/// git 会带走的内容: 已跟踪 + 未跟踪未忽略; 无 git 时遍历 (跳 SKIP_DIRS)。
pub fn list_scanned_files(root: &Path) -> Vec<String> {
    let mut files: Vec<String> = Vec::new();
    let mut seen = BTreeSet::new();
    let git_ok = (|| -> Option<()> {
        for args in [&["ls-files", "-z"][..], &["ls-files", "--others", "--exclude-standard", "-z"][..]] {
            let out = Command::new("git").arg("-C").arg(root).args(args).output().ok()?;
            if !out.status.success() { return None; }
            for rel in out.stdout.split(|b| *b == 0) {
                if rel.is_empty() { continue; }
                let rel = String::from_utf8_lossy(rel).into_owned();
                if !seen.contains(&rel) && root.join(&rel).is_file() {
                    seen.insert(rel.clone());
                    files.push(rel);
                }
            }
        }
        Some(())
    })();
    if git_ok.is_none() {
        files.clear();
        // 迭代遍历 + 已访目录规范路径去重: 符号链接环不许递归爆栈/重复扫,
        // 深目录不靠调用栈; 覆盖面与原递归一致 (链接目录仍跟随一次)。
        let mut stack: Vec<std::path::PathBuf> = vec![root.to_path_buf()];
        let mut visited: BTreeSet<std::path::PathBuf> = BTreeSet::new();
        while let Some(dir) = stack.pop() {
            if let Ok(canon) = std::fs::canonicalize(&dir) {
                if !visited.insert(canon) { continue; }
            }
            let Ok(rd) = std::fs::read_dir(&dir) else { continue };
            for e in rd.flatten() {
                let p = e.path();
                let rel = p.strip_prefix(root).unwrap_or(&p).to_string_lossy().replace('\\', "/");
                if p.is_dir() {
                    let name = e.file_name().to_string_lossy().into_owned();
                    if [".git", "node_modules", "dist", "__pycache__", ".venv", "target", ".cache", "build"]
                        .contains(&name.as_str()) { continue; }
                    stack.push(p);
                } else if p.is_file() {
                    files.push(rel);
                }
            }
        }
    }
    files.sort();
    files
}

fn clip(line: &str) -> String {
    line.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(90).collect()
}

// ---- 本机路径: /home/ /root/ /Users/ 或盘符 Users, 捕获用户段 ----
/// 本机路径全部匹配: (整段字面量, 用户段小写)。自豁免精确白名单按
/// 整段相等放行, 故须回带字面量原文 (如规则示例段), 真用户段不相等照拦。
fn local_path_matches(line: &str) -> Vec<(String, String, usize, usize)> {
    let b = line.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i < b.len() {
        if !line.is_char_boundary(i) { i += 1; continue; }
        let mut seg_start: Option<usize> = None;
        for pat in ["/home/", "/root/", "/Users/"] {
            if line[i..].starts_with(pat) { seg_start = Some(i + pat.len()); break; }
        }
        if seg_start.is_none() && i + 2 < b.len() && b[i].is_ascii_alphabetic() && b[i + 1] == b':' {
            // 盘符 Users 路径, 裸写法与 JSON 转义写法 (1-2 个反斜杠)
            let mut j = i + 2;
            let mut slashes = 0;
            while j < b.len() && b[j] == b'\\' && slashes < 2 { j += 1; slashes += 1; }
            if slashes >= 1 && line[j..].starts_with("Users") {
                let mut k = j + 5;
                let mut s2 = 0;
                while k < b.len() && b[k] == b'\\' && s2 < 2 { k += 1; s2 += 1; }
                if s2 >= 1 { seg_start = Some(k); }
            }
        }
        if let Some(st) = seg_start {
            let mut e = st;
            while e < b.len() && (b[e].is_ascii_alphanumeric() || matches!(b[e], b'.' | b'_' | b'-')) { e += 1; }
            out.push((line[i..e].to_string(), line[st..e].to_ascii_lowercase(), i, e));
            i = e.max(i + 1);
            continue;
        }
        i += 1;
    }
    out
}

/// 本机路径逐匹配分类 (同步上传准备2 gate51 处置 + 刑部 conditional
/// 返工闭伪装4形, 精确上下文):
/// Error=真用户段照拦, 含伪装形: 空段后斜杠/空格接真段 (双斜杠真
/// 路径等价)、尖/方括号内非占位词 (真名套括号)、闭括号后真路径
/// (URL 片段界含闭括号, 不被网址吞); Warn=无真段的模式提及降告警
/// 明标 (脱敏正则字面量、尖括号占位词、裸根提及、夹具假段 secret、
/// URL 路径非占位段不静默); Skip=占位段。同行任一 Error 即整行
/// 拦截, Warn 不掩盖真段。
#[derive(PartialEq)]
enum PathClass { Skip, Warn(&'static str), Error(bool) }

fn word_prefix(s: &str) -> &str {
    let e = s.find(|c: char| !(c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-')))
        .unwrap_or(s.len());
    &s[..e]
}

fn is_placeholder_word(w: &str, placeholders: &BTreeSet<String>,
                       bracket: &BTreeSet<String>) -> bool {
    let low = w.to_ascii_lowercase();
    placeholders.contains(&low) || bracket.contains(&low)
}

/// 括号内容判定: true=真名伪装照拦, false=占位/模式降
/// 告警。尖括号内按词元全占位才降告警 (混真名照拦); 方括号纯词
/// 非占位照拦, 字符类/转义/范围/省略号形是正则模式降告警。
fn bracket_is_real_name(content: &str, angle: bool,
                        placeholders: &BTreeSet<String>,
                        bracket: &BTreeSet<String>) -> bool {
    let c = content.trim();
    if c.is_empty() { return false; }
    if angle {
        let toks: Vec<&str> = c.split(|ch: char| !(ch.is_ascii_alphanumeric()
            || matches!(ch, '.' | '_' | '-'))).filter(|t| !t.is_empty()).collect();
        return !toks.is_empty()
            && !toks.iter().all(|t| is_placeholder_word(t, placeholders, bracket));
    }
    // 方括号: 正则字符类形 (否定/转义/类内斜杠空白/元字符/省略号/
    // 单字范围如 a-z、a-zA-Z) 降告警; 纯词非占位照拦
    if c.starts_with('.') || c.chars().any(|ch| matches!(ch,
        '^' | '\\' | '/' | '$' | '*' | '+' | '?' | '|' | '(' | ')' | '{' | '}')
        || ch.is_whitespace()) { return false; }
    let b = c.as_bytes();
    let is_range_class = b.len() % 3 == 0 && (0..b.len()).step_by(3)
        .all(|i| b[i].is_ascii_alphanumeric() && b[i + 1] == b'-'
             && b[i + 2].is_ascii_alphanumeric());
    if is_range_class { return false; }
    if c.chars().all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '.' | '_' | '-'))
        && c.chars().next().is_some_and(|ch| ch.is_ascii_alphanumeric()) {
        return !is_placeholder_word(c, placeholders, bracket);
    }
    false
}

fn classify_local_path(line: &str, seg: &str, start: usize, end: usize,
                       placeholders: &BTreeSet<String>,
                       bracket: &BTreeSet<String>, fixture: bool) -> PathClass {
    if !seg.is_empty() && placeholders.contains(seg) { return PathClass::Skip; }
    // URL 上下文: 匹配前同一片段含 :// 即网址路径段; 片段界含闭括号
    // (返工: 闭括号后的真路径不再被前面的网址吞掉)
    let before = &line[..start];
    let span_start = before.rfind(|c: char| c.is_whitespace()
        || matches!(c, '"' | '\'' | '`' | '(' | '[' | '<' | ')' | ']' | '}' | '>'))
        .map(|i| i + before[i..].chars().next().unwrap().len_utf8()).unwrap_or(0);
    if before[span_start..].contains("://") {
        // URL 内非占位段降告警明标不静默 (返工); 占位段已在上方 Skip
        return PathClass::Warn("URL 路径含非占位段降告警明标（网址路径非本机路径）");
    }
    if seg.is_empty() {
        let rest = &line[end..];
        // 空段后斜杠接真段: 双斜杠等价真路径照拦; 接占位段降告警
        let after_slashes = rest.trim_start_matches(['/', '\\']);
        if after_slashes.len() < rest.len() {
            let w = word_prefix(after_slashes);
            if !w.is_empty() && !is_placeholder_word(w, placeholders, bracket) {
                return PathClass::Error(true);
            }
            return PathClass::Warn("裸本机路径根提及（无真用户段）降告警明标");
        }
        // 空段后空格接真段再接斜杠照拦 (空格伪装)
        if rest.starts_with([' ', '\t']) {
            let t = rest.trim_start_matches([' ', '\t']);
            let w = word_prefix(t);
            if !w.is_empty() && t[w.len()..].starts_with(['/', '\\'])
                && !is_placeholder_word(w, placeholders, bracket) {
                return PathClass::Error(true);
            }
            return PathClass::Warn("裸本机路径根提及（无真用户段）降告警明标");
        }
        if let Some(inner) = rest.strip_prefix('<') {
            let content = inner.split(['>', '/', '\\', ' ', '\t', '"', '\''])
                .next().unwrap_or("");
            // 尖括号内可含空格词组: 有闭括号时取整段内容判定
            let content = match inner.find('>') {
                Some(i) => &inner[..i],
                None => content,
            };
            if bracket_is_real_name(content, true, placeholders, bracket) {
                return PathClass::Error(true);
            }
            return PathClass::Warn("尖括号占位段提及（无真用户段）降告警明标");
        }
        if let Some(inner) = rest.strip_prefix('[') {
            let content = match inner.find(']') {
                Some(i) => &inner[..i],
                None => inner.split(['/', '\\', ' ', '\t', '"', '\''])
                    .next().unwrap_or(""),
            };
            if bracket_is_real_name(content, false, placeholders, bracket) {
                return PathClass::Error(true);
            }
            return PathClass::Warn("脱敏正则字面量（无真用户段）降告警明标");
        }
        return PathClass::Warn("裸本机路径根提及（无真用户段）降告警明标");
    }
    if fixture && seg == "secret" {
        return PathClass::Warn("夹具假用户段 secret 降告警明标");
    }
    PathClass::Error(true)
}

/// 整行本机路径判定: 返回 (拦截规则, 告警规则), 至多各一。
fn local_path_verdict(line: &str, placeholders: &BTreeSet<String>,
                      bracket: &BTreeSet<String>, fixture: bool)
    -> (Option<String>, Option<&'static str>) {
    let mut warn = None;
    for (_token, seg, start, end) in local_path_matches(line) {
        match classify_local_path(line, &seg, start, end, placeholders, bracket, fixture) {
            PathClass::Skip => {}
            PathClass::Warn(r) => { if warn.is_none() { warn = Some(r); } }
            PathClass::Error(has_seg) => {
                return (Some(if has_seg { "真实用户目录段".into() } else { "裸本机路径根".into() }), None);
            }
        }
    }
    (None, warn)
}

/// GitHub 令牌正则字面量判定: 本行全部令牌前缀出现处都紧跟字符类 [
/// (如脱敏正则 github_pat_[A-Za-z..]{8,}) 才算模式字面量; 任一前缀
/// 后跟真令牌字符即不成立, 照拦。
fn github_pattern_literal_only(line: &str) -> bool {
    let mut seen = false;
    for pat in [concat!("gh", "p_"), concat!("gh", "o_"), concat!("github_", "pat_")] {
        let mut from = 0;
        while let Some(pos) = line[from..].find(pat) {
            seen = true;
            let after = from + pos + pat.len();
            // 前缀后紧跟非令牌字符 ([ 字符类、/ 枚举分隔、空白/引号)
            // 是模式提及不是令牌; 后跟令牌字符 (哪怕短) 照拦
            let next = line[after..].chars().next();
            if matches!(next, Some(c) if c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.')) {
                return false;
            }
            from = after;
        }
    }
    seen
}

/// 自豁免文件规则字面量精确白名单 (整段相等才放行): 闸门源码/自测
/// 夹具里的示例用户段与裸路径根。真用户名路径与此不相等, 照拦。
const SELF_EXEMPT_LITERAL_WHITELIST: &[&str] = &[
    "/home/", "/root/", "/Users/",
    "/home/demo", "/home/alice",
    "C:\\Users\\", "C:\\\\Users\\\\",
    "C:\\Users\\Bob", "C:\\\\Users\\\\Bob",
    "C:\\Users\\X", "C:\\\\Users\\\\X",
];

/// 高置信密钥格式 (夹具内也拦截, 含 Bearer 长令牌: 本仓 Bearer
/// 告警为 0, 移入高置信不新增误拦, 刑部复审二次返工); 只剩密码
/// 赋值是通用形状, 夹具内降告警明标 (假口令常见), 非夹具照拦。
fn is_high_confidence_secret(rule: &str) -> bool {
    matches!(rule, "sk-令牌" | "AWS访问键" | "私钥头" | "GitHub令牌" | "加密密文" | "Bearer令牌")
}

/// 明显占位标记: 只查命中令牌本身 (调用方传令牌文本, 不传整行),
/// 只认令牌里明写的假值词, 重复字符之类不算 (fail-closed 方向)。
/// 同行注释/变量名/邻近文本含 fake/sample/example 不得降告警。
fn has_placeholder_marker(token: &str) -> bool {
    let low = token.to_ascii_lowercase();
    ["example", "placeholder", "fake", "dummy", "sample", "changeme",
     "your-", "your_", "xxxx", "test-token", "test_token", "not-a-real",
     "not_real", "redacted"].iter().any(|m| low.contains(m))
}

/// 按规则从行内提取全部命中令牌文本 (只供占位标记判定, 不回显、
/// 不入报告)。提取不到返回空: 调用方 fail-closed 拦截不降告警。
fn secret_tokens(rule: &str, line: &str) -> Vec<String> {
    let b = line.as_bytes();
    let is_tok = |c: u8| c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_' | b'.');
    let mut out: Vec<String> = Vec::new();
    match rule {
        "sk-令牌" => {
            let mut i = 0;
            while i + 3 <= b.len() {
                if &b[i..i + 3] == b"sk-" && (i == 0 || !b[i - 1].is_ascii_alphanumeric()) {
                    let mut j = i + 3;
                    while j < b.len() && is_tok(b[j]) { j += 1; }
                    if j - (i + 3) >= 16 { out.push(line[i..j].to_string()); }
                    i = j.max(i + 3);
                } else { i += 1; }
            }
        }
        "AWS访问键" => {
            let is_aws = |c: u8| c.is_ascii_uppercase() || c.is_ascii_digit();
            let mut i = 0;
            while i + 20 <= b.len() {
                if (&b[i..i + 4] == b"AKIA" || &b[i..i + 4] == b"ASIA")
                    && (i == 0 || !is_aws(b[i - 1]))
                    && b[i + 4..i + 20].iter().all(|&c| is_aws(c))
                    && (i + 20 == b.len() || !is_aws(b[i + 20])) {
                    out.push(line[i..i + 20].to_string());
                    i += 20;
                } else { i += 1; }
            }
        }
        "私钥头" => {
            if let Some(pos) = line.find("-----BEGIN ") {
                if let Some(end) = line[pos..].find("PRIVATE KEY-----") {
                    out.push(line[pos..pos + end + "PRIVATE KEY-----".len()].to_string());
                }
            }
        }
        "GitHub令牌" => {
            for pat in [concat!("gh", "p_"), concat!("gh", "o_"), concat!("github_", "pat_")] {
                let mut from = 0;
                while let Some(pos) = line[from..].find(pat) {
                    let st = from + pos;
                    let mut j = st + pat.len();
                    while j < b.len() && is_tok(b[j]) { j += 1; }
                    out.push(line[st..j].to_string());
                    from = j.max(st + pat.len());
                }
            }
        }
        "加密密文" => {
            let pat = concat!("enc:", "v2:");
            let mut from = 0;
            while let Some(pos) = line[from..].find(pat) {
                let st = from + pos;
                let mut j = st + pat.len();
                while j < b.len() && !b[j].is_ascii_whitespace() { j += 1; }
                if j - (st + pat.len()) >= 8 { out.push(line[st..j].to_string()); }
                from = j.max(st + pat.len());
            }
        }
        "Bearer令牌" => {
            // 令牌 = Bearer 后长令牌本身 (不含 Bearer 一词)
            let low = line.to_ascii_lowercase();
            let mut from = 0;
            while let Some(pos) = low[from..].find("bearer ") {
                let mut st = from + pos + "bearer ".len();
                while st < b.len() && matches!(b[st], b' ' | b'\t') { st += 1; }
                let mut j = st;
                while j < b.len() && is_tok(b[j]) { j += 1; }
                if j - st >= 16 { out.push(line[st..j].to_string()); }
                from = j.max(from + pos + 7);
            }
        }
        _ => {}
    }
    out
}

/// 夹具高置信命中是否降告警: 该规则本行全部令牌本身都含占位
/// 标记才降; 任一真形令牌 (或提取不到令牌) 照拦。
fn fixture_placeholder_only(rule: &str, line: &str) -> bool {
    let tokens = secret_tokens(rule, line);
    !tokens.is_empty() && tokens.iter().all(|t| has_placeholder_marker(t))
}

fn is_gen_path(rel: &str) -> bool {
    let low = rel.to_ascii_lowercase();
    for ext in [".generated.ts", ".generated.tsx", ".generated.js", ".generated.jsx", ".generated.json", ".generated.py"] {
        if low.contains(ext) { return true; }
    }
    low.starts_with("generated/") || low.contains("/generated/")
}

/// 快照时间戳: 键 + ["'\s:：=]{0,8} + 20YY-MM-DD, 返回日期。
fn snap_time(line: &str) -> Option<String> {
    const KEYS: &[&str] = &["generatedAt", "generated_at", "capturedAt", "snapshotAt",
        "exportedAt", "\"updated\"", "采集时间", "生成时间", "快照时间"];
    let chars: Vec<char> = line.chars().collect();
    for key in KEYS {
        let mut from = 0;
        while let Some(pos) = line[from..].find(key) {
            let after = from + pos + key.len();
            // 跳过至多 8 个分隔字符
            let mut idx = line[..after].chars().count();
            let mut skipped = 0;
            while idx < chars.len() && skipped < 8
                && matches!(chars[idx], '"' | '\'' | ' ' | '\t' | ':' | '：' | '=') {
                idx += 1; skipped += 1;
            }
            let rest: String = chars[idx..].iter().collect();
            let rb = rest.as_bytes();
            if rb.len() >= 10 && &rb[0..2] == b"20" && rb[2].is_ascii_digit() && rb[3].is_ascii_digit()
                && rb[4] == b'-' && rb[5].is_ascii_digit() && rb[6].is_ascii_digit()
                && rb[7] == b'-' && rb[8].is_ascii_digit() && rb[9].is_ascii_digit() {
                return Some(rest[..10].to_string());
            }
            from = after;
        }
    }
    None
}

fn demo_false(line: &str) -> bool {
    let low = line.to_ascii_lowercase();
    // "demo"\s*:\s*false | demo\s*=\s*false | isdemo\s*[:=]\s*false
    for pat in ["\"demo\"", "demo", "isdemo"] {
        let mut from = 0;
        while let Some(pos) = low[from..].find(pat) {
            let rest = low[from + pos + pat.len()..].trim_start();
            if let Some(r2) = rest.strip_prefix(':').or_else(|| rest.strip_prefix('=')) {
                if r2.trim_start().starts_with("false") { return true; }
            }
            from += pos + pat.len();
        }
    }
    false
}

fn demo_mark(line: &str) -> bool {
    let low = line.to_ascii_lowercase();
    if line.contains("示例数据") || line.contains("演示数据") || line.contains("内置示例") {
        return true;
    }
    let mut from = 0;
    while let Some(pos) = low[from..].find("\"demo\"") {
        let rest = low[from + pos + 6..].trim_start();
        if let Some(r2) = rest.strip_prefix(':') {
            if r2.trim_start().starts_with("true") { return true; }
        }
        from += pos + 6;
    }
    false
}

// ---- 财政细则五式 (手写等价, 字符级) ----
fn digits_at(chars: &[char], mut i: usize) -> Option<usize> {
    // \d+(\.\d+)? 返回结束下标
    let start = i;
    while i < chars.len() && chars[i].is_ascii_digit() { i += 1; }
    if i == start { return None; }
    if i < chars.len() && chars[i] == '.' && i + 1 < chars.len() && chars[i + 1].is_ascii_digit() {
        i += 1;
        while i < chars.len() && chars[i].is_ascii_digit() { i += 1; }
    }
    Some(i)
}

fn skip_ws(chars: &[char], mut i: usize) -> usize {
    while i < chars.len() && (chars[i] == ' ' || chars[i] == '\t') { i += 1; }
    i
}

fn fin_hit(line: &str) -> Option<&'static str> {
    let chars: Vec<char> = line.chars().collect();
    let s: String = chars.iter().collect();
    // 1: (全)?预算[^%]{0,12}\d+(\.\d+)?\s*%
    let mut from = 0;
    while let Some(pos) = s[from..].find("预算") {
        let after = s[..from + pos].chars().count() + 2;
        for gap in 0..=12usize {
            let i = after + gap;
            if i >= chars.len() { break; }
            if chars[after..i].contains(&'%') { break; }
            if let Some(e) = digits_at(&chars, i) {
                let j = skip_ws(&chars, e);
                if j < chars.len() && chars[j] == '%' { return Some("预算比例上限"); }
            }
        }
        from += pos + "预算".len();
    }
    // 2: \d+(\.\d+)?\s*%[^%]{0,8}预算
    for i in 0..chars.len() {
        if let Some(e) = digits_at(&chars, i) {
            let j = skip_ws(&chars, e);
            if j < chars.len() && chars[j] == '%' {
                let tail: String = chars[j + 1..].iter().take(10).collect();
                if let Some(p) = tail.find("预算") {
                    let gap = tail[..p].chars().count();
                    if gap <= 8 && !tail[..p].contains('%') { return Some("预算比例上限"); }
                }
            }
        }
    }
    // 3: 单日[^%]{0,10}?\$?\d+(\.\d+)?\s*(美元|元|usd)
    let mut from = 0;
    while let Some(pos) = s[from..].find("单日") {
        let after = s[..from + pos].chars().count() + 2;
        for gap in 0..=10usize {
            let mut i = after + gap;
            if i >= chars.len() { break; }
            if chars[after..i].contains(&'%') { break; }
            if chars[i] == '$' { i += 1; }
            if let Some(e) = digits_at(&chars, i) {
                let j = skip_ws(&chars, e);
                let tail: String = chars[j..].iter().collect::<String>().to_ascii_lowercase();
                if tail.starts_with("美元") || tail.starts_with('元') || tail.starts_with("usd") {
                    return Some("单日金额上限");
                }
            }
        }
        from += pos + "单日".len();
    }
    // 4: \$\d+(\.\d+)?\s*(/|每)(天|日)
    for i in 0..chars.len() {
        if chars[i] == '$' {
            if let Some(e) = digits_at(&chars, i + 1) {
                let j = skip_ws(&chars, e);
                if j + 1 < chars.len() && (chars[j] == '/' || chars[j] == '每')
                    && (chars[j + 1] == '天' || chars[j + 1] == '日') {
                    return Some("每日金额");
                }
            }
        }
    }
    // 5: (超|超过|告警线)\s*\$?\d+(\.\d+)?\s*(美元|元)
    for key in ["超过", "告警线", "超"] {
        let mut from = 0;
        while let Some(pos) = s[from..].find(key) {
            let after = s[..from + pos].chars().count() + key.chars().count();
            let mut i = skip_ws(&chars, after);
            if i < chars.len() && chars[i] == '$' { i += 1; }
            if let Some(e) = digits_at(&chars, i) {
                let j = skip_ws(&chars, e);
                let tail: String = chars[j..].iter().collect();
                if tail.starts_with("美元") || tail.starts_with('元') {
                    return Some("超限告警金额");
                }
            }
            from += pos + key.len();
        }
    }
    None
}

fn is_fixture_path(rel: &str) -> bool {
    let base = rel.rsplit('/').next().unwrap_or(rel).to_ascii_lowercase();
    base.starts_with("test_") || base.starts_with("test-") || base.contains("_test.") || base.contains(".example.")
        || rel.to_ascii_lowercase().contains("/examples/")
        || rel.to_ascii_lowercase().starts_with("examples/")
}

fn is_backup_path(rel: &str) -> bool {
    let low = rel.to_ascii_lowercase();
    low.ends_with(".bak") || low.ends_with(".orig") || low.ends_with('~') || low.ends_with(".swp")
}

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
        "backend/hud/quota.json" | "backend/orca/quota.json"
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
    if [".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3"]
        .iter().any(|s| low.ends_with(s)) {
        return Some("本机数据库文件");
    }
    None
}

/// 扫单文件内容 (四类 + 密钥形状), 返回 (errors, warnings)。
pub fn scan_file_content(rel: &str, text: &str, conf: &Conf) -> (Vec<GateHit>, Vec<GateHit>) {
    let mut errors = Vec::new();
    let mut warns = Vec::new();
    let placeholders: BTreeSet<String> = conf.placeholder_path_users.iter()
        .map(|u| u.to_ascii_lowercase()).collect();
    let bracket: BTreeSet<String> = conf.placeholder_bracket_words.iter()
        .map(|u| u.to_ascii_lowercase()).collect();
    let dates: BTreeSet<&str> = conf.snapshot_placeholder_dates.iter().map(|s| s.as_str()).collect();
    let is_gen = is_gen_path(rel);
    let fixture = is_fixture_path(rel);
    let hit = |errors: &mut Vec<GateHit>, line: usize, cat: &'static str, rule: String, snippet: String| {
        errors.push(GateHit { file: rel.to_string(), line, category: cat, rule, snippet });
    };
    for name in &conf.private_names {
        if rel.to_ascii_lowercase().contains(&name.to_ascii_lowercase()) {
            hit(&mut errors, 0, "私人项目名", format!("路径含「{name}」"), rel.to_string());
        }
    }
    let mut snap_dates: Vec<(usize, String, String)> = Vec::new();
    let mut has_demo_mark = false;
    let mut has_demo_false = false;
    for (n, line) in text.lines().enumerate() {
        let n = n + 1;
        let (path_err, path_warn) = local_path_verdict(line, &placeholders, &bracket, fixture);
        if let Some(rule) = path_err {
            hit(&mut errors, n, "本机路径", rule, clip(line));
        } else if let Some(rule) = path_warn {
            warns.push(GateHit { file: rel.to_string(), line: n, category: "本机路径",
                rule: rule.into(), snippet: clip(line) });
        }
        let low = line.to_ascii_lowercase();
        for name in &conf.private_names {
            if low.contains(&name.to_ascii_lowercase()) {
                hit(&mut errors, n, "私人项目名", format!("内容含「{name}」"), clip(line));
                break;
            }
        }
        if let Some(rule) = fin_hit(line) {
            hit(&mut errors, n, "财政细则", rule.into(), clip(line));
        }
        for h in scan::scan_line(n, line) {
            if h.category != "密钥形状" { continue; }
            if h.rule == "GitHub令牌" && github_pattern_literal_only(line) {
                warns.push(GateHit { file: rel.to_string(), line: n, category: "密钥形状",
                    rule: "GitHub令牌模式提及（前缀后无令牌字符）降告警明标".into(),
                    snippet: "（不回显原文）".into() });
            } else if !fixture {
                hit(&mut errors, n, "密钥形状", h.rule.into(), "（密钥形状命中，不回显原文）".into());
            } else if is_high_confidence_secret(h.rule) && !fixture_placeholder_only(h.rule, line) {
                // 条件1+复审: 夹具高置信真密钥形状仍拦截, 不因 test/example
                // 放行; 占位标记只查令牌本身, 同行注释/变量名含标记不降告警
                hit(&mut errors, n, "密钥形状",
                    format!("{}（夹具高置信密钥仍拦截）", h.rule),
                    "（密钥形状命中，不回显原文）".into());
            } else {
                warns.push(GateHit { file: rel.to_string(), line: n, category: "密钥形状",
                    rule: format!("{}（夹具{}降告警明标）", h.rule,
                        if is_high_confidence_secret(h.rule) { "令牌内占位标记" } else { "密码赋值通用形状" }),
                    snippet: "（不回显原文）".into() });
            }
        }
        if let Some(d) = snap_time(line) {
            snap_dates.push((n, d, clip(line)));
        }
        if demo_false(line) { has_demo_false = true; }
        if demo_mark(line) { has_demo_mark = true; }
    }
    let real: Vec<_> = snap_dates.iter().filter(|(_, d, _)| !dates.contains(d.as_str())).collect();
    if is_gen {
        if let Some((n, d, s)) = real.first() {
            hit(&mut errors, *n, "真实快照", format!("generated 文件带非占位日期 {d}"), s.clone());
        }
        if has_demo_false {
            hit(&mut errors, 0, "真实快照", "generated 文件声明 demo:false".into(), rel.to_string());
        }
    } else if let Some((n, d, s)) = real.first() {
        if fixture && !has_demo_mark {
            // 夹具写死日期是测试数据不是运行快照; 非夹具照拦, generated 照拦
            warns.push(GateHit { file: rel.to_string(), line: *n, category: "真实快照",
                rule: format!("夹具写死日期 {d} 降告警明标"), snippet: s.clone() });
        } else if !has_demo_mark {
            hit(&mut errors, *n, "真实快照",
                format!("运行快照带非占位日期 {d} 且无示例声明"), s.clone());
        } else {
            warns.push(GateHit { file: rel.to_string(), line: *n, category: "真实快照",
                rule: format!("非占位日期 {d}，文件已声明示例/演示，放行但留痕"), snippet: s.clone() });
        }
    }
    (errors, warns)
}

const MAX_FILE_BYTES: u64 = 8 * 1024 * 1024;
/// 全文扫描硬上限: 超此不扫但拦截明标 (fail-closed), 绝不静默跳过。
const HARD_MAX_FILE_BYTES: u64 = 64 * 1024 * 1024;

/// 全仓扫描 (git 口径清单), 打印口径与旧 Python 版一致。返回退出码。
pub fn run_gate(root: &Path, layers: &[(PathBuf, bool)]) -> i32 {
    run_gate_files(root, layers, None)
}

/// 扫描入口: exact=None 走 git 口径全仓清单; exact=Some(清单) 只扫
/// 确切上传集 (刑部条件3: 上传前扫确切上传集, CI 事后报警挡不住
/// 进历史)。清单内文件缺失照样报读取失败拒绝放行 (fail-closed),
/// 运行态路径硬规则对清单逐条生效、不看内容。
pub fn run_gate_files(root: &Path, layers: &[(PathBuf, bool)],
                      exact: Option<Vec<String>>) -> i32 {
    let (conf, loaded, external) = match load_conf(layers) {
        Ok(v) => v,
        Err(e) => {
            eprintln!("✗ 配置错误：{e}（私人名单可能未生效，拒绝按默认口径假绿放行）");
            return 2;
        }
    };
    let exact_mode = exact.is_some();
    let files = match exact {
        Some(mut list) => {
            for f in list.iter_mut() {
                *f = f.replace('\\', "/");
                if let Some(s) = f.strip_prefix("./") { *f = s.to_string(); }
            }
            list.sort();
            list.dedup();
            list
        }
        None => list_scanned_files(root),
    };
    let exempt: BTreeSet<&str> = conf.self_exempt.iter().map(|s| s.as_str()).collect();
    let mut errors: Vec<GateHit> = Vec::new();
    let mut warns: Vec<GateHit> = Vec::new();
    let skipped = 0usize; // 大文件/二进制不再跳过, 恒 0 明标
    let mut big_scanned = 0usize;
    let mut fixture_files = 0usize;
    let placeholders: BTreeSet<String> = conf.placeholder_path_users.iter()
        .map(|u| u.to_ascii_lowercase()).collect();
    let bracket: BTreeSet<String> = conf.placeholder_bracket_words.iter()
        .map(|u| u.to_ascii_lowercase()).collect();
    for rel in &files {
        let p = root.join(rel);
        // 路径级硬拦 (清单即入仓): 运行态路径 / 备份文件, 自豁免不
        // 豁免路径级; 运行态只看路径不看内容 (干净快照照拦)。
        if let Some(rule) = runtime_path_rule(rel) {
            errors.push(GateHit { file: rel.clone(), line: 0, category: "运行态路径",
                rule: format!("{rule}入仓（路径硬规则，不看内容）"), snippet: rel.clone() });
        }
        if is_backup_path(rel) {
            errors.push(GateHit { file: rel.clone(), line: 0, category: "备份文件",
                rule: "备份文件入仓".into(), snippet: rel.clone() });
        }
        if exempt.contains(rel.as_str()) {
            // 条件1: 自豁免只豁免规则字面量 (私人演示名/财政示例/快照示例),
            // 密钥形状与本机路径仍扫; 本机路径整段字面量在精确白名单才放行。
            let etext = match std::fs::read(&p) {
                Ok(b) => String::from_utf8_lossy(&b).into_owned(),
                Err(e) => {
                    errors.push(GateHit { file: rel.clone(), line: 0, category: "读取失败",
                        rule: format!("自豁免文件读失败拒绝放行: {e}"), snippet: rel.clone() });
                    continue;
                }
            };
            for (n, line) in etext.lines().enumerate() {
                let n = n + 1;
                let low = line.to_ascii_lowercase();
                for name in &external {
                    if low.contains(&name.to_ascii_lowercase()) {
                        errors.push(GateHit { file: rel.clone(), line: n,
                            category: "私人项目名",
                            rule: "自豁免文件携带配置名单真名（豁免不豁免泄露）".into(),
                            snippet: clip(line) });
                        break;
                    }
                }
                for (token, seg, st, en) in local_path_matches(line) {
                    // 白名单只放行整段示例段/裸根告警; 空段伪装形
                    // (括号真名/双斜杠/空格) token 虽是裸根也照拦 (返工)
                    let whitelisted = SELF_EXEMPT_LITERAL_WHITELIST
                        .contains(&token.as_str());
                    match classify_local_path(line, &seg, st, en, &placeholders, &bracket, false) {
                        PathClass::Skip => {}
                        PathClass::Warn(r) => if !whitelisted {
                            warns.push(GateHit {
                                file: rel.clone(), line: n, category: "本机路径",
                                rule: r.into(), snippet: clip(line) })
                        },
                        PathClass::Error(_) if whitelisted && !seg.is_empty() => {}
                        PathClass::Error(_) => {
                            errors.push(GateHit { file: rel.clone(), line: n, category: "本机路径",
                                rule: "自豁免文件真实用户目录段（豁免不豁免泄露）".into(),
                                snippet: clip(line) });
                            break;
                        }
                    }
                }
                for h in scan::scan_line(n, line) {
                    if h.category == "密钥形状" {
                        if h.rule == "GitHub令牌" && github_pattern_literal_only(line) {
                            warns.push(GateHit { file: rel.clone(), line: n, category: "密钥形状",
                                rule: "GitHub令牌模式提及（前缀后无令牌字符）降告警明标".into(),
                                snippet: "（不回显原文）".into() });
                        } else {
                            errors.push(GateHit { file: rel.clone(), line: n, category: "密钥形状",
                                rule: format!("{}（自豁免文件仍扫密钥）", h.rule),
                                snippet: "（密钥形状命中，不回显原文）".into() });
                        }
                    }
                }
            }
            continue;
        }
        if is_fixture_path(rel) { fixture_files += 1; }
        // 条件1: 大文件不静默跳过 (>8MB 全文扫并计数明标, >64MB 拦截);
        // 二进制 lossy 解码照扫; 读失败拦截 (fail-closed)。
        let text = match std::fs::metadata(&p) {
            Ok(m) if m.len() > HARD_MAX_FILE_BYTES => {
                errors.push(GateHit { file: rel.clone(), line: 0, category: "大文件未扫",
                    rule: format!("文件 {} 字节超 64MB 扫描上限, 未扫拒绝放行", m.len()),
                    snippet: rel.clone() });
                continue;
            }
            Ok(m) => {
                if m.len() > MAX_FILE_BYTES { big_scanned += 1; }
                match std::fs::read(&p) {
                    Ok(b) => String::from_utf8_lossy(&b).into_owned(),
                    Err(e) => {
                        errors.push(GateHit { file: rel.clone(), line: 0, category: "读取失败",
                            rule: format!("读失败拒绝放行: {e}"), snippet: rel.clone() });
                        continue;
                    }
                }
            }
            Err(e) => {
                errors.push(GateHit { file: rel.clone(), line: 0, category: "读取失败",
                    rule: format!("stat 失败拒绝放行: {e}"), snippet: rel.clone() });
                continue;
            }
        };
        let (e, w) = scan_file_content(rel, &text, &conf);
        errors.extend(e);
        warns.extend(w);
    }
    println!("扫描范围 {}：{} {} 个文件（跳过 {}，大文件>8MB已全文扫 {}，自豁免 {}）",
        root.display(),
        if exact_mode { "确切上传集" } else { "git 口径" },
        files.len(), skipped, big_scanned, exempt.len());
    println!("配置来源：内置默认 + {}（私人名单 {} 条，外接 {} 条含自豁免复核）",
        if loaded.is_empty() { "无外部配置".to_string() } else { loaded.join("、") },
        conf.private_names.len(), external.len());
    println!("判定引擎：console-core gate-scan (Rust) 单判定；夹具 {} 个文件（高置信密钥含Bearer仍拦截、令牌内占位标记/密码赋值/夹具假段与写死日期降告警明标；脱敏正则字面量与裸根提及降告警、真用户段/真令牌照拦），自豁免仍扫密钥/本机路径，运行态/备份路径硬拦（不看内容），大文件不静默跳过", fixture_files);
    errors.sort_by(|a, b| (a.category, &a.file, a.line).cmp(&(b.category, &b.file, b.line)));
    for h in &errors {
        println!("  ✗ {}:{} [{}] {} → {}", h.file, h.line, h.category, h.rule, h.snippet);
    }
    warns.sort_by(|a, b| (&a.file, a.line).cmp(&(&b.file, b.line)));
    for h in &warns {
        println!("  ⚠ {}:{} [{}] {}", h.file, h.line, h.category, h.rule);
    }
    let mut cats: Vec<(&str, usize)> = Vec::new();
    for h in &errors {
        if let Some(c) = cats.iter_mut().find(|c| c.0 == h.category) { c.1 += 1; }
        else { cats.push((h.category, 1)); }
    }
    cats.sort();
    let summary = if cats.is_empty() { "无".to_string() }
        else { cats.iter().map(|(k, v)| format!("{k} {v}")).collect::<Vec<_>>().join("、") };
    println!("结论：命中 {} 条（{}），告警 {} 条（大文件>8MB已扫 {}，跳过 {}）",
        errors.len(), summary, warns.len(), big_scanned, skipped);
    if errors.is_empty() { 0 } else { 1 }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn conf() -> Conf { default_conf() }

    #[test]
    fn clean_no_hits() {
        let (e, w) = scan_file_content("docs/README.md",
            "给访客试用要设单日上限，预算比例在配置里，不写死。\n路径 /home/demo 示例。\n", &conf());
        assert!(e.is_empty() && w.is_empty(), "{e:?}");
    }

    #[test]
    fn four_categories_hit() {
        let (e, _) = scan_file_content("notes.md",
            "本机的 /home/alice/workspace 下有备份。\n全预算最多用 17%。\ndemo_private_a 项目。\n历史中转单日 7 美元。\n", &conf());
        let cats: Vec<_> = e.iter().map(|h| h.category).collect();
        assert!(cats.contains(&"本机路径") && cats.contains(&"财政细则") && cats.contains(&"私人项目名"), "{cats:?}");
    }

    #[test]
    fn windows_path_both_forms() {
        let (e, _) = scan_file_content("win.md",
            "转义 \"C:\\\\Users\\\\Bob\" 出现。\n裸 C:\\Users\\Bob。\n", &conf());
        assert_eq!(e.iter().filter(|h| h.category == "本机路径").count(), 2);
    }

    #[test]
    fn snapshot_rules() {
        let (e, _) = scan_file_content("src/real.generated.ts",
            "export const S = {\"generatedAt\": \"2026-12-17T09:00:00+08:00\",\"demo\": false};\n", &conf());
        assert_eq!(e.iter().filter(|h| h.category == "真实快照").count(), 2);
        let (e, w) = scan_file_content("backend/data/live.json",
            "{\"generatedAt\":\"2026-12-17T01:00:00Z\",\"demo\":true}\n", &conf());
        assert!(e.is_empty() && w.len() == 1);
    }

    #[test]
    fn secret_shape_no_echo_and_fixture_grading() {
        let line = format!("{} = \"{}\"", "password", "hunter2-hunter2");
        let (e, _) = scan_file_content("src/a.py", &line, &conf());
        assert!(e.iter().any(|h| h.category == "密钥形状"));
        assert!(!format!("{e:?}").contains("hunter2"), "不得回显密钥");
        // 通用形状 (密码赋值) 夹具降告警不拦截
        let (e2, w2) = scan_file_content("src/test_a.py", &line, &conf());
        assert!(!e2.iter().any(|h| h.category == "密钥形状"), "夹具通用形状不拦截");
        assert!(w2.iter().any(|h| h.category == "密钥形状"), "夹具通用形状降告警明标");
    }

    #[test]
    fn fixture_high_confidence_secret_still_blocked() {
        // 条件1探针: 真密钥形状放 test/example 仍拦 (拼接构造, 源码不落字面量)
        let sk = format!("KEY = \"{}{}\"", "sk-", "Z9x8Y7w6V5u4T3s2R1q0");
        for rel in ["src/test_a.py", "src/app.example.py", "tests/a.py"] {
            let (e, _) = scan_file_content(rel, &sk, &conf());
            assert!(e.iter().any(|h| h.category == "密钥形状"), "{rel} 高置信密钥须拦");
        }
        let gh = format!("T = \"{}{}\"", concat!("gh", "p_"), "Z9x8Y7w6V5u4T3s2R1q0P9o8");
        let (e, _) = scan_file_content("src/test_a.py", &gh, &conf());
        assert!(e.iter().any(|h| h.category == "密钥形状"), "夹具 GitHub 令牌须拦");
        let privkey = format!("-----BEGIN {} PRIVATE KEY-----", "RSA");
        let (e, _) = scan_file_content("src/test_a.py", &privkey, &conf());
        assert!(e.iter().any(|h| h.category == "密钥形状"), "夹具私钥头须拦");
        // 明显占位标记降告警
        let fake = format!("KEY = \"{}{}\"", "sk-", "fake-Z9x8Y7w6V5u4T3s2");
        let (e, w) = scan_file_content("src/test_a.py", &fake, &conf());
        assert!(!e.iter().any(|h| h.category == "密钥形状"), "占位形状不拦截");
        assert!(w.iter().any(|h| h.category == "密钥形状"), "占位形状降告警明标");
    }

    #[test]
    fn fixture_same_line_marker_does_not_downgrade() {
        // 复审 A1-A3: 真形令牌同行注释/变量名/邻近词含标记仍拦,
        // 占位标记只查令牌本身 (拼接构造, 源码不落字面量)
        let real = format!("{}{}", "sk-", "Z9x8Y7w6V5u4T3s2R1q0");
        for line in [
            format!("KEY = \"{real}\" # fake"),
            format!("sample_key = \"{real}\""),
            format!("KEY = \"{real}\"  # example below"),
            // 同行一占位一真形: 任一真形照拦
            format!("A = \"{}fake-{}\" B = \"{real}\"", "sk-", "Z9x8Y7w6V5u4T3s2"),
        ] {
            let (e, _) = scan_file_content("src/test_a.py", &line, &conf());
            assert!(e.iter().any(|h| h.category == "密钥形状"),
                "同行标记不得降告警: {line}");
        }
        // 令牌本身含标记仍降告警
        let fake = format!("KEY = \"{}{}\"", "sk-", "fake-Z9x8Y7w6V5u4T3s2");
        let (e, w) = scan_file_content("src/test_a.py", &fake, &conf());
        assert!(!e.iter().any(|h| h.category == "密钥形状"), "令牌内占位不拦截");
        assert!(w.iter().any(|h| h.category == "密钥形状"), "令牌内占位降告警明标");
    }

    #[test]
    fn fixture_bearer_token_still_blocked() {
        // 复审 A4: Bearer 长令牌移入高置信, 夹具仍拦;
        // 仅令牌本身含占位标记才降告警
        let bearer = format!("H = \"{} {}\"", "Bearer", "Z9x8Y7w6V5u4T3s2R1q0P9o8");
        let (e, _) = scan_file_content("src/test_a.py", &bearer, &conf());
        assert!(e.iter().any(|h| h.category == "密钥形状" && h.rule.contains("Bearer")),
            "夹具 Bearer 长令牌须拦");
        let bearer_fake = format!("H = \"{} {}\"", "Bearer", "fake-Z9x8Y7w6V5u4T3s2");
        let (e, w) = scan_file_content("src/test_a.py", &bearer_fake, &conf());
        assert!(!e.iter().any(|h| h.category == "密钥形状"), "Bearer 令牌内占位不拦截");
        assert!(w.iter().any(|h| h.category == "密钥形状"), "Bearer 令牌内占位降告警明标");
        // 同行 fake 注释不救真形 Bearer
        let bearer_comment = format!("{bearer} # fake");
        let (e, _) = scan_file_content("src/test_a.py", &bearer_comment, &conf());
        assert!(e.iter().any(|h| h.category == "密钥形状"), "Bearer 同行标记不得降告警");
    }

    #[test]
    fn self_exempt_whitelist_exact_only() {
        // 白名单整段相等放行, 真用户段不相等
        assert!(SELF_EXEMPT_LITERAL_WHITELIST.contains(&"/home/alice"));
        // 真用户段拼接构造, 源码不落真实本机路径字面量 (自豁免仍扫)
        let real = format!("/home/{}", "hatch");
        assert!(!SELF_EXEMPT_LITERAL_WHITELIST.contains(&real.as_str()));
        let line = format!("证据在 {real}/workspace 下, 示例 /home/alice 下");
        let m = local_path_matches(&line);
        assert_eq!(m.len(), 2);
        assert_eq!(m[0].0, real);
        assert_eq!(m[1].0, "/home/alice");
    }

    #[test]
    fn backup_and_data_path() {
        assert!(is_backup_path("a/b.md.bak") && is_backup_path("x~"));
        assert!(!is_backup_path("a/b.md"));
        assert!(scan::is_live_snapshot_path("backend/data/commitments.json"));
        assert!(!scan::is_live_snapshot_path("backend/data/commitments.example.json"));
    }

    #[test]
    fn runtime_path_hard_rule() {
        // 条件2: 运行态路径一律命中不看内容, 任意扩展名/子目录;
        // backend/data 内 example 也不豁免 (样例放 backend/examples/)。
        for rel in ["backend/data/sansheng-live.json", "backend/data/clean.json",
                    "backend/data/x.example.json", "backend/data/sub/a.jsonl",
                    "backend/data/notes.txt", "./backend/data/a.json",
                    "public/sansheng-live.json", "public/sub/feed.json",
                    "backend/hud/quota.json", "backend/orca/quota.json",
                    "backend/hud/messages.jsonl",
                    "backend/platform-points/points-live.json",
                    "backend/orca/acp-live.json", "x-live.json",
                    "a/b.db", "x.sqlite3", "y.db-wal", ".env", "sub/.env.local"] {
            assert!(runtime_path_rule(rel).is_some(), "{rel} 运行态路径须命中");
        }
        for rel in ["backend/data/.gitkeep", "public/.gitkeep",
                    "backend/examples/commitments.example.json",
                    "backend/examples/quota-live.example.json",
                    "backend/hud/quota.py", "src/live.json", "assets/live-abc.js",
                    ".env.example",
                    "docs/backend-data.md", "backend/database/schema.json"] {
            assert!(runtime_path_rule(rel).is_none(), "{rel} 不得误伤");
        }
    }

    #[test]
    fn private_names_shape_validation() {
        // 加速前端17 (前端16刑部条件2): 显式层形状错全拒, 可选层
        // 缺键/空数组合法; 占位双片段拒, 单片段真名不误伤。
        let ok = |txt: &str, req: bool| validate_private_names(&parse(txt).unwrap(), req);
        assert_eq!(ok(r#"{"private_names":["甲项目","My Project"]}"#, true).unwrap().len(), 2);
        assert!(ok(r#"{}"#, false).unwrap().is_empty());
        assert!(ok(r#"{"private_names":[]}"#, false).unwrap().is_empty());
        for bad in [
            r#"{}"#,                                    // 显式缺键
            r#"{"private_names":"甲项目"}"#,             // 单个字符串
            r#"{"private_names":[]}"#,                  // 显式空数组
            r#"{"private_names":["甲",123]}"#,           // 混非字符串
            r#"{"private_names":["甲",null]}"#,
            r#"{"private_names":["甲",{}]}"#,
            r#"{"private_names":["甲",""]}"#,            // 空字符串
            r#"{"private_names":[" 甲"]}"#,              // 首空白
            r#"{"private_names":["甲 "]}"#,              // 尾空白
            "{\"private_names\":[\"甲\\t\"]}",           // 尾 tab
            r#"{"private_names":["   "]}"#,             // 纯空白
        ] {
            assert!(ok(bad, true).is_err(), "显式层须拒: {bad}");
        }
        // 可选层形状错同样拒 (只豁免缺键/空数组)
        assert!(ok(r#"{"private_names":"甲"}"#, false).is_err());
        assert!(ok(r#"{"private_names":["甲 "]}"#, false).is_err());
        // 模板占位双片段组合拒 (拼接构造, 不抄占位原文整句)
        let placeholder = format!("在此逐行{}为真实私人项目名（假名{}，勿原样）",
            "替换", "占位");
        let txt = format!(r#"{{"private_names":["甲","{placeholder}"]}}"#);
        assert!(ok(&txt, true).is_err(), "占位条目须拒");
        // 不误伤: 单含占位/真实/example 的名字照常放行
        for good in ["占位符项目", "真实项目甲", "example项目", "替换计划"] {
            let txt = format!(r#"{{"private_names":["{good}"]}}"#);
            assert!(ok(&txt, true).is_ok(), "真名不得误伤: {good}");
        }
        // 错误不回显条目内容
        let err = ok(r#"{"private_names":["秘密甲项目 "]}"#, true).unwrap_err();
        assert!(!err.contains("秘密甲项目"), "错误不得回显条目: {err}");
    }

    #[test]
    fn gate51_pattern_context_downgrade_and_real_still_blocked() {
        // 同步上传准备2: 模式提及降告警明标, 真段/真令牌/真快照照拦
        let warn_only = |rel: &str, line: &str| {
            let (e, w) = scan_file_content(rel, line, &conf());
            assert!(e.is_empty(), "{rel} {line} 不应拦截: {e:?}");
            assert!(!w.is_empty(), "{rel} {line} 应降告警明标");
        };
        // 脱敏正则字面量 / 尖括号占位 / 裸根提及 / 夹具假段 secret
        warn_only("src/a.py", "msg = re.sub(r\"/home/[^/\\s]+\", \"~\", msg)\n");
        warn_only("src/a.py", "# 剥 /home/<user> 与仓根\n");
        warn_only("src/a.py", "assert \"/home/\" not in text\n");
        warn_only("scripts/test_a.py", &format!("w = \"x /ho{}/secret/path\"\n", "me"));
        // GitHub 令牌正则字面量 (前缀紧跟字符类)
        warn_only("src/a.py", &format!("RE = r\"{}{}[A-Za-z0-9]{{8,}}\"\n", "github_", "pat_"));
        warn_only("docs/a.md", &format!("剥 {}_/JWT/Bearer 形\n", "ghp"));
        // 夹具写死日期
        warn_only("backend/orca/test_a.py",
            "json.dump({\"generatedAt\": \"2026-12-19T00:00:00Z\"}, f)\n");
        // URL 路径非占位段降告警明标不静默 (刑部返工)
        warn_only("src/a.py", "见 https://example.com/home/page\n");
        warn_only("src/a.py", &format!("见 https://example.com/ho{}/alice/page\n", "me"));
        // 占位段 someone/x 静默放行 (无告警)
        for line in ["p = \"/home/someone/repo\"\n", "note:/home/x 冒号形\n"] {
            let (e, w) = scan_file_content("src/a.py", line, &conf());
            assert!(e.is_empty() && w.is_empty(), "{line}: {e:?} {w:?}");
        }
        // 负例: 真用户段 (含包进正则/同行混模式提及/夹具内) 照拦
        let real = format!("/ho{}/alice/repo", "me");
        for (rel, line) in [
            ("src/a.py", format!("p = \"{real}\"\n")),
            ("scripts/test_a.py", format!("p = \"{real}\"\n")),
            ("src/a.py", format!("re.sub(r\"/home/[^/]+\", \"~\", \"{real}\")\n")),
            ("src/a.py", format!("p = \"/ho{}/secret/path\"\n", "me")), // 非夹具 secret 照拦
        ] {
            let (e, _) = scan_file_content(rel, &line, &conf());
            assert!(e.iter().any(|h| h.category == "本机路径"), "{rel} {line} 真段须拦");
        }
        // 返工负例: 伪装4形+空格形照拦 (拼接构造, 本文件不落真形字面量)
        let h = "ha".to_string() + "tch";
        for line in [
            format!("(https://a.example)/ho{}/{h}/secret\n", "me"),
            format!("[https://a.example]/ho{}/{h}/secret\n", "me"),
            format!("p = \"/ho{}/<{h}>/secret\"\n", "me"),
            format!("p = \"/ho{}/[{h}]/secret\"\n", "me"),
            format!("p = \"/ho{}//{h}/secret\"\n", "me"),
            format!("p = \"/ho{}/ {h}/secret\"\n", "me"),
            format!("p = \"/ho{}/<alice>/secret\"\n", "me"),
            format!("p = \"/ho{}/[alice]/secret\"\n", "me"),
        ] {
            let (e, _) = scan_file_content("src/a.py", &line, &conf());
            assert!(e.iter().any(|x| x.category == "本机路径"),
                "伪装形须拦: {line} {e:?}");
            // 夹具内同样照拦
            let (e, _) = scan_file_content("scripts/test_a.py", &line, &conf());
            assert!(e.iter().any(|x| x.category == "本机路径"),
                "夹具内伪装形须拦: {line}");
        }
        // 返工正例: 括号占位词/字符类/占位双斜杠仍降告警不拦截
        warn_only("src/a.py", "# 剥 /home/<username> 与 /home/<your name>\n");
        warn_only("src/a.py", "p = \"/home/[user]/repo\"\n");
        warn_only("src/a.py", "RE = r\"/home/[a-z]+/\"\n");
        warn_only("src/a.py", "p = \"/home//someone/repo\"\n");
        warn_only("src/a.py", "p = \"/home/ someone/repo\"\n");
        // 负例: 真 GitHub 令牌 (含与正则字面量同行) 照拦
        let tok = format!("{}{}", concat!("github_", "pat_"), "Z9x8Y7w6V5u4T3s2R1q0P9o8");
        for line in [format!("T = \"{tok}\"\n"),
                     format!("RE = r\"{}{}[A-Za-z]{{8,}}\"; T = \"{tok}\"\n", "github_", "pat_")] {
            let (e, _) = scan_file_content("src/a.py", &line, &conf());
            assert!(e.iter().any(|h| h.category == "密钥形状"), "真令牌须拦: {line}");
        }
        // 负例: 非夹具真快照日期照拦
        let (e, _) = scan_file_content("src/a.py",
            "json.dump({\"generatedAt\": \"2026-12-19T00:00:00Z\"}, f)\n", &conf());
        assert!(e.iter().any(|h| h.category == "真实快照"), "非夹具真快照须拦");
    }
}
