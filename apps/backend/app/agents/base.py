import re
from dataclasses import dataclass, field

from app.llm.gateway import StructuredResult


@dataclass
class AgentOutcome:
    output: dict
    warnings: list[str] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    llm: StructuredResult | None = None
    # Set when the LLM step failed but code-computed results are still returned.
    error: str | None = None
    # Set when the step does not apply (e.g. fundamentals for crypto); the reason is shown in the report.
    skipped: str | None = None


_NUMBER = re.compile(r"(?<![\w.])[-+]?\d[\d,]*\.?\d*%?")
# Indicator parameters and conventional thresholds an explanation may legitimately mention.
ALLOWED_CONSTANTS = {9, 12, 14, 20, 25, 26, 30, 50, 70, 80, 100, 200}


def unverified_numbers(text: str, facts: list[float], rel_tol: float = 0.01) -> list[str]:
    """Numbers in LLM prose that match neither a provided fact nor a known constant."""
    bad = []
    for m in _NUMBER.finditer(text):
        raw = m.group()
        if text[m.end():m.end() + 2][:1] == "-" and text[m.end() + 1:m.end() + 2].isalpha():
            continue  # part of a compound word such as "10-year" or "200-day"
        token = raw.rstrip("%").replace(",", "")
        try:
            v = float(token)
        except ValueError:
            continue
        candidates = [v, v / 100] if raw.endswith("%") else [v]
        if abs(v) in ALLOWED_CONSTANTS or any(
                abs(c - f) <= max(1e-9, rel_tol * abs(f)) or round(f, 0) == c or round(f, 1) == c or round(f, 2) == c
                for c in candidates for f in facts):
            continue
        bad.append(raw)
    return bad
