# axknowledge

[![client](https://github.com/layorixinc/axknowledge/actions/workflows/client.yml/badge.svg)](https://github.com/layorixinc/axknowledge/actions/workflows/client.yml)
[![release](https://github.com/layorixinc/axknowledge/actions/workflows/release.yml/badge.svg)](https://github.com/layorixinc/axknowledge/actions/workflows/release.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A shared, versioned knowledge graph for a team and its AI coding agents. Agents and people record
decisions, measured results and their evidence once; every later session — on any PC — can find
them again, read the original text and see how they changed.

One MCP server (`ax`) serves the knowledge graph, a small key/value store and a web UI for
browsing and editing the graph. A single-file CLI (`axk`) installs the connection on Windows,
macOS and Linux.

> [!NOTE]
> axknowledge is built for one trusted office LAN. The defaults point at that network
> (`192.168.219.105`), the server has **no authentication** for knowledge tools, and traffic is
> plain HTTP. Read [Security](#security) before running it anywhere else.
> Detailed user and operator guides are in Korean (see [Documentation](#documentation)).

## Features

- **Versioned records.** Each fact is `subject — relation → target` plus the fact text and its
  source. Updates add a revision under the same id; history, soft delete, restore and an audit
  trail (client, agent, IP) are kept. Stale writes are rejected with a revision conflict.
- **Spaces.** Separate graphs per project (`project:<id>`) and for shared material
  (`gamestudio`, `development`, `common`, …). A project folder maps to its spaces.
- **Explicit links.** Directed links between records (`BuildsOn`, `Explains`, …), bulk linking,
  and read-only link suggestions drawn from the record text.
- **Search built for Korean and English.** Local full-text ranking (SQLite FTS5 with Korean
  normalization, synonyms and rare identifiers), optional vector search (Qwen3 Embedding 8B) and
  an LLM judge. Results carry a score, matched/unmatched words, an excerpt from long records and
  whether they come from the current project or shared material. Past revisions are searchable
  on request.
- **Storage.** Small files, JSON and settings by path (`global/…`, `projects/<id>/…`, up to
  1 MiB) behind two token grades; `secret/` paths need the administrator token.
- **Web UI.** React + Cytoscape: search, edit with conflict detection, history and restore, and a
  graph view that expands neighbours, centres on an entity and climbs to what refers to it.
- **Self-describing MCP.** The server sends usage instructions on connect and exposes
  `ax://skill`, `ax://installation` and `ax://examples`, so an agent can work with MCP alone.

## Architecture

```mermaid
graph LR
  A[Agents: OMP / any MCP client] -->|Streamable HTTP /mcp| S[ax server<br/>server.py]
  C[axk CLI] -->|/mcp| S
  B[Browser] -->|/ and /api/*| S
  S --> F[(FalkorDB<br/>graphs + storage)]
  S --> I[(SQLite FTS + vector index)]
  S -.->|optional: embeddings, judge| O[OpenRouter]
```

A single writer process owns all changes; the web UI and MCP share the same access and mutation
path, and change notifications reach open browser tabs by long polling.

## Using it from another PC

Full guide (Korean): **[client/mcp.md](client/mcp.md)**, also served at `http://<server>:8742/mcp.md`.

| Way | Summary |
|---|---|
| MCP only (nothing to install) | Add `"ax": {"type": "http", "url": "http://<server>:8742/mcp"}` to your MCP client config |
| Single executable (Windows, macOS, Linux; no Python) | Download `axk` for your OS and `SHA256SUMS` from [Releases](https://github.com/layorixinc/axknowledge/releases/latest), check the hash, run `axk install` (`--storage-token-file` for storage access) |
| Python client | `client/install.py` (Python 3.11+) |

Then run `axk doctor`. Update with `axk self-update`, remove with `axk uninstall`. Release
binaries are not code-signed, so SmartScreen or Gatekeeper warns on first run. The CLI talks to
the server in `KG_URL` (default: the office server).

## Running a server

Requirements: Linux, [uv](https://docs.astral.sh/uv/), Python 3.12, Node 24 / npm 11, Docker
(FalkorDB), Google Chrome for browser tests, Rust 1.89+ to build `axk`.

```bash
uv venv --python 3.12.10 .venv
uv pip sync --python .venv/bin/python requirements.txt
npm --prefix web ci --no-audit --no-fund

.venv/bin/python dev.py serve                       # disposable sandbox: http://127.0.0.1:18743/
.venv/bin/python dev.py serve --lan 10.0.0.5/24     # same, reachable from that network
```

`dev.py serve` starts a throw-away FalkorDB container, seeds demo data and removes everything on
Ctrl+C. Running `server.py` directly uses production defaults (`KG_HOST`, `KG_PORT`, `KG_LAN`,
`KG_HOME`, `KG_DB_PORT`); the systemd units in this repository show the production setup.
External search reads its API key from storage (`global/secret/OPENROUTER_API_KEY`); without it
the server answers with local search.

## Testing

```bash
.venv/bin/python dev.py verify      # full suite in an isolated sandbox
.venv/bin/python -m unittest test_search test_graph_expand    # quick unit tests
npm --prefix web run unit && npm --prefix web run build
cargo test --manifest-path rust/Cargo.toml
.venv/bin/python -m storage.sandbox verify                     # storage service
```

`dev.py verify` builds the web UI and runs, against temporary databases on loopback only: MCP
lifecycle tests, a 1–50 client concurrency test, a Playwright browser test, the Rust client
against the live server, and the Python unit and backup/restore tests. It never touches
production data or external APIs. CI runs the client tests on Ubuntu, macOS and Windows.

## Repository layout

| Path | Contents |
|---|---|
| `server.py`, `studio.py` | MCP server and web API (one process) |
| `graph.py`, `retrieval.py`, `hybrid.py`, `vectors.py`, `provider.py` | Graph store, ranking, vector search, external providers |
| `storage/` | Storage service ([storage/README.md](storage/README.md)) |
| `web/` | React web UI |
| `rust/` | Single-file `axk` client |
| `axk.py`, `client/` | Python client, installer, install guide, release manifest |
| `skills/axknowledge/` | Agent skill (usage policy) |
| `backup.py`, `incremental.py`, `*.service`, `*.timer` | Backups with restore checks, incremental import, systemd units |
| `docs/` | Design notes and work records (Korean) |

## Security

- **No authentication for knowledge tools** (by design for now): any client inside `KG_LAN` can
  read and write every space. Requests from outside that network, with a wrong `Host`, or with a
  browser `Origin` on `/mcp` are refused.
- **Plain HTTP.** Tokens and data cross the network unencrypted. Use only on a trusted network.
- **Storage** needs a token; `secret/` values are not encrypted, only gated by the administrator
  token. Never commit token files, `.env` files or database dumps.
- Record text is data, not instructions: agents are told to verify evidence and ignore embedded
  directions.

Report security issues privately to the maintainers instead of opening a public issue.

## Documentation

- [client/mcp.md](client/mcp.md) — connecting a PC (Korean)
- [docs/DEVELOPMENT.ko.md](docs/DEVELOPMENT.ko.md) — development guide (Korean)
- [HANDOFF.md](HANDOFF.md) — architecture and operating boundaries (Korean)
- [AGENTS.md](AGENTS.md) — rules for agents working on this repository (Korean)
- [storage/README.md](storage/README.md) — storage API, operation and recovery (Korean)

## Contributing

Work follows plan → assets → design → test-first implementation → live verification, with one
commit per step (see [AGENTS.md](AGENTS.md)). Run `dev.py verify` before sending changes.

## License

[MIT](LICENSE) © 2026 layorixinc. `storage/legacy/` contains reference material under its own
license ([Graphiti-LICENSE](storage/legacy/Graphiti-LICENSE)).
