// -----------------------------------------------------------------------------
// PERIDOT SOVEREIGN KERNEL v1.6.1 | HARDWARE PROBE (Rust port)
// Copyright (C) 2026 uncoalesced
// Licensed under the MIT License.
// -----------------------------------------------------------------------------
//! Same dict as `core_system.hardware.detect_hardware()`:
//! {vendor, name, vram_total_gb, vram_free_gb, backend, ram_total_gb, ram_avail_gb, nvme, compute_cap}.
//! Stdlib only (the spec's sysinfo / nvml-wrapper / windows crates are not used: the workspace
//! builds offline). Every probe degrades instead of failing.
//! shortcut: NVIDIA via nvidia-smi only; AMD/Intel/Vulkan come out as backend "cpu". The Python
//! probe covers those; extend here (DXGI on Windows, sysfs on Linux) when Python stops being the fallback.

use peridot_planner::json::{obj, Value};
use std::path::Path;
use std::process::Command;

const GIB: f64 = (1u64 << 30) as f64;

pub fn vendor(name: &str) -> &'static str {
    let low = name.to_lowercase();
    if ["nvidia", "geforce", "rtx", "quadro"].iter().any(|w| low.contains(w)) {
        "NVIDIA"
    } else if ["amd", "radeon", "advanced micro"].iter().any(|w| low.contains(w)) {
        "AMD"
    } else if low.contains("intel") {
        "Intel"
    } else {
        "Unknown"
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Gpu {
    pub name: String,
    pub vram_total_gb: f64,
    pub vram_free_gb: f64,
    pub compute_cap: Option<String>,
}

fn is_cc(s: &str) -> bool {
    let mut parts = s.split('.');
    let ok = |p: Option<&str>| p.is_some_and(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()));
    ok(parts.next()) && ok(parts.next()) && parts.next().is_none()
}

/// `memory.total,memory.free,compute_cap,name` csv (MiB, noheader, nounits) -> the GPU with most VRAM.
pub fn parse_nvidia_smi(text: &str) -> Option<Gpu> {
    text.lines()
        .filter_map(|line| {
            let mut p = line.splitn(4, ',').map(str::trim);
            let total: f64 = p.next()?.parse().ok()?;
            let free: f64 = p.next()?.parse().ok()?;
            let cc = p.next()?;
            let name = p.next()?.to_string();
            Some(Gpu {
                name,
                vram_total_gb: total / 1024.0,
                vram_free_gb: free / 1024.0,
                compute_cap: is_cc(cc).then(|| cc.to_string()),
            })
        })
        .fold(None, |best: Option<Gpu>, g| match best {
            Some(b) if b.vram_total_gb >= g.vram_total_gb => Some(b),
            _ => Some(g),
        })
}

/// /proc/meminfo -> (total_gib, available_gib); modelfit.parse_meminfo.
pub fn parse_meminfo(text: &str) -> (f64, f64) {
    let kb = |key: &str| {
        text.lines().find_map(|l| {
            let (k, rest) = l.split_once(':')?;
            (k == key).then(|| rest.split_whitespace().next()?.parse::<f64>().ok()).flatten()
        })
    };
    let total = kb("MemTotal").unwrap_or(0.0) / 1024f64.powi(2);
    let avail = kb("MemAvailable").or_else(|| kb("MemFree")).unwrap_or(0.0) / 1024f64.powi(2);
    (total, if avail != 0.0 { avail } else { total })
}

fn run(exe: &str, args: &[&str]) -> Option<String> {
    let out = Command::new(exe).args(args).output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).into_owned())
}

fn smi_candidates() -> Vec<String> {
    let mut c = vec!["nvidia-smi".to_string()];
    if cfg!(windows) {
        let root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
        let pf = std::env::var("ProgramFiles").unwrap_or_else(|_| r"C:\Program Files".into());
        c.push(format!(r"{root}\System32\nvidia-smi.exe"));
        c.push(format!(r"{pf}\NVIDIA Corporation\NVSMI\nvidia-smi.exe"));
    }
    c
}

pub fn probe_nvidia() -> Option<Gpu> {
    let args = ["--query-gpu=memory.total,memory.free,compute_cap,name", "--format=csv,noheader,nounits"];
    smi_candidates().iter().find_map(|exe| parse_nvidia_smi(&run(exe, &args)?))
}

