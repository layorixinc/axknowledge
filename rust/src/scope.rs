//! Project routes (`~/.local/share/axknowledge/projects.json`): scope, init, attach, detach,
//! projects, sync. Same file format and rules as Python `workflow.py` / `enrollment.py`.

use crate::mcp::Session;
use crate::util::{home, set_mode};
use crate::{CliError, Result, EXIT_TOOL, EXIT_USAGE};
use regex::Regex;
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};

type Rules = Map<String, Value>;

pub const PROFILES: [(&str, &[&str]); 5] = [
    ("gamestudio", &["gamestudio", "development", "common"]),
    ("development", &["development", "common"]),
    ("personal", &["common"]),
    ("infrastructure", &["common"]),
    ("isolated", &[]),
];

pub fn rules_path() -> PathBuf {
    home().join(".local/share/axknowledge/projects.json")
}

fn usage(e: impl std::fmt::Display) -> CliError {
    CliError::new(e.to_string(), EXIT_USAGE)
}

pub fn canonical(path: &Path) -> Result<PathBuf> {
    dunce::canonicalize(path).map_err(|e| usage(format!("{}: {e}", path.display())))
}

fn key(path: &Path) -> String {
    path.display().to_string()
}

pub fn read_rules(path: &Path) -> Result<Rules> {
    match std::fs::read(path) {
        Ok(data) => serde_json::from_slice(&data).map_err(|e| usage(format!("{}: {e}", path.display()))),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Rules::new()),
        Err(e) => Err(usage(format!("{}: {e}", path.display()))),
    }
}

/// The mapped spaces for `cwd`: the nearest registered ancestor, stopping at a project root marker.
pub fn resolve(cwd: &Path, rules: &Rules) -> Result<Option<Vec<String>>> {
    let cwd = canonical(cwd)?;
    for root in cwd.ancestors() {
        if let Some(spaces) = rules.get(&key(root)) {
            if spaces.is_object() {
                return Ok(None);
            }
            let list: Option<Vec<String>> = spaces.as_array().filter(|l| !l.is_empty()).and_then(|l| l.iter().map(|s| s.as_str().map(str::to_string)).collect());
            return list.map(Some).ok_or_else(|| usage("Invalid space mapping"));
        }
        if [".git", ".omp/studio.json", ".omp/knowledge.json"].iter().any(|m| root.join(m).exists()) {
            break;
        }
    }
    Ok(None)
}

pub fn scope() -> Result<Option<Vec<String>>> {
    let cwd = std::env::current_dir().map_err(usage)?;
    resolve(&cwd, &read_rules(&rules_path())?)
}

pub fn safe_record<'a>(values: impl IntoIterator<Item = &'a str>) -> Result<()> {
    let re = Regex::new(
        r#"(?i)bearer\s+\S+|-----BEGIN [\w ]*PRIVATE KEY-----|(?:api[_-]?key|token|password|secret)\s*["']?\s*[:=]|\bsk-[\w-]{16,}"#,
    )
    .unwrap();
    if values.into_iter().any(|v| re.is_match(v)) {
        return Err(usage("Possible credential; omit sensitive material"));
    }
    Ok(())
}

pub fn descriptor(slug: &Value, profile: &Value) -> Result<Value> {
    let slug = slug
        .as_str()
        .filter(|s| Regex::new("^[a-z0-9][a-z0-9_-]{0,63}$").unwrap().is_match(s))
        .ok_or_else(|| usage("Use --id with a lowercase project slug (1..64 characters)"))?;
    let profile = profile.as_str().unwrap_or("");
    let related = PROFILES.iter().find(|(p, _)| *p == profile).map(|(_, r)| *r).ok_or_else(|| usage("Unknown project profile"))?;
    let primary = if matches!(profile, "personal" | "infrastructure") { profile.to_string() } else { format!("project:{slug}") };
    let mut search = vec![primary.clone()];
    search.extend(related.iter().map(|s| s.to_string()));
    Ok(json!({"version": 1, "projectId": slug, "profile": profile, "space": primary, "searchSpaces": search, "writeSpace": primary}))
}

