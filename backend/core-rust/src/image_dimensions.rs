// image_dimensions.rs —— 图片宽高范围判定核
// 自 Python 迁入 Rust 单判定（加速Rust31 工部施工待刑部
// 独立审，本地未推云端；真派证据见前端证据文件）。
// 范围：backend/orca/acp_images.py _dimensions 判定——
// type(width) is not int 或 type(height) is not int
// （bool/int 子类均排除）或 width<1 或 height<1 或
// width>8192 或 height>8192 或 width*height>20_000_000
// 则 raise ImageInputError(
// 'image_dimensions_out_of_range')，否则返回
// (width, height)。唯一来源本文件 console-core
// image-dimensions-check --stdin kind
// `image_dimensions`。Python 薄壳只提取布尔/数值事实并
// 保 oracle 短路顺序（width 精确 int→height 精确 int→
// 数值比较；短路未取事实标 null 且 Rust 校验一致性）：
// width 非精确时 heightExactInt/width/height 须 null；
// width 精确但 height 非精确时 width/height 须 null
// （oracle 尚未求值数值比较）；两者精确时 width/height
// 须为钳制到 [-1,8193] 的整数。钳制等价：合法域
// 1..8192 在钳制区间内不变，域外映射到 -1/0/8193
// 仍非法，乘积只在两者入域时决定，钳制不改变判定，
// 且巨大 int 原文不入 stdin。图片字节/路径/密钥不入
// stdin，env 仅 PATH 由 Python 侧守。事实不一致/畸形/
// bogus exit 2。原判定留 _dimensions_python 作 oracle/
// 回滚（IMAGE_DIMENSIONS_RUST_CHECK=0 纯 Python 降级
// 非等价明标）；二进制缺失/超时/畸形/假 verdict 护栏
// 拒绝时 fail-closed：raise 同一 ImageInputError，绝不
// 放行，记 LAST_IMAGE_DIMENSIONS_RUST_ERROR，不造绿。
// 假 verdict 护栏（Python 侧）：verdict 须与全部事实
// expected 严格相等（guard 只拒不放行，放行仍须 Rust
// verdict）；语义级假 verdict 属二进制信任边界，不
// 宣称全拦。未迁明标：PNG/JPEG 解析、文件读取与
// load/validate 其余逻辑留 Python。

use crate::{obj, parse, s, to_string, J};
use std::process::ExitCode;

const MAX_DIMENSION: i64 = 8192;
const MAX_PIXELS: i64 = 20_000_000;
const CLAMP_LO: i64 = -1;
const CLAMP_HI: i64 = 8193;

fn str_field<'a>(case: &'a J, name: &str) -> Result<&'a str, String> {
    match case.get(name) {
        Some(J::Str(t)) => Ok(t.as_str()),
        _ => Err(format!("case 缺字符串 {name}")),
    }
}

fn bool_field(case: &J, name: &str) -> Result<bool, String> {
    match case.get(name) {
        Some(J::Bool(b)) => Ok(*b),
        _ => Err(format!("case 缺布尔 {name}")),
    }
}

/// 布尔或 null；want 与实际不一致 = 事实不一致畸形。
fn opt_bool_field(case: &J, name: &str, want: bool) -> Result<Option<bool>, String> {
    match case.get(name) {
        Some(J::Null) => {
            if want {
                Err(format!("{name} 应为布尔却为 null（事实不一致）"))
            } else {
                Ok(None)
            }
        }
        Some(J::Bool(b)) => {
            if want {
                Ok(Some(*b))
            } else {
                Err(format!("{name} 短路未取应为 null（事实不一致）"))
            }
        }
        _ => Err(format!("case 缺布尔或 null {name}")),
    }
}

/// 钳制整数或 null；want 与实际不一致 = 事实不一致畸形，
/// 非 null 时须为整数且在 [CLAMP_LO, CLAMP_HI] 内。
fn opt_clamped_field(case: &J, name: &str, want: bool) -> Result<Option<i64>, String> {
    match case.get(name) {
        Some(J::Null) => {
            if want {
                Err(format!("{name} 应为数值却为 null（事实不一致）"))
            } else {
                Ok(None)
            }
        }
        Some(J::Num(n)) => {
            if !want {
                return Err(format!("{name} 短路未取应为 null（事实不一致）"));
            }
            if !n.is_finite() || n.fract() != 0.0
                || *n < CLAMP_LO as f64 || *n > CLAMP_HI as f64 {
                return Err(format!("{name} 须为 [{CLAMP_LO},{CLAMP_HI}] 钳制整数"));
            }
            Ok(Some(*n as i64))
        }
        _ => Err(format!("case 缺数值或 null {name}")),
    }
}

/// _dimensions 判定：valid 一决定。
fn image_dimensions_case(case: &J) -> Result<String, String> {
    let width_exact = bool_field(case, "widthExactInt")?;
    let height_exact = opt_bool_field(case, "heightExactInt", width_exact)?;
    let both_exact = width_exact && height_exact == Some(true);
    let width = opt_clamped_field(case, "width", both_exact)?;
    let height = opt_clamped_field(case, "height", both_exact)?;
    let valid = both_exact && {
        let (w, h) = (width.unwrap(), height.unwrap());
        (1..=MAX_DIMENSION).contains(&w)
            && (1..=MAX_DIMENSION).contains(&h)
            && w * h <= MAX_PIXELS
    };
    Ok(to_string(&obj(vec![("valid", J::Bool(valid))])))
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let value = match str_field(case, "kind")? {
        "image_dimensions" => image_dimensions_case(case)?,
        kind => return Err(format!("未知 kind: {kind}")),
    };
    Ok(obj(vec![("status", s("ok")), ("value", s(&value))]))
}

