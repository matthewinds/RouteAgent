"""Page language: UI text, labels, English page helpers and display-time translation of backend text.

The backend produces its explanations and check reasons in Chinese. On the
English page they are translated only for display: exact sentences from a
catalogue built from the saved runs, plus patterns for sentences that carry
numbers, names or lists. Sentences neither covers are translated once by
DeepSeek (non-thinking) and cached on disk; if that call fails the sentence
is shown as it is. Planning, evidence and verification are unchanged.
"""
import json
import re
import threading
import time
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

LANGS = {"zh": "中文", "en": "English"}
SG = ZoneInfo("Asia/Singapore")


def lang():
    return st.session_state.get("lang", "zh")


def init_lang():
    """The ?lang=en query parameter wins on first load; afterwards the sidebar switch."""
    if "lang" not in st.session_state:
        requested = st.query_params.get("lang", "zh")
        st.session_state.lang = requested if requested in LANGS else "zh"


def set_lang(value):
    st.session_state.lang = value
    st.query_params["lang"] = value


def en():
    return lang() == "en"


def t(text):
    """UI string: the Chinese source text is the key."""
    return UI.get(text, text) if en() else text


# ---- labels -----------------------------------------------------------------
MODES = {"zh": {"driving": "自驾", "walking": "全程步行", "drive_walk": "自驾＋步行接驳", "transit": "公交／地铁", "bus": "公交", "rail": "轨道交通"},
         "en": {"driving": "Self-drive", "walking": "Walk all the way", "drive_walk": "Drive + walk", "transit": "Bus / MRT", "bus": "Bus", "rail": "Rail"}}
LEG_MODES = {"zh": {"driving": "自驾", "walking": "步行", "bus": "公交", "rail": "地铁"},
             "en": {"driving": "Drive", "walking": "Walk", "bus": "Bus", "rail": "MRT"}}
STATES = {"zh": {"verified": "基础检查通过", "violated": "不满足条件", "unverified": "待核实"},
          "en": {"verified": "Basic checks passed", "violated": "Constraints not met", "unverified": "To be verified"}}
CHECK_STATUS = {"zh": {"pass": "通过", "fail": "违反", "unknown": "待更新证据"},
                "en": {"pass": "Pass", "fail": "Fail", "unknown": "Awaiting evidence"}}
ITINERARY = {"walking": "Walk", "driving": "Drive", "bus": "Bus", "rail": "MRT/Rail"}

CHECK_LABELS_EN = {
    "mode": "Travel mode", "required_poi": "Required stop", "avoid_highways": "Avoid highways", "duration": "Total time limit",
    "arrival_deadline": "Arrival deadline", "congestion": "Congestion limit", "opening_hours": "Opening hours",
    "continuity": "Leg connections", "walking_distance": "Total walking distance", "parking": "Current parking",
    "parking_access": "Parking transfer entrance", "named_parking": "Named car park", "dry_weather": "Stay dry all the way",
    "multiple_stops": "Multiple stops", "cost": "Transport cost", "weather_reference": "Weather reference",
    "speed_reference": "Complete time estimate", "congestion_reference": "Congestion comparison",
    "rain_exposure": "Rain avoidance", "transit_timing": "Waiting, transfer and stop timing", "car_access": "Vehicle availability",
    "required_stops": "Stops in order", "lta_train_status": "LTA train service status", "lta_current_reference": "LTA current traffic reference",
    **{"opening_hours_" + str(i): "Opening hours of stop " + str(i) for i in range(1, 4)},
    **{"lta_bus_arrival_" + str(i): "LTA bus arrival reference, leg " + str(i) for i in range(1, 21)},
}
REASON_LABELS_EN = {"time": "time", "distance": "distance", "cost": "fare reference", "traffic": "LTA coverage and congestion",
                    "weather": "weather forecast", "walking": "total walking", "poi": "real stop", "parking": "current parking"}
CATEGORY_EN = {"bakery": "bakery", "cafe": "café", "restaurant": "restaurant", "hospital": "hospital", "fuel": "petrol station",
               "pharmacy": "pharmacy", "supermarket": "supermarket", "charging_station": "charging station"}
PROMPTS_EN = {
    "origin": "Where are you starting from?", "destination": "Where are you going?",
    "mode": "Choose driving, walking all the way, or driving then walking.",
    "departure_time": "When are you leaving?",
    "stop_duration_s": "How many minutes will you stay at the stop? The system finds the place itself; enter 0 if only passing by.",
    "poi_name": "What do you need to stop for, or is there a specific place? Without a named store the system finds one.",
    "parking_duration_s": "How many minutes should be reserved for parking and changing mode? Enter your actual plan.",
    "origin_place_id": "Please choose the correct starting point.", "destination_place_id": "Please choose the correct destination.",
    "poi_place_id": "Please choose the correct stop.", "car_access": "Do you have a car you can drive?",
    "arrival_deadline": "When do you need to arrive?", "max_duration_s": "What is the longest the trip may take (minutes)?",
    "max_walking_m": "What is the most you are willing to walk in total (metres)?",
}


def modes():
    return MODES[lang()]


def leg_modes():
    return LEG_MODES[lang()]


def states():
    return STATES[lang()]


def check_label(constraint, zh_labels):
    return CHECK_LABELS_EN.get(constraint, constraint) if en() else zh_labels.get(constraint, constraint)


def category(value, zh_label):
    if not en():
        return zh_label(value)
    return CATEGORY_EN.get((value or "").split(":")[-1], "required stop")


def prompt(field, text):
    return PROMPTS_EN.get(field, tb(text)) if en() else text


# ---- English versions of the page's route helpers -----------------------------
def itinerary_label_en(route):
    return " → ".join(ITINERARY[l.mode] + (" " + l.service_name if l.service_name else "") for l in route.legs)


def verification_summary_en(route):
    passed = sum(c.status == "pass" for c in route.checks)
    pending = [CHECK_LABELS_EN.get(c.constraint, c.constraint) for c in route.checks if c.status == "unknown"]
    failed = [CHECK_LABELS_EN.get(c.constraint, c.constraint) for c in route.checks if c.status == "fail"]
    pieces = [f"{passed} checks passed"]
    if pending:
        pieces.append(f"{len(pending)} still lack evidence: " + ", ".join(pending))
    if failed:
        pieces.append("not met: " + ", ".join(failed))
    return "; ".join(pieces) + "."


def _arrival(request, seconds):
    return (request.departure_time + timedelta(seconds=seconds)).astimezone(SG)


def base_arrival_note_en(route, request):
    if route.provider_total_s is None or request.departure_time is None:
        return None
    arrival = _arrival(request, route.provider_total_s)
    note = "Base estimate: arrive around " + arrival.strftime("%m-%d %H:%M") + " (Singapore time)"
    if request.arrival_deadline:
        slack = (request.arrival_deadline - arrival).total_seconds() / 60
        note += f", about {slack:.1f} min before the deadline" if slack >= 0 else f", about {-slack:.1f} min past the deadline"
    return note + "; unknown traffic delays and unmodelled parking or building access are not included."


def estimated_arrival_note_en(route, request):
    if route.estimated_total_s is None or request.departure_time is None:
        return None
    arrival = _arrival(request, route.estimated_total_s)
    note = "Partial-traffic estimate: arrive around " + arrival.strftime("%m-%d %H:%M") + " (Singapore time)"
    if request.arrival_deadline:
        slack = (request.arrival_deadline - arrival).total_seconds() / 60
        note += f", estimated {slack:.1f} min to spare" if slack >= 0 else f", estimated {-slack:.1f} min late"
    return note + "; delays on uncovered roads are unknown and the deadline is not yet verified."


