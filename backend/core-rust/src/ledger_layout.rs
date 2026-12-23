//! Checked copy and replacement ranges for one active goal in a flat ledger.
//! No path, text, identity, receipt, or credential enters this calculation.
//! All integers cross the JSON boundary as exact unsigned decimal strings.
use crate::{obj, s, J};

const MAX_RANGES: usize = 256;
const MAX_BYTES: u64 = i64::MAX as u64;

fn bytes(value: &J) -> Result<u64, String> {
    let raw = value.as_str();
    if raw.is_empty()
        || raw.len() > 19
        || raw.starts_with('0')
        || !raw.bytes().all(|b| b.is_ascii_digit())
    {
        return Err("invalid byte count".into());
    }
    raw.parse()
        .ok()
        .filter(|&n| n <= MAX_BYTES)
        .ok_or_else(|| "byte count out of range".into())
}

fn plus(a: u64, b: u64) -> Result<u64, String> {
    a.checked_add(b)
        .filter(|&n| n <= MAX_BYTES)
        .ok_or_else(|| "file offset overflow".into())
}

fn decimal(n: u64) -> J {
    s(&n.to_string())
}

pub(crate) fn check_case(case: &J) -> Result<J, String> {
    let Some(J::Arr(ranges)) = case.get("ranges") else {
        return Err("missing ledger ranges".into());
    };
    if case.count() != 2 || !(3..=MAX_RANGES).contains(&ranges.len()) {
        return Err("invalid ledger range count".into());
    }
    let total = bytes(case.get("size").ok_or("missing input size")?)?;
    let mut output = 0;
    let mut end = 0;
    let mut last_edit_end = 0;
    let mut offsets = Vec::with_capacity(ranges.len());
    let mut transfers = Vec::with_capacity(ranges.len());
    let (mut roots, mut streams, mut children) = (0, 0, 0);
    let (mut task_edit, mut event_edit) = (false, false);
    for raw in ranges {
        let J::Arr(row) = raw else {
            return Err("invalid ledger range".into());
        };
        let [kind, at, length, replacement] = row.as_slice() else {
            return Err("invalid ledger range shape".into());
        };
        let start = bytes(at)?;
        let old = bytes(length)?;
        // The gaps contain object keys and JSON punctuation. An edit may
        // replace a single complete value, never touch the gap or outer EOF.
        if start <= end {
            return Err("unsorted, adjacent or overlapping values".into());
        }
        output = plus(output, start - end)?;
        offsets.push(decimal(output));
        end = plus(start, old)?;
        if end >= total {
            return Err("value outside document".into());
        }
        let edit = !matches!(replacement, J::Null);
        match kind.as_str() {
            "root" => {
                roots += 1;
                task_edit |= edit;
            }
            "step" => {
                children += 1;
                task_edit |= edit;
            }
            "events" => {
                streams += 1;
                event_edit |= edit;
            }
            "fixed" if !edit => {}
            _ => return Err("unexpected mutable section".into()),
        }
        if edit {
            let new = bytes(replacement)?;
            transfers.push(J::Arr(vec![decimal(start - last_edit_end), decimal(old)]));
            last_edit_end = end;
            output = plus(output, new)?;
        } else {
            output = plus(output, old)?;
        }
    }
    if roots != 1 || streams != 1 || children == 0 || !task_edit || !event_edit {
        return Err("incomplete goal publication".into());
    }
    let size = plus(output, total - end)?;
    let layout = obj(vec![
        ("offsets", J::Arr(offsets)),
        ("transfers", J::Arr(transfers)),
        ("tail", decimal(total - last_edit_end)),
        ("size", decimal(size)),
    ]);
    Ok(obj(vec![("status", s("ok")), ("value", layout)]))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::parse;

    fn case() -> J {
        parse(
            r#"{"size":"90","ranges":[["fixed","5","5",null],["root","14","6","10"],
            ["step","32","9","3"],["step","50","2",null],["events","57","6","12"]]}"#,
        )
        .unwrap()
    }

    fn alter(idx: usize, field: usize, value: J) -> J {
        let mut case = case();
        let J::Obj(map) = &mut case else {
            unreachable!()
        };
        let J::Arr(rows) = &mut map[1].1 else {
            unreachable!()
        };
        let J::Arr(row) = &mut rows[idx] else {
            unreachable!()
        };
        row[field] = value;
        case
    }

    #[test]
    fn original_and_published_offsets_are_distinct() {
        let result = check_case(&case()).unwrap();
        let expected = parse(r#"{"offsets":["5","14","36","48","55"],"transfers":[["14","6"],["12","9"],["16","6"]],"tail":"27","size":"94"}"#).unwrap();
        assert_eq!(result.get("value"), Some(&expected));
    }

    #[test]
    fn gaps_and_bounds_are_mandatory() {
        for start in ["0", "1", "19", "20", "50", "88", "9223372036854775807"] {
            assert!(check_case(&alter(2, 1, s(start))).is_err());
        }
        for bad in [
            J::Num(3.0),
            J::Bool(true),
            s("03"),
            s("+2"),
            s("-2"),
            s("3.0"),
            s("18446744073709551616"),
        ] {
            assert!(check_case(&alter(1, 2, bad)).is_err());
        }
        assert!(check_case(&alter(4, 2, s("33"))).is_err());
        assert!(check_case(&alter(1, 3, decimal(MAX_BYTES))).is_err());
    }

    #[test]
    fn rejects_partial_or_unrelated_updates() {
        assert!(check_case(&alter(0, 3, s("9"))).is_err());
        assert!(check_case(&alter(4, 3, J::Null)).is_err());
        assert!(check_case(&alter(1, 0, s("step"))).is_err());
        assert!(check_case(&alter(3, 0, s("root"))).is_err());
        assert!(check_case(&alter(3, 0, s("events"))).is_err());
        assert!(check_case(&alter(3, 0, s("unknown"))).is_err());
    }

    #[test]
    fn all_supported_counts_reconstruct_the_document() {
        for count in 3..=MAX_RANGES + 1 {
            let mut input = Vec::new();
            let mut expected = Vec::new();
            let mut offsets = Vec::new();
            let mut ranges = Vec::new();
            let mut changes = Vec::new();
            for i in 0..count {
                let kind = match i {
                    0 => "root",
                    1 => "events",
                    2 => "step",
                    _ if i % 3 == 0 => "fixed",
                    _ => "step",
                };
                let gap = vec![b','; 1 + ((i * 5 + count) % 23)];
                let old = vec![b'o'; 1 + ((i * 3 + count) % 17)];
                let new = vec![b'n'; 1 + ((i * 9 + count) % 19)];
                input.extend_from_slice(&gap);
                expected.extend_from_slice(&gap);
                let start = decimal(input.len() as u64);
                offsets.push(decimal(expected.len() as u64));
                input.extend_from_slice(&old);
                let field = if kind == "fixed" || (i >= 3 && i % 7 == 0) {
                    expected.extend_from_slice(&old);
                    J::Null
                } else {
                    expected.extend_from_slice(&new);
                    let length = decimal(new.len() as u64);
                    changes.push(new);
                    length
                };
                ranges.push(J::Arr(vec![
                    s(kind),
                    start,
                    decimal(old.len() as u64),
                    field,
                ]));
            }
            input.push(b'}');
            expected.push(b'}');
            let request = obj(vec![
                ("size", decimal(input.len() as u64)),
                ("ranges", J::Arr(ranges)),
            ]);
            let response = check_case(&request);
            if count > MAX_RANGES {
                assert!(response.is_err());
                continue;
            }
            let response = response.unwrap();
            let value = response.get("value").unwrap();
            assert_eq!(value.get("offsets"), Some(&J::Arr(offsets)));
            assert_eq!(value.get("size"), Some(&decimal(expected.len() as u64)));
            let Some(J::Arr(ops)) = value.get("transfers") else {
                panic!("missing plan")
            };
            assert_eq!(ops.len(), changes.len());
            let mut actual = Vec::new();
            let mut src = 0;
            for (op, new) in ops.iter().zip(changes) {
                let J::Arr(pair) = op else {
                    panic!("invalid transfer")
                };
                let end = src + bytes(&pair[0]).unwrap() as usize;
                actual.extend_from_slice(&input[src..end]);
                actual.extend_from_slice(&new);
                src = end + bytes(&pair[1]).unwrap() as usize;
            }
            assert_eq!(
                value.get("tail"),
                Some(&decimal((input.len() - src) as u64))
            );
            actual.extend_from_slice(&input[src..]);
            assert_eq!(actual, expected);
        }
    }

    #[test]
    fn exact_beyond_floating_point_integers() {
        let c = parse(r#"{"size":"9007199254741033","ranges":[["root","9007199254740993","3",null],["step","9007199254741001","5","8"],["events","9007199254741011","6","5"]]}"#).unwrap();
        let result = check_case(&c).unwrap();
        assert_eq!(
            result.get("value").unwrap().get("size"),
            Some(&s("9007199254741035"))
        );
    }
}
