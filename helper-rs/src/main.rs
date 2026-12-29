// Energy Guardian - Ultra Rescue helper
//
// Rust binary replacing the Bash helper at `scripts/ultra-ahorro`.
// Installed as /usr/local/sbin/ultra-ahorro.
//
// Supported commands and aliases: status, on|enable|start, off|disable|stop, toggle.
// Unknown commands or extra arguments print usage to stderr and exit with code 2.
// `status` is unprivileged; all other commands require root.

use std::collections::{BTreeMap, HashSet};
use std::env;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::Command;

use serde::{Deserialize, Serialize};

const STATE_DIR: &str = "/var/lib/guardia-energia";
const STATE_FILE: &str = "/var/lib/guardia-energia/rescate.state";
const INSTALL_PATH: &str = "/usr/local/sbin/ultra-ahorro";
const CPU_ROOT: &str = "/sys/devices/system/cpu";
const BACKLIGHT_ROOT: &str = "/sys/class/backlight";
const INTEL_NO_TURBO_PATH: &str = "/sys/devices/system/cpu/intel_pstate/no_turbo";
const CPU_BOOST_PATH: &str = "/sys/devices/system/cpu/cpufreq/boost";

// ---------------------------------------------------------------------------
// Saved state (JSON) in STATE_FILE
// ---------------------------------------------------------------------------

/// Schema for /var/lib/guardia-energia/rescate.state.
#[derive(Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct State {
    pub version: i64,
    pub active: bool,
    /// <backlight basename> -> previous brightness
    pub brightness: BTreeMap<String, i64>,
    /// Present only when /sys/devices/system/cpu/intel_pstate/no_turbo exists.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub intel_no_turbo: Option<String>,
    /// Present only when /sys/devices/system/cpu/cpufreq/boost exists.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cpu_boost: Option<String>,
    /// <cpuN or policyN> -> previous max_freq for supported CPU policies.
    pub cpu_max_freq: BTreeMap<String, i64>,
    /// <cpuN or policyN> -> previous governor for the same policies.
    pub cpu_governor: BTreeMap<String, String>,
    /// Value from `powerprofilesctl get` (null if unavailable).
    pub power_profile: Option<String>,
    /// true/false (null if rfkill is unavailable).
    pub bluetooth_soft_blocked: Option<bool>,
    /// Adapter state, if bluetoothctl could query it.
    pub bluetooth_powered: Option<bool>,
}

// ---------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Cmd {
    Status,
    On,
    Enable,
    Start,
    Off,
    Disable,
    Stop,
    Toggle,
}

pub fn cmd_name(cmd: Cmd) -> &'static str {
    match cmd {
        Cmd::Status => "status",
        Cmd::On => "on",
        Cmd::Enable => "enable",
        Cmd::Start => "start",
        Cmd::Off => "off",
        Cmd::Disable => "disable",
        Cmd::Stop => "stop",
        Cmd::Toggle => "toggle",
    }
}

/// Parse arguments without the executable name.
/// Returns None for an unknown command or extra arguments.
pub fn parse_cmd(args: &[String]) -> Option<Cmd> {
    if args.len() > 1 {
        return None;
    }
    match args.first().map(|s| s.as_str()) {
        None => Some(Cmd::Status),
        Some("status") => Some(Cmd::Status),
        Some("on") => Some(Cmd::On),
        Some("enable") => Some(Cmd::Enable),
        Some("start") => Some(Cmd::Start),
        Some("off") => Some(Cmd::Off),
        Some("disable") => Some(Cmd::Disable),
        Some("stop") => Some(Cmd::Stop),
        Some("toggle") => Some(Cmd::Toggle),
        _ => None,
    }
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let cmd = match parse_cmd(&args) {
        Some(cmd) => cmd,
        None => {
            eprintln!("Usage: ultra-ahorro {{status|on|enable|start|off|disable|stop|toggle}}");
            std::process::exit(2);
        }
    };
    let result = match cmd {
        Cmd::Status => run_status(),
        Cmd::On | Cmd::Enable | Cmd::Start => {
            require_root(&cmd_name(cmd));
            run_apply()
        }
        Cmd::Off | Cmd::Disable | Cmd::Stop => {
            require_root(&cmd_name(cmd));
            run_restore()
        }
        Cmd::Toggle => {
            require_root(&cmd_name(cmd));
            match state_file_exists() {
                Ok(true) => run_restore(),
                Ok(false) => run_apply(),
                Err(error) => Err(format!("cannot inspect saved state: {error}")),
            }
        }
    };
    if let Err(error) = result {
        eprintln!("Error: {error}");
        std::process::exit(1);
    }
}

