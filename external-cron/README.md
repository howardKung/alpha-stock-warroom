# 外部準點觸發器（$0 零成本根治 GitHub Actions 排程延遲）

GitHub Actions 免費版 `on: schedule` 在高峰時段常延遲 2.5～6 小時，且盤中 20 分鐘排程容易丟包。  
以下提供三種 **$0 零額外成本** 方案，皆可秒級準點呼叫 GitHub `workflow_dispatch` API：

1. **現有 Contabo / Linux VPS（最推薦，2 分鐘完成、免註冊任何第三方）**
2. **Cloudflare Workers 免費版（無 VPS 時首選，3 分鐘完成）**
3. **cron-job.org（純網頁 GUI 備選）**

---

## 🖥️ 方案 1：現有 Contabo / Linux VPS（2 分鐘搞定，零第三方依賴）

腳本內建強制以 `TZ=Asia/Taipei` 計算台灣時間，**無論你的 Contabo VPS 預設時區是 UTC 還是德國 CET，都能 100% 準點不跑偏**，且只佔用 `crontab` 一行。

### Step 1：取得最小權限 GitHub PAT（同下方 Step 1，只開 `Actions: Read and write`）

### Step 2：SSH 進 Contabo VPS 貼上這 4 行指令即可上線
```bash
mkdir -p ~/alpha-cron && curl -fsSL https://raw.githubusercontent.com/howardKung/alpha-stock-warroom/main/external-cron/vps-cron/alpha_cron.sh -o ~/alpha-cron/alpha_cron.sh && chmod +x ~/alpha-cron/alpha_cron.sh

# 寫入 GitHub PAT（請把 YOUR_GITHUB_PAT 換成你的 github_pat_...，權限自動鎖 600）
printf 'GH_PAT=%s\n' 'YOUR_GITHUB_PAT' > ~/.alpha_cron.env && chmod 600 ~/.alpha_cron.env

# 測試 Token 與 GitHub API 連線（不會洗版 Telegram）
~/alpha-cron/alpha_cron.sh check

# 寫入每 5 分鐘精準計時器（保留你原有的 crontab 不覆蓋）
(crontab -l 2>/dev/null | grep -v 'alpha_cron.sh'; echo '*/5 * * * * $HOME/alpha-cron/alpha_cron.sh tick >> $HOME/alpha-cron/cron.log 2>&1') | crontab -
```
完成後可隨時用 `tail -f ~/alpha-cron/cron.log` 查看準點觸發紀錄！

---

## 🚀 方案 2：Cloudflare Workers（3 分鐘完成、無 VPS 首選）

### Step 1：建立最小權限 GitHub Fine-Grained PAT（1 分鐘）
1. 前往 GitHub：**Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**
2. **Repository access**：選擇 `Only select repositories`，勾選以下 2 個倉庫：
   - `howardKung/alpha-stock-warroom`
   - `howardKung/project-lifeblood-rpg-office`
3. **Repository permissions**：只開 **`Actions` → `Read and write`**（其餘全不開）。
4. 按 **Generate token** 並複製（`github_pat_...`）。

