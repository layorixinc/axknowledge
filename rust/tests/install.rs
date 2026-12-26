//! WO-29 I1-I7, U1: `axk install`, `uninstall` and `update` in a throwaway HOME.
mod common;

use common::*;
use serde_json::{json, Value};
use std::path::PathBuf;

const WINDOWS: bool = cfg!(windows);

fn installed(h: &Home) -> PathBuf {
    h.path(if WINDOWS { ".local/bin/axk.exe" } else { ".local/bin/axk" })
}

fn mcp(h: &Home) -> Value {
    serde_json::from_slice(&std::fs::read(h.path(".omp/agent/mcp.json")).unwrap()).unwrap()
}

fn install(h: &Home, extra: &[&str]) -> Run {
    let mut args = vec!["install", "--server", "http://127.0.0.1:1", "--yes"];
    args.extend_from_slice(extra);
    axk(&args, h, None, None)
}

fn ok(run: &Run) {
    assert_eq!(run.code, 0, "stdout: {}\nstderr: {}", run.stdout, run.stderr);
}

#[test]
fn i1_install_twice_keeps_other_settings() {
    let h = Home::new();
    std::fs::create_dir_all(h.path(".omp/agent")).unwrap();
    std::fs::write(h.path(".omp/agent/mcp.json"), r#"{"mcpServers": {"other": {"type": "http", "url": "http://x/mcp"}}}"#).unwrap();
    let run = install(&h, &[]);
    ok(&run);
    assert!(run.stdout.contains("Planned changes:"));
    let servers = &mcp(&h)["mcpServers"];
    assert_eq!(servers["other"], json!({"type": "http", "url": "http://x/mcp"}));
    assert_eq!(servers["ax"], json!({"type": "http", "url": "http://127.0.0.1:1/mcp"}));
    let backups = std::fs::read_dir(h.path(".omp/agent")).unwrap().flatten()
        .filter(|e| e.file_name().to_string_lossy().starts_with("mcp.json.axk-backup-")).count();
    assert_eq!(backups, 1);
    let skill = std::fs::read(h.path(".omp/agent/skills/axknowledge/SKILL.md")).unwrap();
    assert_eq!(skill, std::fs::read(repo().join("skills/axknowledge/SKILL.md")).unwrap(), "the embedded skill");
    let ext = std::fs::read(h.path(".omp/agent/extensions/axknowledge-policy.ts")).unwrap();
    assert_eq!(ext, std::fs::read(repo().join("axknowledge-policy.ts")).unwrap());
    let version = run_in(&installed(&h), &["--version"], &h, &h.dir, None, None);
    assert_eq!(version.stdout.trim(), format!("axk {}", env!("CARGO_PKG_VERSION")));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(std::fs::metadata(installed(&h)).unwrap().permissions().mode() & 0o777, 0o755);
    }
    let before = h.snapshot();
    let again = install(&h, &[]);
    ok(&again);
    assert!(again.stdout.contains("already installed"), "{}", again.stdout);
    assert_eq!(h.snapshot(), before);
    // Running the installed copy is the same installation.
    let again = run_in(&installed(&h), &["install", "--server", "http://127.0.0.1:1", "--yes"], &h, &h.dir, None, None);
    ok(&again);
    assert_eq!(h.snapshot(), before);
}

#[test]
fn i2_a_different_ax_entry_is_never_overwritten() {
    let h = Home::new();
    std::fs::create_dir_all(h.path(".omp/agent")).unwrap();
    let original = r#"{"mcpServers": {"ax": {"type": "http", "url": "http://elsewhere/mcp"}}}"#;
    std::fs::write(h.path(".omp/agent/mcp.json"), original).unwrap();
    let run = install(&h, &[]);
    assert_eq!(run.code, 1);
    assert!(run.stderr.contains("different 'ax' server"), "{}", run.stderr);
    assert_eq!(std::fs::read_to_string(h.path(".omp/agent/mcp.json")).unwrap(), original);
    assert_eq!(h.snapshot(), vec![".omp", ".omp/agent", ".omp/agent/mcp.json"].iter().map(|s| s.replace('/', std::path::MAIN_SEPARATOR_STR)).collect::<Vec<_>>());
}

#[test]
fn i3_the_python_client_must_be_removed_first() {
    let h = Home::new();
    std::fs::create_dir_all(h.path(".local/share/axk-client")).unwrap();
    std::fs::write(h.path(".local/share/axk-client/installed.json"), "{}").unwrap();
    let before = h.snapshot();
    let run = install(&h, &[]);
    assert_eq!(run.code, 1);
    assert!(run.stderr.contains("install.py uninstall"), "{}", run.stderr);
    assert_eq!(h.snapshot(), before);
}

#[test]
fn i4_foreign_files_stop_the_install() {
    let h = Home::new();
    std::fs::create_dir_all(installed(&h).parent().unwrap()).unwrap();
    std::fs::write(installed(&h), "someone else's axk").unwrap();
    let run = install(&h, &[]);
    assert_eq!(run.code, 1);
    assert!(run.stderr.contains("was not installed by axk"), "{}", run.stderr);
    assert!(!h.path(".omp").exists() && !h.path(".local/share/axk").exists());
}