pub fn image_dimensions_check_stdin_cli() -> ExitCode {
    use std::io::Read as _;
    let malformed = |msg: &str| -> ExitCode {
        println!("{}", to_string(&obj(vec![
            ("ok", J::Bool(false)),
            ("code", s("malformed")),
            ("error", s(&format!("输入畸形: {msg}"))),
        ])));
        ExitCode::from(2)
    };
    let mut text = String::new();
    if std::io::stdin().read_to_string(&mut text).is_err() {
        return malformed("stdin 不是合法 UTF-8");
    }
    let doc = match parse(&text) {
        Ok(v) => v,
        Err(e) => return malformed(&format!("JSON 解析失败: {e}")),
    };
    let cases: Vec<J> = match doc.get("cases") {
        Some(J::Arr(items)) => items.clone(),
        _ => return malformed("cases 须为数组"),
    };
    let mut results: Vec<J> = Vec::new();
    for case in &cases {
        match check_case(case) {
            Ok(r) => results.push(r),
            Err(e) => return malformed(&e),
        }
    }
    println!("{}", to_string(&obj(vec![
        ("ok", J::Bool(true)),
        ("results", J::Arr(results)),
    ])));
    ExitCode::from(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn verdict_of(text: &str) -> String {
        check_case(&parse(text).unwrap()).unwrap()
            .get("value").unwrap().as_str().to_string()
    }

    fn case(w_exact: bool, h_exact: Option<bool>,
            w: Option<i64>, h: Option<i64>) -> String {
        let oi = |v: Option<i64>| v.map(|n| n.to_string()).unwrap_or("null".into());
        let ob = |v: Option<bool>| v.map(|b| b.to_string()).unwrap_or("null".into());
        format!(concat!(
            r#"{{"kind":"image_dimensions","widthExactInt":{}, "#,
            r#""heightExactInt":{},"width":{},"height":{}}}"#),
            w_exact, ob(h_exact), oi(w), oi(h))
    }

    #[test]
    fn image_dimensions_paths() {
        // 正常 / 最小 / 单边最大
        assert_eq!(verdict_of(&case(true, Some(true), Some(800), Some(600))),
                   r#"{"valid":true}"#);
        assert_eq!(verdict_of(&case(true, Some(true), Some(1), Some(1))),
                   r#"{"valid":true}"#);
        assert_eq!(verdict_of(&case(true, Some(true), Some(8192), Some(1))),
                   r#"{"valid":true}"#);
        assert_eq!(verdict_of(&case(true, Some(true), Some(1), Some(8192))),
                   r#"{"valid":true}"#);
        // 乘积临界：4472*4472=19998784 放行，4473*4472 超限
        assert_eq!(verdict_of(&case(true, Some(true), Some(4472), Some(4472))),
                   r#"{"valid":true}"#);
        assert_eq!(verdict_of(&case(true, Some(true), Some(4473), Some(4472))),
                   r#"{"valid":false}"#);
        // 双边最大乘积超限 / 钳制哨兵 -1、0、8193 非法
        assert_eq!(verdict_of(&case(true, Some(true), Some(8192), Some(8192))),
                   r#"{"valid":false}"#);
        for (w, h) in [(-1, 5), (0, 5), (8193, 1), (5, -1), (5, 0), (1, 8193)] {
            assert_eq!(verdict_of(&case(true, Some(true), Some(w), Some(h))),
                       r#"{"valid":false}"#, "{w}x{h}");
        }
        // 非精确 int 短路：width 非精确 / height 非精确
        assert_eq!(verdict_of(&case(false, None, None, None)),
                   r#"{"valid":false}"#);
        assert_eq!(verdict_of(&case(true, Some(false), None, None)),
                   r#"{"valid":false}"#);
    }

    #[test]
    fn fact_inconsistency_malformed() {
        // width 非精确却带后续事实
        assert!(check_case(&parse(&case(false, Some(true), None, None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(false, None, Some(5), None)).unwrap()).is_err());
        // width 精确 heightExact null / height 非精确却带数值
        assert!(check_case(&parse(&case(true, None, None, None)).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(false), Some(5), Some(5))).unwrap()).is_err());
        // 两者精确却数值 null / 超钳制域 / 小数
        assert!(check_case(&parse(&case(true, Some(true), None, Some(5))).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(true), Some(8194), Some(5))).unwrap()).is_err());
        assert!(check_case(&parse(&case(true, Some(true), Some(-2), Some(5))).unwrap()).is_err());
        let text = case(true, Some(true), Some(5), Some(5))
            .replace("\"width\":5", "\"width\":5.5");
        assert!(check_case(&parse(&text).unwrap()).is_err());
        // 类型错 / bogus kind / 缺字段
        let text = case(true, Some(true), Some(5), Some(5))
            .replace("\"widthExactInt\":true", "\"widthExactInt\":1");
        assert!(check_case(&parse(&text).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"bogus"}"#).unwrap()).is_err());
        assert!(check_case(&parse(r#"{"kind":"image_dimensions"}"#).unwrap()).is_err());
    }
}
