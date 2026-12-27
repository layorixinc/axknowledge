//! `axk install`, `uninstall`, `update`: the single executable installs itself, the skill, the OMP
//! policy extension and the 'ax' MCP entry. Same protection rules as client/install.py: the plan is
//! shown and approved first, settings are backed up and never overwritten, foreign files stop the
//! install, only owned items are removed, and a failed update keeps the working binary.

use crate::mcp::Session;
use crate::util::{home, set_mode, sha256_hex, user_env, write_atomic};
use crate::{CliError, Result, EXIT_TOOL, VERSION};
use clap::ArgMatches;
use serde_json::{json, Map, Value};
use std::io::{IsTerminal, Write};
use std::path::{Path, PathBuf};

const SKILL: &[u8] = include_bytes!("../../skills/axknowledge/SKILL.md");
const POLICY: &[u8] = include_bytes!("../../axknowledge-policy.ts");
const SKILL_MARK: &str = ".axk-rust";
/// The 0.3.0 Windows header: the name of a user environment variable holding the bearer value.
const TOKEN_ENV: &str = "AX_STORAGE_AUTHORIZATION";
const RELEASES: &str = "https://github.com/layorixinc/axknowledge/releases/download/";

struct Paths {
    bin: PathBuf,
    data: PathBuf,
    state: PathBuf,
    python_state: PathBuf,
    config: PathBuf,
    skill: PathBuf,
    extension: PathBuf,
    token: PathBuf,
}

fn paths(config: Option<&String>) -> Paths {
    let home = home();
    let omp = home.join(".omp/agent");
    Paths {
        bin: home.join(".local/bin").join(if cfg!(windows) { "axk.exe" } else { "axk" }),
        data: home.join(".local/share/axk"),
        state: home.join(".local/share/axk/installed.json"),
        python_state: home.join(".local/share/axk-client/installed.json"),
        config: config.map(PathBuf::from).unwrap_or_else(|| omp.join("mcp.json")),
        skill: omp.join("skills/axknowledge"),
        extension: omp.join("extensions/axknowledge-policy.ts"),
        token: home.join(".config/ax/storage-token"),
    }
}

fn stop(message: impl Into<String>) -> CliError {
    CliError::new(message, EXIT_TOOL)
}

fn io(context: &Path) -> impl Fn(std::io::Error) -> CliError + '_ {
    move |e| stop(format!("{}: {e}", context.display()))
}

fn read_json(path: &Path) -> Result<Option<Value>> {
    match std::fs::read(path) {
        Ok(d) => serde_json::from_slice(&d).map(Some).map_err(|e| stop(format!("{}: {e}", path.display()))),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(io(path)(e)),
    }
}

fn read_config(path: &Path) -> Result<Value> {
    let mut data = read_json(path)?.unwrap_or_else(|| json!({}));
    if !data.is_object() {
        return Err(stop(format!("{}: not a JSON object", path.display())));
    }
    match data.get("mcpServers") {
        None => data["mcpServers"] = json!({}),
        Some(Value::Object(_)) => {}
        Some(_) => return Err(stop(format!("{}: mcpServers is not an object", path.display()))),
    }
    Ok(data)
}

fn write_config(path: &Path, data: &Value) -> Result<()> {
    if path.exists() {
        let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let backup = path.with_file_name(format!("{}.axk-backup-{stamp}", path.file_name().unwrap().to_string_lossy()));
        std::fs::copy(path, &backup).map_err(io(&backup))?;
    }
    let text = serde_json::to_string_pretty(data).unwrap() + "\n";
    write_atomic(path, text.as_bytes()).map_err(io(path))
}

/// WO-30: the Authorization header OMP runs through its built-in brush shell on every OS. The token
/// stays in its private file; `windows` turns '\\' into '/' so brush does not read it as an escape.
pub fn token_header(path: &str, windows: bool) -> Result<String> {
    let path = if windows { path.replace('\\', "/") } else { path.to_string() };
    if path.contains('\'') {
        return Err(stop(format!("the storage token path {path} contains a quote; use the MCP-only setup in /mcp.md")));
    }
    Ok(format!("!printf 'Bearer %s' \"$(cat '{path}')\""))
}

fn entry(url: &str, token: Option<&Path>) -> Result<Value> {
    let mut e = json!({"type": "http", "url": url});
    if let Some(path) = token {
        e["headers"] = json!({"Authorization": token_header(&path.display().to_string(), cfg!(windows))?});
    }
    Ok(e)
}

