// Private pipe protocol. Both directions: CC01 | u64 request number | u32
// byte length (network order) | UTF-8 batch-check JSON. No command dispatch.
// Invalid envelopes end the session. Individual case failures stay in results.
use crate::{batch::judge_batch, parse, to_string};
use std::io::{self, Read, Write};
use std::process::ExitCode;

const MAX_FRAME: usize = 8 * 1024 * 1024;
const VERSION: &[u8] = b"CC01";

fn invalid() -> io::Error {
    io::Error::from(io::ErrorKind::InvalidData)
}

fn serve(mut input: impl Read, mut output: impl Write) -> io::Result<()> {
    let mut header = [0u8; 16];
    let mut seq = 0u64;
    loop {
        // EOF is clean only at a frame boundary.
        if input.read(&mut header[..1])? == 0 {
            return Ok(());
        }
        input.read_exact(&mut header[1..])?;
        seq = seq.checked_add(1).ok_or_else(invalid)?;
        if &header[..4] != VERSION || header[4..12] != seq.to_be_bytes() {
            return Err(invalid());
        }
        let size = u32::from_be_bytes(header[12..].try_into().unwrap()) as usize;
        if !(1..=MAX_FRAME).contains(&size) {
            return Err(invalid());
        }
        let reply = {
            let mut bytes = vec![0; size];
            input.read_exact(&mut bytes)?;
            let text = std::str::from_utf8(&bytes).map_err(|_| invalid())?;
            let doc = parse(text).map_err(|_| invalid())?;
            judge_batch(&doc).map_err(|_| invalid())?
        };
        let body = to_string(&reply);
        if body.len() > MAX_FRAME {
            return Err(invalid());
        }
        header[12..].copy_from_slice(&(body.len() as u32).to_be_bytes());
        output.write_all(&header)?;
        output.write_all(body.as_bytes())?;
        output.flush()?;
    }
}

pub fn run() -> ExitCode {
    match serve(io::stdin().lock(), io::stdout().lock()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::from(2),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frame(id: u64, data: &[u8]) -> Vec<u8> {
        let mut wire = VERSION.to_vec();
        wire.extend(id.to_be_bytes());
        wire.extend((data.len() as u32).to_be_bytes());
        wire.extend(data);
        wire
    }

    #[test]
    fn batches_are_independent() {
        let a = r#"{"cases":[{"check":"unknown","case":{}}]}"#;
        let b = r#"{"cases":[{"check":"route-attention","case":{"kind":"attention_counts","items":[],"containerError":null}}]}"#;
        let mut input = vec![];
        let mut expected = vec![];
        for (id, text) in [(1, a), (2, b)] {
            input.extend(frame(id, text.as_bytes()));
            let answer = judge_batch(&parse(text).unwrap()).unwrap();
            expected.extend(frame(id, to_string(&answer).as_bytes()));
        }
        let mut actual = vec![];
        serve(&input[..], &mut actual).unwrap();
        assert_eq!(actual, expected);
    }

    #[test]
    fn rejects_bad_frames_without_results() {
        let valid = br#"{"cases":[{}]}"#;
        let mut version = frame(1, valid);
        version[3] = b'2';
        let mut large = frame(1, valid);
        large[12..16].copy_from_slice(&u32::MAX.to_be_bytes());
        let mut partial = frame(1, valid);
        partial.pop();
        for wire in [
            version,
            large,
            partial,
            vec![b'C'],
            frame(0, valid),
            frame(2, valid),
            frame(1, b""),
            frame(1, &[0xff]),
            frame(1, b"{"),
            frame(1, b"{}"),
        ] {
            let mut output = vec![];
            assert!(serve(&wire[..], &mut output).is_err());
            assert!(output.is_empty());
        }
    }
}