// ---------------------------------------------------------------------------
// Pure functions (for tests)
// ---------------------------------------------------------------------------

/// target = min + (max - min) * 30 / 100, rounded down.
pub fn compute_cpu_max_freq_target(min_freq: i64, max_freq: i64) -> i64 {
    min_freq + (max_freq - min_freq) * 30 / 100
}

/// target = max * 20 / 100, with a minimum of 1.
pub fn compute_brightness_target(max_brightness: i64) -> i64 {
    let target = max_brightness * 20 / 100;
    if target < 1 {
        1
    } else {
        target
    }
}

// ---------------------------------------------------------------------------
// root check
// ---------------------------------------------------------------------------

fn is_root() -> bool {
    if let Ok(status) = fs::read_to_string("/proc/self/status") {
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
    match Command::new("id").arg("-u").output() {
        Ok(out) => String::from_utf8_lossy(&out.stdout).trim() == "0",
        Err(_) => false,
    }
}

fn require_root(cmd: &str) {
    if !is_root() {
        eprintln!(
            "Error: root privileges are required (run: sudo {} {}).",
            INSTALL_PATH, cmd
        );
        std::process::exit(1);
    }
}

// ---------------------------------------------------------------------------
// CLI commands
// ---------------------------------------------------------------------------

fn state_file_exists() -> io::Result<bool> {
    match fs::symlink_metadata(STATE_FILE) {
        Ok(metadata) if metadata.file_type().is_file() && metadata.uid() == 0 => Ok(true),
        Ok(_) => Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "state path is not a root-owned regular file",
        )),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(error),
    }
}

fn run_status() -> Result<(), String> {
    let active = state_file_exists().map_err(|error| error.to_string())?;
    println!("{}", if active { "active" } else { "inactive" });
    Ok(())
}

// ---------------------------------------------------------------------------
// Filesystem and sysfs utilities
// ---------------------------------------------------------------------------

fn set_mode(path: &Path, mode: u32) -> io::Result<()> {
    fs::set_permissions(path, fs::Permissions::from_mode(mode))
}

fn ensure_state_dir() -> io::Result<()> {
    let path = Path::new(STATE_DIR);
    match fs::create_dir(path) {
        Ok(()) => {}
        Err(error) if error.kind() == io::ErrorKind::AlreadyExists => {}
        Err(error) => return Err(error),
    }
    let metadata = fs::symlink_metadata(path)?;
    if !metadata.file_type().is_dir() || metadata.uid() != 0 {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "state directory must be a root-owned directory",
        ));
    }
    set_mode(path, 0o755)
}

fn write_sysfs_str(path: &Path, value: &str) -> io::Result<()> {
    fs::write(path, format!("{value}\n"))
}

fn write_sysfs_int(path: &Path, value: i64) -> io::Result<()> {
    write_sysfs_str(path, &value.to_string())
}

fn read_trim_to_string(path: &Path) -> Option<String> {
    let content = fs::read_to_string(path).ok()?;
    let trimmed = content.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_string())
    }
}

fn read_int(path: &Path) -> Option<i64> {
    let content = fs::read_to_string(path).ok()?;
    content.trim().parse::<i64>().ok()
}

fn is_cpu_dir_name(name: &str) -> bool {
    match name.strip_prefix("cpu") {
        Some(rest) => match rest.chars().next() {
            Some(c) if c.is_ascii_digit() => true,
            _ => false,
        },
        None => false,
    }
}

