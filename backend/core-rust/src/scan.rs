// scan.rs: 推仓扫描纯函数 (零依赖, 自包含, 不依赖 crate::J)
// 给定文本行, 检出:
//   1. 密钥形状: sk-令牌/AWS访问键/私钥头/密码类赋值/Bearer/GitHub令牌/enc密文/secret_key等键名;
//   2. 数据快照路径: backend/data/*.json 运行态文件 (live 快照/账本,
//      *.example.json 示例骨架除外)。
// 只报命中类别与行号, 绝不回显命中的密钥原文 (与 main.rs
// has_secret_shape「只报有无不回显」同口径)。占位值 (example/xxx/
// 环境变量引用/空值等) 不报, 防示例与代码引用误拦。
// 本模块已在 main.rs 注册 , #![allow(dead_code)]

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Hit {
    /// 1 起行号; 路径级命中 (scan_path) 为 0。
    pub line: usize,
    /// 类别: "密钥形状" / "数据快照"。
    pub category: &'static str,
    /// 规则名, 如 "sk-令牌" / "AWS访问键" / "私钥头" / "密码赋值" /
    /// "运行态数据文件入仓"。
    pub rule: &'static str,
}

fn hit(line: usize, category: &'static str, rule: &'static str) -> Hit {
    Hit {
        line,
        category,
        rule,
    }
}

fn is_token_char(c: u8) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, b'-' | b'_' | b'.')
}

fn is_placeholder_run(run: &str) -> bool {
    let low = run.to_ascii_lowercase();
    low.contains("example")
        || low.contains("placeholder")
        || low.contains("your-")
        || low.contains("your_")
        || run.chars().all(|c| matches!(c, 'x' | 'X' | '*' | '-' | '_' | '.'))
}

/// sk- 后跟 >=16 位令牌字符 (与 main.rs check_token_run 同阈值),
/// 前一字符须非字母数字 (防把普通单词尾巴误判)。
fn has_sk_token(b: &[u8]) -> bool {
    let mut i = 0;
    while i + 3 <= b.len() {
        if &b[i..i + 3] == b"sk-" && (i == 0 || !b[i - 1].is_ascii_alphanumeric()) {
            let start = i + 3;
            let mut j = start;
            while j < b.len() && is_token_char(b[j]) {
                j += 1;
            }
            if j - start >= 16 && !is_placeholder_run(&String::from_utf8_lossy(&b[start..j])) {
                return true;
            }
            i = j.max(i + 3);
        } else {
            i += 1;
        }
    }
    false
}

/// AKIA/ASIA + 16 位大写字母数字 (AWS 访问键共 20 位), 前后须非该字符集。
fn has_aws_key(b: &[u8]) -> bool {
    let is_aws_char = |c: u8| c.is_ascii_uppercase() || c.is_ascii_digit();
    let mut i = 0;
    while i + 20 <= b.len() {
        let head = &b[i..i + 4];
        if (head == b"AKIA" || head == b"ASIA")
            && (i == 0 || !is_aws_char(b[i - 1]))
            && b[i + 4..i + 20].iter().all(|&c| is_aws_char(c))
            && (i + 20 == b.len() || !is_aws_char(b[i + 20]))
        {
            return true;
        }
        i += 1;
    }
    false
}

/// 私钥头: -----BEGIN ... PRIVATE KEY----- (含 RSA/EC/OPENSSH/PGP/
/// ENCRYPTED 等中段, 也含无中段的裸头)。分段匹配, 本文件不落完整字面量。
fn has_private_key_header(line: &str) -> bool {
    if let Some(pos) = line.find("-----BEGIN ") {
        let rest = &line[pos + 11..];
        if let Some(end) = rest.find("PRIVATE KEY-----") {
            // 中段只允许大写字母与空格, 防普通句子误判
            return rest[..end]
                .chars()
                .all(|c| c.is_ascii_uppercase() || c == ' ');
        }
    }
    // 裸头: BEGIN 后直接跟 PRIVATE (中段为空的情形上面已覆盖,
    // 这里兜住 "BEGIN PRIVATE" 无尾随空格变体之外的写法不另放宽)
    false
}

