"""The simple alternative: search the text for words that sound like infrastructure.

Fixed before any rule was written. It never answers unknown, because grep does not.
"""

from __future__ import annotations

import re

KEYWORDS = re.compile(
    r"time[d]?[ -]?out|connection (?:refused|reset|closed)|network|could not resolve|rate limit|"
    r"too many requests|\b50[0234]\b|service unavailable|bad gateway|no space left|out of memory|"
    r"\bkilled\b|lost communication|runner has received a shutdown",
    re.IGNORECASE,
)


def predict(texts: list[str]) -> str:
    return "infrastructure" if any(KEYWORDS.search(t) for t in texts) else "code"