fn list_cpu_dirs() -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Ok(entries) = fs::read_dir(CPU_ROOT) {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if is_cpu_dir_name(&name) {
                out.push(entry.path());
            }
        }
    }
    out
}

fn list_cpu_freq_dirs() -> Vec<(String, PathBuf)> {
    let policy_root = Path::new(CPU_ROOT).join("cpufreq");
    let mut policies = Vec::new();
    if let Ok(entries) = fs::read_dir(&policy_root) {
        for entry in entries.flatten() {
            let path = entry.path();
            let name = entry.file_name().to_string_lossy().to_string();
            if name.strip_prefix("policy").is_some_and(|digits| {
                !digits.is_empty() && digits.bytes().all(|byte| byte.is_ascii_digit())
            }) && path.is_dir()
            {
                policies.push((name, path));
            }
        }
    }
    if !policies.is_empty() {
        policies.sort_by(|left, right| left.0.cmp(&right.0));
        return policies;
    }

    let mut seen = HashSet::new();
    let mut cpu_policies = Vec::new();
    for cpu in list_cpu_dirs() {
        let path = cpu.join("cpufreq");
        if !path.is_dir() {
            continue;
        }
        let identity = fs::canonicalize(&path).unwrap_or_else(|_| path.clone());
        if seen.insert(identity) {
            cpu_policies.push((basename(&cpu), path));
        }
    }
    cpu_policies.sort_by(|left, right| left.0.cmp(&right.0));
    cpu_policies
}

fn cpu_freq_dir(name: &str) -> Option<PathBuf> {
    if name.strip_prefix("policy").is_some_and(|digits| {
        !digits.is_empty() && digits.bytes().all(|byte| byte.is_ascii_digit())
    }) {
        Some(Path::new(CPU_ROOT).join("cpufreq").join(name))
    } else if valid_cpu_dir_name(name) {
        Some(Path::new(CPU_ROOT).join(name).join("cpufreq"))
    } else {
        None
    }
}

fn valid_cpu_dir_name(name: &str) -> bool {
    name.strip_prefix("cpu").is_some_and(|digits| {
        !digits.is_empty() && digits.bytes().all(|byte| byte.is_ascii_digit())
    })
}

fn list_backlight_dirs() -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Ok(entries) = fs::read_dir(BACKLIGHT_ROOT) {
        for entry in entries.flatten() {
            out.push(entry.path());
        }
    }
    out
}

fn basename(path: &Path) -> String {
    path.file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_default()
}

// ---------------------------------------------------------------------------
// External tool discovery and execution
// ---------------------------------------------------------------------------

/// Resolve an executable by absolute path or from trusted system directories.
fn resolve_tool(name: &str, absolute: &str) -> Option<PathBuf> {
    let is_executable = |path: &Path| {
        path.metadata()
            .map(|metadata| metadata.is_file() && metadata.permissions().mode() & 0o111 != 0)
            .unwrap_or(false)
    };
    if is_executable(Path::new(absolute)) {
        return Some(PathBuf::from(absolute));
    }
    for directory in ["/usr/bin", "/usr/sbin", "/bin", "/sbin"] {
        let candidate = Path::new(directory).join(name);
        if is_executable(&candidate) {
            return Some(candidate);
        }
    }
    None
}

/// Run a system tool from a trusted system directory with a cleared environment.
fn system_tool(path: &str, args: &[&str]) -> Result<(), String> {
    let name = Path::new(path)
        .file_name()
        .and_then(|name| name.to_str())
        .ok_or_else(|| format!("invalid system tool path: {path}"))?;
    let Some(executable) = resolve_tool(name, path) else {
        return Ok(());
    };
    let mut cmd = Command::new(executable);
    cmd.args(args).env_clear();
    let status = cmd
        .status()
        .map_err(|error| format!("could not run {path}: {error}"))?;
    if status.success() {
        Ok(())
    } else {
        Err(format!("{path} exited with {status}"))
    }
}

fn record_write(errors: &mut Vec<String>, path: &Path, result: io::Result<()>) {
    if let Err(error) = result {
        errors.push(format!("{}: {error}", path.display()));
    }
}

