//! Pure budget transitions. No account, invoice, session or prompt reaches this kernel.
//! The JSON parser uses f64, so every money field is a canonical decimal string.
use crate::{obj, s, J};

fn amount(case: &J, key: &str) -> Result<u64, String> {
    let value = case.get(key).map(J::as_str).unwrap_or("");
    if value.is_empty()
        || value.len() > 19
        || value.starts_with('0') && value.len() > 1
        || !value.bytes().all(|b| b.is_ascii_digit())
    {
        return Err(format!("invalid {key}"));
    }
    value
        .parse::<u64>()
        .ok()
        .filter(|n| *n <= i64::MAX as u64)
        .ok_or_else(|| format!("out of range {key}"))
}

fn add(a: u64, b: u64) -> Result<u64, String> {
    a.checked_add(b)
        .filter(|n| *n <= i64::MAX as u64)
        .ok_or_else(|| "account overflow".into())
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let cap = amount(case, "cap")?;
    let held = amount(case, "held")?;
    let spent = amount(case, "spent")?;
    let reserved = amount(case, "reserved")?;
    let used = add(held, spent)?;
    let (accepted, after_held, after_spent) = match case.get("op").map(J::as_str) {
        Some("reserve") if case.count() == 5 => {
            // An overdrawn account is frozen even for zero-cost reservations.
            if used <= cap && reserved <= cap - used {
                (true, add(held, reserved)?, spent)
            } else {
                (false, held, spent)
            }
        }
        Some("settle") if case.count() == 6 => {
            // Never discard an invoice because it exceeds the original quote.
            let actual = amount(case, "actual")?;
            let left = held.checked_sub(reserved).ok_or("missing hold")?;
            (true, left, add(spent, actual)?)
        }
        _ => return Err("unsupported budget operation".into()),
    };
    let after = add(after_held, after_spent)?;
    let value = obj(vec![
        ("accepted", J::Bool(accepted)),
        ("held", s(&after_held.to_string())),
        ("spent", s(&after_spent.to_string())),
        ("available", s(&cap.saturating_sub(after).to_string())),
        ("overrun", s(&after.saturating_sub(cap).to_string())),
    ]);
    Ok(obj(vec![("status", s("ok")), ("value", value)]))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parse;

    fn project(raw: &str) -> J {
        check_case(&parse(raw).unwrap())
            .unwrap()
            .get("value")
            .unwrap()
            .clone()
    }

    #[test]
    fn concurrent_holds_consume_one_balance() {
        let out = project(
            r#"{"op":"reserve","cap":"1000000","held":"800000","spent":"0","reserved":"800000"}"#,
        );
        assert_eq!(out.get("accepted"), Some(&J::Bool(false)));
        assert_eq!(out.get("available"), Some(&s("200000")));
        let exact = project(
            r#"{"op":"reserve","cap":"9007199254740993","held":"9007199254740992","spent":"0","reserved":"1"}"#,
        );
        assert_eq!(exact.get("held"), Some(&s("9007199254740993")));
    }

    #[test]
    fn settle_reports_overrun_without_clamping_invoice() {
        let out = project(
            r#"{"op":"settle","cap":"100","held":"80","spent":"20","reserved":"50","actual":"71"}"#,
        );
        assert_eq!(out.get("spent"), Some(&s("91")));
        assert_eq!(out.get("overrun"), Some(&s("21")));
        let frozen =
            project(r#"{"op":"reserve","cap":"100","held":"30","spent":"91","reserved":"0"}"#);
        assert_eq!(frozen.get("accepted"), Some(&J::Bool(false)));
    }

    #[test]
    fn rejects_lossy_or_inconsistent_transitions() {
        for bad in [
            r#""-1""#,
            r#""+1""#,
            r#""01""#,
            "1.0",
            "true",
            r#""9223372036854775808""#,
        ] {
            let raw =
                format!(r#"{{"op":"reserve","cap":{bad},"held":"0","spent":"0","reserved":"0"}}"#);
            assert!(check_case(&parse(&raw).unwrap()).is_err());
        }
        for bad in [
            r#"{"op":"settle","cap":"1","held":"1","spent":"0","reserved":"2","actual":"1"}"#,
            r#"{"op":"settle","cap":"1","held":"1","spent":"1","reserved":"1","actual":"9223372036854775807"}"#,
            r#"{"op":"reserve","cap":"1","held":"1","spent":"9223372036854775807","reserved":"1"}"#,
        ] {
            assert!(check_case(&parse(bad).unwrap()).is_err());
        }
    }
}