def poi_search_summary_en(searches):
    if not searches:
        return None
    count = len({ident for s in searches for ident in s.get("place_ids", [])})
    if not any("place_ids" in s for s in searches):
        count = max(s["count"] for s in searches)
    return (f"{len(searches)} place searches found {count} real stop candidates; the system keeps comparing them on actual "
            "routes. The search scope is limited.")


def time_notes_en(route, traffic_context, request, historical, scheduled):
    notes = []
    if route.parking and route.parking_s is None:
        notes.append("Parking and mode-change time is not confirmed, so the base total cannot be fully summed.")
    if route.mode in ("driving", "drive_walk") and route.total_s is None:
        context = traffic_context or {}
        if request and historical(request, context):
            notes.append("The departure time is earlier than the traffic data's valid window, so current traffic cannot recreate "
                         "conditions then. The base route is shown; the deadline and congestion avoidance are not verified. "
                         "Change the departure time if you plan to leave later.")
            return notes
        if request and scheduled(request, context):
            notes.append("Scheduled departure: current traffic cannot predict that time. The base route is fine for planning "
                         "ahead; the deadline and congestion avoidance need fresh traffic data close to departure. This is not "
                         "a planning failure.")
            return notes
        if context.get("missing"):
            notes.append("Traffic query not completed: " + tb(context["missing"]))
        if [item for item in context.get("collection", {}).values() if not item.get("complete")]:
            notes.append("Some traffic data was not fully read; the successful results are kept (see the tool log).")
        notes.append(f"Valid traffic evidence covers {route.traffic_coverage:.0%} of the driving distance, not enough to verify "
                     "a fully traffic-adjusted time." if route.traffic_coverage is not None else
                     "LTA traffic was not queried (planning ended early or it was not called); the driving time is a base "
                     "estimate without traffic.")
    notes.extend(tb(c.reason) for c in route.checks if c.constraint in ("duration", "arrival_deadline") and c.status == "unknown")
    return list(dict.fromkeys(notes))


def explain_en(route, place_label, include_unknown=True):
    pieces = [f"Distance {route.distance_m/1000:.2f} km."]
    if route.total_s is not None:
        pieces.append(f"Estimated total time {route.total_s/60:.1f} min ({tb(route.time_basis)}).")
    elif route.provider_total_s is not None:
        pieces.append(f"Base trip estimate {route.provider_total_s/60:.1f} min, excluding unknown traffic delays.")
    else:
        pieces.append("Total time not yet verified.")
    if route.total_s is None and route.estimated_total_s is not None:
        pieces.append(f"With partial traffic on covered roads: {route.estimated_total_s/60:.1f} min; uncovered parts use the base estimate.")
    if route.poi:
        pieces.append(f"Stop at {place_label(route.poi)}, {route.stop_s/60:g} min.")
    if route.stops:
        pieces.append("Stops in order: " + " → ".join(f"{place_label(p)} ({d/60:g} min)"
                                                   for p, d in zip(route.stops, route.stop_durations_s)) + ".")
    if route.parking:
        lots = route.parking.available_lots if route.parking.available_lots is not None else "unknown"
        pieces.append(f"Parking transfer: {route.parking.name}; current lots {lots}, not guaranteed on arrival.")
    if route.mode != "driving":
        pieces.append(f"Total walking {route.walking_m:.0f} m, walking estimate {route.walking_s/60:.1f} min.")
    if route.mode == "transit":
        from route_agent.ranking import exposure_reference
        pieces.append("Legs: " + itinerary_label_en(route) + ".")
        pieces.append(f"About {exposure_reference(route)['waiting_s']/60:.1f} min of waiting and transfers, included in the total.")
    if include_unknown and route.traffic_coverage is not None:
        pieces.append(f"LTA road coverage {route.traffic_coverage:.0%}.")
    if route.fare_sgd is not None:
        pieces.append(f"Fare reference S${route.fare_sgd:.2f} ({tb(route.fare_basis)}).")
    if route.reasons:
        pieces.append("DeepSeek's basis: " + ", ".join(REASON_LABELS_EN.get(x, x) for x in route.reasons) + ".")
    unknown = [CHECK_LABELS_EN.get(c.constraint, c.constraint) for c in route.checks if c.status == "unknown"]
    if unknown and include_unknown:
        pieces.append("To verify: " + ", ".join(unknown) + ".")
    pieces.append("API time estimates and forecasts do not guarantee punctuality, dry weather or parking availability.")
    return " ".join(pieces)


# ---- display-time translation of stored backend text ---------------------------
def _labels(items):
    """Translate a Chinese '、'-separated list of check / reason labels."""
    from route_agent.ranking import CHECK_LABELS, REASON_LABELS
    reverse = {v: CHECK_LABELS_EN.get(k, k) for k, v in CHECK_LABELS.items()}
    reverse.update({v: REASON_LABELS_EN[k] for k, v in REASON_LABELS.items()})
    return ", ".join(reverse.get(x.strip(), tb(x.strip())) for x in re.split(r"[、，]", items) if x.strip())


def _itinerary(text):
    words = {"步行": "Walk", "自驾": "Drive", "公交": "Bus", "地铁／轨道": "MRT/Rail", "地铁": "MRT"}
    return " → ".join(next((words[w] + part[len(w):] for w in sorted(words, key=len, reverse=True) if part.startswith(w)), part)
                      for part in text.split(" → "))


def _evidence_keys(text):
    return text.replace("（按原意选择）", " (choose by intent)").replace("、", ", ")