fn get_power_profile() -> Option<String> {
    let exe = match resolve_tool("powerprofilesctl", "/usr/bin/powerprofilesctl") {
        Some(exe) => exe,
        None => return None,
    };
    let output = match Command::new(&exe).arg("get").env_clear().output() {
        Ok(output) => output,
        Err(_) => return None,
    };
    if !output.status.success() {
        return None;
    }
    let stdout = String::from_utf8_lossy(&output.stdout);
    let trimmed = stdout.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_string())
    }
}

fn get_bluetooth_soft_blocked() -> Option<bool> {
    let exe = match resolve_tool("rfkill", "/usr/sbin/rfkill") {
        Some(exe) => exe,
        None => return None,
    };
    let output = match Command::new(&exe)
        .args(["list", "bluetooth"])
        .env_clear()
        .output()
    {
        Ok(output) => output,
        Err(_) => return None,
    };
    if !output.status.success() {
        return None;
    }
    let stdout = String::from_utf8_lossy(&output.stdout);
    for line in stdout.lines() {
        if line.contains("Soft blocked:") {
            let fields: Vec<&str> = line.split_whitespace().collect();
            if fields.len() >= 3 {
                return match fields[2] {
                    "yes" => Some(true),
                    _ => Some(false),
                };
            }
        }
    }
    None
}

fn get_bluetooth_powered() -> Option<bool> {
    let exe = resolve_tool("bluetoothctl", "/usr/bin/bluetoothctl")?;
    let output = Command::new(exe).arg("show").env_clear().output().ok()?;
    if !output.status.success() {
        return None;
    }
    for line in String::from_utf8_lossy(&output.stdout).lines() {
        if let Some(value) = line.trim().strip_prefix("Powered:") {
            return match value.trim() {
                "yes" => Some(true),
                "no" => Some(false),
                _ => None,
            };
        }
    }
    None
}

// ---------------------------------------------------------------------------
// Save and load state
// ---------------------------------------------------------------------------

fn safe_sysfs_name(name: &str) -> bool {
    !name.is_empty()
        && name != "."
        && name != ".."
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'.'))
}

fn valid_cpu_key(name: &str) -> bool {
    ["cpu", "policy"].iter().any(|prefix| {
        name.strip_prefix(prefix).is_some_and(|digits| {
            !digits.is_empty() && digits.bytes().all(|byte| byte.is_ascii_digit())
        })
    })
}

pub fn validate_state(state: &State) -> Result<(), String> {
    if state.version != 1 {
        return Err(format!("unsupported state version {}", state.version));
    }
    if !state.active {
        return Err("saved state is not marked active".to_string());
    }
    if state
        .brightness
        .iter()
        .any(|(name, value)| !safe_sysfs_name(name) || *value < 0)
        || state
            .cpu_max_freq
            .iter()
            .any(|(cpu, value)| !valid_cpu_key(cpu) || *value <= 0)
        || state.cpu_governor.iter().any(|(cpu, governor)| {
            !valid_cpu_key(cpu)
                || governor.is_empty()
                || governor.len() > 64
                || !governor
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'))
        })
    {
        return Err("state contains invalid sysfs values".to_string());
    }
    if state
        .power_profile
        .as_deref()
        .is_some_and(|profile| !matches!(profile, "performance" | "balanced" | "power-saver"))
    {
        return Err("state contains an unsupported power profile".to_string());
    }
    if state
        .intel_no_turbo
        .as_deref()
        .is_some_and(|value| !matches!(value, "0" | "1"))
        || state
            .cpu_boost
            .as_deref()
            .is_some_and(|value| !matches!(value, "0" | "1"))
    {
        return Err("state contains an invalid CPU boost value".to_string());
    }
    Ok(())
}

