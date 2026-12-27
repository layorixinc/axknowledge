# axk client changelog

Install, update and removal: see `/mcp.md` on the server or `client/install.py --help`.
Recovery: an update that fails its check leaves the previous version active; to go back by hand,
run `install.py install --tag <older tag>` (the older release is kept until uninstall).

## 0.3.1 (2026-12-27)
- Storage token (WO-30): every OS now uses the same MCP header, a command OMP runs in its built-in
  shell to read `~/.config/ax/storage-token` by absolute path. Windows no longer sets the user
  environment variable `AX_STORAGE_AUTHORIZATION`; `axk self-update` / `axk install` rewrites the
  header of an earlier install and removes the variable it had set. Changing the token needs only the
  file and `/mcp reload` (no OMP restart).
- `axk doctor` reports `storage.mcp_header` (`command`, `environment`, `none`, `other`).

## 0.3.0 (2026-12-27)
- Single-file `axk` (Rust, WO-29) for Windows, macOS (universal) and Linux (static), published as a
  GitHub Release with SHA256SUMS. No Python needed: `axk install`, `axk uninstall`, `axk self-update`.
  Same commands, JSON output and exit codes as the Python client, checked side by side on a server.
- The OMP policy extension prefers `axk.exe` on Windows.
- Releases carry one version for both clients (`release.py` checks `rust/Cargo.toml`).

## 0.2.0 (2026-12-26)
- Windows and macOS: the installer, `axk` and the OMP policy extension run on Linux, macOS and
  Windows (tested in CI on all three with Python 3.11 and 3.13). Windows gets an `axk.cmd` launcher;
  the skill and extension are copied (no symlinks). The storage token header uses a per-user
  environment variable `AX_STORAGE_AUTHORIZATION` on Windows (restart OMP after installing).
- Updating from 0.1.x replaces its links with copies; uninstall removes both forms.
- `axk` writes UTF-8 output on Windows consoles; `--output` files are written byte-exact.

## 0.1.1 (2026-12-26)
- Installer checks that `python -m venv` works before changing anything (Debian/Ubuntu need
  `python3-venv`, or pass `--python`), and a failed first install leaves no folder behind.

## 0.1.0 (2026-12-26)
- First standalone release: `axk` CLI (knowledge commands, `axk storage …`, `axk doctor` with storage
  and release checks), the axknowledge skill and the OMP policy extension.
- MCP server name `ax`: tools appear as `mcp__ax_knowledge_search`, `mcp__ax_storage_get`.
- Linux only, Python 3.10+.
