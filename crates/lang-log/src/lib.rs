//! Minimal logger that writes one line per record to stderr, such as
//! `2026-12-12T10:11:12.345Z INFO  lang_http::client: message`.
//!
//! ```
//! lang_log::set_level("debug".parse().unwrap());
//! lang_log::info!("listening on port {}", 8080);
//! lang_log::trace!("not emitted at debug level");
//! ```

use std::error::Error;
use std::fmt::{self, Write as _};
use std::io::{self, Write as _};
use std::str::FromStr;
use std::sync::atomic::{AtomicU8, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

/// Severity of a log record, from most to least severe.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
#[repr(u8)]
pub enum Level {
    Error,
    Warn,
    Info,
    Debug,
    Trace,
}

impl Level {
    const ALL: [Level; 5] = [
        Level::Error,
        Level::Warn,
        Level::Info,
        Level::Debug,
        Level::Trace,
    ];

    fn name(self) -> &'static str {
        match self {
            Level::Error => "ERROR",
            Level::Warn => "WARN",
            Level::Info => "INFO",
            Level::Debug => "DEBUG",
            Level::Trace => "TRACE",
        }
    }
}

impl fmt::Display for Level {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.pad(self.name())
    }
}

/// Error returned when a string names no [`Level`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ParseLevelError;

impl fmt::Display for ParseLevelError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("expected one of error, warn, info, debug, trace")
    }
}

impl Error for ParseLevelError {}

impl FromStr for Level {
    type Err = ParseLevelError;

    fn from_str(s: &str) -> Result<Self, Self::Err> {
        Level::ALL
            .into_iter()
            .find(|level| level.name().eq_ignore_ascii_case(s))
            .ok_or(ParseLevelError)
    }
}

static MAX_LEVEL: AtomicU8 = AtomicU8::new(Level::Info as u8);

/// Sets the most verbose level that is emitted, process-wide.
pub fn set_level(level: Level) {
    MAX_LEVEL.store(level as u8, Ordering::Relaxed);
}

/// Returns the most verbose level that is emitted; `Info` until [`set_level`] is called.
pub fn level() -> Level {
    Level::ALL[usize::from(MAX_LEVEL.load(Ordering::Relaxed))]
}

/// Logs a `format!`-style message at [`Level::Error`].
#[macro_export]
macro_rules! error {
    ($($arg:tt)+) => {
        $crate::__log($crate::Level::Error, ::core::module_path!(), ::core::format_args!($($arg)+))
    };
}

/// Logs a `format!`-style message at [`Level::Warn`].
#[macro_export]
macro_rules! warn {
    ($($arg:tt)+) => {
        $crate::__log($crate::Level::Warn, ::core::module_path!(), ::core::format_args!($($arg)+))
    };
}

/// Logs a `format!`-style message at [`Level::Info`].
#[macro_export]
macro_rules! info {
    ($($arg:tt)+) => {
        $crate::__log($crate::Level::Info, ::core::module_path!(), ::core::format_args!($($arg)+))
    };
}

/// Logs a `format!`-style message at [`Level::Debug`].
#[macro_export]
macro_rules! debug {
    ($($arg:tt)+) => {
        $crate::__log($crate::Level::Debug, ::core::module_path!(), ::core::format_args!($($arg)+))
    };
}

/// Logs a `format!`-style message at [`Level::Trace`].
#[macro_export]
macro_rules! trace {
    ($($arg:tt)+) => {
        $crate::__log($crate::Level::Trace, ::core::module_path!(), ::core::format_args!($($arg)+))
    };
}

/// Writes one record to stderr if `level` is enabled; called by the logging macros.
#[doc(hidden)]
pub fn __log(level: Level, target: &str, args: fmt::Arguments<'_>) {
    if level > self::level() {
        return;
    }
    let line = format_line(SystemTime::now(), level, target, args);
    let _ = io::stderr().lock().write_all(line.as_bytes());
}

fn format_line(time: SystemTime, level: Level, target: &str, args: fmt::Arguments<'_>) -> String {
    let since_epoch = time.duration_since(UNIX_EPOCH).unwrap_or_default();
    let secs = since_epoch.as_secs();
    let (year, month, day) = civil_from_days(secs / 86_400);
    let secs_of_day = secs % 86_400;
    let mut line = String::with_capacity(64);
    let _ = writeln!(
        line,
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}.{:03}Z {level:<5} {target}: {args}",
        secs_of_day / 3600,
        secs_of_day / 60 % 60,
        secs_of_day % 60,
        since_epoch.subsec_millis(),
    );
    line
}

// Howard Hinnant's civil_from_days, restricted to days on or after 1970-01-01.
fn civil_from_days(days: u64) -> (u64, u64, u64) {
    let z = days + 719_468;
    let era = z / 146_097;
    let doe = z % 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + u64::from(month <= 2);
    (year, month, day)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    fn line_at(millis_since_epoch: u64, level: Level) -> String {
        let time = UNIX_EPOCH + Duration::from_millis(millis_since_epoch);
        format_line(
            time,
            level,
            "lang_http::client",
            format_args!("got {}", 200),
        )
    }

    #[test]
    fn formats_unix_epoch() {
        assert_eq!(
            line_at(0, Level::Info),
            "1970-01-01T00:00:00.000Z INFO  lang_http::client: got 200\n"
        );
    }

    #[test]
    fn formats_known_instant_with_milliseconds() {
        assert_eq!(
            line_at(1_797_070_272_345, Level::Info),
            "2026-12-12T10:11:12.345Z INFO  lang_http::client: got 200\n"
        );
    }

    #[test]
    fn formats_leap_days() {
        assert_eq!(
            line_at(1_709_251_199_999, Level::Error),
            "2024-02-29T23:59:59.999Z ERROR lang_http::client: got 200\n"
        );
        assert_eq!(
            line_at(951_782_400_000, Level::Debug),
            "2000-02-29T00:00:00.000Z DEBUG lang_http::client: got 200\n"
        );
    }

    #[test]
    fn rolls_over_to_the_next_year() {
        assert_eq!(
            line_at(946_684_799_000, Level::Warn),
            "1999-12-31T23:59:59.000Z WARN  lang_http::client: got 200\n"
        );
        assert_eq!(
            line_at(946_684_800_000, Level::Trace),
            "2000-01-01T00:00:00.000Z TRACE lang_http::client: got 200\n"
        );
    }

    #[test]
    fn levels_are_ordered_from_error_to_trace() {
        assert!(Level::Error < Level::Warn);
        assert!(Level::Warn < Level::Info);
        assert!(Level::Info < Level::Debug);
        assert!(Level::Debug < Level::Trace);
    }

    #[test]
    fn display_prints_upper_case_names() {
        let names: Vec<String> = Level::ALL.iter().map(Level::to_string).collect();
        assert_eq!(names, ["ERROR", "WARN", "INFO", "DEBUG", "TRACE"]);
    }

    #[test]
    fn from_str_round_trips_and_ignores_case() {
        for level in Level::ALL {
            assert_eq!(level.to_string().parse(), Ok(level));
            assert_eq!(level.to_string().to_lowercase().parse(), Ok(level));
        }
        assert_eq!("Warn".parse(), Ok(Level::Warn));
    }

    #[test]
    fn from_str_rejects_unknown_names() {
        assert_eq!("verbose".parse::<Level>(), Err(ParseLevelError));
        assert_eq!("".parse::<Level>(), Err(ParseLevelError));
        assert_eq!("warning".parse::<Level>(), Err(ParseLevelError));
    }
}