pub fn read_descriptor(root: &Path) -> Result<Value> {
    let path = root.join(".omp/knowledge.json");
    if path.is_symlink() || path.parent().unwrap().is_symlink() {
        return Err(usage("Refusing symlinked project metadata"));
    }
    let data = std::fs::read(&path).map_err(|e| usage(format!("{}: {e}", path.display())))?;
    let d: Value = serde_json::from_slice(&data).map_err(|e| usage(format!("{}: {e}", path.display())))?;
    if !d.is_object() || d != descriptor(&d["projectId"], &d["profile"])? {
        return Err(usage("Project metadata does not match its profile"));
    }
    Ok(d)
}

fn register(root: &Path, rules: &mut Rules, spec: &Value, action: &str) -> Result<()> {
    let primary = spec["space"].as_str().unwrap();
    let existing = rules.get(&key(root)).cloned();
    if let Some(Value::Array(_)) = &existing {
        if existing.as_ref() != Some(&spec["searchSpaces"]) {
            return Err(usage("Different local mapping; review before detaching"));
        }
    }
    let pending = json!({"action": action, "spec": spec});
    if let Some(e @ Value::Object(_)) = &existing {
        if *e != pending {
            return Err(usage("Different pending registration; detach first"));
        }
    }
    if action == "init" && primary.starts_with("project:") {
        for (path, route) in rules.iter() {
            let other = if route.is_array() { &route[0] } else { &route["spec"]["space"] };
            if *path != key(root) && other == primary {
                return Err(usage("Project ID already registered; use a unique --id or attach an existing project"));
            }
        }
    }
    let path = root.join(".omp/knowledge.json");
    if path.parent().unwrap().is_symlink() {
        return Err(usage("Refusing symlinked .omp"));
    }
    if action == "init" && !path.exists() {
        std::fs::create_dir_all(path.parent().unwrap()).map_err(usage)?;
        use std::io::Write;
        let mut f = std::fs::OpenOptions::new().write(true).create_new(true).open(&path).map_err(usage)?;
        f.write_all(format!("{}\n", serde_json::to_string_pretty(spec).unwrap()).as_bytes()).map_err(usage)?;
    } else if read_descriptor(root)? != *spec {
        return Err(usage("Existing project metadata differs; refusing to overwrite"));
    }
    if existing.is_none() {
        rules.insert(key(root), pending);
    }
    Ok(())
}

/// Run `f` on the registry under an exclusive lock and save it if `f` succeeds. The lock (std
/// `File::lock`: flock, or LockFileEx on Windows) excludes Python axk writers too.
pub fn with_registry<T>(f: impl FnOnce(&mut Rules) -> Result<T>) -> Result<T> {
    let path = rules_path();
    let dir = path.parent().unwrap();
    if !dir.exists() {
        std::fs::create_dir_all(dir).map_err(usage)?;
        set_mode(dir, 0o700).map_err(usage)?;
    }
    let lock = std::fs::OpenOptions::new().create(true).append(true).read(true).open(path.with_extension("lock")).map_err(usage)?;
    lock.lock().map_err(usage)?;
    let mut rules = read_rules(&path)?;
    let out = f(&mut rules)?;
    crate::util::write_atomic(&path, serde_json::to_string_pretty(&rules).unwrap().as_bytes()).map_err(usage)?;
    drop(lock);
    Ok(out)
}

