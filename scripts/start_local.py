"""Start the supported local POI service before opening the application."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from route_agent.poi_health import inspect_poi_service

URL = "http://127.0.0.1:12347/api/interpreter"


def docker_ready(docker):
    return subprocess.run([docker, "info", "--format", "{{.ServerVersion}}"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15).returncode == 0


def ensure_service():
    docker = shutil.which("docker")
    if not docker:
        raise RuntimeError("找不到 Docker。請先安裝並啟動 Docker Desktop。")
    if not docker_ready(docker):
        if sys.platform == "darwin":
            subprocess.run(["open", "-a", "Docker"], check=True)
        deadline = time.monotonic() + 120
        while not docker_ready(docker):
            if time.monotonic() >= deadline:
                raise RuntimeError("Docker 未能啟動；請查看 Docker Desktop。")
            time.sleep(3)
    if not (ROOT / "data/runtime/overpass/source/singapore.osm.pbf").is_file():
        subprocess.run([sys.executable, str(ROOT / "scripts/prepare_local_poi.py")], check=True)
    subprocess.run([docker, "compose", "-f", str(ROOT / "ops/overpass/compose.yaml"), "up", "-d"], check=True)
    deadline = time.monotonic() + 300
    while True:
        status = inspect_poi_service(URL)
        if status["available"]:
            print("POI 服務可用，資料時間：" + status["data_at"], flush=True)
            if status["age_hours"] > 48:
                print("注意：資料超過 48 小時，請查看服務更新日誌。", flush=True)
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("POI 服務未就緒；保留資料，請查看 routeagent-overpass-live 日誌。")
        time.sleep(3)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--service-only", action="store_true")
    parser.add_argument("--port", type=int, default=8502)
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    ensure_service()
    if args.service_only:
        return
    # Only open an existing app when it is a live Streamlit endpoint.
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/_stcore/health", timeout=2) as reply:
            already_running = reply.status == 200 and reply.read().strip() == b"ok"
    except OSError:
        already_running = False
    if already_running:
        if sys.platform == "darwin" and not args.headless:
            subprocess.run(["open", f"http://127.0.0.1:{args.port}"], check=True)
        return
    env = dict(os.environ, OVERPASS_URL=URL)
    os.chdir(ROOT)
    os.execve(sys.executable, [sys.executable, "-m", "streamlit", "run", "app/streamlit_app.py",
                            "--server.address", "127.0.0.1", "--server.port", str(args.port),
                            "--server.headless", str(args.headless).lower(),
                            "--browser.gatherUsageStats", "false"], env)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
