"""WO-09 B trial runner: one fresh, isolated OMP session per question.

Each session starts in an empty temporary directory whose only MCP server is the read-only
proxy (proxy.py), with no rules, context files, other skills, built-in tools or saved session.
It sees the question and its spaces, never the gold, this repository or earlier conversations.

    .venv/bin/python eval/wo09b/run.py --set eval/wo09-public.json:wo09_public --out /tmp/wo09b.json

Spends model tokens: every session is capped by --max-cost (USD) and --max-time.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from eval_search import gold_hit  # noqa: E402

SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "evidence": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "space": {"type": "string"},
                    "id": {"type": "string"},
                    "revision": {"type": "integer"},
                    "quote": {"type": "string"},
                },
                "required": ["space", "id", "revision", "quote"],
            },
        },
        "checked": {"type": "string", "description": "what was searched and read"},
        "unanswered": {"type": "boolean"},
    },
    "required": ["answer", "evidence", "checked", "unanswered"],
}

PROMPT = """질문: {q}
검색 가능한 공간: {spaces}

지침에 있는 {skill} 규칙을 따라 kb 도구로 근거를 찾고 한국어로 답한 뒤 yield로 결과를 제출하라.
evidence에는 실제로 읽은 기록의 id·revision과 원문 그대로의 짧은 인용만 넣는다."""


def skill_name(path):
    return next(line.split(":", 1)[1].strip() for line in Path(path).read_text().splitlines()
                if line.startswith("name:"))


def read_before_reword(calls):
    """True when a record was read between the first and the second search (None: one search)."""
    tools = [c["tool"] for c in calls if c.get("error") != "limit"]
    searches = [i for i, t in enumerate(tools) if t == "knowledge_search"]
    if len(searches) < 2:
        return None
    return "knowledge_read" in tools[searches[0] + 1 : searches[1]]


def session(item, args):
    with tempfile.TemporaryDirectory(prefix="wo09b-") as tmp:
        tmp = Path(tmp)
        log = tmp / "calls.jsonl"
        (tmp / ".omp").mkdir()
        (tmp / ".omp" / "mcp.json").write_text(json.dumps({"mcpServers": {"kb": {
            "type": "stdio",
            "command": str(ROOT / ".venv" / "bin" / "python"),
            "args": [str(HERE / "proxy.py")],
            "env": {"KB_URL": args.url, "KB_SPACES": ",".join(item["spaces"]), "KB_LOG": str(log),
                    "KB_MODE": args.mode,
                    "KG_AGENT": "wo09b-trial"},
        }}}))
        command = [
            "omp", "-p", "--no-session", "--no-rules", "--no-context-files", "--no-skills", "--no-lsp",
            # `--skill` only lists a skill; without the read tool its body never reaches the model
            # (checked 2026-12-26), so the skill text is appended to the system prompt instead.
            "--no-extensions", "--append-system-prompt", str(args.skill), "--only-mcp", "kb", "--tools", "",
            "--max-cost", str(args.max_cost), "--max-time", args.max_time, "--thinking", args.thinking,
            "--mode", "json", "--output-schema", json.dumps(SCHEMA),
            PROMPT.format(q=item["q"], spaces=", ".join(item["spaces"]), skill=skill_name(args.skill)),
        ]
        start = time.perf_counter()
        proc = subprocess.run(command, cwd=tmp, capture_output=True, text=True, timeout=900)
        seconds = time.perf_counter() - start
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    cost = tokens = 0
    result = None
    for e in events:
        m = e.get("message") or {}
        if e.get("type") == "message_end" and m.get("role") == "assistant":
            usage = m.get("usage") or {}
            cost += (usage.get("cost") or {}).get("total", 0)
            tokens += usage.get("totalTokens", 0)
            for part in m.get("content") or []:
                if part.get("type") == "toolCall" and part.get("name") == "yield":
                    data = part["arguments"].get("data")
                    result = json.loads(data) if isinstance(data, str) else data
    return dict(exit=proc.returncode, seconds=round(seconds, 1), cost=round(cost, 4), tokens=tokens,
                calls=calls, result=result, stderr=proc.stderr[-500:] if proc.returncode else "")


def score(item, run):
    """Evidence is found when a cited id+revision is a gold record and its quote is in that record's
    text as the proxy delivered it (a quote the session invented does not count)."""
    result = run["result"] or {}
    cited = result.get("evidence") or []
    gold_cited = [c for c in cited if gold_hit(dict(id=c["id"], revision=c["revision"]), {"gold": item.get("gold", [])})]
    counts = {}
    for c in run["calls"]:
        kind = c["tool"].replace("knowledge_", "")
        counts[kind] = counts.get(kind, 0) + (0 if c.get("error") == "limit" else 1)
    returned = {tuple(x) for c in run["calls"] for x in c.get("ids", [])}
    return dict(
        evidence_found=bool(gold_cited),
        cited_unseen=[c["id"][:8] for c in cited if (c["id"], c["revision"]) not in returned],
        unanswered=result.get("unanswered"),
        searches=counts.get("search", 0),
        reads=counts.get("read", 0),
        relations=counts.get("neighbors", 0) + counts.get("suggest_links", 0),
        refused=sum(c.get("error") == "limit" for c in run["calls"]),
        read_before_reword=read_before_reword(run["calls"]),
        bytes=sum(c.get("bytes", 0) for c in run["calls"]),
        first_search_hit=any(
            gold_hit(dict(id=i, revision=r), {"gold": item.get("gold", [])})
            for c in run["calls"][:1] if c["tool"] == "knowledge_search" for i, r in c.get("ids", [])[:5]
        ),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--set", required=True, help="question file and list name, e.g. eval/wo09-public.json:wo09_public")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--url", default="http://192.168.219.105:8742/mcp")
    p.add_argument("--max-cost", type=float, default=1.0)
    p.add_argument("--max-time", default="10m")
    p.add_argument("--thinking", default="low")
    p.add_argument("--skill", type=Path, default=HERE / "SKILL.md", help="skill file injected into every session")
    p.add_argument("--repeat", type=int, default=1, help="independent sessions per question")
    p.add_argument("--mode", choices=["local", "hybrid", "auto"], default="local",
                   help="search mode the proxy sends (auto/hybrid call the paid embedding/judge APIs)")
    a = p.parse_args()
    path, name = a.set.split(":")
    items = json.loads(Path(path).read_text())[name]
    rows = []
    for round_ in range(1, a.repeat + 1):
        for item in items:
            run = session(item, a)
            rows.append(dict(round=round_, q=item["q"], gold=item.get("gold"), **score(item, run), run=run))
            print(json.dumps({k: v for k, v in rows[-1].items() if k not in ("run", "gold")}, ensure_ascii=False),
                  f"cost={run['cost']} s={run['seconds']}", flush=True)
    totals = dict(
        sessions=len(rows),
        evidence_found={r: sum(x["evidence_found"] for x in rows if x["round"] == r) for r in range(1, a.repeat + 1)},
        first_search_hit=sum(r["first_search_hit"] for r in rows),
        cost=round(sum(r["run"]["cost"] for r in rows), 4), tokens=sum(r["run"]["tokens"] for r in rows),
        seconds=[r["run"]["seconds"] for r in rows],
    )
    a.out.write_text(json.dumps(dict(totals=totals, rows=rows), ensure_ascii=False, indent=1))
    print(json.dumps(totals, ensure_ascii=False))


if __name__ == "__main__":
    main()