/// `init`, `attach`, `detach`, `projects`, `sync`.
pub fn enroll(cmd: &str, profile: Option<&str>, id: Option<&str>, current: bool, url: &str) -> Result<Value> {
    let root = canonical(&std::env::current_dir().map_err(usage)?)?;
    if cmd == "detach" {
        with_registry(|rules| {
            rules.remove(&key(&root));
            Ok(())
        })?;
        return Ok(json!({"status": "detached", "path": key(&root)}));
    }
    let mut spec = Value::Null;
    if cmd == "init" || cmd == "attach" {
        spec = if cmd == "init" {
            let slug = id.map(str::to_string).unwrap_or_else(|| root.file_name().map(|n| n.to_string_lossy().to_lowercase()).unwrap_or_default());
            descriptor(&json!(slug), &json!(profile.unwrap_or("development")))?
        } else {
            read_descriptor(&root)?
        };
        with_registry(|rules| register(&root, rules, &spec, cmd))?;
    }
    let rules = read_rules(&rules_path())?;
    if cmd == "projects" {
        return Ok(Value::Object(rules));
    }
    let ancestors: Vec<String> = root.ancestors().map(key).collect();
    let pending: Vec<(String, Value)> = rules
        .iter()
        .filter(|(_, v)| v.is_object())
        .filter(|(p, _)| (cmd == "sync" && !current) || ancestors.contains(p))
        .filter(|(p, _)| cmd == "sync" || **p == key(&root))
        .map(|(p, v)| (p.clone(), v.clone()))
        .collect();
    if pending.is_empty() {
        return Ok(if cmd != "sync" { json!({"status": "registered", "space": spec["space"]}) } else { json!({"synced": []}) });
    }
    let mut session = Session::connect(url, None)?;
    let mut available: Vec<Value> = session.call("space_list", Map::new())?["result"].as_array().cloned().unwrap_or_default();
    let (mut synced, mut failed) = (Vec::new(), Map::new());
    for (path, entry) in pending {
        let attempt = (|| -> Result<String> {
            let folder = PathBuf::from(&path);
            if canonical(&folder)? != folder || read_descriptor(&folder)? != entry["spec"] {
                return Err(usage("Project metadata changed"));
            }
            let space = entry["spec"]["space"].clone();
            if !available.contains(&space) {
                if entry["action"] != "init" {
                    return Err(usage("Space missing or inaccessible; attach never creates it"));
                }
                session.call("space_create", json!({"space": space}).as_object().unwrap().clone())?;
                available.push(space.clone());
            }
            with_registry(|current| {
                if current.get(&path) != Some(&entry) {
                    return Err(usage("Local registration changed"));
                }
                current.insert(path.clone(), entry["spec"]["searchSpaces"].clone());
                Ok(())
            })?;
            Ok(space.as_str().unwrap_or("").to_string())
        })();
        match attempt {
            Ok(space) => synced.push(space),
            Err(e) => {
                failed.insert(path, json!(e.message));
            }
        }
    }
    if !failed.is_empty() {
        return Err(CliError::new("Registration pending; retry axk sync", EXIT_TOOL).with("failed", Value::Object(failed)).with("synced", json!(synced)));
    }
    Ok(json!({"status": "registered", "synced": synced}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn credentials_are_refused() {
        for bad in ["Bearer abc", "api_key: x", "token=1", "sk-abcdefghijklmnop12", "-----BEGIN RSA PRIVATE KEY-----", "PASSWORD \"=x"] {
            assert!(safe_record([bad]).is_err(), "{bad}");
        }
        for fine in ["타일 크기 16px", "token bucket rate", "the secret ingredient"] {
            assert!(safe_record([fine]).is_ok(), "{fine}");
        }
    }

    #[test]
    fn descriptors() {
        let d = descriptor(&json!("game"), &json!("personal")).unwrap();
        assert_eq!(d["space"], "personal");
        assert_eq!(d["searchSpaces"], json!(["personal", "common"]));
        assert!(descriptor(&json!("Game"), &json!("development")).is_err());
        assert!(descriptor(&json!("g"), &json!("other")).is_err());
    }

    #[test]
    fn r4_concurrent_registrations_are_all_kept() {
        let dir = std::env::temp_dir().join(format!("axk-reg-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        // SAFETY: this test is the only one in this binary that reads or sets HOME/USERPROFILE.
        unsafe {
            std::env::set_var("HOME", &dir);
            std::env::set_var("USERPROFILE", &dir);
        }
        let threads: Vec<_> = (0..16)
            .map(|i| {
                std::thread::spawn(move || {
                    with_registry(|rules| {
                        rules.insert(format!("/p/{i}"), json!(["project:x"]));
                        Ok(())
                    })
                    .unwrap()
                })
            })
            .collect();
        for t in threads {
            t.join().unwrap();
        }
        let rules = read_rules(&rules_path()).unwrap();
        assert_eq!(rules.len(), 16);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
