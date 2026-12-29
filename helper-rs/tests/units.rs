#![allow(dead_code)]

// Include src/main.rs as a module to test its pure functions.
#[path = "../src/main.rs"]
mod core;

use core::{
    compute_brightness_target, compute_cpu_max_freq_target, parse_cmd, parse_legacy_state,
    validate_state, Cmd, State,
};

fn args(list: &[&str]) -> Vec<String> {
    list.iter().map(|s| s.to_string()).collect()
}

#[test]
fn parse_cmd_accepts_valid_subcommands() {
    assert_eq!(parse_cmd(&args(&[])), Some(Cmd::Status));
    assert_eq!(parse_cmd(&args(&["status"])), Some(Cmd::Status));
    assert_eq!(parse_cmd(&args(&["on"])), Some(Cmd::On));
    assert_eq!(parse_cmd(&args(&["enable"])), Some(Cmd::Enable));
    assert_eq!(parse_cmd(&args(&["start"])), Some(Cmd::Start));
    assert_eq!(parse_cmd(&args(&["off"])), Some(Cmd::Off));
    assert_eq!(parse_cmd(&args(&["disable"])), Some(Cmd::Disable));
    assert_eq!(parse_cmd(&args(&["stop"])), Some(Cmd::Stop));
    assert_eq!(parse_cmd(&args(&["toggle"])), Some(Cmd::Toggle));
}

#[test]
fn parse_cmd_rejects_unknown_and_extra_args() {
    assert_eq!(parse_cmd(&args(&["bogus"])), None);
    assert_eq!(parse_cmd(&args(&["status", "extra"])), None);
    assert_eq!(parse_cmd(&args(&["on", "x"])), None);
    assert_eq!(parse_cmd(&args(&["toggle", "a", "b"])), None);
}

#[test]
fn cpu_max_freq_target_is_min_plus_30_percent_of_range() {
    // min=800000, max=2500000 -> 800000 + (2500000-800000)*30/100 = 1310000
    assert_eq!(compute_cpu_max_freq_target(800000, 2500000), 1310000);
    assert_eq!(compute_cpu_max_freq_target(1000, 1000), 1000);
    assert_eq!(compute_cpu_max_freq_target(0, 100), 30);
    assert_eq!(compute_cpu_max_freq_target(100, 200), 130);
    assert_eq!(compute_cpu_max_freq_target(500, 600), 530);
    // Rounding down: 3*30/100 = 0
    assert_eq!(compute_cpu_max_freq_target(0, 3), 0);
}

#[test]
fn brightness_target_is_20_percent_with_min_one() {
    assert_eq!(compute_brightness_target(100), 20);
    assert_eq!(compute_brightness_target(50), 10);
    assert_eq!(compute_brightness_target(5), 1);
    assert_eq!(compute_brightness_target(1), 1);
    assert_eq!(compute_brightness_target(0), 1);
}

#[test]
fn state_serialization_schema() {
    let mut state = State::default();
    state.version = 1;
    state.active = true;
    state.intel_no_turbo = Some("1".to_string());
    state.cpu_boost = Some("0".to_string());
    state.power_profile = Some("power-saver".to_string());
    state.bluetooth_soft_blocked = Some(false);
    state.bluetooth_powered = Some(true);

    let json = serde_json::to_string(&state).unwrap();
    assert!(json.contains("\"version\":1"));
    assert!(json.contains("\"active\":true"));
    assert!(json.contains("\"intel_no_turbo\":\"1\""));
    assert!(json.contains("\"cpu_boost\":\"0\""));
    assert!(json.contains("\"power_profile\":\"power-saver\""));
    assert!(json.contains("\"bluetooth_soft_blocked\":false"));
    assert!(json.contains("\"bluetooth_powered\":true"));

    // intel_no_turbo / cpu_boost are omitted when null.
    let state2 = State::default();
    let json2 = serde_json::to_string(&state2).unwrap();
    assert!(!json2.contains("intel_no_turbo"));
    assert!(!json2.contains("cpu_boost"));
    assert!(json2.contains("\"power_profile\":null"));
    assert!(json2.contains("\"bluetooth_soft_blocked\":null"));
    assert!(json2.contains("\"bluetooth_powered\":null"));
}

#[test]
fn legacy_state_is_parsed_as_data_and_rejects_path_values() {
    let state = parse_legacy_state(
        "ACTIVE=1\nBRIGHTNESS_intel_backlight=42\nMAXFREQ_cpu0=1800000\n\
         GOV_cpu0=powersave\nINTEL_NO_TURBO=1\nPPD_PROFILE=balanced\n\
         BT_SOFT_BLOCKED=no\nGOV_cpu1=../../etc/passwd\n",
    )
    .unwrap();
    assert_eq!(state.brightness.get("intel_backlight"), Some(&42));
    assert_eq!(state.cpu_max_freq.get("cpu0"), Some(&1800000));
    assert_eq!(
        state.cpu_governor.get("cpu0").map(String::as_str),
        Some("powersave")
    );
    assert!(!state.cpu_governor.contains_key("cpu1"));
    assert_eq!(state.power_profile.as_deref(), Some("balanced"));
    assert_eq!(state.bluetooth_soft_blocked, Some(false));
    assert!(validate_state(&state).is_ok());
}

#[test]
fn invalid_json_state_paths_are_rejected() {
    let mut state = State::default();
    state.version = 1;
    state.active = true;
    state.cpu_max_freq.insert("../cpu0".to_string(), 1_000_000);
    assert!(validate_state(&state).is_err());
}

#[test]
fn state_accepts_generic_cpufreq_policy_names() {
    let mut state = State::default();
    state.version = 1;
    state.active = true;
    state.cpu_max_freq.insert("policy0".to_string(), 1_000_000);
    assert!(validate_state(&state).is_ok());
}

#[test]
fn legacy_state_requires_an_active_marker() {
    assert!(parse_legacy_state("PPD_PROFILE=balanced\n").is_err());
}