### Step 2：貼上 Worker 程式碼並綁定 Secret（1 分鐘）
1. 登入 [Cloudflare Dashboard](https://dash.cloudflare.com/)（免費註冊，免綁信用卡）→ 左側 **Workers & Pages → Create → Create Worker**。
2. 命名為 `antigravity-alpha-cron` → 點 **Deploy** → 點 **Edit code**。
3. 將 [`cloudflare-worker/worker.js`](./cloudflare-worker/worker.js) 完整內容全選貼上覆蓋 → 按右上角 **Deploy**。
4. 回到 Worker 頁面 → **Settings → Variables and Secrets → Add**：
   - Type：`Secret`
   - Variable name：`GH_PAT`
   - Value：貼上 Step 1 的 `github_pat_...` → **Deploy**。

### Step 3：開啟 5 分鐘精準計時器（30 秒）
1. 在同一個 Worker 頁面 → **Settings → Trigger Events → Cron Triggers → Add Cron Trigger**。
2. 輸入：`*/5 * * * *` → 按 **Add Trigger**。
3. 打開 Worker 網址（例如 `https://antigravity-alpha-cron.<你的帳號>.workers.dev`），看到 `"patConfigured": true` 與完整台灣時間排程表即大功告成！

---

## 📅 完整準點觸發時刻表（全部對齊台灣時間 UTC+8）

| 台灣時間 | 星期 | 目標倉庫 / Workflow | 傳入參數 (`inputs`) | 用途 |
| :--- | :--- | :--- | :--- | :--- |
| **08:15** | 週一～週五 | `alpha-stock-warroom` / `daily_nav_settlement.yml` | `mode: pre_tw`, `trigger_source: external_cron` | 台股盤前獨立早報 |
| **08:20** | 週一～週五 | `project-lifeblood-rpg-office` / `daily_office_sync.yml` | `slot: am`, `trigger_source: external_cron` | RPG 辦公室早報打卡同步 |
| **09:00～13:20 (每20m)** | 週一～週五 | `alpha-stock-warroom` / `intraday_sniper_radar.yml` | `trigger_source: auto_20m` | 台股盤中 20m 撮合與雷達 |
| **13:50** | 週一～週五 | `alpha-stock-warroom` / `daily_nav_settlement.yml` | `mode: post_tw`, `trigger_source: external_cron` | 台股盤後獨立結算專報 |
| **13:55** | 週一～週五 | `project-lifeblood-rpg-office` / `daily_office_sync.yml` | `slot: tw`, `trigger_source: external_cron` | RPG 辦公室台股盤後同步 |
| **21:00** | 週一～週五 | `alpha-stock-warroom` / `daily_nav_settlement.yml` | `mode: pre_us`, `trigger_source: external_cron` | 美股盤前獨立戰略專報 |
| **22:40～05:00 (每20m)** | 週一晚～週六晨 | `alpha-stock-warroom` / `intraday_sniper_radar.yml` | `trigger_source: auto_20m` | 美股冬令盤中 20m 盯盤 |
| **05:30** | 週二～週六 | `alpha-stock-warroom` / `daily_nav_settlement.yml` | `mode: post_us`, `trigger_source: external_cron` | 美股盤後暨全日總結算 |
| **05:35** | 週二～週六 | `project-lifeblood-rpg-office` / `daily_office_sync.yml` | `slot: us`, `trigger_source: external_cron` | RPG 辦公室美股盤後同步 |

---

## 🔄 備選方案：cron-job.org（免貼程式碼，純網頁介面）

若偏好使用 [cron-job.org](https://cron-job.org/)（完全免費），請將時區設為 `Asia/Taipei`，所有工作皆使用 **POST** 方法與相同 Headers：

- `Authorization`: `Bearer <你的 GH_PAT>`
- `Accept`: `application/vnd.github+json`
- `X-GitHub-Api-Version`: `2022-11-28`
- `Content-Type`: `application/json`

Endpoint 格式：
`https://api.github.com/repos/howardKung/<REPO>/actions/workflows/<WORKFLOW>/dispatches`

| 工作名稱 | 時區排程 (`Asia/Taipei`) | Repo / Workflow | JSON Request Body |
| :--- | :--- | :--- | :--- |
| 台股盤前 | `15 8 * * 1-5` | `alpha-stock-warroom` / `daily_nav_settlement.yml` | `{"ref":"main","inputs":{"mode":"pre_tw","trigger_source":"external_cron"}}` |
| 台股盤後 | `50 13 * * 1-5` | `alpha-stock-warroom` / `daily_nav_settlement.yml` | `{"ref":"main","inputs":{"mode":"post_tw","trigger_source":"external_cron"}}` |
| 美股盤前 | `0 21 * * 1-5` | `alpha-stock-warroom` / `daily_nav_settlement.yml` | `{"ref":"main","inputs":{"mode":"pre_us","trigger_source":"external_cron"}}` |
| 美股盤後 | `30 5 * * 2-6` | `alpha-stock-warroom` / `daily_nav_settlement.yml` | `{"ref":"main","inputs":{"mode":"post_us","trigger_source":"external_cron"}}` |
| 台股20m | `0,20,40 9-12 * * 1-5`（另加 `0,20 13 * * 1-5`） | `alpha-stock-warroom` / `intraday_sniper_radar.yml` | `{"ref":"main","inputs":{"trigger_source":"auto_20m"}}` |
| 美股20m | `40 22 * * 1-5`、`0,20,40 23 * * 1-5`、`0,20,40 0-4 * * 2-6`、`0 5 * * 2-6` | `alpha-stock-warroom` / `intraday_sniper_radar.yml` | `{"ref":"main","inputs":{"trigger_source":"auto_20m"}}` |
| 辦公室早/台/美同步 | `20 8 * * 1-5` / `55 13 * * 1-5` / `35 5 * * 2-6` | `project-lifeblood-rpg-office` / `daily_office_sync.yml` | `{"ref":"main","inputs":{"slot":"am","trigger_source":"external_cron"}}`（依序換 `tw` / `us`） |
