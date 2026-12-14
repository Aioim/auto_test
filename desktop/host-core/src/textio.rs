//! Text boundary: decode, LF normalization, content version, and EOL/BOM
//! restoration on write.
//!
//! The desktop contract has one rule: **the text on the wire is always LF**.
//! Line endings and a UTF-8 BOM belong to the file on disk; on write we read the
//! file being replaced and restore them line by line. The version is always
//! `sha1(lf_text)[:16]`, shared by read, write and undo — if the three ever
//! disagree, the save right after a save hits a false `E_CONFLICT`.
//!
//! This mirrors the Python sidecar's `services/textio.py` byte for byte so a
//! Rust host and a Python host produce identical versions for identical files.

use std::fmt::Write as _;

/// UTF-8 byte order mark, stripped from the text view and restored on write.
pub const UTF8_BOM: &[u8] = b"\xef\xbb\xbf";

const LF: &str = "\n";
const CRLF: &str = "\r\n";
const CR: &str = "\r";

/// Dominant line ending, decided by "does it occur", matching the old rule.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Eol {
    Lf,
    Crlf,
    Cr,
}

impl Eol {
    pub fn as_str(self) -> &'static str {
        match self {
            Eol::Lf => "lf",
            Eol::Crlf => "crlf",
            Eol::Cr => "cr",
        }
    }

    pub fn ending(self) -> &'static str {
        match self {
            Eol::Lf => LF,
            Eol::Crlf => CRLF,
            Eol::Cr => CR,
        }
    }
}

/// One file's LF view plus the per-line endings needed to restore it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodedText {
    /// Normalized text: only `\n` line breaks, no BOM.
    pub text: String,
    /// `endings[i]` follows `text.split('\n')[i]`; the last line has `""` when
    /// the file does not end with a newline.
    pub endings: Vec<&'static str>,
    /// Dominant ending of the original bytes.
    pub eol: Eol,
    /// Whether the file started with a UTF-8 BOM.
    pub bom: bool,
}

/// Decode bytes into the LF view.
///
/// Invalid UTF-8 is replaced (`errors="replace"`), matching the Python decoder;
/// a Rust host must never refuse to open a file the editor can still show.
pub fn decode(raw: &[u8]) -> DecodedText {
    let (bom, body) = match raw.strip_prefix(UTF8_BOM) {
        Some(body) => (true, body),
        None => (false, raw),
    };
    let decoded = String::from_utf8_lossy(body).into_owned();
    let eol = eol_of(&decoded);
    let (lines, endings) = split_lines(&decoded);
    DecodedText {
        text: lines.join(LF),
        endings,
        eol,
        bom,
    }
}

/// Dominant ending by occurrence: CRLF wins over CR, CR wins over LF.
pub fn eol_of(text: &str) -> Eol {
    if text.contains(CRLF) {
        Eol::Crlf
    } else if text.contains(CR) {
        Eol::Cr
    } else {
        Eol::Lf
    }
}

/// `\r\n` and lone `\r` become `\n`; text without CR is returned unchanged.
pub fn normalize_newlines(text: &str) -> String {
    if !text.contains(CR) {
        return text.to_string();
    }
    text.replace(CRLF, LF).replace(CR, LF)
}

/// Content version: first 16 hex chars of the SHA-1 of the LF text.
pub fn text_version(lf_text: &str) -> String {
    sha1_hex(lf_text.as_bytes()).chars().take(16).collect()
}

/// Write an LF text back using the previous file's endings.
///
/// `previous` = `None` (new file) keeps LF and adds no BOM: a new file has no
/// history, so it gets the most portable ending and exactly the text the client
/// sent.
pub fn restore_endings(new_lf: &str, previous: Option<&DecodedText>) -> String {
    let Some(previous) = previous else {
        return new_lf.to_string();
    };
    let dominant = previous.eol.ending();
    let previous_lines: Vec<&str> = previous.text.split('\n').collect();
    let next_lines: Vec<&str> = new_lf.split('\n').collect();
    let endings = align_endings(&previous_lines, &previous.endings, &next_lines, dominant);
    next_lines
        .iter()
        .zip(endings.iter())
        .map(|(line, ending)| format!("{line}{ending}"))
        .collect()
}

/// Keep the ending of every line that did not move.
///
/// Same line count: position-wise reuse (the common "edit a few words in
/// place"). Different count: reuse the common prefix/suffix, and use the
/// dominant ending for inserted or rewritten lines. In every path the last line
/// has no ending and the middle lines always do.
pub fn align_endings(
    previous_lines: &[&str],
    previous_endings: &[&str],
    next_lines: &[&str],
    dominant: &str,
) -> Vec<String> {
    let mut result: Vec<String> = vec![dominant.to_string(); next_lines.len()];
    let previous_count = previous_lines.len();
    let next_count = next_lines.len();

    if previous_count == next_count {
        for index in 0..next_count {
            if index < previous_endings.len() {
                result[index] = previous_endings[index].to_string();
            }
        }
    } else {
        let mut prefix = 0;
        while prefix < previous_count
            && prefix < next_count
            && previous_lines[prefix] == next_lines[prefix]
        {
            prefix += 1;
        }
        let mut suffix = 0;
        while suffix < previous_count - prefix
            && suffix < next_count - prefix
            && previous_lines[previous_count - 1 - suffix] == next_lines[next_count - 1 - suffix]
        {
            suffix += 1;
        }
        for index in 0..prefix {
            if index < previous_endings.len() {
                result[index] = previous_endings[index].to_string();
            }
        }
        for index in 0..suffix {
            let source = previous_count - 1 - index;
            let target = next_count - 1 - index;
            if source < previous_endings.len() {
                result[target] = previous_endings[source].to_string();
            }
        }
    }

    for index in 0..result.len().saturating_sub(1) {
        if result[index].is_empty() {
            result[index] = dominant.to_string();
        }
    }
    if let Some(last) = result.last_mut() {
        last.clear();
    }
    result
}

