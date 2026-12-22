"""Print jobs compactly for reading. Usage: uv run python eval/show.py dev [first] [last] [lines]"""

from __future__ import annotations

import sys

from review import read_jobs


def main() -> None:
    split = sys.argv[1]
    first, last, lines = (int(v) for v in (sys.argv[2:5] + ["0", "1000000", "14"][len(sys.argv) - 2 :]))
    for index, job in enumerate(read_jobs(split)):
        if first <= index < last:
            failed = [s["name"] for s in job["meta"]["steps"] if s["conclusion"] == "failure"]
            print(f"\n### {index} {job['job_id']} {job['repo']} | {job['job'][:60]} | step: {failed[:2]}")
            for note in job["annotations"][:4]:
                if note["annotation_level"] == "failure" and "exit code" not in note["message"]:
                    print("  @", note["message"][:200])
            for line in job["excerpt"][-lines:]:
                print("  ", line[:170])


if __name__ == "__main__":
    main()