/// Whether the user environment variable holds the bearer value an 0.3.0 install put there.
fn old_env(state: &Option<Value>) -> bool {
    state.as_ref().is_some_and(|s| s["mcp"]["entry"]["headers"]["Authorization"] == TOKEN_ENV)
        && user_env(TOKEN_ENV, None).ok().flatten().is_some_and(|v| v.starts_with("Bearer "))
}

fn file_sha(path: &Path) -> Option<String> {
    std::fs::read(path).ok().map(|d| sha256_hex(&d))
}

fn current_exe() -> Result<PathBuf> {
    std::env::current_exe().and_then(dunce::canonicalize).map_err(|e| stop(format!("cannot locate this program: {e}")))
}

fn same_file(a: &Path, b: &Path) -> bool {
    match (dunce::canonicalize(a), dunce::canonicalize(b)) {
        (Ok(a), Ok(b)) => a == b,
        _ => false,
    }
}

fn remove_any(path: &Path) -> std::io::Result<()> {
    if path.is_symlink() || path.is_file() {
        std::fs::remove_file(path)
    } else if path.is_dir() {
        std::fs::remove_dir_all(path)
    } else {
        Ok(())
    }
}

fn confirm(items: &[String], yes: bool) -> Result<()> {
    println!("Planned changes:");
    for item in items {
        println!("  - {item}");
    }
    if yes {
        return Ok(());
    }
    if !std::io::stdin().is_terminal() {
        return Err(stop("no terminal to confirm; rerun with --yes after reviewing the plan"));
    }
    print!("Apply? [y/N] ");
    std::io::stdout().flush().ok();
    let mut answer = String::new();
    std::io::stdin().read_line(&mut answer).ok();
    if answer.trim().eq_ignore_ascii_case("y") {
        Ok(())
    } else {
        Err(stop("cancelled"))
    }
}

/// Whether `path` is something axk install put there (so it may be replaced or removed).
fn owned_binary(p: &Paths, state: &Option<Value>, me: &[u8]) -> bool {
    let sha = file_sha(&p.bin);
    sha.is_some() && (sha == Some(sha256_hex(me)) || sha.as_deref() == state.as_ref().and_then(|s| s["owned"]["binary_sha256"].as_str()))
}

fn owned_skill(p: &Paths) -> bool {
    p.skill.join(SKILL_MARK).is_file() && !p.skill.is_symlink()
}

fn owned_extension(p: &Paths, state: &Option<Value>) -> bool {
    let sha = file_sha(&p.extension);
    sha.is_some() && (sha == Some(sha256_hex(POLICY)) || sha.as_deref() == state.as_ref().and_then(|s| s["owned"]["extension_sha256"].as_str()))
}

fn store_token(p: &Paths, source: &str) -> Result<String> {
    let value = std::fs::read_to_string(source).map_err(io(Path::new(source)))?.trim().to_string();
    if value.chars().count() < 32 {
        return Err(stop("the token file does not hold a token"));
    }
    let dir = p.token.parent().unwrap();
    std::fs::create_dir_all(dir).map_err(io(dir))?;
    set_mode(dir, 0o700).map_err(io(dir))?;
    {
        let mut opts = std::fs::OpenOptions::new();
        opts.write(true).create(true).truncate(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            opts.mode(0o600);
        }
        let mut f = opts.open(&p.token).map_err(io(&p.token))?;
        f.write_all(format!("{value}\n").as_bytes()).map_err(io(&p.token))?;
    }
    set_mode(&p.token, 0o600).map_err(io(&p.token))?;
    Ok(p.token.display().to_string())
}

fn on_path(dir: &Path) -> bool {
    std::env::var_os("PATH").is_some_and(|v| std::env::split_paths(&v).any(|d| d == dir))
}