RULES = [
    (r"(\w+) · 完成", lambda m: f"{m[1]} · done"),
    (r"(\w+) · 失败：(.+)", lambda m: f"{m[1]} · failed: {tb(m[2])}"),
    (r"已搜索到 (\d+) 个真实经停候选，将由系统比较绕行和约束", lambda m: f"Found {m[1]} real stop candidates; the system will compare detours and constraints"),
    (r"硬约束必须提供用户原文依据：(.+?)。?", lambda m: f"Hard constraints need evidence from the user's text: {m[1]}."),
    (r"原文确实要求了 (\w+)，但引用的短语「(.+?)」过短，不能单独表明这一要求；?",
     lambda m: f"The text does ask for {m[1]}, but the quoted phrase “{m[2]}” is too short to show this on its own;"),
    (r"evidence 的键必须是需求字段名，以下键无效：(.+?)。?", lambda m: f"Evidence keys must be request field names; invalid keys: {_evidence_keys(m[1])}."),
    (r"这些字段已有用户原文依据，却没有提取对应值：(.+?)。?", lambda m: f"These fields have evidence in the user's text but no extracted value: {m[1]}."),
    (r"(\w+) 的需求依据必须是用户原文中的准确短语。?", lambda m: f"The evidence for {m[1]} must be an exact phrase from the user's text."),
    (r"LTA 参数格式不合法：(.*?)。?", lambda m: f"Invalid LTA parameter format: {m[1]}"),
    (r"LTA 参数不合法或缺少必填参数：(.*?)。?", lambda m: f"Invalid or missing required LTA parameters: {m[1]}"),
    (r"只经过可填 (\d+)。?", lambda m: f"enter {m[1]} if you are only passing by."),
    (r"距离 ([\d.]+) 公里。?", lambda m: f"Distance {m[1]} km."),
    (r"累计步行 (\d+) 米，步行服务估计 ([\d.]+) 分钟。?", lambda m: f"Total walking {m[1]} m, walking estimate {m[2]} min."),
    (r"预计总时间 ([\d.]+) 分钟（(.+)）。?", lambda m: f"Estimated total time {m[1]} min ({tb(m[2])})."),
    (r"基础行程估计 ([\d.]+) 分钟，未计入未知交通延误。?", lambda m: f"Base trip estimate {m[1]} min, excluding unknown traffic delays."),
    (r"结合已覆盖路段的部分路况估计 ([\d.]+) 分钟；?", lambda m: f"With partial traffic on covered roads: {m[1]} min;"),
    (r"经停 (.+)，停留 ([\d.]+) 分钟。?", lambda m: f"Stop at {m[1]}, {m[2]} min."),
    (r"依次经停 (.+?)。?", lambda m: "Stops in order: " + re.sub(r"（停留 ([\d.]+) 分钟）", r" (\1 min)", m[1]) + "."),
    (r"停车转换点：(.+?)；当前车位 (.+?)，不保证到达时可用。?",
     lambda m: f"Parking transfer: {m[1]}; current lots {'unknown' if m[2] == '未知' else m[2]}, not guaranteed on arrival."),
    (r"分段行程：(.+?)。?", lambda m: "Legs: " + _itinerary(m[1]) + "."),
    (r"候车及换乘等待约 ([\d.]+) 分钟，已计入总时间。?", lambda m: f"About {m[1]} min of waiting and transfers, included in the total."),
    (r"LTA 路段覆盖 (\d+%)。?", lambda m: f"LTA road coverage {m[1]}."),
    (r"交通费用参考 S\$([\d.]+)（(.+)）。?", lambda m: f"Fare reference S${m[1]} ({tb(m[2])})."),
    (r"DeepSeek 依据：(\S+)(?: (.+))?", lambda m: f"DeepSeek's basis: {_labels(m[1])}." + (" " + tb(m[2]) if m[2] else "")),
    (r"待核实：(.+?)。?", lambda m: f"To verify: {_labels(m[1])}."),
    (r"(\d+) 个候选(步行|预计时间|到达所需时间)超出上限：(.+?) (米|分钟)，上限 (\d+) (米|分钟)",
     lambda m: f"{m[1]} candidates exceed the {'walking' if m[2] == '步行' else 'time'} limit: {m[3]} "
               f"{'m' if m[4] == '米' else 'min'} (limit {m[5]} {'m' if m[6] == '米' else 'min'})"),
    (r"整程票价尚未完整核实：(.+)", lambda m: f"Whole-trip fare not fully verified: {tb(m[1])}"),
    (r"(.+?)起终点直接查询未取得：(.+)", lambda m: f"{m[1]}: direct endpoint query returned nothing: {tb(m[2])}"),
    (r"「(.+)」是一片区域，坐标为区域中心，不一定是可到达的入口；?",
     lambda m: f"“{m[1]}” is an area; its coordinates are the area centre, not necessarily a reachable entrance;"),
    (r"沿途 POI 查询未完成，0 个结果不代表沿途没有该类门店：(.+)",
     lambda m: f"The along-route POI search did not finish; 0 results does not mean there is no such shop on the way: {tb(m[1])}"),
    (r"门店查询服务失败：(.+)", lambda m: f"Shop search service failed: {tb(m[1])}"),
    (r"(.+?) 未能完成请求（HTTP (\d+)）。?", lambda m: f"{m[1]} could not complete the request (HTTP {m[2]})."),
    (r"(.+?) 连接超时或网络不可用。?", lambda m: f"{m[1]} timed out or the network is unavailable."),
    (r"(.+?) 拒绝访问，请检查 Key、服务权限或配额。?", lambda m: f"{m[1]} denied access; check the key, service permissions or quota."),
    (r"(.+?) 配额已用尽，请稍后重试。?", lambda m: f"{m[1]} quota is used up; please try again later."),
    (r"(.+?) 返回了无法使用的数据。?", lambda m: f"{m[1]} returned unusable data."),
    (r"(.+?) 服务响应", lambda m: f"{m[1]} service response"),
    (r"请在 \.env 中配置 (.+?)。?", lambda m: f"Please set {m[1]} in .env."),
]
RULES = [(re.compile(p), f) for p, f in RULES]

