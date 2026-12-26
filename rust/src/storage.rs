//! WO-25 storage commands: values come from a file or stdin, never from arguments; a secret value
//! is only written to a new private file.

use crate::util::{expand_tilde, py_dumps, set_mode};
use crate::{CliError, Result, EXIT_USAGE};
use base64::Engine;
use clap::ArgMatches;
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};

pub const DEFAULT_TOKEN_FILE: &str = "~/.config/ax/storage-token";

pub fn token_file() -> PathBuf {
    let configured = std::env::var("KG_STORAGE_TOKEN_FILE").ok().filter(|v| !v.is_empty());
    expand_tilde(configured.as_deref().unwrap_or(DEFAULT_TOKEN_FILE))
}

pub fn load_token(path: &Path) -> Result<String> {
    let read = || -> std::io::Result<(std::fs::Metadata, String)> { Ok((std::fs::metadata(path)?, std::fs::read_to_string(path)?)) };
    let (meta, value) = read().map_err(|e| CliError::new(format!("cannot read storage token file {}: {e}", path.display()), EXIT_USAGE))?;
    #[cfg(unix)]
    {
        // Windows has no POSIX mode bits; the file sits in the user's profile, protected by its ACL.
        use std::os::unix::fs::PermissionsExt;
        if meta.permissions().mode() & 0o077 != 0 {
            let p = path.display();
            return Err(CliError::new(format!("storage token file {p} is readable by others; run: chmod 600 {p}"), EXIT_USAGE));
        }
    }
    let _ = meta;
    let value = value.trim().to_string();
    if value.chars().count() < 32 {
        return Err(CliError::new(format!("storage token file {} does not hold a token", path.display()), EXIT_USAGE));
    }
    Ok(value)
}

pub fn is_secret(path: &str) -> bool {
    let parts: Vec<&str> = path.split('/').collect();
    let start = if parts[0] == "global" { 1 } else { 2 };
    parts.get(start) == Some(&"secret")
}

/// (tool, arguments, output file) for `axk storage OP`.
pub fn storage_call(op: &str, m: &ArgMatches, stdin: Option<Vec<u8>>) -> Result<(String, Map<String, Value>, Option<PathBuf>)> {
    let s = |name: &str| m.get_one::<String>(name).cloned().unwrap_or_default();
    let flag = |name: &str| m.get_flag(name);
    let args = |v: Value| v.as_object().unwrap().clone();
    match op {
        "put" => {
            let raw = match m.get_one::<String>("file") {
                Some(f) => Some(std::fs::read(f).map_err(|e| CliError::new(format!("cannot read {f}: {e}"), EXIT_USAGE))?),
                None => stdin,
            };
            let raw = raw.ok_or_else(|| CliError::new("give the value with --file or on stdin", EXIT_USAGE))?;
            let kind = s("kind");
            let value = if kind == "binary" {
                json!(base64::engine::general_purpose::STANDARD.encode(&raw))
            } else {
                let invalid = |e: String| CliError::new(format!("value is not valid {kind}: {e}"), EXIT_USAGE);
                let text = String::from_utf8(raw).map_err(|e| invalid(e.to_string()))?;
                if kind == "json" { serde_json::from_str(&text).map_err(|e| invalid(e.to_string()))? } else { json!(text) }
            };
            Ok(("storage_put".into(), args(json!({"path": s("path"), "value": value, "kind": kind, "overwrite": flag("overwrite")})), None))
        }
        "get" => {
            let path = s("path");
            let output = m.get_one::<String>("output").map(PathBuf::from);
            let reveal = flag("reveal_secret");
            if is_secret(&path) {
                if !reveal {
                    return Err(CliError::new("secret paths need --reveal-secret and --output FILE", EXIT_USAGE));
                }
                if output.is_none() {
                    return Err(CliError::new("a secret value is only written to a file: add --output FILE", EXIT_USAGE));
                }
            }
            if let Some(o) = output.as_ref().filter(|o| o.exists()) {
                return Err(CliError::new(format!("{} exists; choose a new file", o.display()), EXIT_USAGE));
            }
            Ok(("storage_get".into(), args(json!({"path": path, "reveal_secret": reveal})), output))
        }
        "list" => Ok(("storage_list".into(), args(json!({"prefix": s("prefix"), "after": s("after"),
            "limit": m.get_one::<i64>("limit")})), None)),
        "copy" | "move" => Ok((format!("storage_{op}"), args(json!({"source": s("source"), "destination": s("destination"),
            "overwrite": flag("overwrite")})), None)),
        _ => Ok((format!("storage_{op}"), args(json!({"path": s("path")})), None)),
    }
}

/// Write a got value into a new private file and return the metadata without the value.
pub fn write_output(path: &Path, meta: Value) -> Result<Value> {
    let mut meta = meta.as_object().cloned().unwrap_or_default();
    let value = meta.remove("value").unwrap_or(Value::Null);
    let data = match meta.get("kind").and_then(Value::as_str) {
        Some("binary") => base64::engine::general_purpose::STANDARD
            .decode(value.as_str().unwrap_or(""))
            .map_err(|e| CliError::new(format!("invalid binary value: {e}"), crate::EXIT_TOOL))?,
        Some("json") => py_dumps(&value).into_bytes(),
        _ => value.as_str().unwrap_or("").as_bytes().to_vec(),
    };
    let fail = |e: std::io::Error| CliError::new(format!("cannot write {}: {e}", path.display()), EXIT_USAGE);
    {
        use std::io::Write;
        let mut opts = std::fs::OpenOptions::new();
        opts.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut f = opts.open(path).map_err(fail)?;
        f.write_all(&data).map_err(fail)?;
    }
    set_mode(path, 0o600).map_err(fail)?;
    meta.insert("output".into(), json!(path.display().to_string()));
    Ok(Value::Object(meta))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn secret_paths() {
        assert!(is_secret("global/secret/K"));
        assert!(is_secret("projects/x/secret/K"));
        assert!(!is_secret("global/notes/secret"));
        assert!(!is_secret("projects/secret/n/x"));
    }
}