fn save_state() -> Result<State, String> {
    ensure_state_dir().map_err(|error| format!("cannot prepare state directory: {error}"))?;

    let mut state = State::default();
    state.version = 1;
    state.active = true;

    // Save current brightness for each available backlight.
    for backlight in list_backlight_dirs() {
        let brightness_path = backlight.join("brightness");
        if brightness_path.exists() {
            if let Some(value) = read_int(&brightness_path) {
                let name = basename(&backlight);
                state.brightness.insert(name, value);
            }
        }
    }

    // Save Intel turbo state when supported.
    if Path::new(INTEL_NO_TURBO_PATH).exists() {
        if let Some(value) = read_trim_to_string(Path::new(INTEL_NO_TURBO_PATH)) {
            state.intel_no_turbo = Some(value);
        }
    }

    // Save generic CPU boost state when supported.
    if Path::new(CPU_BOOST_PATH).exists() {
        if let Some(value) = read_trim_to_string(Path::new(CPU_BOOST_PATH)) {
            state.cpu_boost = Some(value);
        }
    }

    // Save max frequency and governor for each CPU with cpufreq support.
    for (name, cpufreq) in list_cpu_freq_dirs() {
        if !cpufreq.join("scaling_max_freq").exists() {
            continue;
        }
        let max_freq = match read_int(&cpufreq.join("scaling_max_freq")) {
            Some(v) => v,
            None => continue,
        };
        state.cpu_max_freq.insert(name.clone(), max_freq);
        let governor_path = cpufreq.join("scaling_governor");
        if governor_path.exists() {
            if let Some(governor) = read_trim_to_string(&governor_path) {
                if !governor.is_empty() {
                    state.cpu_governor.insert(name, governor);
                }
            }
        }
    }

    state.power_profile = get_power_profile();
    state.bluetooth_soft_blocked = get_bluetooth_soft_blocked();
    state.bluetooth_powered = get_bluetooth_powered();

    validate_state(&state)?;
    let json = serde_json::to_vec_pretty(&state)
        .map_err(|error| format!("cannot serialize state: {error}"))?;
    let temporary = Path::new(STATE_DIR).join(format!(".rescate.state.{}.tmp", std::process::id()));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&temporary)
        .map_err(|error| format!("cannot create temporary state file: {error}"))?;
    let write_result = file
        .write_all(&json)
        .and_then(|()| file.sync_all())
        .map_err(|error| format!("cannot write state: {error}"));
    drop(file);
    if let Err(error) = write_result {
        let _ = fs::remove_file(&temporary);
        return Err(error);
    }
    if let Err(error) = fs::hard_link(&temporary, STATE_FILE) {
        let _ = fs::remove_file(&temporary);
        if error.kind() == io::ErrorKind::AlreadyExists {
            return Err("Ultra Ahorro is already active".to_string());
        }
        return Err(format!("cannot publish saved state: {error}"));
    }
    fs::remove_file(&temporary)
        .map_err(|error| format!("cannot remove temporary state: {error}"))?;
    fs::File::open(STATE_DIR)
        .and_then(|directory| directory.sync_all())
        .map_err(|error| format!("cannot sync state directory: {error}"))?;
    Ok(state)
}

pub fn parse_legacy_state(content: &str) -> Result<State, String> {
    let mut state = State {
        version: 1,
        active: false,
        ..State::default()
    };
    for line in content.lines() {
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        match key {
            "ACTIVE" if value == "1" => state.active = true,
            "INTEL_NO_TURBO" if matches!(value, "0" | "1") => {
                state.intel_no_turbo = Some(value.to_string())
            }
            "CPU_BOOST" if matches!(value, "0" | "1") => state.cpu_boost = Some(value.to_string()),
            "PPD_PROFILE" if matches!(value, "performance" | "balanced" | "power-saver") => {
                state.power_profile = Some(value.to_string())
            }
            "BT_SOFT_BLOCKED" if matches!(value, "yes" | "no") => {
                state.bluetooth_soft_blocked = Some(value == "yes")
            }
            _ if key.starts_with("BRIGHTNESS_") => {
                let name = &key["BRIGHTNESS_".len()..];
                if safe_sysfs_name(name) {
                    if let Ok(brightness) = value.parse::<i64>() {
                        if brightness >= 0 {
                            state.brightness.insert(name.to_string(), brightness);
                        }
                    }
                }
            }
            _ if key.starts_with("MAXFREQ_") => {
                let cpu = &key["MAXFREQ_".len()..];
                if valid_cpu_key(cpu) {
                    if let Ok(freq) = value.parse::<i64>() {
                        if freq > 0 {
                            state.cpu_max_freq.insert(cpu.to_string(), freq);
                        }
                    }
                }
            }
            _ if key.starts_with("GOV_") => {
                let cpu = &key["GOV_".len()..];
                if valid_cpu_key(cpu) && !value.is_empty() && value.len() <= 64 {
                    if value
                        .bytes()
                        .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'))
                    {
                        state
                            .cpu_governor
                            .insert(cpu.to_string(), value.to_string());
                    }
                }
            }
            _ => {}
        }
    }
    if !state.active {
        return Err("legacy state file is missing ACTIVE=1".to_string());
    }
    Ok(state)
}