/// Split on CRLF / CR / LF, returning the line contents and their endings.
fn split_lines(text: &str) -> (Vec<&str>, Vec<&'static str>) {
    let bytes = text.as_bytes();
    let mut lines = Vec::new();
    let mut endings = Vec::new();
    let mut start = 0usize;
    let mut index = 0usize;
    while index < bytes.len() {
        match bytes[index] {
            b'\r' => {
                lines.push(&text[start..index]);
                if index + 1 < bytes.len() && bytes[index + 1] == b'\n' {
                    endings.push(CRLF);
                    index += 2;
                } else {
                    endings.push(CR);
                    index += 1;
                }
                start = index;
            }
            b'\n' => {
                lines.push(&text[start..index]);
                endings.push(LF);
                index += 1;
                start = index;
            }
            _ => index += 1,
        }
    }
    lines.push(&text[start..]);
    endings.push("");
    (lines, endings)
}

/// SHA-1, hand-rolled because the host must not gain a dependency just to hash
/// a file's text (and it keeps the version byte-identical to Python's).
pub(crate) fn sha1_hex(data: &[u8]) -> String {
    let mut state: [u32; 5] = [
        0x6745_2301,
        0xEFCD_AB89,
        0x98BA_DCFE,
        0x1032_5476,
        0xC3D2_E1F0,
    ];
    let bit_len = (data.len() as u64).wrapping_mul(8);

    let mut message = Vec::with_capacity(data.len() + 72);
    message.extend_from_slice(data);
    message.push(0x80);
    while message.len() % 64 != 56 {
        message.push(0);
    }
    message.extend_from_slice(&bit_len.to_be_bytes());

    for chunk in message.chunks(64) {
        let mut words = [0u32; 80];
        for (index, word) in words.iter_mut().take(16).enumerate() {
            let offset = index * 4;
            *word = u32::from_be_bytes([
                chunk[offset],
                chunk[offset + 1],
                chunk[offset + 2],
                chunk[offset + 3],
            ]);
        }
        for index in 16..80 {
            words[index] =
                (words[index - 3] ^ words[index - 8] ^ words[index - 14] ^ words[index - 16])
                    .rotate_left(1);
        }

        let [mut a, mut b, mut c, mut d, mut e] = state;
        for (index, word) in words.iter().enumerate() {
            let (f, k) = match index {
                0..=19 => ((b & c) | ((!b) & d), 0x5A82_7999),
                20..=39 => (b ^ c ^ d, 0x6ED9_EBA1),
                40..=59 => ((b & c) | (b & d) | (c & d), 0x8F1B_BCDC),
                _ => (b ^ c ^ d, 0xCA62_C1D6),
            };
            let temp = a
                .rotate_left(5)
                .wrapping_add(f)
                .wrapping_add(e)
                .wrapping_add(k)
                .wrapping_add(*word);
            e = d;
            d = c;
            c = b.rotate_left(30);
            b = a;
            a = temp;
        }
        state[0] = state[0].wrapping_add(a);
        state[1] = state[1].wrapping_add(b);
        state[2] = state[2].wrapping_add(c);
        state[3] = state[3].wrapping_add(d);
        state[4] = state[4].wrapping_add(e);
    }

    let mut hex = String::with_capacity(40);
    for word in state {
        let _ = write!(hex, "{word:08x}");
    }
    hex
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn crlf_is_normalized_and_endings_recorded() {
        let decoded = decode(b"a\r\nb\r\n");
        assert_eq!(decoded.text, "a\nb\n");
        assert_eq!(decoded.endings, vec!["\r\n", "\r\n", ""]);
        assert_eq!(decoded.eol, Eol::Crlf);
        assert!(!decoded.bom);
    }

    #[test]
    fn bom_is_stripped_and_reported() {
        let decoded = decode(b"\xef\xbb\xbfa\n");
        assert_eq!(decoded.text, "a\n");
        assert!(decoded.bom);
        assert_eq!(decoded.eol, Eol::Lf);
    }

    #[test]
    fn mixed_endings_keep_their_kind() {
        let decoded = decode(b"a\r\nb\nc\rd");
        assert_eq!(decoded.text, "a\nb\nc\nd");
        assert_eq!(decoded.endings, vec!["\r\n", "\n", "\r", ""]);
        assert_eq!(decoded.eol, Eol::Crlf);
    }

    #[test]
    fn empty_file_has_one_empty_line() {
        let decoded = decode(b"");
        assert_eq!(decoded.text, "");
        assert_eq!(decoded.endings, vec![""]);
        assert_eq!(decoded.eol, Eol::Lf);
    }

    #[test]
    fn no_trailing_newline_is_preserved() {
        let decoded = decode(b"a\nb");
        assert_eq!(decoded.text, "a\nb");
        assert_eq!(decoded.endings, vec!["\n", ""]);
    }

    #[test]
    fn normalize_newlines_handles_lone_cr() {
        assert_eq!(normalize_newlines("a\r\nb\rc"), "a\nb\nc");
        assert_eq!(normalize_newlines("a\nb"), "a\nb");
    }

    #[test]
    fn invalid_utf8_is_replaced_not_rejected() {
        let decoded = decode(b"a\xffb\n");
        assert!(decoded.text.starts_with("a\u{fffd}b"));
    }

    #[test]
    fn invalid_utf8_replacement_matches_pythons_errors_replace() {
        // Python: b"\xe2\x82" -> "\ufffd"; b"a\xff\xfeb" -> "a\ufffd\ufffdb";
        // b"\xed\xa0\x80" (surrogate) -> three replacements.
        assert_eq!(decode(b"\xe2\x82").text, "\u{fffd}");
        assert_eq!(decode(b"a\xff\xfeb").text, "a\u{fffd}\u{fffd}b");
        assert_eq!(decode(b"\xed\xa0\x80").text, "\u{fffd}\u{fffd}\u{fffd}");
    }

    #[test]
    fn version_ignores_line_endings_and_bom() {
        let lf = decode(b"a\nb\n");
        let crlf = decode(b"a\r\nb\r\n");
        let bom = decode(b"\xef\xbb\xbfa\nb\n");
        assert_eq!(text_version(&lf.text), text_version(&crlf.text));
        assert_eq!(text_version(&lf.text), text_version(&bom.text));
    }

    #[test]
    fn version_is_sha1_prefix_of_the_lf_text() {
        assert_eq!(text_version(""), "da39a3ee5e6b4b0d"); // sha1("")
        assert_eq!(text_version("abc"), "a9993e364706816a"); // sha1("abc")
    }

    #[test]
    fn sha1_matches_known_vectors() {
        assert_eq!(sha1_hex(b""), "da39a3ee5e6b4b0d3255bfef95601890afd80709");
        assert_eq!(sha1_hex(b"abc"), "a9993e364706816aba3e25717850c26c9cd0d89d");
        assert_eq!(
            sha1_hex(b"The quick brown fox jumps over the lazy dog"),
            "2fd4e1c67a2d28fced849ee1bb76e7391b93eb12"
        );
    }

    #[test]
    fn same_line_count_keeps_each_position() {
        let endings = align_endings(
            &["a", "b", "c"],
            &["\r\n", "\n", ""],
            &["a", "B", "c"],
            "\r\n",
        );
        assert_eq!(endings, vec!["\r\n", "\n", ""]);
    }

    #[test]
    fn added_line_uses_dominant_and_fixes_the_last_line() {
        let endings = align_endings(&["a", "b"], &["\r\n", ""], &["a", "b", "c"], "\r\n");
        assert_eq!(endings, vec!["\r\n", "\r\n", ""]);
    }

    #[test]
    fn removed_line_keeps_the_remaining_endings() {
        let endings = align_endings(&["a", "b", "c"], &["\r\n", "\n", ""], &["a", "b"], "\r\n");
        assert_eq!(endings, vec!["\r\n", ""]);
    }

    #[test]
    fn empty_result_has_no_ending() {
        assert_eq!(align_endings(&["a"], &[""], &[""], "\n"), vec![""]);
    }

    #[test]
    fn middle_insert_uses_dominant() {
        let endings = align_endings(
            &["a", "b", "c", "d"],
            &["\r\n", "\n", "\r\n", ""],
            &["a", "b", "x", "c", "d"],
            "\r\n",
        );
        assert_eq!(endings, vec!["\r\n", "\n", "\r\n", "\r\n", ""]);
    }

    #[test]
    fn new_file_is_lf() {
        assert_eq!(restore_endings("a\nb\n", None), "a\nb\n");
    }

    #[test]
    fn previous_crlf_is_restored() {
        let previous = decode(b"a\r\nb\r\n");
        assert_eq!(restore_endings("a\nB\n", Some(&previous)), "a\r\nB\r\n");
    }

    #[test]
    fn restored_text_decodes_back_to_the_same_lf_text() {
        let previous = decode(b"a\r\nb\nc\r\n");
        let body = restore_endings("a\nB\nc\n", Some(&previous));
        assert_eq!(decode(body.as_bytes()).text, "a\nB\nc\n");
    }

    #[test]
    fn restoring_preserves_a_missing_final_newline() {
        let previous = decode(b"a\nb");
        assert_eq!(restore_endings("a\nB", Some(&previous)), "a\nB");
    }
}