pub fn install(m: &ArgMatches) -> Result<()> {
    let p = paths(m.get_one::<String>("omp_config"));
    let mode = m.get_one::<String>("mode").unwrap().as_str();
    let server = m.get_one::<String>("server").unwrap().trim_end_matches('/').to_string();
    let url = m.get_one::<String>("mcp_url").cloned().unwrap_or_else(|| format!("{server}/mcp"));
    let token_source = m.get_one::<String>("storage_token_file");
    if p.python_state.exists() {
        return Err(stop(format!(
            "the Python axk client is installed ({}); remove it first: python3 install.py uninstall",
            p.python_state.display()
        )));
    }
    let state = read_json(&p.state)?;
    let me_path = current_exe()?;
    let me = std::fs::read(&me_path).map_err(io(&me_path))?;
    let token = token_source.is_some() || state.as_ref().is_some_and(|s| s["token"].is_string());
    let want = entry(&url, token.then_some(p.token.as_path()))?;
    let env_old = old_env(&state);
    let config = read_config(&p.config)?;
    let current = config["mcpServers"].get("ax");
    let full = mode == "full";

    let binary_same = file_sha(&p.bin) == Some(sha256_hex(&me));
    let skill_same = owned_skill(&p) && std::fs::read(p.skill.join("SKILL.md")).ok().as_deref() == Some(SKILL);
    let ext_same = file_sha(&p.extension) == Some(sha256_hex(POLICY));
    let recorded = state.as_ref().map(|s| (s["version"].as_str(), s["mode"].as_str()));
    if recorded == Some((Some(VERSION), Some(mode))) && token_source.is_none() && current == Some(&want) && !env_old
        && (!full || (binary_same && skill_same && ext_same))
    {
        println!("axk {VERSION} already installed ({mode}); nothing to change");
        return Ok(());
    }

    let mut items = Vec::new();
    match current {
        None => items.push(format!("add MCP server 'ax' -> {url} in {} (backup first)", p.config.display())),
        Some(c) if c == &want => {}
        Some(c) if Some(c) == state.as_ref().map(|s| &s["mcp"]["entry"]) => items.push(format!("update MCP server 'ax' in {} (backup first)", p.config.display())),
        Some(_) => return Err(stop(format!("{} already has a different 'ax' server; remove or rename it first", p.config.display()))),
    }
    if token_source.is_some() {
        items.push(format!("copy storage token to {} (private to this user)", p.token.display()));
    }
    if env_old {
        items.push(format!("remove the per-user environment variable {TOKEN_ENV} (the MCP setting reads the token file now)"));
    }
    if full {
        let checks: [(&Path, bool, bool); 3] = [
            (&p.bin, owned_binary(&p, &state, &me), binary_same),
            (&p.skill, owned_skill(&p), skill_same),
            (&p.extension, owned_extension(&p, &state), ext_same),
        ];
        for (path, owned, same) in checks {
            if path.exists() || path.is_symlink() {
                if !owned {
                    return Err(stop(format!("{} exists and was not installed by axk; move it away first", path.display())));
                }
                if !same {
                    items.push(format!("update {}", path.display()));
                }
            } else {
                items.push(format!("create {}", path.display()));
            }
        }
        if !on_path(p.bin.parent().unwrap()) {
            items.push(format!("note: {} is not on PATH; add it to run 'axk' by name", p.bin.parent().unwrap().display()));
        }
    }
    confirm(&items, m.get_flag("yes"))?;

    let mut owned = Map::new();
    if full {
        if !binary_same && !same_file(&me_path, &p.bin) {
            let dir = p.bin.parent().unwrap();
            std::fs::create_dir_all(dir).map_err(io(dir))?;
            write_atomic(&p.bin, &me).map_err(io(&p.bin))?;
        }
        set_mode(&p.bin, 0o755).map_err(io(&p.bin))?;
        // Copies, not links: Windows creates symlinks only with Developer Mode or as administrator.
        remove_any(&p.skill).map_err(io(&p.skill))?;
        std::fs::create_dir_all(&p.skill).map_err(io(&p.skill))?;
        std::fs::write(p.skill.join("SKILL.md"), SKILL).map_err(io(&p.skill))?;
        std::fs::write(p.skill.join(SKILL_MARK), format!("{VERSION}\n")).map_err(io(&p.skill))?;
        remove_any(&p.extension).map_err(io(&p.extension))?;
        std::fs::create_dir_all(p.extension.parent().unwrap()).map_err(io(&p.extension))?;
        std::fs::write(&p.extension, POLICY).map_err(io(&p.extension))?;
        owned.insert("binary".into(), json!(p.bin.display().to_string()));
        owned.insert("binary_sha256".into(), json!(sha256_hex(&me)));
        owned.insert("skill".into(), json!(p.skill.display().to_string()));
        owned.insert("extension".into(), json!(p.extension.display().to_string()));
        owned.insert("extension_sha256".into(), json!(sha256_hex(POLICY)));
    }
    let mut token_path = state.as_ref().and_then(|s| s["token"].as_str().map(str::to_string));
    if let Some(source) = token_source {
        token_path = Some(store_token(&p, source)?);
    }
    if current != Some(&want) {
        let mut config = config.clone();
        config["mcpServers"]["ax"] = want.clone();
        write_config(&p.config, &config)?;
    }
    // Only after the header stopped naming it, so OMP never sees a header without a value.
    if env_old {
        user_env(TOKEN_ENV, Some(None)).map_err(|e| stop(format!("{TOKEN_ENV}: {e}")))?;
    }
    let record = json!({"version": VERSION, "mode": mode, "token": token_path,
        "mcp": {"config": p.config.display().to_string(), "entry": want}, "owned": owned});
    write_atomic(&p.state, serde_json::to_string_pretty(&record).unwrap().as_bytes()).map_err(io(&p.state))?;
    let doctor = if full { format!(" or run: {} doctor", p.bin.display()) } else { String::new() };
    println!("installed axk {VERSION} ({mode}). Reload MCP (OMP: /mcp reload), then call server_info{doctor}");
    Ok(())
}

