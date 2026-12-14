"""Download and checksum the initial Singapore extract for the runtime service.

After initialization the container consumes the matching regional minute diffs;
this command is not needed for ordinary starts or updates.
"""
import hashlib
import json
from pathlib import Path
import re
import time
from datetime import datetime, timezone
import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://download.openstreetmap.fr/extracts/asia/singapore.osm.pbf"
DEST = ROOT / "data/runtime/overpass/source"


def checksum(text):
    value = text.split()[0]
    if not re.fullmatch(r"[a-fA-F0-9]{32}", value):
        raise ValueError("Invalid source MD5 response")
    return value.lower()


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=True) as client:
        response = client.get(BASE + ".md5")
        response.raise_for_status()
        expected = checksum(response.text)
        state = client.get(BASE.replace(".osm.pbf", ".state.txt"))
        state.raise_for_status()
        if not re.search(r"^sequenceNumber=\d+$", state.text, re.M):
            raise ValueError("Missing regional replication sequence")
        current = DEST / "singapore.osm.pbf"
        if current.is_file() and hashlib.md5(current.read_bytes()).hexdigest() == expected:
            confirm = client.get(BASE + ".md5")
            confirm.raise_for_status()
            if checksum(confirm.text) != expected:
                raise RuntimeError("Source rotated during metadata verification; active data preserved")
            (DEST / "singapore.state.txt").write_text(state.text)
            print("來源檔已通過校驗。")
            return
        partial = DEST / "singapore.osm.pbf.part"
        digest, sha = hashlib.md5(), hashlib.sha256()
        started, total = time.monotonic(), 0
        with client.stream("GET", BASE) as reply:
            reply.raise_for_status()
            with partial.open("wb") as file:
                for chunk in reply.iter_bytes():
                    total += len(chunk)
                    if total > 100_000_000 or time.monotonic() - started > 600:
                        raise RuntimeError("Source download exceeded the bounded size/time limit")
                    digest.update(chunk)
                    sha.update(chunk)
                    file.write(chunk)
        if digest.hexdigest() != expected:
            raise RuntimeError("Source checksum changed or download is incomplete; active data preserved")
        # Refuse promotion if the source rotated during download.
        check = client.get(BASE + ".md5")
        check.raise_for_status()
        if checksum(check.text) != expected:
            raise RuntimeError("Source rotated during download; active data preserved")
        final_state = client.get(BASE.replace(".osm.pbf", ".state.txt"))
        final_state.raise_for_status()
        if final_state.text != state.text:
            raise RuntimeError("Source replication state rotated during download; active data preserved")
        partial.replace(current)
        (DEST / "singapore.osm.pbf.md5").write_text(response.text)
        (DEST / "singapore.state.txt").write_text(state.text)
        (DEST / "download.json").write_text(json.dumps({
            "url": BASE, "downloaded_at": datetime.now(timezone.utc).isoformat(),
            "md5": expected, "sha256": sha.hexdigest(), "size": total,
        }, indent=2))
        print("新加坡來源檔已下載及校驗。")


if __name__ == "__main__":
    main()
