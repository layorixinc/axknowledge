"""WO-13 (c): real handoff trial in a project folder with the default OMP setup.

Runs one fresh `omp -p` session in the project (global settings, extensions, rules, skills and MCP
as configured; no injected trial skill, no record ids in the prompt) and prints a summary of its
knowledge activity: axk CLI commands and knowledge MCP calls. The raw event stream stays in /tmp;
only the summary is meant for the evidence file (no conversation text).

    .venv/bin/python eval/wo13c/run.py --project ~/PROJECTS/gamestudio/projects/sandbox \
        --label sandbox-A --prompt "..." --out /tmp/wo13c
"""

import argparse
import json
import re
import subprocess
import time
from pathlib import Path

KG = re.compile(r"(?:^|[\s;&|(])(?:~/\.local/bin/)?axk\s+(\w[\w-]*)")


def summarize(events):
    calls, cost, tokens, final = [], 0.0, 0, ""
    for e in events:
        m = e.get("message") or {}
        if e.get("type") != "message_end" or m.get("role") != "assistant":
            continue
        usage = m.get("usage") or {}
        cost += (usage.get("cost") or {}).get("total", 0)
        tokens += usage.get("totalTokens", 0)
        for part in m.get("content") or []:
            if part.get("type") == "text":
                final = part.get("text", "")
            if part.get("type") != "toolCall":
                continue
            name, args = part.get("name", ""), part.get("arguments") or {}
            if "knowledge" in name:
                calls.append(dict(kind="mcp", tool=name, args={k: v for k, v in args.items() if k != "items"}))
            elif name == "bash":
                command = args.get("command", "")
                for sub in KG.findall(command):
                    calls.append(dict(kind="cli", tool=sub, command=command[:300]))
            elif name == "read" and "skill://axknowledge" in str(args.get("path", "")):
                calls.append(dict(kind="skill", tool="read", args=args))
    return dict(cost=round(cost, 4), tokens=tokens, knowledge_calls=calls, final_chars=len(final))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--prompt", required=True)
    p.add_argument("--out", type=Path, default=Path("/tmp/wo13c"))
    p.add_argument("--max-cost", type=float, default=3.0)
    p.add_argument("--max-time", default="15m")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    start = time.time()
    proc = subprocess.run(
        ["omp", "-p", "--no-session", "--auto-approve", "--mode", "json", "--max-cost", str(a.max_cost),
         "--max-time", a.max_time, "--cwd", str(a.project.expanduser()), a.prompt],
        cwd=a.project.expanduser(), capture_output=True, text=True, timeout=1200,
    )
    raw = a.out / f"{a.label}.jsonl"
    raw.write_text(proc.stdout)
    events = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    summary = dict(label=a.label, exit=proc.returncode, started=start, seconds=round(time.time() - start, 1),
                   **summarize(events))
    (a.out / f"{a.label}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