pub fn uninstall(m: &ArgMatches) -> Result<()> {
    let base = paths(None);
    let Some(state) = read_json(&base.state)? else {
        println!("nothing installed by axk install");
        return Ok(());
    };
    let p = paths(state["mcp"]["config"].as_str().map(str::to_string).as_ref());
    let state = Some(state);
    let me_path = current_exe()?;
    let me = std::fs::read(&me_path).map_err(io(&me_path))?;
    let s = state.as_ref().unwrap();
    let binary = (s["owned"]["binary"].is_string() && owned_binary(&p, &state, &me)).then(|| p.bin.clone());
    let skill = owned_skill(&p).then(|| p.skill.clone());
    let extension = owned_extension(&p, &state).then(|| p.extension.clone());
    let mut config = read_config(&p.config)?;
    let drop_entry = config["mcpServers"].get("ax") == Some(&s["mcp"]["entry"]);
    let env_ours = old_env(&state);
    let remove_token = m.get_flag("remove_token") && s["token"].is_string();
    let mut plan: Vec<String> = [&skill, &extension, &binary].iter().filter_map(|x| x.as_ref()).map(|x| format!("remove {}", x.display())).collect();
    plan.push(format!("remove {}", p.data.display()));
    if drop_entry {
        plan.push(format!("remove MCP server 'ax' from {} (backup first)", p.config.display()));
    }
    if env_ours {
        plan.push(format!("remove the per-user environment variable {TOKEN_ENV}"));
    }
    if remove_token {
        plan.push(format!("remove {}", s["token"].as_str().unwrap()));
    }
    confirm(&plan, m.get_flag("yes"))?;
    for path in [&skill, &extension].into_iter().flatten() {
        remove_any(path).map_err(io(path))?;
    }
    if drop_entry {
        config["mcpServers"].as_object_mut().unwrap().remove("ax");
        write_config(&p.config, &config)?;
    }
    if env_ours {
        user_env(TOKEN_ENV, Some(None)).map_err(|e| stop(format!("{TOKEN_ENV}: {e}")))?;
    }
    if remove_token {
        let _ = std::fs::remove_file(s["token"].as_str().unwrap());
    }
    remove_any(&p.data).map_err(io(&p.data))?;
    if let Some(bin) = binary {
        if same_file(&bin, &me_path) {
            // A running program cannot simply be deleted on Windows; self_delete handles every OS.
            self_replace::self_delete().map_err(|e| stop(format!("{}: {e}", bin.display())))?;
        } else {
            std::fs::remove_file(&bin).map_err(io(&bin))?;
        }
    }
    println!("uninstalled; project mappings, other settings and server data were kept");
    Ok(())
}

fn asset() -> Result<&'static str> {
    match (std::env::consts::OS, std::env::consts::ARCH) {
        ("windows", "x86_64") => Ok("axk-windows-x86_64.exe"),
        ("macos", _) => Ok("axk-macos-universal"),
        ("linux", "x86_64") => Ok("axk-linux-x86_64"),
        (os, arch) => Err(stop(format!("no release build for {os}/{arch}"))),
    }
}

fn fetch(url: &str) -> Result<Vec<u8>> {
    if let Some(path) = url.strip_prefix("file://") {
        // file:///C:/x on Windows, file:///x elsewhere
        let path = if cfg!(windows) { path.trim_start_matches('/') } else { path };
        return std::fs::read(path).map_err(|e| stop(format!("{url}: {e}")));
    }
    if !url.starts_with("https://") {
        return Err(stop(format!("unsupported URL {url}")));
    }
    let agent = ureq::AgentBuilder::new().https_only(true).timeout(std::time::Duration::from_secs(300)).build();
    let resp = agent.get(url).call().map_err(|e| stop(format!("cannot download {url}: {e}")))?;
    let mut data = Vec::new();
    use std::io::Read;
    resp.into_reader().take(256 * 1024 * 1024).read_to_end(&mut data).map_err(|e| stop(format!("{url}: {e}")))?;
    Ok(data)
}

