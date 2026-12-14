"""Small uncached operational probe; never treated as route/POI evidence."""
from datetime import datetime, timezone
import time
import httpx


def inspect_poi_service(url, *, timeout=3):
    started = time.monotonic()
    result = {"available": False, "data_at": None, "age_hours": None}
    try:
        with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            response = client.get(url, params={"data": '[out:json][timeout:2];node(1);out;'},
                                  headers={"User-Agent": "FYP-RouteAgent/0.2", "Accept": "application/json"})
        response.raise_for_status()
        data = response.json()
        if data.get("remark") or not isinstance(data.get("elements"), list):
            raise ValueError("Incomplete Overpass response")
        stamp = data.get("osm3s", {}).get("timestamp_osm_base")
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if when.tzinfo is None:
            raise ValueError("Missing timestamp timezone")
        age = (datetime.now(timezone.utc) - when).total_seconds() / 3600
        if age < -1:
            raise ValueError("Future data timestamp")
        result.update(available=True, data_at=stamp, age_hours=round(max(0, age), 1))
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        pass
    result["latency_ms"] = round((time.monotonic() - started) * 1000)
    return result