fn load_state() -> Result<State, String> {
    let metadata = fs::symlink_metadata(STATE_FILE)
        .map_err(|error| format!("cannot inspect saved state: {error}"))?;
    if !metadata.file_type().is_file() || metadata.uid() != 0 {
        return Err("state path is not a root-owned regular file".to_string());
    }
    let content = fs::read_to_string(STATE_FILE)
        .map_err(|error| format!("cannot read saved state: {error}"))?;
    let state = if content.trim_start().starts_with('{') {
        serde_json::from_str::<State>(&content)
            .map_err(|error| format!("saved state is invalid JSON: {error}"))?
    } else {
        parse_legacy_state(&content)?
    };
    validate_state(&state)?;
    Ok(state)
}

// ---------------------------------------------------------------------------
// Enable Rescue mode
// ---------------------------------------------------------------------------

fn run_apply() -> Result<(), String> {
    if state_file_exists().map_err(|error| error.to_string())? {
        load_state()?;
        println!("active");
        return Ok(());
    }
    let state = save_state()?;
    let mut errors = Vec::new();

    // 2. Limit CPU max frequency to ~30% of the range and select powersave.
    for (name, cpufreq) in list_cpu_freq_dirs() {
        if cpufreq.join("scaling_max_freq").exists()
            && cpufreq.join("cpuinfo_min_freq").exists()
            && cpufreq.join("cpuinfo_max_freq").exists()
            && state.cpu_max_freq.contains_key(&name)
        {
            if let (Some(min_freq), Some(max_freq)) = (
                read_int(&cpufreq.join("cpuinfo_min_freq")),
                read_int(&cpufreq.join("cpuinfo_max_freq")),
            ) {
                if min_freq >= 0 && max_freq >= min_freq {
                    let path = cpufreq.join("scaling_max_freq");
                    let target = compute_cpu_max_freq_target(min_freq, max_freq);
                    record_write(&mut errors, &path, write_sysfs_int(&path, target));
                }
            }
        }
        if cpufreq.join("scaling_governor").exists() && state.cpu_governor.contains_key(&name) {
            let path = cpufreq.join("scaling_governor");
            record_write(&mut errors, &path, write_sysfs_str(&path, "powersave"));
        }
    }

    // 3. Disable Intel turbo boost.
    if state.intel_no_turbo.is_some() && Path::new(INTEL_NO_TURBO_PATH).exists() {
        let path = Path::new(INTEL_NO_TURBO_PATH);
        record_write(&mut errors, path, write_sysfs_str(path, "1"));
    }
    // 4. Disable generic CPU boost.
    if state.cpu_boost.is_some() && Path::new(CPU_BOOST_PATH).exists() {
        let path = Path::new(CPU_BOOST_PATH);
        record_write(&mut errors, path, write_sysfs_str(path, "0"));
    }

    // 5. Set brightness to 20%.
    for backlight in list_backlight_dirs() {
        let name = basename(&backlight);
        if state.brightness.contains_key(&name)
            && backlight.join("brightness").exists()
            && backlight.join("max_brightness").exists()
        {
            let max = read_int(&backlight.join("max_brightness")).unwrap_or(0);
            if max > 0 {
                let path = backlight.join("brightness");
                let target = compute_brightness_target(max);
                record_write(&mut errors, &path, write_sysfs_int(&path, target));
            }
        }
    }

    // User services are left running because their previous state cannot be
    // reliably inferred or restored across desktop sessions.
    if state.bluetooth_soft_blocked == Some(false) {
        if let Err(error) = system_tool("/usr/sbin/rfkill", &["block", "bluetooth"]) {
            errors.push(error);
        }
    }
    if state.bluetooth_powered == Some(true) {
        if let Err(error) = system_tool("/usr/bin/bluetoothctl", &["power", "off"]) {
            errors.push(error);
        }
    }
    if state.power_profile.is_some() {
        if let Err(error) = system_tool("/usr/bin/powerprofilesctl", &["set", "power-saver"]) {
            errors.push(error);
        }
    }

    println!("active");
    if errors.is_empty() {
        Ok(())
    } else {
        Err(format!(
            "mode was only partially applied; saved state was kept for recovery: {}",
            errors.join("; ")
        ))
    }
}

