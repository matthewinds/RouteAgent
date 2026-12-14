"""Conservative reader for common OSM opening_hours tags.

Supported: 24/7; rules separated by ";" (a later rule replaces earlier ones on
the days it names) or by ", <days>" (additional rule); day selectors such as
Mo-Fr, Sa,Su and PH; one or more HH:MM-HH:MM ranges, including ranges past
midnight; off/closed. Days no rule names are closed. Anything else (comments,
months, week numbers, open ends, sunrise) is not interpreted and stays unknown.

Times are Singapore local time. Public holidays are not looked up: when a PH
rule could change the verdict, the result is unknown.
"""
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

SGT = ZoneInfo("Asia/Singapore")
DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
_DAY = r"(?:Mo|Tu|We|Th|Fr|Sa|Su|PH)"
_ITEM = rf"{_DAY}(?:-{_DAY})?"
_SELECTOR = rf"{_ITEM}(?:\s*,\s*{_ITEM})*"
_RANGE = r"\d{1,2}:\d{2}-\d{1,2}:\d{2}"
_RULE = re.compile(rf"(?:(?P<sel>{_SELECTOR})\s+)?(?P<body>{_RANGE}(?:\s*,\s*{_RANGE})*|off|closed|24/7)", re.I)
# A comma starts an additional rule only after a time range or off/closed, not inside "Sa, Su".
_ADDITIONAL = re.compile(rf"(?<=[\dfdD])\s*,\s*(?={_DAY}\b)")


class Rule:
    def __init__(self, days, ph, ranges, additional):
        self.days, self.ph, self.ranges, self.additional = days, ph, ranges, additional

    def applies(self, weekday, holiday):
        return self.days is None or weekday in self.days or (holiday and self.ph)


def _minutes(text):
    h, m = map(int, text.split(":"))
    if m > 59 or h > 24 or (h == 24 and m):
        raise ValueError(text)
    return h * 60 + m


def _selector(text):
    days, ph = set(), False
    for item in re.split(r"\s*,\s*", text):
        if item == "PH":
            ph = True
            continue
        if "PH" in item:
            raise ValueError(item)
        a, _, b = item.partition("-")
        i, j = DAYS.index(a), DAYS.index(b or a)
        days |= {(i + k) % 7 for k in range((j - i) % 7 + 1)}
    return days, ph


def parse(tag):
    """Rules for a supported tag, or None when the tag is missing or not understood."""
    tag = (tag or "").strip().rstrip(";").strip()
    if not tag:
        return None
    rules = []
    try:
        for segment in tag.split(";"):
            for k, part in enumerate(_ADDITIONAL.split(segment.strip())):
                m = _RULE.fullmatch(part.strip())
                if not m:
                    return None
                days, ph = _selector(m["sel"]) if m["sel"] else (None, False)
                body = m["body"].lower()
                if body in ("off", "closed"):
                    ranges = []
                elif body == "24/7":
                    ranges = [(0, 1440)]
                else:
                    ranges = []
                    for r in re.split(r"\s*,\s*", body):
                        a, b = map(_minutes, r.split("-"))
                        ranges.append((a, b if b > a else b + 1440))
                rules.append(Rule(days, ph, ranges, additional=k > 0))
    except ValueError:
        return None
    return rules


def day_ranges(rules, weekday, holiday):
    ranges = []
    for rule in rules:
        if rule.applies(weekday, holiday):
            ranges = ranges + rule.ranges if rule.additional else list(rule.ranges)
    return ranges


def _intervals(rules, first, last, holiday):
    out = []
    day = first - timedelta(days=1)  # ranges past midnight spill into the next day
    while day <= last:
        start = datetime.combine(day, time(), SGT)
        out += [(start + timedelta(minutes=a), start + timedelta(minutes=b)) for a, b in day_ranges(rules, day.weekday(), holiday)]
        day += timedelta(days=1)
    merged = []
    for a, b in sorted(out):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _verdict(rules, earliest, latest, holiday):
    intervals = _intervals(rules, earliest.date(), latest.date(), holiday)
    if any(a <= earliest and latest <= b for a, b in intervals):
        return "pass"
    if all(b <= earliest or latest <= a for a, b in intervals):
        return "fail"
    return "unknown"


def open_state(tag, earliest, latest):
    """pass / fail / unknown for being open over [earliest, latest], plus a reason."""
    rules = parse(tag)
    if rules is None:
        return "unknown", "缺少可可靠解释的营业时间，未猜测复杂表达式。"
    earliest, latest = earliest.astimezone(SGT), latest.astimezone(SGT)
    state = _verdict(rules, earliest, latest, False)
    if any(r.ph for r in rules) and _verdict(rules, earliest, latest, True) != state:
        return "unknown", "公众假期另有营业规则，未核实当天是否公众假期。"
    if state == "pass":
        if tag.strip() == "24/7":
            return "pass", "OSM 营业标签为全天开放；标签不代表现场核验。"
        return "pass", "预计整个经停时段处于 OSM 标注的营业区间（新加坡时间）。"
    if state == "fail":
        return "fail", "预计经停时段处于 OSM 标注的营业区间之外（新加坡时间）。"
    return "unknown", "预计时段跨越营业边界。"