EXACT = {
    "部分候选完整时间尚未核实，只能比较已有服务估计，不能确认所有可用方式中最快。":
        "Full times for some candidates are not verified; only the available service estimates can be compared, so the fastest of all available modes cannot be confirmed.",
    "建议选择区域内的具体建筑、航站楼或车站。": "choose a specific building, terminal or station inside the area instead.",
    "必需经停的真实门店查询未能完成，暂不能判断沿途是否有符合要求的门店。":
        "The search for real shops for the required stop did not finish, so it is not yet known whether a suitable shop exists along the way.",
    "这不代表没有符合条件的门店或可行行程，可稍后重试。": "This does not mean there is no suitable shop or feasible trip; please try again later.",
    "OneMap 在这些端点和时段未找到路线；可查询真实车站并验证步行接驳，不能据此判断所有组合不可达。":
        "OneMap found no route for these endpoints and times; real stations can be queried and walking links verified, but this does not show that every combination is unreachable.",
    "OSRM 当前路网未找到可行路线或地点入口。": "OSRM found no feasible route or place entrance on the current road network.",
    "此 OSRM 实例不支持避高速排除选项；没有改用普通路线。": "This OSRM instance does not support avoiding highways; no ordinary route was substituted.",
    "OSM 查询未完整完成，请稍后重试或调整真实服务端点。": "The OSM query did not complete; try again later or change the service endpoint.",
    "首版只支持新加坡范围，请修改地点。": "This version only covers Singapore; please change the place.",
    "等待路线服务间隔将超出候选搜索预算，保留时间用于核验和推荐。": "Waiting for the routing service would exceed the candidate search budget; the time is kept for verification and recommendation.",
    "等待 OSRM 请求间隔时已达到预算。": "The budget ran out while waiting between OSRM requests.",
    "沿途搜索需要真实分段路线几何。": "Searching along the route needs real leg geometry.",
    "沿途搜索缺少真实路线服务证据。": "Searching along the route lacks real routing evidence.",
    "沿途路线坐标无效。": "The route coordinates are invalid.",
    "POI 搜索超出允许范围。": "The POI search is outside the allowed range.",
    "道路查询超出允许范围。": "The road query is outside the allowed range.",
    "该地点没有 OSM 身份，不能编造营业信息。": "This place has no OSM identity, so opening information cannot be made up.",
    "OSM 未返回此地点的营业信息。": "OSM returned no opening information for this place.",
    "工具未能完成请求": "The tool could not complete the request",
    "DeepSeek 正在根据需求与工具证据选择下一步": "DeepSeek is choosing the next step from the request and tool evidence",
    "核对实际分段交通方式。": "Checked the actual travel mode of each leg.",
    "部分路况估计：已匹配道路使用 LTA 速度，未匹配部分按距离占比分配 OSRM 基础时间；": "Partial-traffic estimate: matched roads use LTA speeds; unmatched parts get OSRM base time pro rata by distance;",
    "不是完整实时 ETA": "not a complete real-time ETA",
    "累计所有步行段的 API 距离。": "Sum of the API distances of all walking legs.",
    "核对 API 几何连接及 OneMap 同站点的服务换乘时刻；": "Checked API geometry connections and OneMap same-station transfer times;",
    "站点与道路中心线的小量偏移未补画虚构连接。": "small offsets between stops and road centrelines were not bridged with invented links.",
    "不保证实际准时。": "Not a guarantee of on-time arrival.",
    "工具执行完成": "Tool finished",
    "OSRM 步行服务估计": "OSRM walking estimate",
    "全程步行无需交通票价；": "no fare for a walking trip;",
    "不含个人消费": "excludes personal spending",
    "按 LTA 速度区间／OSRM 步行服务估计和用户预留满足；": "Met using LTA speed bands / OSRM walking estimates and the user's reserved time;",
    "按真实 POI 身份与经停段检查。": "Checked against the real POI identity and the stop legs.",
    "缺少可可靠解释的营业时间，未猜测复杂表达式。": "Opening hours missing or not reliably interpretable; complex expressions were not guessed.",
    "请引用原文中包含完整要求的准确短语（例如带“到/去”的整句片段）。": "Quote the exact phrase from the original text that states the whole requirement (e.g. the clause with “to”).",
    "按服务时刻核对候车、换乘顺序和已确认经停时长，完整总时间不得省略等待。": "Waiting, transfer order and confirmed stop durations were checked against service times; the total may not omit waiting.",
    "非准时保证": "not an on-time guarantee",
    "按 OneMap 含候车与换乘的服务估计及用户预留满足；": "Met using OneMap's estimate including waiting and transfers, plus the user's reserved time;",
    "没有对应字段的说明（例如没有经停）直接省略，不要写入 evidence。": "Omit statements with no matching field (e.g. 'no stops'); do not put them in evidence.",
    "可比较查询到的服务预计时间；": "Retrieved service estimates can be compared;",
    "不证明全局最快。": "this does not prove the globally fastest option.",
    "正在调用路线服务比较真实分段行程": "Calling route services to compare real legs",
    "OneMap 返回的公共交通参考票价（SGD），实际支付规则需核实": "public-transport reference fare from OneMap (SGD); actual payment rules to be verified",
    "已检查基础路线与列出的条件；": "The base route and the listed conditions have been checked;",
    "服务估计不保证实际到达。": "service estimates do not guarantee actual arrival.",
    "按完整候选行程、换乘、经停及列出的约束比较": "Compared by complete candidate itineraries, transfers, stops and the listed constraints",
    "尚无有效 LTA 地铁运营通告，不能声称已核对实时中断。": "No valid LTA train service alert yet; real-time disruptions cannot be claimed as checked.",
    "预计经停时段处于 OSM 标注的营业区间之外（新加坡时间）。": "The expected stop time is outside the OSM opening hours (Singapore time).",
    "OneMap 公交／地铁服务预计时间，含候车与换乘；": "OneMap bus/MRT service estimate, including waiting and transfers;",
    "真实步行接驳＋公交／地铁服务估计，含候车、换乘与确认的经停；": "real walking access + bus/MRT service estimate, including waiting, transfers and confirmed stops;",
    "成人交通卡标准票价参考；": "adult card standard fare reference;",
    "已取得参考路线，但部分出行需求尚未核实。": "A reference route was obtained, but some trip requirements are not yet verified.",
    "该站点/线路未取得有效公交到站观测；": "No valid bus arrival observation for this stop/service;",
    "OneMap 时刻仍是服务估计。": "OneMap times remain service estimates.",
    "按用户需求由 DeepSeek 解析": "Interpreted by DeepSeek from the user's request",
    "不含个人／时段优惠、通票或支付附加费": "excludes personal/off-peak concessions, passes or payment surcharges",
    "围绕已取得的真实参考路线、最多五个采样位置分别搜索；": "Searched around up to five sample points on the real reference routes;",
    "合并有限门店候选，再计算各方式的实际经停行程。": "merged the limited store candidates, then computed the actual stop itinerary for each mode.",
    "搜索不保证覆盖所有门店。": "The search does not guarantee covering every store.",
    "API 预计时间和预报不保证实际准时、无雨或有停车位。": "API time estimates and forecasts do not guarantee punctuality, dry weather or parking availability.",
    "请补全后重新提交 set_request；": "Complete it and resubmit set_request;",
    "不能忽略已给条件，也不需要用户重复填写。": "given conditions must not be ignored, and the user need not re-enter them.",
    "API 分段入口存在未建模连接，需核实实际通行。": "Some leg entrances have unmodelled connections; actual access needs checking.",
    "在本次有限真实搜索范围内未找到满足要求的方案。": "No plan meeting the requirements was found within this limited real search.",
    "真实工具返回了候选，但部分硬约束尚未核实。": "Real tools returned candidates, but some hard constraints are not yet verified.",
    "服务时间估计的乐观值仍超出限制。": "Even the optimistic service-time estimate exceeds the limit.",
    "缺少完整驾车交通时间区间或停车预留，不能核实总时间。": "Without a complete driving-time range or parking allowance, the total time cannot be verified.",
    "OSRM 基础时间，非实时交通时间": "OSRM base time, not real-time traffic",
    "燃油、过路费、停车或叫车费用尚未核实": "fuel, tolls, parking or ride-hailing costs not verified",
    "请补充或确认以下信息后继续在线规划。": "Please add or confirm the following to continue planning.",
    "按实际上下车站点及经停换乘规则核算的官方票价参考。": "Official fare reference computed from the actual boarding/alighting stations and stop-transfer rules.",
    "根据检查结果继续比较真实组合": "Continuing to compare real combinations based on the checks",
    "预计整个经停时段处于 OSM 标注的营业区间（新加坡时间）。": "The whole expected stop falls within the OSM opening hours (Singapore time).",
    "这次经停预计停留多少分钟？": "How many minutes will you stay at the stop?",
    "系统会自行查找地点；": "The system finds the place itself;",
    "沿途搜索需要先解析起终点。": "Searching along the route requires resolved endpoints first.",
    "确认地点已不在本次查询结果中，请重新选择。": "The confirmed place is no longer in this search's results; please choose again.",
    "请先提取并确认需求。": "Extract and confirm the request first.",
    "必须先验证首批已生成的候选，才能根据结果扩大 POI 搜索。": "The first batch of candidates must be verified before widening the POI search.",
    "重複的候選組合不會再次規劃；": "A duplicate candidate combination will not be planned again;",
    "請依驗證結果探索新組合。": "explore new combinations based on the verification results.",
    "按 check_lta_routes 返回的真实站点/线路查询后再核对。": "Query the real stops/lines returned by check_lta_routes, then check again.",
    "未知或违反硬约束的路线不能发布为正式推荐。": "A route with unknown or violated hard constraints cannot be published as the recommendation.",
    "LTA 当前报告正常服务或轻微延误；": "LTA currently reports normal service or minor delays;",
    "不是后续运行的准时保证。": "not a guarantee for later services.",
    "OSM 营业标签为全天开放；": "The OSM opening-hours tag says open 24/7;",
    "标签不代表现场核验。": "the tag is not an on-site verification.",
    "无法连接 DeepSeek 服务，请检查网络连接。": "Cannot connect to the DeepSeek service; please check the network.",
    "沿线 LTA 车速页面均未取得。": "None of the LTA speed-band pages along the route were retrieved.",
    "参数或服务返回数据无效，请修正调用。": "Invalid parameters or service data; please correct the call.",
    "尚未尝试查询该公共交通行程需要的 LTA 数据；": "The LTA data needed for this public-transport trip has not been queried yet;",
    "未覆盖部分沿用基础估计。": "uncovered parts use the base estimate.",
    "为停车及转换交通方式预留多少分钟？": "How many minutes should be reserved for parking and changing mode?",
    "请按自己的实际安排填写。": "Please enter your actual plan.",
    "必须保留用户明确指定的交通方式。": "The travel mode the user specified must be kept.",
    "用户需求已有交通方式，不能覆盖。": "The request already specifies a travel mode; it cannot be overridden.",
    "围绕已解析地点搜索；": "Searched around the resolved places;",
    "候选需继续算路和验证。": "candidates still need routing and verification.",
    "比较交通方式前，请先解析起终点。": "Resolve the endpoints before comparing travel modes.",
    "若没有合格方案，请去掉 alternative_ids 再调用 finish_plan 如实结束。": "If no plan qualifies, drop alternative_ids and call finish_plan to end honestly.",
    "请先用 check_lta_routes 核对公共交通实时证据并处理缺口。": "Use check_lta_routes to check real-time public-transport evidence and handle gaps first.",
    "DeepSeek 已达到交互轮数上限，未完成有效规划。": "DeepSeek reached the round limit without completing a valid plan.",
    "需求提取包含不支持的字段。": "The extracted request contains unsupported fields.",
    "仅有基础行程时间，完整交通时间未知，不能确认最快。": "Only base trip times are known; full traffic time is unknown, so fastest cannot be confirmed.",
    "最终比较未完成，请把它们当作参考。": "The final comparison was not completed; treat them as references.",
    "可根据失败原因更换真实站点或门店重规划。": "You may replan with other real stops or stores based on the failure reasons.",
    "LTA 当前后续三班观测未覆盖或未匹配预计上车时刻；": "LTA's next three arrivals do not cover or match the expected boarding time;",
    "缺测不等于停运，可重新查询完整公共交通候选。": "missing observations do not mean no service; complete public-transport candidates can be re-queried.",
    "未调用真实路线工具，不能报告搜索结束。": "No real routing tool was called, so the search cannot be reported as finished.",
    "不需要用户指定地址。": "No address from the user is needed.",
    "请先解析接驳搜索的端点。": "Resolve the endpoint for the access search first.",
    "来源未覆盖时保留未知并完成推荐。": "Where sources do not cover it, keep it unknown and complete the recommendation.",
    "没有推荐时不能发布正式备选；": "Alternatives cannot be published without a recommendation;",
    "存在通过检查的方案，请选择候选 ID 后完成。": "A plan passed the checks; choose its candidate ID to finish.",
    "每段路线都必须引用其服务证据。": "Every leg must cite its service evidence.",
    "本轮经停／接驳组合没有返回可衔接的路线；": "This round's stop/access combinations returned no connectable route;",
    "接驳查询需要已解析的终点和接驳模式。": "The access query needs a resolved endpoint and access mode.",
    "已取得真实地点候选，请审阅后用 resolve_place candidate_ids 展示相关候选供选择，不能要求重填地点。": "Real place candidates exist; review them and present the relevant ones with resolve_place candidate_ids instead of asking the user to re-enter the place.",
    "推荐依据必须引用该候选真实存在的证据。": "The recommendation must cite evidence that really exists for that candidate.",
    "规划轮数已用完，已列出取得的参考方案；": "The planning rounds ran out; the reference plans obtained are listed;",
    "泛指经停类别应使用 search_pois 自动搜索，再规划多个门店候选；": "A generic stop category should be searched with search_pois, then several store candidates planned;",
    "请重新提交用户需求。": "Resubmit the user request.",
    "所选公共交通行程的整程票价尚未查询，请用 get_transit_fares 核实；": "The whole-trip fare of the chosen transit itinerary has not been queried; verify it with get_transit_fares;",
    "OneMap 未返回完整票价，费用未知": "OneMap did not return a complete fare; cost unknown",
    "mode 的需求依据必须是用户原文中的准确短语。": "The evidence for mode must be an exact phrase from the user's text.",
    "请先澄清经停类别或具体店铺名称。": "Clarify the stop category or a specific store name first.",
    "LTA 到站参考与预计上车时刻接近；": "The LTA arrival reference is close to the expected boarding time;",
    "未核对同一车辆/方向与后续接驳，不据此替换整程时间。": "the same vehicle/direction and onward connections were not checked, so the whole-trip time is not replaced.",
    "候选必须来自该起点或终点的真实查询，不能使用其他角色、POI 或生成的 ID。": "Candidates must come from the real search for that origin or destination; other roles, POIs or generated IDs cannot be used.",
    "DeepSeek 请求超时，已列出取得的参考方案；": "The DeepSeek request timed out; the reference plans obtained are listed;",
    "无法连接 DeepSeek，已列出取得的参考方案；": "Cannot connect to DeepSeek; the reference plans obtained are listed;",
    "请先解析起终点，以真实坐标查询天气。": "Resolve the endpoints first to query weather at real coordinates.",
    "已确认需求不可被模型修改；": "A confirmed request cannot be changed by the model;",
    "是否有可用车辆必须依据用户原文或用户确认，不能从赶时间推断。": "Vehicle availability must come from the user's text or confirmation, not be inferred from urgency.",
    "起终点尚未解析。": "The endpoints have not been resolved yet.",
    "共同動態快照沒有此精確請求；": "The shared dynamic snapshot has no such exact request;",
    "不得在採集或回放中補錄較晚觀測。": "later observations may not be back-filled during collection or replay.",
    "靜態共用服務暫時不可用（unavailable）；": "Static shared service temporarily unavailable;",
    "未寫入共用帳本。": "not written to the shared ledger.",
    "规划尚未完成。": "Planning not finished yet.",
    "规划未能完成，请检查输入或稍后重试。": "Planning could not be completed; check the input or try again later.",
    "请先填写出行需求。": "Please enter a trip request first.",
    "真实路线服务未返回可达候选。": "The real routing service returned no reachable candidate.",
    "候选搜索达到本批次或预留边界，保留预算用于核验已有行程和完成推荐；": "The candidate search reached this batch's limit or the reserve;",
    "搜索范围有限。": "the budget is kept for verifying existing itineraries and finishing the recommendation. The search scope is limited.",
    "缺少完整费用，不能以经济实惠作为推荐依据。": "Without complete fares, low cost cannot be a reason for the recommendation.",
    "候选路线 ID 不存在。": "That candidate route ID does not exist.",
    "模型请求了未注册工具。": "The model requested an unregistered tool.",
    "原組合的路線服務重試": "Retrying the route service for the same combination",
    "暂以参考路线探索公共交通": "Exploring public transport from a reference route for now",
    "总时间尚未核实。": "Total time not yet verified.",
    "已提交，正在理解你的需求": "Submitted; understanding your request",
    "请选择正确的起点。": "Please choose the correct starting point.",
    "请选择正确的终点。": "Please choose the correct destination.",
    "已达到本次交通查询时限，保留已取得的数据。": "The transport query time limit was reached; retrieved data kept.",
}