const CREDENTIAL_KEYS: &[&str] = &[
    "password",
    "passwd",
    "api_key",
    "api-key",
    "apikey",
    "secret",
    "access_token",
    "auth_token","secret_key","access-token","pwd","secret-key","private_key",
];

fn is_placeholder_value(v: &str) -> bool {
    let low = v.to_ascii_lowercase();
    v.is_empty()
        || matches!(low.as_str(), "null" | "none" | "true" | "false")
        || low.contains("example")
        || low.contains("placeholder")
        || low.contains("changeme")
        || low.contains("your-")
        || low.contains("your_")
        || v.starts_with('<')
        || v.starts_with("${")
        || v.starts_with("{{")
        || v.chars().all(|c| matches!(c, 'x' | 'X' | '*' | '-' | '_' | '.'))
}

/// 密码类赋值: 键名后跟 : 或 = 再跟 >=8 字符的带引号值;
/// 无引号值只认 >=12 位令牌形 (防把变量引用/函数调用误判)。
/// 环境变量引用 (os.environ / process.env / $VAR) 不是字面密钥, 不报。
fn has_credential_assignment(line: &str) -> bool {
    let low = line.to_ascii_lowercase();
    let b = low.as_bytes();
    for key in CREDENTIAL_KEYS {
        let mut from = 0;
        while let Some(rel) = low[from..].find(key) {
            let kpos = from + rel;
            let mut i = kpos + key.len();
            // 键名后只允许空白/引号, 然后必须紧跟 : 或 = (== 比较不算赋值)
            while i < b.len() && matches!(b[i], b' ' | b'\t' | b'"' | b'\'') {
                i += 1;
            }
            if i < b.len() && (b[i] == b':' || b[i] == b'=') {
                if b[i] == b'=' && b.get(i + 1) == Some(&b'=') {
                    from = kpos + key.len();
                    continue;
                }
                i += 1;
                while i < b.len() && matches!(b[i], b' ' | b'\t') {
                    i += 1;
                }
                if i < b.len() && (b[i] == b'"' || b[i] == b'\'') {
                    let quote = b[i];
                    let start = i + 1;
                    let mut j = start;
                    while j < b.len() && b[j] != quote {
                        j += 1;
                    }
                    let value = &line[start..j.min(line.len())];
                    if value.chars().count() >= 8 && !is_placeholder_value(value) {
                        return true;
                    }
                } else {
                    // 无引号: 取令牌形连续段, 引用式写法含 . ( [ $ 不会整段命中
                    let start = i;
                    let mut j = i;
                    while j < b.len() && is_token_char(b[j]) {
                        j += 1;
                    }
                    let value = &line[start..j];
                    if value.len() >= 12
                        && value.chars().any(|c| c.is_ascii_digit())
                        && !is_placeholder_value(value)
                    {
                        return true;
                    }
                }
            }
            from = kpos + key.len();
        }
    }
    false
}

/// 路径是否运行态数据文件: backend/data/<名>.json, 示例骨架
/// (*.example.json) 与子目录 examples/ 除外。接受 / 与 \ 分隔、
/// 带任意前缀目录 (如 ./ 或仓库相对路径)。
pub fn is_live_snapshot_path(path: &str) -> bool {
    let norm = path.replace('\\', "/");
    let Some(pos) = norm.find("backend/data/") else {
        return false;
    };
    // backend 段前须是路径边界, 防 xbackend/data 误判
    if pos > 0 && !matches!(norm.as_bytes()[pos - 1], b'/' | b'"' | b'\'' | b' ' | b'(') {
        return false;
    }
    let rest = &norm[pos + "backend/data/".len()..];
    // 文件名段: 到空白/引号/括号/逗号为止
    let name: &str = rest
        .split(|c: char| c.is_whitespace() || matches!(c, '"' | '\'' | ')' | ']' | ',' | ';'))
        .next()
        .unwrap_or("");
    if name.starts_with("examples/") || name.ends_with(".example.json") {
        return false;
    }
    // 形如 <名>.json 或 <子目录>/<名>.json, 名段须为普通文件名字符
    // (通配 *.json 是模式说明不是真路径, 不报)
    let Some(stem) = name.strip_suffix(".json") else {
        return false;
    };
    !stem.is_empty()
        && stem
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.' | '/'))
        && !stem.ends_with('/')
}

