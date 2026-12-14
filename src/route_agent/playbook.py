"""Versioned prompt playbook for the tier-A self-improvement loop.

A playbook is a JSON file of general planning rules proposed from failure
clusters and accepted by the gate. It is appended after SYSTEM, so the stable
prefix (and provider prompt caching) is unchanged. With no playbook configured
the system prompt is exactly SYSTEM.

    {"version": "gen-01", "rules": [{"id": "r1", "text": "...", "clusters": ["..."]}]}
"""
import hashlib
import json
from pathlib import Path

HEADER = "\nAccepted planning rules (general; tools and backend checks still decide every fact):\n"
MAX_RULES = 12
MAX_RULE_CHARS = 400


def load(path):
    """The playbook at path, validated; None when no path is configured."""
    if not path:
        return None
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    rules = data.get("rules")
    if not isinstance(data.get("version"), str) or not isinstance(rules, list):
        raise ValueError("playbook needs a version string and a rules list")
    if len(rules) > MAX_RULES:
        raise ValueError(f"playbook has more than {MAX_RULES} rules")
    ids = set()
    for rule in rules:
        text = rule.get("text") if isinstance(rule, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_RULE_CHARS:
            raise ValueError("each rule needs non-empty text of at most %d characters" % MAX_RULE_CHARS)
        if not isinstance(rule.get("id"), str) or rule["id"] in ids:
            raise ValueError("each rule needs a unique id")
        ids.add(rule["id"])
    return {"version": data["version"], "rules": rules, "sha256": hashlib.sha256(raw).hexdigest()}


def system_prompt(base, playbook):
    """base unchanged without rules; otherwise base followed by the numbered rules."""
    if not playbook or not playbook["rules"]:
        return base
    return base + HEADER + "".join(f"{i}. {rule['text'].strip()}\n" for i, rule in enumerate(playbook["rules"], 1))


def record(playbook):
    """What a run stores about the playbook it used."""
    if not playbook:
        return None
    return {"version": playbook["version"], "sha256": playbook["sha256"], "rule_ids": [r["id"] for r in playbook["rules"]]}