_STOPS = "。；！？"


def _split(text):
    """Sentences at Chinese full stops/semicolons outside full-width brackets, keeping the mark."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "（":
            depth += 1
        elif ch == "）":
            depth = max(0, depth - 1)
        elif ch in _STOPS and depth == 0:
            out.append(text[start:i + 1])
            start = i + 1
    if start < len(text):
        out.append(text[start:])
    return [s for s in (p.strip() for p in out) if s]


def _one(sentence):
    if not sentence.strip(_STOPS + " "):
        return ""  # a stray mark left between joined messages ("。；")
    if sentence in EXACT:
        return EXACT[sentence]
    bare = sentence.rstrip(_STOPS)
    for key in (bare, bare + "。", bare + "；"):
        if key in EXACT:
            return EXACT[key]
    for pattern, render in RULES:
        match = pattern.fullmatch(sentence) or pattern.fullmatch(bare)
        if match:
            return render(match)
    return None


def tb(text):
    """Backend text for the current page language; untranslated sentences stay as they are."""
    if not en() or not isinstance(text, str) or not re.search(r"[㐀-鿿]", text):
        return text
    text = text.strip()
    if text in EXACT:
        return EXACT[text]
    # Sentence by sentence, so a pattern never swallows the sentences after it.
    sentences = _split(text)
    parts = [_one(s) for s in sentences]
    missing = [s for p, s in zip(parts, sentences) if p is None and _HAN.search(s)]
    machine = _machine(missing) if missing else {}
    return " ".join(p if p is not None else machine.get(s, s) for p, s in zip(parts, sentences) if p != "")


# ---- machine fallback ------------------------------------------------------------
_HAN = re.compile(r"[㐀-鿿]")
_CACHE_FILE = Path(__file__).resolve().parents[1] / ".cache" / "ui_translations_en.json"
_LOCK = threading.Lock()
_GLOSSARY = ("You translate short status messages of RouteAgent, a Singapore trip planner, from Chinese into concise "
             "natural English for its English page. Keep place names, numbers, units, codes, tool names and URLs "
             "unchanged; text inside 「」 or “” is the user's own words or a place name and stays as it is. Terms: "
             "经停=stop, 门店=shop, 候选=candidate, 证据=evidence, 核实=verify, 自驾=self-drive, 公交／地铁=bus/MRT, "
             "步行=walking, 到达时限=arrival deadline, 停留=stop duration. Reply with a JSON object mapping each input "
             "string exactly to its translation.")


def _load_cache():
    try:
        return json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_cache = _load_cache()
_tried = {}
_RETRY_S = 60
_down_until = 0.0
_QUOTED = re.compile(r"「[^」]*」|“[^”]*”")


def _machine(sentences):
    """DeepSeek translation for sentences the catalogue does not cover; {} when unavailable."""
    global _down_until
    now = time.monotonic()
    todo = [s for s in dict.fromkeys(sentences) if s not in _cache and now - _tried.get(s, -_RETRY_S) >= _RETRY_S]
    if todo and now >= _down_until:
        _tried.update(dict.fromkeys(todo, now))  # a failed sentence waits before retrying, so reruns stay fast
        try:
            from openai import OpenAI
            import httpx
            from route_agent.config import Settings
            settings = Settings()
            key = settings.credential("DEEPSEEK_API_KEY")
            if not key:
                return {s: _cache[s] for s in sentences if s in _cache}
            client = OpenAI(api_key=key, base_url=settings.deepseek_base, max_retries=0,
                            http_client=httpx.Client(trust_env=False), timeout=15)
            reply = client.chat.completions.create(
                model=settings.model, max_tokens=2048, response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}},
                messages=[{"role": "system", "content": _GLOSSARY},
                          {"role": "user", "content": json.dumps(todo, ensure_ascii=False)}])
            found = json.loads(reply.choices[0].message.content or "{}")
            with _LOCK:
                _cache.update({s: v for s, v in found.items()
                               if s in todo and isinstance(v, str) and v.strip() and not _HAN.search(_QUOTED.sub("", v))})
                _CACHE_FILE.parent.mkdir(exist_ok=True)
                _CACHE_FILE.write_text(json.dumps(_cache, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            # Display-only: keep the original sentence, and stop calling for a while so an
            # unreachable service cannot stall every remaining sentence on the page.
            _down_until = time.monotonic() + _RETRY_S
    return {s: _cache[s] for s in sentences if s in _cache}


# ---- UI strings ----------------------------------------------------------------
UI = {
    "本地门店服务尚未就绪。请打开项目中的“啟動 RouteAgent.command”，等待服务启动后再规划。": "The local POI service is not ready. Open the project launcher and wait for it to start before planning.",
    "OSM 门店与道路：可用": "OSM places and roads: available",
    "OSM 数据时间（UTC）：": "OSM data timestamp (UTC): ",
    "OSM 数据已超过 48 小时，自动更新可能中断，请检查门店服务。": "OSM data is over 48 hours old. Check the POI service updater.",
    "OSM 门店服务未就绪，请使用项目启动器恢复服务。": "OSM POI service is not ready. Use the project launcher to restore it.",
    "OSM 门店与道路：公共服务，可能因拥挤暂时不可用。": "OSM places and roads: public service, availability depends on load.",
    # page and sidebar
    "RouteAgent · 新加坡出行规划": "RouteAgent · Singapore trip planner",
    "新加坡出行规划": "Singapore trip planner",
    "语言": "Language",
    "部分后端说明由 DeepSeek 即时翻译，仅用于显示。": "Some backend messages are translated by DeepSeek on the fly, for display only.",
    "今天要去哪？": "Where are you going today?",
    "用一句话说清起点、终点和时间。顺路想去的地方、到达时限、预算都可以写上，交通方式交给系统比较。":
        "Describe your start, destination and time in one sentence. Add a stop on the way, an arrival deadline or a budget if you like; the system compares the travel modes for you.",
    "DeepSeek 理解需求": "DeepSeek request understanding", "ORS 地址定位": "ORS geocoding", "LTA 交通数据": "LTA traffic data",
    "OneMap 公交与票价": "OneMap transit and fares", "Tavily 网页地点检索": "Tavily web place search",
    "缺少 Key": "Key missing", "未配置": "Not configured", "已配置": "Configured",
    "“已配置”只表示填写了 Key，不代表已验证服务可用。": "“Configured” only means a key is set, not that the service has been verified.",
    "刷新配置状态": "Refresh configuration", "数据来源与限制": "Data sources and limits",
    "地点搜索使用地图、公司登记和公开网页来源；景点、酒店等也可检索，存在歧义时会请你确认实际地点。":
        "Place search uses maps, company registries and public web sources; attractions and hotels can be found too. When a place is ambiguous you will be asked to confirm it.",
    "未配置 Tavily 时，地图未收录的办公室可能无法匹配；在本地 .env 配置 TAVILY_API_KEY 后点击“刷新配置状态”。":
        "Without Tavily, offices missing from the map may not be matched; set TAVILY_API_KEY in the local .env and click “Refresh configuration”.",
    "OSRM 算路无需 Key，驾车{driving}端点，步行{walking}端点。公共 OSRM 仅供轻量试用，每秒最多一次；批量实验请配置自建服务。":
        "OSRM routing needs no key; driving endpoint {driving}, walking endpoint {walking}. The public OSRM is for light use, at most one request per second; configure a self-hosted service for batch experiments.",
    "已填写": "set", "缺少": "missing",
    "当前公共服务不支持强制避高速；此类请求会提示更换算路服务。": "The current public service cannot force avoiding highways; such requests will suggest another routing service.",
    "未接入公共交通或缺少票价时，不能证明最经济实惠或最快。": "Without public transport or fares, the cheapest or fastest option cannot be proven.",
    "OSM 道路与经停地点通过公开 Overpass 接口查询；Open-Meteo 天气为非商业公开接口；NEA 可作为官方区域补充。":
        "OSM roads and stops are queried through the public Overpass API; Open-Meteo weather is a non-commercial public API; NEA can add official regional forecasts.",
    "模型和服务调用可能产生费用或消耗配额。": "Model and service calls may cost money or use quota.",
    "全程步行无需 LTA；驾车实时路况与停车查询需要 LTA Key。": "Walking trips need no LTA; real-time driving traffic and parking need an LTA key.",
    "模型：": "Model: ",
    "请先在项目根目录 .env 填写：{missing}。填写后点击左侧“刷新配置状态”。不会使用离线规则或演示结果替代。":
        "Please set {missing} in the project's .env, then click “Refresh configuration” on the left. Offline rules or demo results are never used instead.",
    "你的出行需求": "Your trip request",
    "例如：明早 9 点从 Toa Payoh 出发去 NUS，路上买杯咖啡，10 点前到。":
        "e.g. Leave Toa Payoh at 9 am tomorrow for NUS, grab a coffee on the way, arrive by 10.",
    "没写出发时间时，按现在出发规划。": "Without a departure time, the plan assumes you leave now.",
    "开始在线规划": "Plan my trip",
    "请先输入你的出行需求。": "Please enter your trip request first.",
    "当前任务仍在运行，请等待结果。": "A plan is still running; please wait for the result.",
    "可比较自驾、步行、公交与地铁组合，并加入一个顺路经停点。路线、时间和票价都来自真实地图与交通服务。":
        "Compares driving, walking, bus and MRT combinations, with a stop on the way. Routes, times and fares all come from real map and transport services.",
    "已提交，正在理解你的需求": "Submitted; understanding your request",
    "显示的是正在进行的步骤，不代表剩余时间。": "These are the steps in progress, not the remaining time.",
    "规划没有完成。请检查左侧服务状态后重新提交。": "Planning did not finish. Check the service status on the left and submit again.",
    # units and small values
    "{value} 分钟": "{value} min", "尚未核实": "Not yet verified", "无": "None", "经停": "Stop", "经停 {n}": "Stop {n}",
    "停车": "Parking", "停车转换": "Parking transfer", "出发": "Start", "到达": "Arrival", "到": "to", "分钟": "min", "分": "min",
    "公里": "km", "费用未知": "Cost unknown", "未知": "Unknown", "不适用": "N/A", "是": "Yes", "否": "No",
    # trip card
    "预计总用时": "Estimated total time", "基础估计，未含路况": "Base estimate, no traffic", "总用时尚未核实": "Total time not verified",
    "约 {time} 到达，": "Arrive around {time}, ",
    "方案 {n} · {mode}": "Option {n} · {mode}", "{distance} 公里 · {source} 服务预计 {minutes} 分钟": "{distance} km · {source} estimate {minutes} min",
    "实线为车行或公共交通，虚线为步行；没有已验证路线的分段之间不连线。地图数据 © OpenStreetMap contributors。":
        "Solid lines are driving or public transport, dashed lines walking; legs without a verified route are not joined. Map data © OpenStreetMap contributors.",
    # clarification form
    "还需要你确认": "Please confirm",
    "名称／语言别名": "name / language alias", "可能的拼写修正": "possible spelling correction",
    "自然语言描述": "natural-language description", "公开来源的地址线索": "address clue from a public source",
    "AI 按「{query}」提出{kind}候选；位置来自真实查询，请选择实际要去的地点。":
        "The AI proposed {kind} candidates for “{query}”; locations come from real searches. Please choose the place you actually mean.",
    "根据「{query}」搜索到以下地图候选，请确认实际地点。": "These map candidates were found for “{query}”; please confirm the actual place.",
    "地址来源：[查看原始记录]({url})": "Address source: [view the original record]({url})",
    "地点": "Place", "地址": "Address", "来源": "Source", "见地图名称中的区域信息": "See the area in the map name",
    "旧记录未保留来源名称": "Source name not kept in older records",
    "请选择你确认的地点": "Choose the place you confirm",
    "候选不正确？重新输入地点名称或经纬度": "Wrong candidates? Re-enter a place name or coordinates",
    "全程步行": "Walk all the way", "公交／地铁": "Bus / MRT",
    "有可用车辆，愿意自驾": "I have a car and will drive", "没有车辆或不愿意自驾": "No car, or I won't drive",
    "其他时间": "Another time", "请选择到达时限": "Choose the arrival deadline",
    "确认并继续在线规划": "Confirm and continue planning",
    "请先完成所有选择（地点或到达时限）；不会默认使用第一项。": "Please complete every choice (place or deadline) first; the first option is never assumed.",
    # understood request
    "起点": "Origin", "终点": "Destination", "方式": "Mode", "自动比较组合": "Compare automatically",
    "出发时间": "Departure", "到达时限": "Arrival deadline", "未指定": "Not given",
    "{time}（新加坡时间）": "{time} (Singapore time)",
    "希望经济实惠": "Prefer low cost", "希望尽快到达": "Prefer fastest", "需要天气参考": "Weather reference wanted",
    "已确认可自驾": "Car available", "总时间上限（分钟）": "Total time limit (min)",
    "由系统选择沿途{category}": "A {category} on the way, chosen by the system",
    "必须经停": "Stop required", "停留（分钟）": "Stay (min)", "避开高速": "Avoid highways",
    "累计步行上限（米）": "Walking limit (m)", "停车预留（分钟）": "Parking allowance (min)",
    "避雨偏好": "Prefer avoiding rain", "要求全程不淋雨": "Must stay dry", "项目": "Item", "内容": "Value",
    # results
    "当前路况不适用": "Current traffic not applicable", "出发时段无有效路况": "No valid traffic for the departure time",
    "已生成参考方案。": "Reference plan generated. ",
    "参考方案": "Reference plans", "推荐与备选": "Recommended and alternatives", "待核实方案": "Plans to verify",
    "选择方案": "Choose a plan",
    "基础预计总时长": "Base total time", "交通修正总时长": "Traffic-adjusted total", "行驶与步行距离": "Travel distance",
    "累计步行": "Total walking", "LTA 交通覆盖": "LTA traffic coverage",
    "临近出发时更新": "Updated near departure", "历史路况未接入": "Historic traffic not available", "未查询路况": "Traffic not queried",
    "{value} 米": "{value} m", "{value} 公里": "{value} km",
    "地图／路线服务给出的时间，加上已确认的停留与停车预留。": "Time from the map/route service plus confirmed stops and parking allowance.",
    "用 LTA 实时车速修正后的时间，只适用于自驾。": "Time adjusted with LTA real-time speeds; driving only.",
    "路线中有 LTA 实时车速观测的道路比例。": "Share of the route's roads with LTA real-time speed observations.",
    "部分路况预计总时长": "Partial-traffic total time",
    "方案比较": "Compare plans", "行程细节": "Trip details", "检查与天气": "Checks and weather",
    "交通数据": "Transport data", "已理解的需求": "Understood request", "运行记录": "Run log",
    "下载本次规划记录": "Download this planning record",
    # comparison tab
    "交通方式比较": "Travel mode comparison",
    "仅比较已查询到的服务估计。自驾费用不等于出租车或网约车报价；未取得的方式和费用无法参与完整比较。":
        "Only the service estimates retrieved are compared. Driving cost is not a taxi or ride-hailing quote; modes and fares not obtained cannot be fully compared.",
    "参考预计时间": "Reference time", "费用参考（SGD）": "Fare reference (SGD)", "费用说明": "Fare note",
    "完整行程比较": "Complete itinerary comparison",
    "含真实经停绕行、步行及公共交通候车与换乘；自动探索的方式不会成为整程限制。":
        "Includes real stop detours, walking, and public-transport waiting and transfers; modes explored automatically do not restrict the whole trip.",
    "分段方式": "Legs", "完整服务预计时间": "Complete service time", "步行时间": "Walking time",
    "候车与换乘等待": "Waiting and transfers", "状态": "Status",
    "{mode}完整行程未取得：{message}": "{mode}: complete itinerary not obtained: {message}",
    "{mode}起终点直接查询未取得：{message}": "{mode}: direct endpoint query returned nothing: {message}",
    "未参与比较的候选组合": "Candidate combinations not compared",
    "以下组合未取得有效行程；已成功返回的其他组合保留并继续验证。":
        "These combinations returned no valid itinerary; the other successful ones are kept and verified.",
    "所有方案": "All plans", "状态只表示列出的检查结果，不代表最便宜、全局最快或天气有保证。":
        "Status only reflects the listed checks; it does not mean cheapest, globally fastest, or guaranteed weather.",
    "方案": "Plan", "方案 {n}": "Plan {n}", "距离（公里）": "Distance (km)", "步行（米）": "Walking (m)", "交通覆盖": "Traffic coverage",
    "待更新：{labels}": "To update: {labels}", "基础检查通过；偏好比较不完整": "Basic checks passed; preference comparison incomplete",
    "另外有 {n} 个待核实候选，不作为正式推荐。": "{n} more candidates still need verification and are not recommended.",
    # details tab
    "基础总时长＝道路服务时间＋已确认的停留／停车预留；自驾未计入未知交通延误。":
        "Base total = road service time + confirmed stop/parking allowance; unknown traffic delays are not included for driving.",
    "LTA 的公交到站与地铁状态用于实时核对；当前未据此单独计算整程修正时间。候车或换乘变化时，需要重新查询完整行程。":
        "LTA bus arrivals and train status are used for real-time checks; no separate whole-trip adjustment is computed. If waiting or transfers change, re-query the whole itinerary.",
    "分段行程": "Legs", "段": "Leg", "线路": "Service", "距离（米）": "Distance (m)", "服务预计时间": "Service time",
    "LTA 时间估计": "LTA time estimate", "费用": "Fare", "费用参考：": "Fare reference: ",
    "已核实部分的费用小计 S${value}；尚有未核实费用，不能当作整程总价。":
        "Verified part subtotal S${value}; some costs are unverified, so this is not the whole-trip price.",
    "交通费用明细与计费依据": "Fare breakdown and basis", "上车": "Board", "下车": "Alight",
    "本段应计金额（SGD）": "Charged on this leg (SGD)", "计费行程": "Fare journey", "换乘依据": "Transfer basis",
    "步行 {walk}；候车与换乘等待 {wait}。": "Walking {walk}; waiting and transfers {wait}. ",
    "经停地点": "Stop", "由系统搜索沿途{category}，比较真实路线后选择，无需指定地点地址。":
        "The system searched for a {category} on the way and chose it by comparing real routes; no address is needed.",
    "查看经停地点地图来源": "View the stop's map source",
    "经停地点（按顺序）": "Stops (in order)", "{n}. {place} · 停留 {minutes} 分钟": "{n}. {place} · stay {minutes} min",
    "各经停点由系统沿途搜索真实地点并比较完整行程后选择；停留时间计入总时长。":
        "Each stop was found by searching real places on the way and comparing whole itineraries; stay times count toward the total.",
    "停车转换点": "Parking transfer", "查询时可用车位": "Lots available when queried",
    "LTA 当前车位不是到达时的预约或保证；停车出入口需要用户核实。": "LTA's current lots are not a reservation or guarantee on arrival; check the car park entrance yourself.",
    "DeepSeek 推荐依据与比较指标": "DeepSeek's basis and comparison metrics",
    "模型只能选择通过后端检查的候选；下面是工具计算的比较权重。": "The model can only choose candidates that passed the backend checks; below are the tool-computed weights.",
    "权重": "Weights", "引用证据": "Cited evidence",
    # checks tab
    "逐项检查": "Checks", "条件": "Condition", "类型": "Type", "必须满足": "Required", "需求与偏好": "Preference", "说明": "Note",
    "当前路况不能核实预约出发时段的到达时间；目前只有基础行程估计。": "Current traffic cannot verify arrival for a scheduled departure; only a base estimate is available.",
    "天气工具：": "Weather tool: ", "天气预报参考": "Weather forecast reference",
    "来源：{source}，参考时段 {window}（新加坡时间）": "Source: {source}, period {window} (Singapore time)",
    "缺少覆盖采样点和行程时段的有效预报，天气保持未知。": "No valid forecast covers the sample points and trip period; weather stays unknown.",
    " 不能证明全程实际无雨，也不提供有遮蔽通道保证。": " This cannot prove the whole trip stays dry, and does not guarantee sheltered paths.",
    "天气数据来源：[Open-Meteo](https://open-meteo.com/)。道路采样不表示预报具备街道级空间分辨率。":
        "Weather data: [Open-Meteo](https://open-meteo.com/). Road sampling does not mean the forecast has street-level resolution.",
    # traffic tab
    "探索方式：": "Mode explored: ", "出行方式：": "Travel mode: ",
    "此驾车方案以你可以使用车辆为前提；若不方便驾车，请在需求中说明。": "This driving plan assumes you can use a car; say so in your request if you cannot drive.",
    "LTA 交通信息": "LTA transport information",
    "LTA 提供道路、公交到站、地铁中断、车站拥挤、设施维护及其他交通数据；公交／地铁组合行程由 OneMap 计算，驾车／步行由 OSRM 计算。Agent 按需求查询，实时信息与历史统计分开使用。":
        "LTA provides road, bus arrival, train disruption, station crowding, facility maintenance and other transport data; bus/MRT itineraries are computed by OneMap and driving/walking by OSRM. The agent queries what the request needs and keeps real-time data separate from historic statistics.",
    "道路实时路况未采集：": "Real-time road traffic not collected: ", "道路路况查询未完成：": "Road traffic query not completed: ",
    "已取得 LTA 道路路况，采集时间：": "LTA road traffic retrieved at ",
    "车速记录 {speeds} 条，事故记录 {incidents} 条。是否匹配本次路线及覆盖比例见检查结果；采集成功不代表所有道路都有观测。":
        "{speeds} speed records and {incidents} incident records. Route matching and coverage are shown in the checks; a successful collection does not mean every road was observed.",
    "未记录": "not recorded",
    "尚未查询 LTA：规划仍在确认需求或地点，还未进入道路路况检查。": "LTA not queried yet: planning is still confirming the request or places.",
    "本次未调用 LTA 道路车速：当前候选为步行或公交／地铁；公共交通时刻来自 OneMap。公交到站和地铁状态的 LTA 核对结果见下方。":
        "LTA road speeds were not used: the candidates are walking or bus/MRT, with timetables from OneMap. LTA checks of bus arrivals and train status are shown below.",
    "本次未调用 LTA 道路车速：当前候选为步行或公交／地铁；公共交通时刻来自 OneMap。":
        "LTA road speeds were not used: the candidates are walking or bus/MRT, with timetables from OneMap.",
    "本次尚未查询 LTA 道路路况；服务配置状态不等于本次查询成功。": "LTA road traffic has not been queried for this plan; a configured service does not mean the query succeeded.",
    "预约出发行程：当前 LTA 路况不能预测该出发时段，临近出发时重新规划可查询当时路况。":
        "Scheduled trip: current LTA traffic cannot predict that departure time; replan close to departure to query traffic then.",
    "出发时间已早于实时路况有效窗口，当前 LTA 数据不能还原当时交通。": "The departure time is before the real-time traffic window; current LTA data cannot recreate traffic then.",
    "查询信息": "Dataset", "结果": "Result", "已取得": "Retrieved", "未取得": "Not retrieved", "采集时间": "Retrieved at",
    "数据范围": "Time basis", "完整性": "Completeness", "文件尚未读取": "File not read yet", "部分文件内容": "Part of the file",
    "已读完本次查询": "Query fully read", "部分分页": "Some pages", "服务未提供可用数据": "No usable data from the service",
    "LTA 与路线的核对结果": "LTA checks against the routes", "LTA 道路摄像头参考": "LTA traffic camera reference",
    "摄像头 {camera} · {time}": "Camera {camera} · {time}",
    "经停地点搜索": "Stop search", "参考路线沿途": "Along the reference route", "起点附近": "Near the origin", "终点附近": "Near the destination",
    "{near}，半径 {radius} 米，返回 {count} 个候选。": "{near}, radius {radius} m, {count} candidates. ",
    # log tab
    "NEA 官方区域预报补充：独立于 Open-Meteo 网格预报，不证明逐路段无雨。":
        "NEA official regional forecast supplement: separate from the Open-Meteo grid forecast; it does not prove each road segment is dry.",
    "已查询的 OSM 道路属性：缺失标签保持未知，不代表实时通行状态。": "OSM road attributes queried: missing tags stay unknown and do not reflect real-time access.",
    "道路名": "Road name",
    "重规划 {replans} 次，模型调用 {calls} 次，外部请求 {http} 次": "{replans} replans, {calls} model calls, {http} external requests",
    "工具": "Tool", "调用 ID": "Call ID", "复用": "Reused", "耗时（毫秒）": "Time (ms)", "证据": "Evidence",
    "原始证据记录": "Raw evidence records",
}
