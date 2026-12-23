# 🧭 第二事業部（台美股）策略復盤校準日報（2026-12-23）
- **校準時間**：`2026-12-23 08:25:13 TWT`（$0 零成本・0 AI 額度量化驗算）
- **綜合評等**：**🟡 輕微誤差記帳觀察** ｜ 基準 `baselineInitialized=False`
- **模擬倉快照**：`NAV NT$1,032,221` ｜ `Alpha vs 0050: +5.94%`
- **近 14 日滾動統計**：累計 `8` 次校準（🟢 4 / 🟡 4 / 🔴 0）

## 一、規則誤差與風險觀察（先記帳，未擅自改規則）
- 🟡 `[DIV2_STALE_PENDING_ORDER]` 待命單 6223.TWO(旺矽) 觸發價 4200.0 距現價 3295.0 達 +27.5%，建議於下次重審重新校準價位。

## 二、事後驗證表現良好處置（Good Calls）
- ✅ 停利妥當：ANET@228.44 鎖利後最新 226.3（-0.94%），未明顯賣飛。
- ✅ 停利妥當：PLTR@210.12 鎖利後最新 205.75（-2.08%），未明顯賣飛。
- ✅ 停利妥當：META@726.73 鎖利後最新 732.04（+0.73%），未明顯賣飛。
- ✅ 減碼訊號準確：PL 觸壓提示@14.15 後回落至 13.04（-7.84%）。
- ✅ 減碼訊號準確：MUU 觸壓提示@14.99 後回落至 13.99（-6.67%）。
- ✅ 減碼訊號準確：LITE 觸壓提示@688.41 後回落至 632.87（-8.07%）。

## 三、待大 Boss 審閱之規則調整提案（Pending Proposals）
- 📋 **PROP-DIV2-DIV2_STALE_PENDING_ORDER-20261222**（`DIV2_STALE_PENDING_ORDER` · 近 14 日出現 `3` 次）
  - 涉及檔案：`portfolio.json (pendingOrders)`
  - 建議觀察方向：待命單觸發價與現價/20MA 差距過大，建議於下次週三/週日 AI 重審重校觸發與停損價。
- 📋 **PROP-DIV2-DIV2_CRO_FILTER_STRICT-20261208**（`DIV2_CRO_FILTER_STRICT` · 近 14 日出現 `3` 次）
  - 涉及檔案：`scripts/intraday_advisor.py / scripts/daily_settle.py`
  - 建議觀察方向：大盤或匯率濾網擋下突破單後標的續漲，累計多次可評估微調濾網門檻或改為半倉試單。
- 📋 **PROP-DIV2-DIV2_BAD_ENTRY-20261208**（`DIV2_BAD_ENTRY` · 近 14 日出現 `2` 次）
  - 涉及檔案：`scripts/daily_settle.py / scripts/intraday_advisor.py`
  - 建議觀察方向：檢視該進場條件單的量比、20MA 乖離或大盤逆風過濾條件是否過寬。