#[test]
fn i5_uninstall_removes_only_what_it_installed() {
    let h = Home::new();
    let rules = h.path(".local/share/axknowledge/projects.json");
    std::fs::create_dir_all(rules.parent().unwrap()).unwrap();
    std::fs::write(&rules, "{}").unwrap();
    let token = token_file(&h);
    ok(&install(&h, &["--storage-token-file", &token.display().to_string()]));
    let mine = h.path(".omp/agent/skills/mine");
    std::fs::create_dir_all(&mine).unwrap();
    // The installed copy removes itself (Windows: a running program cannot simply be deleted).
    let run = run_in(&installed(&h), &["uninstall", "--yes"], &h, &h.dir, None, None);
    ok(&run);
    std::thread::sleep(std::time::Duration::from_millis(1500));
    assert_eq!(mcp(&h)["mcpServers"], json!({}));
    for gone in [installed(&h), h.path(".omp/agent/skills/axknowledge"), h.path(".omp/agent/extensions/axknowledge-policy.ts"),
        h.path(".local/share/axk")] {
        assert!(!gone.exists(), "{}", gone.display());
    }
    assert!(rules.exists() && mine.exists());
    assert!(h.path(".config/ax/storage-token").exists(), "the token stays unless --remove-token");
    assert_eq!(h.user_env(), json!({}));
}

#[test]
fn i6_mcp_only_with_storage_token() {
    let h = Home::new();
    let token = token_file(&h);
    ok(&install(&h, &["--mode", "mcp", "--storage-token-file", &token.display().to_string()]));
    let stored = h.path(".config/ax/storage-token");
    assert_eq!(std::fs::read_to_string(&stored).unwrap().trim(), TOKEN);
    let header = mcp(&h)["mcpServers"]["ax"]["headers"]["Authorization"].as_str().unwrap().to_string();
    assert!(!header.contains(TOKEN));
    if WINDOWS {
        assert_eq!(header, "AX_STORAGE_AUTHORIZATION");
        assert_eq!(h.user_env(), json!({"AX_STORAGE_AUTHORIZATION": format!("Bearer {TOKEN}")}));
    } else {
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(&stored).unwrap().permissions().mode() & 0o777, 0o600);
            assert_eq!(std::fs::metadata(stored.parent().unwrap()).unwrap().permissions().mode() & 0o777, 0o700);
        }
        assert!(header.starts_with('!'));
        let out = std::process::Command::new("sh").arg("-c").arg(&header[1..]).env("HOME", &h.dir).output().unwrap();
        assert_eq!(String::from_utf8(out.stdout).unwrap(), format!("Bearer {TOKEN}"));
    }
    assert!(!installed(&h).exists() && !h.path(".omp/agent/skills").exists());
}

fn release_dir(h: &Home, binary: &[u8], sums_for: Option<&[u8]>) -> PathBuf {
    use sha2::{Digest, Sha256};
    let dir = h.path("release/v0.3.0");
    std::fs::create_dir_all(&dir).unwrap();
    let name = if WINDOWS { "axk-windows-x86_64.exe" } else if cfg!(target_os = "macos") { "axk-macos-universal" } else { "axk-linux-x86_64" };
    std::fs::write(dir.join(name), binary).unwrap();
    let digest = format!("{:x}", Sha256::digest(sums_for.unwrap_or(binary)));
    std::fs::write(dir.join("SHA256SUMS"), format!("{digest}  {name}\n")).unwrap();
    dir.parent().unwrap().to_path_buf()
}

#[test]
fn u1_update_checks_the_release_hash() {
    let mut h = Home::new();
    ok(&install(&h, &[]));
    let binary = std::fs::read(exe()).unwrap();
    let base = release_dir(&h, &binary, Some(b"something else"));
    h.env.push(("AXK_RELEASE_BASE".into(), format!("{}/", url_of(&base))));
    let before = std::fs::read(installed(&h)).unwrap();
    let run = run_in(&installed(&h), &["self-update", "--tag", "v0.3.0", "--force"], &h, &h.dir, None, None);
    assert_eq!(run.code, 1, "{}", run.stdout);
    assert!(run.stderr.contains("SHA-256"), "{}", run.stderr);
    assert_eq!(std::fs::read(installed(&h)).unwrap(), before, "a failed update keeps the working binary");

    release_dir(&h, &binary, None);
    let run = run_in(&installed(&h), &["self-update", "--tag", "v0.3.0"], &h, &h.dir, None, None);
    ok(&run);
    assert!(run.stdout.contains("already"), "{}", run.stdout);
    let run = run_in(&installed(&h), &["self-update", "--tag", "v0.3.0", "--force"], &h, &h.dir, None, None);
    ok(&run);
    std::thread::sleep(std::time::Duration::from_millis(500));
    let version = run_in(&installed(&h), &["--version"], &h, &h.dir, None, None);
    assert_eq!(version.stdout.trim(), format!("axk {}", env!("CARGO_PKG_VERSION")));
    assert!(h.path(".omp/agent/skills/axknowledge/SKILL.md").exists());
}

fn url_of(path: &std::path::Path) -> String {
    let p = path.display().to_string().replace('\\', "/");
    if p.starts_with('/') { format!("file://{p}") } else { format!("file:///{p}") }
}
