# axk client changelog

Install, update and removal: see `/mcp.md` on the server or `client/install.py --help`.
Recovery: an update that fails its check leaves the previous version active; to go back by hand,
run `install.py install --tag <older tag>` (the older release is kept until uninstall).

## 0.1.1 (2026-12-26)
- Installer checks that `python -m venv` works before changing anything (Debian/Ubuntu need
  `python3-venv`, or pass `--python`), and a failed first install leaves no folder behind.

## 0.1.0 (2026-12-26)
- First standalone release: `axk` CLI (knowledge commands, `axk storage …`, `axk doctor` with storage
  and release checks), the axknowledge skill and the OMP policy extension.
- MCP server name `ax`: tools appear as `mcp__ax_knowledge_search`, `mcp__ax_storage_get`.
- Linux only, Python 3.10+.