/// 扫一行, 返回该行全部命中 (同规则只报一次)。
pub fn scan_line(line_no: usize, line: &str) -> Vec<Hit> {
    let mut hits = Vec::new();
    let b = line.as_bytes();
    if has_sk_token(b) {
        hits.push(hit(line_no, "密钥形状", "sk-令牌"));
    }
    if has_aws_key(b) {
        hits.push(hit(line_no, "密钥形状", "AWS访问键"));
    }
    if has_private_key_header(line) {
        hits.push(hit(line_no, "密钥形状", "私钥头"));
    }
    let low = line.to_lowercase();
    if low.split("bearer ").nth(1).map(|t| t.trim().chars().take_while(|c| c.is_ascii_alphanumeric()||matches!(c,'-'|'_'|'.')).count()>=16).unwrap_or(false) { hits.push(hit(line_no, "密钥形状", "Bearer令牌")); }
    if line.contains(concat!("gh","p_")) || line.contains(concat!("gh","o_")) || line.contains(concat!("github_","pat_")) { hits.push(hit(line_no, "密钥形状", "GitHub令牌")); }
    if line.split(concat!("enc:", "v2:")).nth(1).map(|t| t.trim().len()>=8).unwrap_or(false) { hits.push(hit(line_no, "密钥形状", "加密密文")); }
    if has_credential_assignment(line) {
        hits.push(hit(line_no, "密钥形状", "密码赋值"));
    }
    // 行内出现运行态数据路径 (如 git 清单/引用) 同样拦截
    for token in line.split(|c: char| c.is_whitespace() || matches!(c, '"' | '\'' | ',' | ';')) {
        if is_live_snapshot_path(token) {
            hits.push(hit(line_no, "数据快照", "运行态数据文件入仓"));
            break;
        }
    }
    hits
}

/// 读文件扫描: 读失败/目录拒绝放行(fail-closed), 返回 Err。
pub fn scan_file(path: &std::path::Path) -> Result<Vec<Hit>, String> {
    if path.is_dir() { return Err("目录拒绝放行".into()); }
    let b = std::fs::read(path).map_err(|e| format!("读失败拒绝放行: {e}"))?;
    Ok(scan_text(&String::from_utf8_lossy(&b)))
}
/// 扫多行文本 (行号 1 起)。
pub fn scan_text(text: &str) -> Vec<Hit> {
    text.lines()
        .enumerate()
        .flat_map(|(i, line)| scan_line(i + 1, line))
        .collect()
}

/// 批量扫描的一条命中: 路径原样回带, 供 CLI 输出 TSV。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BatchHit {
    pub path: String,
    pub hit: Hit,
}

/// 批量扫文件 (scan --batch): 每文件内容命中 + 路径级命中 (line 0,
/// 与单文件 scan 同口径)。任一文件读失败整批拒绝: 返回全部读失败
/// 明标 (每行一条), 不产出部分命中冒充扫完。成功返回 (命中, 文件数)。
pub fn scan_batch<'a, I: IntoIterator<Item = &'a str>>(
    paths: I,
) -> Result<(Vec<BatchHit>, usize), Vec<String>> {
    let mut hits = Vec::new();
    let mut errors = Vec::new();
    let mut files = 0usize;
    for path in paths {
        files += 1;
        match scan_file(std::path::Path::new(path)) {
            Ok(mut file_hits) => {
                file_hits.extend(scan_paths([path]));
                hits.extend(
                    file_hits
                        .into_iter()
                        .map(|hit| BatchHit { path: path.to_string(), hit }),
                );
            }
            Err(e) => errors.push(format!("scan --batch {path}: {e}")),
        }
    }
    if errors.is_empty() {
        Ok((hits, files))
    } else {
        Err(errors)
    }
}

