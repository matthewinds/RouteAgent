# 日常使用的本機 POI 服務

雙擊專案根目錄的 `啟動 RouteAgent.command`，或執行：

```bash
.venv/bin/python scripts/start_local.py
```

啟動器會啟動 Docker、確認獨立的 POI 服務已就緒，再開啟 RouteAgent。預設頁面為 <http://127.0.0.1:8502>。首次導入可能需要數分鐘；後續直接使用已有資料庫。

## 服務與資料更新

- 容器：`routeagent-overpass-live`；僅綁定 `127.0.0.1:12347`。
- 專用資料卷：`routeagent_overpass_live_db`。
- 初始來源為 OSM France 提供的新加坡區域檔，下載後校驗提供方 MD5，另存 SHA256。
- 使用同一區域的 minute replication feed；每批最多 30 個 sequence，由本機原生 Overpass 套用並保存檢查點。只有原生套用成功才前進，重啟可從已提交位置繼續；首次追平期間仍可查詢已導入的資料。
- 追平後每 300 秒檢查一次。檢查頻率不代表上游資料每五分鐘必有變更；資料時刻來自實際套用之來源狀態，不是把本機現在時間寫成資料時間。
- 更新失敗會在下一個週期再嘗試；仍可查詢已取得的資料，頁面顯示引擎回報的實際資料時間。超過 48 小時顯示警告，不能把舊資料稱為即時店況。
- Docker 設定 `unless-stopped` 重啟策略，內部查詢與更新程序由 supervisor 管理。Docker 停止或電腦關機時不能服務；啟動器會等待 Docker 啟動。
- 每分鐘檢查真實查詢引擎；初始化寬限為 15 分鐘。Docker 健康狀態用於診斷，不宣稱 `unhealthy` 本身會觸發 Docker 重啟策略。
- 兩個實驗容器、原始資料卷及凍結快照均不掛載到本服務。

專案 `.env` 的 `OVERPASS_URL` 應為：

```dotenv
OVERPASS_URL=http://127.0.0.1:12347/api/interpreter
```

本地查詢排除代理環境變數；只影響查店、OSM 道路及營業標籤來源。LLM、定位、公交、路況和天氣仍依賴各自服務及有效憑據。OSM 原生資料和更新不會自動確認門店仍營業，也不是交通即時觀測。

## 維護

此電腦已登記 macOS 登入服務 `com.matthew.routeagent`，在使用者登入後啟動本機服務與頁面伺服器；頁面程式異常退出時由系統重新啟動。沒有自動呼叫模型或執行研究實驗。停止／重新登記這個登入服務：

```bash
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.matthew.routeagent.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.matthew.routeagent.plist
```

登入服務的輸出位於 `data/runtime/overpass/application.log` 與 `application-error.log`。即使未登記登入服務，也可使用專案啟動器；它不會重複開啟已在執行的頁面。

```bash
# 確認服務可用，不呼叫模型
.venv/bin/python scripts/start_local.py --service-only

# 狀態及更新記錄
docker compose -f ops/overpass/compose.yaml ps
docker logs --tail 80 routeagent-overpass-live

# 重啟這一個日常使用容器，不刪資料
docker compose -f ops/overpass/compose.yaml restart

# 手動停止；下次由啟動器恢復
docker compose -f ops/overpass/compose.yaml stop
```

不要執行 `down -v`。停用／重建前保留資料卷。若上游長時間不可用，應查看更新日誌與頁面的資料日期；不要靜默切回擁塞的公共服務或把空結果當作沒有門店。

提供方說明：[OSM France 區域資料](https://download.openstreetmap.fr/extracts/asia/)、[原生 Docker 映像及更新設定](https://github.com/wiktorn/Overpass-API)。
