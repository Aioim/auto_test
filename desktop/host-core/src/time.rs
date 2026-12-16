//! UTC timestamps in the ISO-8601 form the sidecar emits.
//!
//! `generatedAt` fields and workspace event timestamps are compared across the
//! Rust host and the Python reference; keeping one formatter here avoids
//! drifting to a different precision or timezone.

use std::time::{SystemTime, UNIX_EPOCH};

/// `2026-12-14T00:00:00Z` (seconds).
pub fn now_iso8601() -> String {
    let seconds = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .unwrap_or(0);
    iso8601_from_unix(seconds)
}

/// `2026-12-14T00:00:00.000Z` (milliseconds), used by event timestamps.
pub fn now_iso8601_ms() -> String {
    let (seconds, millis) = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| (duration.as_secs(), duration.subsec_millis()))
        .unwrap_or((0, 0));
    let base = iso8601_from_unix(seconds);
    format!("{}.{millis:03}Z", base.trim_end_matches('Z'))
}

/// Format a Unix timestamp (seconds) as UTC `YYYY-MM-DDTHH:MM:SSZ`.
pub fn iso8601_from_unix(seconds: u64) -> String {
    let days = (seconds / 86_400) as i64;
    let remainder = seconds % 86_400;
    let (year, month, day) = civil_from_days(days);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        remainder / 3600,
        (remainder % 3600) / 60,
        remainder % 60
    )
}

/// `20261214-010203-123456` — the snapshot session/backup stamp used by
/// `.autotest/edits` (UTC, microseconds).
pub fn now_stamp_micros() -> String {
    let (seconds, micros) = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| (duration.as_secs(), duration.subsec_micros()))
        .unwrap_or((0, 0));
    let days = (seconds / 86400) as i64;
    let remainder = seconds % 86400;
    let (year, month, day) = civil_from_days(days);
    format!(
        "{year:04}{month:02}{day:02}-{:02}{:02}{:02}-{micros:06}",
        remainder / 3600,
        (remainder % 3600) / 60,
        remainder % 60
    )
}

/// Howard Hinnant's `civil_from_days`: days since 1970-01-01 → (year, month, day).
pub(crate) fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let day_of_era = z - era * 146_097;
    let year_of_era =
        (day_of_era - day_of_era / 1460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let year = year_of_era + era * 400;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let mp = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    (
        if month <= 2 { year + 1 } else { year },
        month as u32,
        day as u32,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn iso8601_matches_known_instants() {
        assert_eq!(iso8601_from_unix(0), "1970-01-01T00:00:00Z");
        assert_eq!(iso8601_from_unix(1_735_689_600), "2025-01-01T00:00:00Z");
        assert_eq!(iso8601_from_unix(1_765_756_800), "2025-12-15T00:00:00Z");
        assert_eq!(iso8601_from_unix(1_765_756_799), "2025-12-14T23:59:59Z");
    }

    #[test]
    fn millisecond_stamp_keeps_three_digits() {
        let stamp = now_iso8601_ms();
        assert!(stamp.ends_with('Z'), "{stamp}");
        let dot = stamp.find('.').expect("fractional part");
        assert_eq!(stamp.len() - dot, 5, "{stamp}"); // ".SSSZ"
    }

    #[test]
    fn second_stamp_has_no_fraction() {
        let stamp = now_iso8601();
        assert_eq!(stamp.len(), "2026-12-14T00:00:00Z".len());
        assert!(!stamp.contains('.'));
    }

    #[test]
    fn snapshot_stamp_has_the_edits_format() {
        let stamp = now_stamp_micros();
        assert_eq!(stamp.len(), "20261214-010203-123456".len(), "{stamp}");
        let bytes = stamp.as_bytes();
        assert_eq!(bytes[8], b'-');
        assert_eq!(bytes[15], b'-');
        assert!(stamp[..8]
            .chars()
            .all(|character| character.is_ascii_digit()));
    }
}
