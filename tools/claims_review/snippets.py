"""Trusted rule snippets with stable IDs (evals/claims-review/v1/rule-snippets.v1.json)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

from tools.agents._common.paths import ROOT

EVAL_DIR = ROOT / "evals" / "claims-review" / "v1"
SNIPPETS_PATH = EVAL_DIR / "rule-snippets.v1.json"


@dataclass(frozen=True)
class Snippet:
    id: str
    rule_code: Optional[str]
    text: str


@lru_cache(maxsize=4)
def load_catalog(path: Path = SNIPPETS_PATH) -> dict[str, Snippet]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    catalog: dict[str, Snippet] = {}
    for s in raw["snippets"]:
        if s["id"] in catalog:
            raise ValueError(f"duplicate snippet id {s['id']}")
        catalog[s["id"]] = Snippet(id=s["id"], rule_code=s.get("ruleCode"), text=s["text"])
    return catalog


def is_relevant(snippet: Snippet, rule_codes: set[str]) -> bool:
    """POLICY.* snippets apply to every claim; RULE.* only to rules that fired."""
    return snippet.rule_code is None or snippet.rule_code in rule_codes