/// 扫路径清单 (如 git ls-files 输出), 命中行号记 0。
pub fn scan_paths<'a, I: IntoIterator<Item = &'a str>>(paths: I) -> Vec<Hit> {
    paths
        .into_iter()
        .filter(|p| is_live_snapshot_path(p))
        .map(|_| hit(0, "数据快照", "运行态数据文件入仓"))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    // 夹具一律拼接构造, 源码本身不带密钥形状/真快照路径字面量,
    // 本文件被推仓扫描时不自命中。
    fn fake_sk() -> String {
        format!("{}{}", "sk-", "A1b2C3d4E5f6G7h8I9j0")
    }
    fn fake_aws() -> String {
        format!("{}{}", "AKIA", "IOSFODNN7EXAMPLE"[..16].to_string())
    }
    fn fake_priv() -> String {
        format!("-----BEGIN {} PRIVATE KEY-----", "RSA")
    }
    fn live_path() -> String {
        format!("backend/data/{}-live.json", "sessions")
    }

    #[test]
    fn detects_sk_token() {
        let hits = scan_line(3, &format!("key = {}", fake_sk()));
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].line, 3);
        assert_eq!(hits[0].rule, "sk-令牌");
    }

    #[test]
    fn short_sk_prefix_not_hit() {
        assert!(scan_line(1, "sk-short").is_empty());
        assert!(scan_line(1, "task-force 与 disk-1234567890123456").is_empty());
    }

    #[test]
    fn detects_aws_access_key() {
        // 注: 夹具后缀经拼接, 与 AWS 文档示例键同形但非真凭据
        let hits = scan_line(1, &format!("aws_access_key_id = {}", fake_aws()));
        assert!(hits.iter().any(|h| h.rule == "AWS访问键"));
    }

    #[test]
    fn aws_key_wrong_length_not_hit() {
        assert!(scan_line(1, "AKIA123").is_empty());
        // 21 位连续大写数字: 不是标准 20 位键形
        assert!(scan_line(1, &format!("{}Z", fake_aws())).is_empty());
    }

    #[test]
    fn detects_private_key_header() {
        let hits = scan_line(2, &fake_priv());
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].rule, "私钥头");
        let bare = format!("-----BEGIN {} KEY-----", "PRIVATE");
        assert_eq!(scan_line(1, &bare).len(), 1);
    }

    #[test]
    fn detects_password_assignment() {
        let line = format!("{} = \"{}\"", "password", "hunter2-hunter2");
        let hits = scan_line(5, &line);
        assert!(hits.iter().any(|h| h.rule == "密码赋值" && h.line == 5));
        let json = format!("\"{}\": \"{}\"", "api_key", "abcd1234efgh");
        assert!(scan_line(1, &json).iter().any(|h| h.rule == "密码赋值"));
    }

    #[test]
    fn placeholder_and_env_ref_not_hit() {
        for line in [
            format!("{} = \"{}\"", "password", "example-password"),
            format!("{} = \"\"", "password"),
            format!("{} = os.environ[\"X\"]", "password"),
            format!("{} == \"{}\"", "password", "hunter2-hunter2"),
            format!("{} = \"${{MY_SECRET}}\"", "secret"),
        ] {
            assert!(scan_line(1, &line).is_empty(), "不应命中: {line}");
        }
    }

    #[test]
    fn detects_live_snapshot_path_in_line() {
        let hits = scan_line(7, &format!("git add {}", live_path()));
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].category, "数据快照");
        assert_eq!(hits[0].line, 7);
    }

    #[test]
    fn example_snapshot_path_not_hit() {
        let p = format!("backend/data/{}.example.json", "commitments");
        assert!(!is_live_snapshot_path(&p));
        assert!(scan_line(1, &p).is_empty());
        // 通配模式说明不是真路径
        assert!(!is_live_snapshot_path("backend/data/*.json"));
    }

    #[test]
    fn snapshot_path_variants() {
        assert!(is_live_snapshot_path(&live_path()));
        assert!(is_live_snapshot_path(&format!("./{}", live_path())));
        assert!(is_live_snapshot_path(&format!(
            "backend\\data\\{}-live.json",
            "quota"
        )));
        assert!(!is_live_snapshot_path("backend/examples/x.json"));
        assert!(!is_live_snapshot_path("frontend/data/x-live.json"));
        assert!(!is_live_snapshot_path(&format!("x{}", live_path())));
    }

    #[test]
    fn scan_text_reports_line_numbers() {
        let text = format!("正常一行\n{}\n又一行 {}", fake_sk(), live_path());
        let hits = scan_text(&text);
        assert_eq!(hits.len(), 2);
        assert_eq!(hits[0].line, 2);
        assert_eq!(hits[1].line, 3);
    }

    #[test]
    fn scan_paths_filters_runtime_files() {
        let live = live_path();
        let hits = scan_paths(["src/main.rs", live.as_str(), "README.md"]);
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].line, 0);
    }

    #[test]
    fn clean_text_no_hits() {
        let text = "目标唤醒进程存在, 开工未确认\n额度刷新完成, 无异常";
        assert!(scan_text(text).is_empty());
    }

    fn batch_fixture_dir(tag: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "console-core-scan-batch-{}-{tag}",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn scan_batch_hits_and_files_count() {
        let dir = batch_fixture_dir("hits");
        let clean = dir.join("clean.txt");
        let dirty = dir.join("dirty.txt");
        std::fs::write(&clean, "正常文本\n").unwrap();
        std::fs::write(&dirty, format!("一行\nkey = {}\n", fake_sk())).unwrap();
        let (hits, files) =
            scan_batch([clean.to_str().unwrap(), dirty.to_str().unwrap()]).unwrap();
        assert_eq!(files, 2);
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].path, dirty.to_str().unwrap());
        assert_eq!(hits[0].hit.line, 2);
        assert_eq!(hits[0].hit.category, "密钥形状");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn scan_batch_path_level_hit_line_zero() {
        let dir = batch_fixture_dir("pathhit");
        let live = dir.join("backend").join("data").join("x-live.json");
        std::fs::create_dir_all(live.parent().unwrap()).unwrap();
        std::fs::write(&live, "{}\n").unwrap();
        let (hits, files) = scan_batch([live.to_str().unwrap()]).unwrap();
        assert_eq!(files, 1);
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].hit.line, 0);
        assert_eq!(hits[0].hit.category, "数据快照");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn scan_batch_read_failure_rejects_whole_batch() {
        let dir = batch_fixture_dir("readfail");
        let clean = dir.join("clean.txt");
        std::fs::write(&clean, "正常\n").unwrap();
        let missing = dir.join("no-such-file.txt");
        let err = scan_batch([clean.to_str().unwrap(), missing.to_str().unwrap()])
            .unwrap_err();
        assert_eq!(err.len(), 1);
        assert!(err[0].contains("scan --batch"), "读失败须明标: {}", err[0]);
        assert!(err[0].contains("no-such-file.txt"));
        // 目录同样拒绝
        assert!(scan_batch([dir.to_str().unwrap()]).is_err());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn scan_batch_empty_no_hits() {
        let (hits, files) = scan_batch([] as [&str; 0]).unwrap();
        assert!(hits.is_empty() && files == 0);
    }

    #[test]
    fn hits_never_echo_secret() {
        let secret = fake_sk();
        let hits = scan_line(1, &secret);
        let debug = format!("{:?}", hits);
        assert!(!debug.contains(&secret), "命中报告不得回显密钥原文");
    }
}
