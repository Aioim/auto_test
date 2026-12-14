//! NDJSON framing for the adapter transport.
//!
//! One line is one JSON-RPC 2.0 message. `stdout` carries protocol frames only;
//! `stderr` is log text and is handled elsewhere. The rules mirror the Python
//! sidecar's `protocol/frames.py` deliberately — a Rust host and a Python host
//! must accept and reject exactly the same byte streams:
//!
//! * one frame may not exceed 32 MB; an oversized line is drained so the next
//!   frame still starts on a clean boundary;
//! * blank lines are skipped;
//! * a line that is not JSON at all is *noise* (a user `conftest.py` printing to
//!   fd 1) and is skipped, with the caller keeping the evidence;
//! * a line that starts with `{` or parses to a non-object is a protocol error —
//!   it might be a truncated frame, and pretending otherwise hides corruption.

use std::io::{BufRead, Read};

use serde_json::Value;

/// One NDJSON frame may not exceed this many bytes (design doc §6.1).
pub const MAX_FRAME_BYTES: usize = 32 * 1024 * 1024;

/// Bytes discarded per read while draining an oversized line.
const DRAIN_CHUNK_BYTES: usize = 64 * 1024;

/// A malformed or oversized frame.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FrameError {
    pub message: String,
    pub detail: Option<String>,
}

impl FrameError {
    pub fn new(message: impl Into<String>, detail: Option<String>) -> Self {
        Self {
            message: message.into(),
            detail,
        }
    }
}

/// Short, single-line preview for logs; newlines are escaped and long lines cut.
pub fn line_preview(text: &str, limit: usize) -> String {
    let escaped = text.replace('\r', "\\r").replace('\n', "\\n");
    if escaped.chars().count() <= limit {
        return escaped;
    }
    let mut preview: String = escaped.chars().take(limit).collect();
    preview.push('…');
    preview
}

/// Serialize one message as a UTF-8 NDJSON frame (with trailing newline).
pub fn encode_frame(value: &Value) -> Result<Vec<u8>, FrameError> {
    let text = serde_json::to_string(value)
        .map_err(|error| FrameError::new("帧无法序列化为 JSON", Some(error.to_string())))?;
    let mut bytes = text.into_bytes();
    if bytes.len() > MAX_FRAME_BYTES {
        return Err(FrameError::new(
            "帧超过单行上限",
            Some(format!("{} > {MAX_FRAME_BYTES}", bytes.len())),
        ));
    }
    bytes.push(b'\n');
    Ok(bytes)
}

/// Reads NDJSON frames from a byte stream.
pub struct FrameReader<R: BufRead> {
    reader: R,
    max_bytes: usize,
}

impl<R: BufRead> FrameReader<R> {
    pub fn new(reader: R) -> Self {
        Self {
            reader,
            max_bytes: MAX_FRAME_BYTES,
        }
    }

    /// Same reader with a smaller limit; used by tests to exercise the cap.
    pub fn with_limit(reader: R, max_bytes: usize) -> Self {
        Self {
            reader,
            max_bytes: max_bytes.max(1),
        }
    }

    /// Return the next frame, or `None` at EOF.
    ///
    /// `on_noise` receives every line that is not JSON at all; the reader keeps
    /// waiting for the next real frame.
    pub fn next_frame<F: FnMut(&str)>(
        &mut self,
        mut on_noise: F,
    ) -> Result<Option<Value>, FrameError> {
        loop {
            let mut line = Vec::new();
            let read = (&mut self.reader)
                .take((self.max_bytes + 1) as u64)
                .read_until(b'\n', &mut line)
                .map_err(|error| FrameError::new("读取适配器输出失败", Some(error.to_string())))?;
            if read == 0 {
                return Ok(None);
            }
            if line.len() > self.max_bytes {
                if line.last() != Some(&b'\n') {
                    self.drain_line()?;
                }
                return Err(FrameError::new(
                    "适配器输出行超过上限",
                    Some(format!("maxBytes={}", self.max_bytes)),
                ));
            }

            let text = std::str::from_utf8(&line).map_err(|error| {
                FrameError::new("适配器输出不是 UTF-8", Some(error.to_string()))
            })?;
            let text = text.trim().trim_start_matches('\u{feff}').trim_start();
            if text.is_empty() {
                continue;
            }

            match serde_json::from_str::<Value>(text) {
                Ok(Value::Object(map)) => return Ok(Some(Value::Object(map))),
                Ok(other) => {
                    return Err(FrameError::new(
                        "适配器输出必须是 JSON 对象",
                        Some(format!(
                            "实际类型：{}；原始行：{}",
                            json_type(&other),
                            line_preview(text, 200)
                        )),
                    ));
                }
                Err(error) => {
                    if text.starts_with('{') {
                        return Err(FrameError::new(
                            "适配器输出了非 JSON 行",
                            Some(format!("{error}；原始行：{}", line_preview(text, 200))),
                        ));
                    }
                    on_noise(text);
                }
            }
        }
    }