#[cfg(windows)]
pub fn ram_gb() -> (f64, f64) {
    #[repr(C)]
    struct MemStatus {
        length: u32,
        load: u32,
        total_phys: u64,
        avail_phys: u64,
        total_page: u64,
        avail_page: u64,
        total_virtual: u64,
        avail_virtual: u64,
        avail_ext_virtual: u64,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GlobalMemoryStatusEx(buf: *mut MemStatus) -> i32;
    }
    let mut st = MemStatus {
        length: std::mem::size_of::<MemStatus>() as u32,
        load: 0,
        total_phys: 0,
        avail_phys: 0,
        total_page: 0,
        avail_page: 0,
        total_virtual: 0,
        avail_virtual: 0,
        avail_ext_virtual: 0,
    };
    // SAFETY: st is a correctly sized, initialised MEMORYSTATUSEX with dwLength set.
    if unsafe { GlobalMemoryStatusEx(&mut st) } != 0 {
        (st.total_phys as f64 / GIB, st.avail_phys as f64 / GIB)
    } else {
        (0.0, 0.0)
    }
}

#[cfg(not(windows))]
pub fn ram_gb() -> (f64, f64) {
    if cfg!(target_os = "macos") {
        // same shortcut as modelfit._ram: available = total on macOS
        let total = run("sysctl", &["-n", "hw.memsize"]).and_then(|s| s.trim().parse::<f64>().ok());
        let t = total.map(|b| b / GIB).unwrap_or(0.0);
        return (t, t);
    }
    std::fs::read_to_string("/proc/meminfo").map(|t| parse_meminfo(&t)).unwrap_or((0.0, 0.0))
}

/// True/False when known, None when it cannot be told.
pub fn probe_nvme() -> Option<bool> {
    if cfg!(windows) {
        let cmd = "(Get-PhysicalDisk | Where-Object BusType -eq 'NVMe' | Measure-Object).Count";
        let out = run("powershell", &["-NoProfile", "-Command", cmd])?;
        out.trim().parse::<u32>().ok().map(|n| n > 0)
    } else if cfg!(target_os = "linux") {
        let dir = std::fs::read_dir(Path::new("/sys/block")).ok()?;
        Some(dir.flatten().any(|e| e.file_name().to_string_lossy().starts_with("nvme")))
    } else {
        None
    }
}

pub fn to_value(gpu: Option<&Gpu>, ram: (f64, f64), nvme: Option<bool>) -> Value {
    let nvme = nvme.map(Value::Bool).unwrap_or(Value::Null);
    let (name, total, free, cc, ven, backend) = match gpu {
        Some(g) => (
            g.name.clone(),
            g.vram_total_gb,
            g.vram_free_gb,
            g.compute_cap.clone().map(Value::Str).unwrap_or(Value::Null),
            vendor(&g.name),
            "cuda",
        ),
        None => (String::new(), 0.0, 0.0, Value::Null, "none", "cpu"),
    };
    obj([
        ("vendor", ven.into()),
        ("name", name.into()),
        ("vram_total_gb", Value::Float(total)),
        ("vram_free_gb", Value::Float(free)),
        ("backend", backend.into()),
        ("ram_total_gb", Value::Float(ram.0)),
        ("ram_avail_gb", Value::Float(ram.1)),
        ("nvme", nvme),
        ("compute_cap", cc),
    ])
}

pub fn detect_hardware() -> Value {
    to_value(probe_nvidia().as_ref(), ram_gb(), probe_nvme())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn smi_picks_largest_and_checks_cc() {
        let text = "8151, 7400, 12.0, NVIDIA GeForce RTX 5050 Laptop GPU\n24576, 20000, [N/A], Tesla, x\nbad line\n";
        let g = parse_nvidia_smi(text).unwrap();
        assert_eq!(g.name, "Tesla, x");
        assert_eq!(g.compute_cap, None);
        assert_eq!(g.vram_total_gb, 24.0);
        let g = parse_nvidia_smi("8192, 7680, 12.0, RTX\n").unwrap();
        assert_eq!((g.vram_free_gb, g.compute_cap.as_deref()), (7.5, Some("12.0")));
        assert_eq!(parse_nvidia_smi(""), None);
    }

    #[test]
    fn meminfo_falls_back_to_memfree() {
        let (t, a) = parse_meminfo("MemTotal:       16777216 kB\nMemFree:  8388608 kB\n");
        assert_eq!((t, a), (16.0, 8.0));
        assert_eq!(parse_meminfo("MemTotal: 1048576 kB\n"), (1.0, 1.0));
    }

    #[test]
    fn value_has_python_keys() {
        let v = to_value(None, (16.0, 8.0), None);
        for k in ["vendor", "name", "vram_total_gb", "vram_free_gb", "backend", "ram_total_gb", "ram_avail_gb",
                  "nvme", "compute_cap"] {
            assert!(v.get(k).is_some(), "{k}");
        }
        assert_eq!(v.get("backend"), Some(&Value::Str("cpu".into())));
        assert_eq!(vendor("NVIDIA GeForce RTX 5050"), "NVIDIA");
        assert_eq!(vendor("AMD Radeon RX 7600"), "AMD");
    }
}
