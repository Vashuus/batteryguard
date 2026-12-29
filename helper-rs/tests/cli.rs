// CLI tests for the compiled ultra-ahorro binary.

use std::path::Path;
use std::process::Command;

fn bin_path() -> &'static str {
    env!("CARGO_BIN_EXE_ultra-ahorro")
}

fn run(args: &[&str]) -> (i32, String, String) {
    let out = Command::new(bin_path()).args(args).output().unwrap();
    (
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stdout).to_string(),
        String::from_utf8_lossy(&out.stderr).to_string(),
    )
}

fn is_root() -> bool {
    if let Ok(status) = std::fs::read_to_string("/proc/self/status") {
        for line in status.lines() {
            if let Some(rest) = line.strip_prefix("Uid:") {
                let mut fields = rest.split_whitespace();
                let _real = fields.next();
                if let Some(effective) = fields.next() {
                    return effective == "0";
                }
            }
        }
    }
    false
}

fn expected_status() -> &'static str {
    if Path::new("/var/lib/guardia-energia/rescate.state").exists() {
        "active"
    } else {
        "inactive"
    }
}

#[test]
fn no_args_defaults_to_status() {
    let (code, stdout, stderr) = run(&[]);
    assert_eq!(code, 0);
    assert_eq!(stdout.trim(), expected_status());
    assert_eq!(stderr, "");
}

#[test]
fn status_command() {
    let (code, stdout, stderr) = run(&["status"]);
    assert_eq!(code, 0);
    assert_eq!(stdout.trim(), expected_status());
    assert_eq!(stderr, "");
}

#[test]
fn valid_subcommands_are_accepted() {
    // status never requires root.
    let (code, stdout, _) = run(&["status"]);
    assert_eq!(code, 0);
    assert_eq!(stdout.trim(), expected_status());

    // The other subcommands require root; skip when running as root.
    if is_root() {
        return;
    }
    for cmd in ["on", "enable", "start", "off", "disable", "stop", "toggle"] {
        let (code, stdout, stderr) = run(&[cmd]);
        assert_eq!(code, 1, "cmd {} must require root", cmd);
        assert!(stdout.is_empty(), "cmd {} must not write to stdout", cmd);
        assert!(
            stderr.contains("root"),
            "cmd {} stderr should mention root: {}",
            cmd,
            stderr
        );
    }
}

#[test]
fn unknown_command_exits_2() {
    for cmd in ["bogus", "help", "", "-h", "STATUS", "activar"] {
        let (code, stdout, stderr) = run(&[cmd]);
        assert_eq!(code, 2, "cmd {:?} must exit 2", cmd);
        assert!(stdout.is_empty(), "cmd {:?} must not write to stdout", cmd);
        assert!(
            !stderr.is_empty(),
            "cmd {:?} must write usage to stderr",
            cmd
        );
    }
}

#[test]
fn extra_args_exit_2() {
    let cases: [&[&str]; 3] = [&["status", "x"], &["on", "x"], &["toggle", "extra", "args"]];
    for args in cases {
        let (code, stdout, stderr) = run(args);
        assert_eq!(code, 2, "args {:?} must exit 2", args);
        assert!(
            stdout.is_empty(),
            "args {:?} must not write to stdout",
            args
        );
        assert!(
            !stderr.is_empty(),
            "args {:?} must write usage to stderr",
            args
        );
    }
}