pub fn update(m: &ArgMatches, url: &str) -> Result<()> {
    let p = paths(None);
    let state = read_json(&p.state)?;
    let tag = match m.get_one::<String>("tag") {
        Some(t) => t.clone(),
        None => {
            let info = Session::connect(url, None)?.call("server_info", Map::new())?;
            info["release"]["tag"].as_str().map(str::to_string).ok_or_else(|| stop("the server announces no client release; pass --tag"))?
        }
    };
    let version = tag.trim_start_matches('v').to_string();
    if version == VERSION && !m.get_flag("force") {
        println!("axk {VERSION} is already the release {tag}; nothing to change");
        return Ok(());
    }
    let name = asset()?;
    let base = std::env::var("AXK_RELEASE_BASE").ok().filter(|v| !v.is_empty()).unwrap_or_else(|| RELEASES.into());
    let sums = String::from_utf8_lossy(&fetch(&format!("{base}{tag}/SHA256SUMS"))?).into_owned();
    let expected = sums.lines().find_map(|l| {
        let (hash, file) = l.split_once(char::is_whitespace)?;
        (file.trim().trim_start_matches('*') == name).then(|| hash.to_lowercase())
    });
    let binary = fetch(&format!("{base}{tag}/{name}"))?;
    if expected.as_deref() != Some(sha256_hex(&binary).as_str()) {
        return Err(stop(format!("downloaded {name} SHA-256 differs from the release SHA256SUMS; nothing changed")));
    }
    let me_path = current_exe()?;
    let target = state.as_ref().filter(|s| s["owned"]["binary"].is_string()).map(|_| p.bin.clone()).unwrap_or(me_path.clone());
    let dir = target.parent().unwrap();
    let tmp = dir.join(format!(".axk-update-{}{}", std::process::id(), std::env::consts::EXE_SUFFIX));
    std::fs::write(&tmp, &binary).map_err(io(&tmp))?;
    set_mode(&tmp, 0o755).map_err(io(&tmp))?;
    let check = std::process::Command::new(&tmp).arg("--version").output();
    let ok = check.as_ref().is_ok_and(|o| o.status.success() && String::from_utf8_lossy(&o.stdout).trim() == format!("axk {version}"));
    if !ok {
        let _ = std::fs::remove_file(&tmp);
        return Err(stop(format!("check failed for axk {version}; the installed version stays")));
    }
    let replaced = if same_file(&target, &me_path) {
        self_replace::self_replace(&tmp).map_err(|e| stop(format!("{}: {e}", target.display())))
    } else {
        std::fs::rename(&tmp, &target).map_err(io(&target))
    };
    let _ = std::fs::remove_file(&tmp);
    replaced?;
    // The new binary refreshes its embedded skill and extension and the install record.
    if let Some(s) = &state {
        let mut cmd = std::process::Command::new(&target);
        cmd.args(["install", "--yes", "--mode", s["mode"].as_str().unwrap_or("full")]);
        if let Some(u) = s["mcp"]["entry"]["url"].as_str() {
            cmd.args(["--mcp-url", u]);
        }
        if let Some(c) = s["mcp"]["config"].as_str() {
            cmd.args(["--omp-config", c]);
        }
        let status = cmd.status().map_err(io(&target))?;
        if !status.success() {
            return Err(stop(format!("axk {version} is installed, but refreshing the skill and extension failed; run: axk install")));
        }
    }
    println!("updated axk to {version}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn h1_header_reads_the_token_file_by_absolute_path() {
        // WO-30: one form on every OS; Windows paths use '/' so brush does not read '\\' as an escape.
        assert_eq!(
            token_header("C:\\Users\\Kim Lee\\.config\\ax\\storage-token", true).unwrap(),
            "!printf 'Bearer %s' \"$(cat 'C:/Users/Kim Lee/.config/ax/storage-token')\""
        );
        assert_eq!(
            token_header("/home/a b/.config/ax/storage-token", false).unwrap(),
            "!printf 'Bearer %s' \"$(cat '/home/a b/.config/ax/storage-token')\""
        );
    }

    #[test]
    fn h2_a_quote_in_the_path_is_refused() {
        assert!(token_header("/home/o'neil/.config/ax/storage-token", false).is_err());
    }
}