    /// Discard the remainder of an oversized line so the next read starts clean.
    fn drain_line(&mut self) -> Result<(), FrameError> {
        let mut chunk = Vec::new();
        loop {
            chunk.clear();
            let read = (&mut self.reader)
                .take(DRAIN_CHUNK_BYTES as u64)
                .read_until(b'\n', &mut chunk)
                .map_err(|error| FrameError::new("读取适配器输出失败", Some(error.to_string())))?;
            if read == 0 || chunk.last() == Some(&b'\n') {
                return Ok(());
            }
        }
    }
}

fn json_type(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "boolean",
        Value::Number(_) => "number",
        Value::String(_) => "string",
        Value::Array(_) => "array",
        Value::Object(_) => "object",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::io::Cursor;

    fn frames(input: &str, limit: usize) -> (Vec<Value>, Vec<String>, Option<FrameError>) {
        let mut reader = FrameReader::with_limit(Cursor::new(input.as_bytes().to_vec()), limit);
        let mut seen = Vec::new();
        let mut noise = Vec::new();
        let error = loop {
            match reader.next_frame(|line| noise.push(line.to_string())) {
                Ok(Some(frame)) => seen.push(frame),
                Ok(None) => break None,
                Err(error) => break Some(error),
            }
        };
        (seen, noise, error)
    }

    #[test]
    fn encodes_one_line_per_frame() {
        let bytes =
            encode_frame(&json!({"jsonrpc": "2.0", "id": 1, "result": {}})).expect("frame encodes");
        assert!(bytes.ends_with(b"\n"));
        assert_eq!(bytes.iter().filter(|byte| **byte == b'\n').count(), 1);
        let decoded: Value = serde_json::from_slice(&bytes[..bytes.len() - 1]).expect("json");
        assert_eq!(decoded["id"], 1);
    }

    #[test]
    fn reads_frames_and_skips_blank_lines() {
        let (seen, noise, error) = frames(
            "\n  \n{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"ok\":true}}\n",
            MAX_FRAME_BYTES,
        );
        assert!(error.is_none());
        assert!(noise.is_empty());
        assert_eq!(seen.len(), 1);
        assert_eq!(seen[0]["result"]["ok"], true);
    }

    #[test]
    fn skips_non_json_noise_but_keeps_it_as_evidence() {
        let (seen, noise, error) = frames(
            "2026-01-01 DEBUG Loading YAML file: demo.yaml\n{\"jsonrpc\":\"2.0\",\"id\":7,\"result\":1}\n",
            MAX_FRAME_BYTES,
        );
        assert!(error.is_none(), "{error:?}");
        assert_eq!(seen.len(), 1);
        assert_eq!(seen[0]["id"], 7);
        assert_eq!(noise.len(), 1);
        assert!(noise[0].contains("Loading YAML"));
    }

    #[test]
    fn rejects_a_truncated_frame_that_starts_with_a_brace() {
        let (seen, _noise, error) = frames("{\"broken\": \n", MAX_FRAME_BYTES);
        assert!(seen.is_empty());
        let error = error.expect("truncated frame is an error");
        assert!(error.message.contains("非 JSON"));
        assert!(error.detail.unwrap_or_default().contains("broken"));
    }

    #[test]
    fn rejects_json_that_is_not_an_object() {
        let (_seen, _noise, error) = frames("42\n", MAX_FRAME_BYTES);
        assert!(error
            .expect("non-object is rejected")
            .message
            .contains("对象"));
    }

    #[test]
    fn rejects_invalid_utf8() {
        let mut input = b"{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":\"".to_vec();
        input.push(0xff);
        input.extend_from_slice(b"\"}\n");
        let mut reader = FrameReader::with_limit(Cursor::new(input), MAX_FRAME_BYTES);
        let error = reader
            .next_frame(|_| {})
            .expect_err("invalid utf-8 is rejected");
        assert!(error.message.contains("UTF-8"));
    }

    #[test]
    fn rejects_and_drains_an_overlong_line_then_keeps_reading() {
        let mut input = String::from("x");
        input.push_str(&"a".repeat(200));
        input.push('\n');
        input.push_str("{\"jsonrpc\":\"2.0\",\"id\":2,\"result\":\"next\"}\n");
        let mut reader = FrameReader::with_limit(Cursor::new(input.into_bytes()), 128);

        let error = reader
            .next_frame(|_| {})
            .expect_err("overlong line is rejected");
        assert!(error.message.contains("超过上限"));

        // The oversized line was drained, so the next frame is intact.
        let frame = reader
            .next_frame(|_| {})
            .expect("next frame reads")
            .expect("next frame exists");
        assert_eq!(frame["id"], 2);
    }

    #[test]
    fn reports_eof_after_the_last_frame() {
        let (seen, _noise, error) = frames("{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":1}\n", 4096);
        assert!(error.is_none());
        assert_eq!(seen.len(), 1);
        let mut reader = FrameReader::with_limit(Cursor::new(b"".to_vec()), 4096);
        assert!(reader.next_frame(|_| {}).expect("eof is fine").is_none());
    }
}
