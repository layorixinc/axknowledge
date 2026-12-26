//! Paths, digests, Python-compatible JSON text and the per-user environment (Windows).

use serde_json::Value;
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

/// Python's `Path.home()`: USERPROFILE on Windows, HOME elsewhere.
pub fn home() -> PathBuf {
    let var = if cfg!(windows) { "USERPROFILE" } else { "HOME" };
    match std::env::var_os(var) {
        Some(v) if !v.is_empty() => PathBuf::from(v),
        _ => std::env::home_dir().unwrap_or_else(|| PathBuf::from(".")),
    }
}

pub fn expand_tilde(text: &str) -> PathBuf {
    match text.strip_prefix('~') {
        Some(rest) if rest.is_empty() || rest.starts_with('/') || rest.starts_with('\\') => {
            home().join(rest.trim_start_matches(['/', '\\']))
        }
        _ => PathBuf::from(text),
    }
}

pub fn sha256_hex(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}

/// WO-17 `file_digest`: the first 12 hex of the content's SHA-256.
pub fn file_digest(path: &Path) -> Option<String> {
    std::fs::read(path).ok().map(|d| sha256_hex(&d)[..12].to_string())
}

/// `json.dumps(value, ensure_ascii=False)` with Python's default separators (", " and ": ").
pub fn py_dumps(value: &Value) -> String {
    match value {
        Value::Array(items) => format!("[{}]", items.iter().map(py_dumps).collect::<Vec<_>>().join(", ")),
        Value::Object(map) => format!(
            "{{{}}}",
            map.iter().map(|(k, v)| format!("{}: {}", Value::String(k.clone()), py_dumps(v))).collect::<Vec<_>>().join(", ")
        ),
        other => other.to_string(),
    }
}

/// Write `data` to `path` through a temporary file in the same folder, then rename over it.
pub fn write_atomic(path: &Path, data: &[u8]) -> std::io::Result<()> {
    let dir = path.parent().unwrap_or(Path::new("."));
    std::fs::create_dir_all(dir)?;
    let tmp = dir.join(format!(".{}.axk-tmp-{}", path.file_name().unwrap_or_default().to_string_lossy(), std::process::id()));
    {
        use std::io::Write;
        let mut f = std::fs::File::create(&tmp)?;
        f.write_all(data)?;
        f.sync_all()?;
    }
    std::fs::rename(&tmp, path).inspect_err(|_| {
        let _ = std::fs::remove_file(&tmp);
    })
}

#[cfg(unix)]
pub fn set_mode(path: &Path, mode: u32) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode))
}

#[cfg(not(unix))]
pub fn set_mode(_path: &Path, _mode: u32) -> std::io::Result<()> {
    Ok(())
}

/// Read, set or delete a per-user environment variable: HKCU\Environment on Windows. Tests point
/// AXK_USER_ENV_FILE at a JSON file instead (the same stand-in as the Python installer's tests).
pub fn user_env(name: &str, change: Option<Option<&str>>) -> std::io::Result<Option<String>> {
    if let Some(stand_in) = std::env::var_os("AXK_USER_ENV_FILE").filter(|v| !v.is_empty()) {
        let path = PathBuf::from(stand_in);
        let mut values: serde_json::Map<String, Value> = std::fs::read(&path)
            .ok()
            .and_then(|d| serde_json::from_slice(&d).ok())
            .unwrap_or_default();
        return match change {
            None => Ok(values.get(name).and_then(|v| v.as_str()).map(str::to_string)),
            Some(new) => {
                match new {
                    Some(v) => values.insert(name.into(), Value::String(v.into())),
                    None => values.remove(name),
                };
                std::fs::write(&path, serde_json::to_vec(&values)?)?;
                Ok(None)
            }
        };
    }
    registry_env(name, change)
}

#[cfg(windows)]
fn registry_env(name: &str, change: Option<Option<&str>>) -> std::io::Result<Option<String>> {
    use winreg::enums::{HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE};
    let key = winreg::RegKey::predef(HKEY_CURRENT_USER).open_subkey_with_flags("Environment", KEY_READ | KEY_SET_VALUE)?;
    match change {
        None => return Ok(key.get_value::<String, _>(name).ok()),
        Some(Some(v)) => key.set_value(name, &v)?,
        Some(None) => match key.delete_value(name) {
            Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(e),
            _ => {}
        },
    }
    // Tell running programs (Explorer, new terminals) that the environment changed.
    use windows_sys::Win32::UI::WindowsAndMessaging::{SendMessageTimeoutW, HWND_BROADCAST, SMTO_ABORTIFHUNG, WM_SETTINGCHANGE};
    let area: Vec<u16> = "Environment\0".encode_utf16().collect();
    unsafe {
        SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, area.as_ptr() as isize, SMTO_ABORTIFHUNG, 5000, std::ptr::null_mut());
    }
    Ok(None)
}

#[cfg(not(windows))]
fn registry_env(_name: &str, _change: Option<Option<&str>>) -> std::io::Result<Option<String>> {
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn python_json_text() {
        assert_eq!(py_dumps(&json!({"fps": 60, "a": [1, "한"], "b": {}})), r#"{"fps": 60, "a": [1, "한"], "b": {}}"#);
    }
}
