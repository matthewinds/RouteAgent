"""Detect explicit constraint wording that no extracted field cites.

The model extracts every value. This module only finds spans of the user's
text that look like a quantity, clock time or date (a number with a unit, a
clock reading, a calendar day) and reports those not covered by the evidence
of a field that could hold them. It never infers or fills a value. A request
that silently drops a stated walking limit or departure date would otherwise
be validated against a simpler task and published as verified.
"""
import re

CN = r"[零〇一二两三四五六七八九十百千]"
NUMBER = r"(?:\d+(?:\.\d+)?|" + CN + r"+(?:点" + CN + r"+)?|半)"
PERIOD = r"(?:[上下]午|早上|早晨|晚上|夜里|中午|凌晨|傍晚)"
HOUR = r"(?:\d{1,2}|" + CN + r"{1,3})\s*[点时](?:\s*(?:\d{1,2}|" + CN + r"{1,3}|半|整)\s*分?)?"
# Latin-word edges. Python's \b treats CJK characters as word characters, so
# "5km以内" or "5pm前" would otherwise never match.
END = r"(?![A-Za-z])"
START = r"(?<![A-Za-z])"

# Patterns run on fold()ed (Simplified) text, which keeps character positions.
PATTERNS = {
    "distance": NUMBER + r"\s*(?:公尺|公里|千米|米|(?:km|kilomet(?:er|re)s?|met(?:er|re)s?|m)" + END + ")",
    # "24小时营业" describes a shop, not a trip limit.
    "duration": r"(?:" + NUMBER + r"\s*(?:个\s*)?(?:分钟|小时|钟头|秒钟?)|\d+(?:\.\d+)?\s*(?:minutes?|mins?|hours?|hrs?|seconds?|secs?)" + END + ")"
                r"(?!\s*(?:[营營]业|开放|便利|open))",
    "clock": r"\d{1,2}\s*[:：]\s*\d{2}(?:\s*(?:am|pm)" + END + r")?|\d{1,2}\s*(?:am|pm)" + END + r"|\d{1,2}\s*[点时](?:\s*(?:\d{1,2}|半|整)\s*分?)?|"
             + PERIOD + r"(?:\s*" + HOUR + r")?|" + CN + r"{1,3}\s*点(?=半|整|钟|前|之前|以前|" + CN + r"+分)|"
             + START + r"(?:noon|midnight)" + END,
    "date": r"(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*[日号]|\d{4}-\d{1,2}-\d{1,2}|(?:周|星期|礼拜)[一二三四五六日天]|周末|"
            r"今[天晚早]|明[天晚早]|后天|下(?:周|星期|礼拜)|"
            + START + r"(?:today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday)" + END,
    # "100%" / "百分之百" express certainty ("保证100%不淋雨"), never a congestion share.
    "fraction": r"(?<![\d.])(?!100(?:\.0+)?\s*%)\d+(?:\.\d+)?\s*%|百分之\s*(?!百)" + NUMBER,
}

# Fields whose evidence may cite each kind of span.
COVERING = {
    "distance": ("max_walking_m",),
    "duration": ("max_duration_s", "stop_duration_s", "parking_duration_s", "departure_time", "arrival_deadline"),
    "clock": ("departure_time", "arrival_deadline"),
    "date": ("departure_time", "arrival_deadline"),
    "fraction": ("max_congestion_fraction",),
}
TEMPORAL = ("clock", "date")
# "2026年10月27日（週二）早上7點" is one time expression made of several matches.
JOINER = re.compile(r"[\s（）()，,、]*")
PLACE_FIELDS = ("origin", "destination", "poi_name", "parking_name")


def _spans(folded):
    found = []
    for kind, pattern in PATTERNS.items():
        for match in re.finditer(pattern, folded, re.I):
            if match.group().strip():
                found.append([kind, match.start(), match.end()])
    found.sort(key=lambda s: (s[1], -s[2]))
    merged = []
    for span in found:
        last = merged[-1] if merged else None
        if last and span[1] < last[2]:  # overlapping: keep the longer, earlier one
            last[2] = max(last[2], span[2])
            continue
        if (last and last[0] in TEMPORAL and span[0] in TEMPORAL and
                JOINER.fullmatch(folded[last[2]:span[1]])):
            last[2] = span[2]
            continue
        merged.append(span)
    return merged


def _occurrences(text, phrase):
    if not phrase:
        return []
    found, start = [], text.find(phrase)
    while start >= 0:
        found.append((start, start + len(phrase)))
        start = text.find(phrase, start + 1)
    return found


def unbound_constraint_spans(request, text, clarifications):
    """Constraint-like spans of text that no covering field's evidence cites."""
    from .parser import fold
    if not text:
        return []
    cited = {field: _occurrences(text, phrase) for field, phrase in request.evidence.items()}
    stop_durations = [r for stop in request.stops for r in _occurrences(text, stop.duration_evidence or "")]
    places = [r for field in PLACE_FIELDS for value in (getattr(request, field, None), request.evidence.get(field))
              for r in _occurrences(text, value or "")]
    places += [r for stop in request.stops for r in _occurrences(text, stop.poi_name or "")]
    unbound = []
    for kind, start, end in _spans(fold(text)):
        fields = COVERING[kind]
        if any(f in clarifications for f in fields):
            continue
        if any(a <= start and end <= b for a, b in places):
            continue  # part of a place name such as "Terminal 3"
        ranges = [r for f in fields for r in cited.get(f, [])] + (stop_durations if kind == "duration" else [])
        if any(a < end and start < b for a, b in ranges):
            continue
        unbound.append({"kind": kind, "phrase": text[start:end], "fields": list(fields)})
    return unbound