// ---------------------------------------------------------------------------
// Disable Rescue mode and restore the saved state.
// ---------------------------------------------------------------------------

fn run_restore() -> Result<(), String> {
    if !state_file_exists().map_err(|error| error.to_string())? {
        println!("inactive");
        return Ok(());
    }
    let state = load_state()?;
    let mut errors = Vec::new();

    // 3. Restore CPU settings.
    for (cpu, max_freq) in &state.cpu_max_freq {
        let Some(cpufreq) = cpu_freq_dir(cpu) else {
            errors.push(format!("invalid saved CPU policy name: {cpu}"));
            continue;
        };
        let path = cpufreq.join("scaling_max_freq");
        if path.exists() {
            record_write(&mut errors, &path, write_sysfs_int(&path, *max_freq));
        }
    }
    for (cpu, governor) in &state.cpu_governor {
        let Some(cpufreq) = cpu_freq_dir(cpu) else {
            errors.push(format!("invalid saved CPU policy name: {cpu}"));
            continue;
        };
        let path = cpufreq.join("scaling_governor");
        if path.exists() {
            record_write(&mut errors, &path, write_sysfs_str(&path, governor));
        }
    }

    // 4. Restore turbo and boost.
    if let Some(value) = &state.intel_no_turbo {
        let path = Path::new(INTEL_NO_TURBO_PATH);
        if path.exists() {
            record_write(&mut errors, path, write_sysfs_str(path, value));
        }
    }
    if let Some(value) = &state.cpu_boost {
        let path = Path::new(CPU_BOOST_PATH);
        if path.exists() {
            record_write(&mut errors, path, write_sysfs_str(path, value));
        }
    }

    // 5. Restore brightness.
    for (backlight, brightness) in &state.brightness {
        let path = Path::new(BACKLIGHT_ROOT).join(backlight).join("brightness");
        if path.exists() {
            record_write(&mut errors, &path, write_sysfs_int(&path, *brightness));
        }
    }

    // 7. Restore Bluetooth only if it was previously unblocked.
    if state.bluetooth_soft_blocked == Some(false) {
        if let Err(error) = system_tool("/usr/sbin/rfkill", &["unblock", "bluetooth"]) {
            errors.push(error);
        }
    }
    if state.bluetooth_powered == Some(true) {
        if let Err(error) = system_tool("/usr/bin/bluetoothctl", &["power", "on"]) {
            errors.push(error);
        }
    }

    // 8. Restore the previous power profile.
    if let Some(profile) = &state.power_profile {
        if let Err(error) = system_tool("/usr/bin/powerprofilesctl", &["set", profile]) {
            errors.push(error);
        }
    }
    if !errors.is_empty() {
        return Err(format!(
            "restoration was incomplete; saved state was kept for retry: {}",
            errors.join("; ")
        ));
    }

    // 9. Remove the saved state file.
    fs::remove_file(STATE_FILE)
        .map_err(|error| format!("restored settings but could not remove state: {error}"))?;

    println!("inactive");
    Ok(())
}
