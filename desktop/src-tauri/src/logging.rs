//! 落盘日志：打包后的客户端没有控制台，`eprintln!` 只存在于开发态。
//!
//! 诊断链路（sidecar 的 JSON stderr 行、RPC 失败、启动失败、装饰激活失败）都写进
//! `<app_log_dir>/desktop.log`，按大小滚动。写之前统一脱敏：用户主目录、AppData、
//! 临时目录会被替换成占位符，避免把 `C:\Users\<真名>` 原样带进诊断包。
//!
//! 刻意不引入 `log`/`tracing`：sidecar 的日志已经是「一行一个 JSON 对象」，
//! 这里只需要一个有界、可滚动、可脱敏的追加器，加依赖换不来什么。

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};

/// 单个文件的上限；sidecar 一次快照扫描会刷出几百行，2MB 足够覆盖最近几次失败。
pub const MAX_BYTES: u64 = 2 * 1024 * 1024;
/// 保留的历史份数（`desktop.log.1` … `desktop.log.3`）。
pub const KEEP: u32 = 3;
const FILE_NAME: &str = "desktop.log";

static SINK: OnceLock<Mutex<Option<PathBuf>>> = OnceLock::new();
/// 串行化写入：sidecar 的 stderr 线程和 RPC 线程会同时追加，不锁的话两行可能交织。
static WRITE_LOCK: Mutex<()> = Mutex::new(());

/// 绑定日志文件。重复调用只替换文件路径，方便重启/换目录时复用。
pub fn init(directory: &Path) -> std::io::Result<PathBuf> {
    fs::create_dir_all(directory)?;
    let path = directory.join(FILE_NAME);
    *SINK
        .get_or_init(|| Mutex::new(None))
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner()) = Some(path.clone());
    Ok(path)
}

/// 当前绑定的日志文件（未初始化时为 `None`）。
pub fn path() -> Option<PathBuf> {
    SINK.get()
        .and_then(|lock| lock.lock().ok())
        .and_then(|guard| guard.clone())
}

pub fn log(level: &str, target: &str, message: &str) {
    let Some(path) = path() else {
        return;
    };
    let line = format!(
        "{} {:<5} {} {}\n",
        timestamp(),
        level,
        target,
        redact(message)
    );
    append(&path, line.as_bytes());
}

/// 追加一行并滚动。写失败只意味着没有日志，不能把一个保存操作带崩。
pub fn append(path: &Path, bytes: &[u8]) {
    let _guard = WRITE_LOCK.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    if let Ok(metadata) = fs::metadata(path) {
        if metadata.len() >= MAX_BYTES {
            rotate(path, KEEP);
        }
    }
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
        let _ = file.write_all(bytes);
    }
}

/// `desktop.log` → `desktop.log.1` → … → `desktop.log.<keep>`，最旧的一份丢弃。
pub fn rotate(path: &Path, keep: u32) {
    if keep == 0 {
        let _ = fs::remove_file(path);
        return;
    }
    for index in (1..keep).rev() {
        let from = numbered(path, index);
        let to = numbered(path, index + 1);
        if from.exists() {
            let _ = fs::rename(&from, &to);
        }
    }
    let _ = fs::rename(path, numbered(path, 1));
}

fn numbered(path: &Path, index: u32) -> PathBuf {
    let mut name = path.file_name().unwrap_or_default().to_os_string();
    name.push(format!(".{index}"));
    path.with_file_name(name)
}

/// 读日志尾部若干行；文件不存在时返回空。诊断包只需要「最近发生了什么」。
#[cfg(test)]
pub fn tail_lines(path: &Path, max_lines: usize) -> Vec<String> {
    let Ok(text) = fs::read_to_string(path) else {
        return Vec::new();
    };
    let mut lines: Vec<String> = text.lines().map(str::to_string).collect();
    if lines.len() > max_lines {
        lines.drain(..lines.len() - max_lines);
    }
    lines
}

/// 把路径里的个人信息换成占位符。大小写不敏感：Windows 上同一路径可能换大小写。
pub fn redact(text: &str) -> String {
    let mut out = text.to_string();
    for key in ["LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP"] {
        let Ok(value) = std::env::var(key) else {
            continue;
        };
        if value.len() < 4 {
            continue;
        }
        out = replace_ascii_ci(&out, &value, placeholder(key));
    }
    out = redact_user_segment(&out);
    out
}

