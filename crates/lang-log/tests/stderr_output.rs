use std::env;
use std::process::Command;

const CHILD_MODE: &str = "LANG_LOG_CHILD_MODE";

#[test]
fn child() {
    let Ok(mode) = env::var(CHILD_MODE) else {
        return;
    };
    match mode.as_str() {
        "debug" => lang_log::set_level(lang_log::Level::Debug),
        "default" => {}
        other => panic!("unknown {CHILD_MODE} {other:?}"),
    }
    lang_log::error!("error {}", 1);
    lang_log::warn!("warn {}", 2);
    lang_log::info!("info {}", 3);
    lang_log::debug!("debug {}", 4);
    lang_log::trace!("trace {}", 5);
}

fn run_child(mode: &str) -> (String, String) {
    let output = Command::new(env::current_exe().unwrap())
        .args(["child", "--exact", "--nocapture", "--test-threads=1"])
        .env(CHILD_MODE, mode)
        .output()
        .unwrap();
    assert!(output.status.success(), "child failed: {output:?}");
    (
        String::from_utf8(output.stdout).unwrap(),
        String::from_utf8(output.stderr).unwrap(),
    )
}

fn is_timestamp(s: &str) -> bool {
    let shape = "dddd-dd-ddTdd:dd:dd.dddZ";
    s.len() == shape.len()
        && s.bytes().zip(shape.bytes()).all(|(c, p)| match p {
            b'd' => c.is_ascii_digit(),
            _ => c == p,
        })
}

fn records(stderr: &str) -> Vec<&str> {
    assert!(stderr.ends_with('\n'), "stderr: {stderr:?}");
    stderr
        .lines()
        .map(|line| {
            let (timestamp, rest) = line.split_once(' ').unwrap();
            assert!(is_timestamp(timestamp), "line: {line:?}");
            rest
        })
        .collect()
}

#[test]
fn set_level_debug_emits_records_up_to_debug_on_stderr() {
    let (stdout, stderr) = run_child("debug");
    assert_eq!(
        records(&stderr),
        [
            "ERROR stderr_output: error 1",
            "WARN  stderr_output: warn 2",
            "INFO  stderr_output: info 3",
            "DEBUG stderr_output: debug 4",
        ]
    );
    assert!(!stdout.contains("stderr_output:"), "stdout: {stdout:?}");
}

#[test]
fn default_level_is_info() {
    let (stdout, stderr) = run_child("default");
    assert_eq!(
        records(&stderr),
        [
            "ERROR stderr_output: error 1",
            "WARN  stderr_output: warn 2",
            "INFO  stderr_output: info 3",
        ]
    );
    assert!(!stdout.contains("stderr_output:"), "stdout: {stdout:?}");
}
