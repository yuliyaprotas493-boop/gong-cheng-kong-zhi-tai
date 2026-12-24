use stage_e_json::parse::{parse, Number, Value};

fn num(src: &str) -> Number {
    match parse(src).unwrap() {
        Value::Num(n) => n,
        other => panic!("not a number: {:?}", other),
    }
}

#[test]
fn integer_precision_beyond_2_53() {
    let n = num("9007199254740993"); // 2^53 + 1，f64 无法精确表示
    assert!(n.is_integer());
    assert_eq!(n.as_u64(), Some(9007199254740993));
    assert_eq!(n.lexeme(), "9007199254740993");
    let big = num("18446744073709551615");
    assert_eq!(big.as_u64(), Some(u64::MAX));
    assert_eq!(big.as_i64(), None);
    assert_eq!(num("9223372036854775807").as_i64(), Some(i64::MAX));
}

#[test]
fn negative_numbers() {
    let n = num("-42");
    assert_eq!(n.as_i64(), Some(-42));
    assert_eq!(n.as_u64(), None);
    assert_eq!(num("-9223372036854775808").as_i64(), Some(i64::MIN));
    assert_eq!(num("-0").as_i64(), Some(0));
    assert_eq!(num("-2.5").as_f64(), -2.5);
    assert!(!num("-2.5").is_integer());
}

#[test]
fn scientific_notation_is_float_not_integer() {
    let n = num("1e2");
    assert!(!n.is_integer());
    assert_eq!(n.as_f64(), 100.0);
    assert_eq!(n.as_u64(), None);
    assert_eq!(num("1.5E-3").as_f64(), 0.0015);
    assert_eq!(num("2e+3").as_f64(), 2000.0);
    assert_eq!(num("1.0").as_u64(), None);
    assert_eq!(num("1e2").lexeme(), "1e2");
}

#[test]
fn overflow_and_illegal_numbers_rejected() {
    for bad in ["18446744073709551616", "-9223372036854775809", "1e309", "-1e309", "01", "-01", "1.", ".5", "+1", "1e", "1e+", "--1", "-", "0x10", "NaN", "Infinity"] {
        assert!(parse(bad).is_err(), "应拒绝 {}", bad);
    }
    assert!(parse("1e308").is_ok());
}

#[test]
fn strict_structure() {
    assert!(parse("{\"a\":1,\"a\":2}").is_err());
    assert!(parse("[1] x").is_err());
    assert!(parse("{").is_err());
    assert!(parse("\"\\ud800\"").is_err());
    let deep = "[".repeat(200) + &"]".repeat(200);
    assert!(parse(&deep).is_err());
    let v = parse(r#"{"a":[1,-2.5,true,null,"x\n\u4e2d\ud83d\ude00"],"b":{}}"#).unwrap();
    match v.get("a").unwrap() {
        Value::Arr(a) => assert_eq!(a[4], Value::Str("x\n中😀".to_string())),
        _ => panic!(),
    }
}

#[test]
fn strings_and_facades_roundtrip() {
    let v = parse(r#"{"z":"x\n\u4e2d\ud83d\ude00","a":[1,2]}"#).unwrap();
    if let Value::Arr(a) = v.get("a").unwrap() {
        assert_eq!(a.len(), 2);
    } else {
        panic!();
    }
    match v.get("z").unwrap() {
        Value::Str(s) => assert_eq!(s, "x\n中😀"),
        _ => panic!(),
    }
    let k = stage_e_json::kernel::parse(r#"{"b":1,"a":1.50}"#).unwrap();
    let mut c = String::new();
    stage_e_json::kernel::canonical(&k, &mut c);
    assert_eq!(c, r#"{"a":1.50,"b":1}"#);
    assert_eq!(k.get("a").unwrap().as_u64(), None);
    let r = stage_e_json::runtime::parse(r#"{"b":1,"a":9007199254740993}"#).unwrap();
    assert_eq!(r.get("a").unwrap().as_u64(), Some(9007199254740993));
    assert_eq!(r.to_string_compact(), r#"{"a":9007199254740993,"b":1}"#);
    let again = stage_e_json::runtime::parse(&r.to_string_pretty()).unwrap();
    assert_eq!(r.to_string_compact(), again.to_string_compact());
}