fn placeholder(key: &str) -> &'static str {
    match key {
        "USERPROFILE" => "<home>",
        "APPDATA" => "<appdata>",
        "LOCALAPPDATA" => "<localappdata>",
        _ => "<temp>",
    }
}

/// `C:\Users\张三` 里的用户名单独替换：路径可能由别的账号/服务拼出来。
fn redact_user_segment(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(index) = rest.to_ascii_lowercase().find("\\users\\") {
        let (head, tail) = rest.split_at(index + "\\users\\".len());
        out.push_str(head);
        let end = tail
            .find(['\\', '/', '"', '\'', ' ', '\n', ')', ','])
            .unwrap_or(tail.len());
        if end == 0 {
            out.push_str(tail);
            return out;
        }
        out.push_str("<user>");
        rest = &tail[end..];
    }
    out.push_str(rest);
    out
}

fn replace_ascii_ci(haystack: &str, needle: &str, replacement: &str) -> String {
    if needle.is_empty() {
        return haystack.to_string();
    }
    let hay = haystack.as_bytes();
    let nee = needle.as_bytes();
    let mut out = String::with_capacity(haystack.len());
    let mut index = 0;
    let mut cursor = 0;
    while index + nee.len() <= hay.len() {
        if hay[index..index + nee.len()].eq_ignore_ascii_case(nee) {
            out.push_str(&haystack[cursor..index]);
            out.push_str(replacement);
            index += nee.len();
            cursor = index;
        } else {
            // 只按字符边界推进：needle 是 ASCII，匹配位置一定落在边界上。
            index += char_len(haystack, index);
        }
    }
    out.push_str(&haystack[cursor..]);
    out
}

fn char_len(text: &str, index: usize) -> usize {
    text[index..]
        .chars()
        .next()
        .map(char::len_utf8)
        .unwrap_or(1)
}

/// `2026-12-13T15:04:05.123Z`，不引依赖。
pub fn timestamp() -> String {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    let seconds = now.as_secs() as i64;
    let millis = now.subsec_millis();
    let days = seconds.div_euclid(86_400);
    let rest = seconds.rem_euclid(86_400);
    let (year, month, day) = civil_from_days(days);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}.{millis:03}Z",
        rest / 3600,
        (rest % 3600) / 60,
        rest % 60
    )
}

/// 1970-01-01 起的天数 → 公历年月日（Howard Hinnant 的 civil_from_days）。
fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe as i64 + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let month = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if month <= 2 { y + 1 } else { y }, month, day)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("log-tests")
            .join(format!("{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).expect("create scratch dir");
        dir
    }

    #[test]
    fn redacts_home_and_appdata_paths() {
        let text = r"写入失败：C:\Users\AIO\Documents\case.yaml";
        let redacted = redact(text);
        assert!(!redacted.contains("AIO"), "{redacted}");
        assert!(redacted.contains("<user>") || redacted.contains("<home>"));
    }

    #[test]
    fn redacts_case_insensitively() {
        let redacted = redact(r"c:\users\aio\appdata\roaming\autotest-core\state.json");
        assert!(!redacted.to_ascii_lowercase().contains(r"aio"));
    }

    #[test]
    fn leaves_unrelated_text_alone() {
        assert_eq!(redact("sidecar ready pid=42"), "sidecar ready pid=42");
    }

    #[test]
    fn rotates_and_keeps_the_newest_line() {
        let dir = scratch("rotate");
        let path = dir.join(FILE_NAME);
        fs::write(&path, vec![b'x'; MAX_BYTES as usize]).expect("fill");
        append(&path, b"after\n");
        let current = fs::read_to_string(&path).expect("read current");
        assert_eq!(current, "after\n");
        assert!(numbered(&path, 1).exists(), "旧内容应滚到 .1");
        assert!(!numbered(&path, 4).exists(), "只保留 KEEP 份");
    }

    #[test]
    fn tail_returns_the_last_lines_only() {
        let dir = scratch("tail");
        let path = dir.join(FILE_NAME);
        fs::write(&path, "a\nb\nc\n").expect("write");
        assert_eq!(tail_lines(&path, 2), vec!["b", "c"]);
        assert!(tail_lines(&dir.join("missing.log"), 5).is_empty());
    }

    #[test]
    fn formats_a_known_instant() {
        assert_eq!(civil_from_days(0), (1970, 1, 1));
        assert_eq!(civil_from_days(20_000), (2024, 10, 4));
        assert!(timestamp().ends_with('Z'));
    }
}
