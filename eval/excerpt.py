"""Build the committed dataset from the cached logs: short, redacted excerpts plus run URLs.

The excerpt is cut by position (distance from the runner's ##[error] markers), never by what the
rules look for, so it does not favour the tool.

Words listed in eval/raw/mask.txt (one per line, not committed) are replaced by [name] everywhere. It was
used for one third-party product name that appeared in three jobs' metadata and excerpts.

Usage: uv run python eval/excerpt.py
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ci_triage.logs import near_failure, parse
from ci_triage.redact import redact
from ci_triage.sanitize import clean

HERE = Path(__file__).parent
RAW = HERE / "raw"
WIDTH, MAX_LINES = 240, 45


def excerpt(raw: str) -> list[str]:
    lines = near_failure(parse(raw), before=25, after=2, per_anchor=6)[-MAX_LINES:]
    return [redact(line.text)[:WIDTH] for line in lines]


def mask(text: str) -> str:
    path = RAW / "mask.txt"
    for word in path.read_text().split() if path.exists() else []:
        text = re.sub(re.escape(word), "[name]", text, flags=re.IGNORECASE)
    return text


def main() -> None:
    records = []
    for path in sorted(RAW.glob("*.json")):
        for record in json.loads(path.read_text()):
            raw = (RAW / f"{record['job_id']}.log").read_text(encoding="utf-8")
            record["excerpt"] = excerpt(raw)
            record["annotations"] = [
                {
                    "annotation_level": a["annotation_level"],
                    "title": redact(clean(a["title"] or ""))[:WIDTH],
                    "message": redact(clean((a["message"] or "").replace("\n", " ")))[: WIDTH * 2],
                }
                for a in record["annotations"][:12]
            ]
            record["meta"]["steps"] = [s for s in record["meta"]["steps"] if s["conclusion"] != "success"]
            for key in ("job", "workflow"):
                record[key] = redact(clean(record[key] or ""))[:WIDTH]
            records.append(record)
    # A run can be re-run while the collector is working and then turn up in both strata. Keep one copy.
    records = list({r["job_id"]: r for r in records}.values())
    for split in ("dev", "heldout"):
        rows = sorted((r for r in records if r["split"] == split), key=lambda r: (r["repo"], r["job_id"]))
        text = "".join(mask(json.dumps(r)) + "\n" for r in rows)
        (HERE / f"{split}.jsonl").write_text(text)
        print(split, len(rows), "jobs,", len({r["repo"] for r in rows}), "repositories")


if __name__ == "__main__":
    main()
