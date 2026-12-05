# 設定說明

`_conf_schema.json` 是唯一設定欄位來源。本機副本只保留簽到、朋友卡、商店與相關執行設定。

## 簽到設定（`checkin_basic`）

| 欄位 | 類型 | 預設值 | 說明 |
| --- | --- | --- | --- |
| `checkin_enabled` | bool | `true` | 啟用簽到與狀態指令。 |
| `checkin_bot_name` | string | `小鯨魚` | 朋友卡顯示的角色名稱。 |
| `checkin_card_quality_tier` | enum | `省流量` | `省流量` 輸出 3080×945；`清晰` 輸出 4004×1229；`极致` 輸出 5544×1701。三檔使用同一版型並縮放。 |
| `checkin_avatar_enabled` | bool | `true` | 嘗試下載並顯示使用者頭像；失敗時使用內建佔位圖。 |
| `checkin_greeting_mode` | enum | `local` | 可選 `local`、`hitokoto`、`ai`；遠端或模型失敗後回退本地文案。 |
| `checkin_hitokoto_categories` | list | `["全部"]` | 一言 API 可使用的繁體分類；既有簡體值仍對應相同 API 分類。 |
| `checkin_hitokoto_timeout` | float | `5.0` | 一言請求逾時，範圍 1–15 秒。 |
| `checkin_ai_greeting_provider_id` | string | 空 | 可選的專用文字模型；留空時嘗試目前會話模型。 |
| `checkin_ai_greeting_prompt` | text | 見 schema | 設定 AI 問候角色與語氣。插件會追加資料邊界和輸出要求。 |
| `checkin_ai_greeting_timeout` | float | `8.0` | 模型問候逾時，範圍 1–30 秒。 |
| `checkin_custom_background` | string | 空 | 可選的本機背景路徑；留空使用隨插件提供的橫幅。 |

朋友卡本體為 1500×945，正反面並排，中間 80 px 透明間距，完整畫布 3080×945，省流量尺寸為 3080×945。清晰與 `极致` 依同一模板放大；圓角外保持透明。

## 商店設定（`checkin_shop`）

| 欄位 | 類型 | 預設值 | 說明 |
| --- | --- | --- | --- |
| `checkin_theme_cost` | int | `1500` | 非預設主題價格，單位為白飯，範圍 0–5000；0 表示免費，預設主題一律免費。 |

加持價格固定為 1 天 200、3 天 500、7 天 1000 白飯。主題購買記錄保留，文字商店與主題指令已撤下，但目前朋友卡對所有主題使用同一固定版型。

## 生圖額度連動（`checkin_omnidraw`）

| 欄位 | 類型 | 預設值 | 說明 |
| --- | --- | --- | --- |
| `checkin_omnidraw_link_enabled` | bool | `false` | 開放通用生圖個人額度購買；保留舊鍵名。 |
| `checkin_omnidraw_quota_cost` | int | `75` | 每張生圖額度價格，單位為白飯，範圍 0–300；0 表示免費。 |
| `checkin_omnidraw_quota_default` | int | `1` | 保留舊設定鍵，範圍 1–50；目前按鈕每次購買一張。 |
| `checkin_omnidraw_quota_daily_max` | int | `10` | 每日商店購買上限，範圍 0–30；0 表示不限。 |

連動預設關閉；開啟後 Discord 私人商店的生圖按鈕可購買當日個人額度。必須有相容的通用生圖及個人額度補丁。額度與扣款共用交易，保留原生使用量及限制規則；不會自動發圖。

## 執行參數（`runtime`）

| 欄位 | 類型 | 預設值 | 說明 |
| --- | --- | --- | --- |
| `network_proxy_url` | string | 空 | 可選代理，支援 `http://`、`socks5://`、`socks5h://`；留空直連。用於頭像、一言與節假日資料等插件請求。 |
| `request_timeout` | float | `30.0` | 頭像請求逾時，範圍 5–120 秒。 |

## 獨立插件識別

本插件資料目錄與 get_px 分離。首次啟動在新庫不存在且舊簽到已關閉時複製原庫並保留備份；已存在的新庫不覆寫。設定另由部署流程搬移保留欄位。舊插件可提供 Pixiv，但簽到入口須停用。

## 好感度來源

`checkin_affection_source` 可選「自己」或「搭配其他插件」，預設後者。`checkin_affection_plugin` 目前支援 Favour Ultra。獨立模式以本機 affection 欄位為準；搭配模式讀寫外部主資料。兩者餘額分開，切換不會自動同步。兩種模式共用簽到區間；加持後仍受設定最高值限制。

## 管理頁與好感度商品

`pages/dashboard` 是 AstrBot 內嵌朋友卡管理頁。設定保存會驗證 schema 並只重載本插件。

- `checkin_affection_product_enabled`：上架開關，預設 false。
- `checkin_affection_price`：每份白飯價格，預設 200，範圍 1–1,000,000。
- 每份固定增加 1 點。依簽到時區，每人每日限買 20 點，購買後好感度不得超過 300 點。每點售價依購買前好感度計：150 以下依設定（預設 200 白飯），超過 150 收 1,000，200 起收 1,500，250 起收 3,000。

購買使用當前好感度來源，扣款、加分、交易紀錄一起結算；Favour 上限容納不下整份商品時整筆回滾。背景商品目前僅草稿，上傳與價格均不會自動啟用販售。

Discord Embed 商店已開放好感度及生圖額度私人按鈕購買；舊主題指令與背景販售仍未開放。

## 通用時區

`general.checkin_shop_timezone` 為 IANA 時區字串，預設 `Asia/Taipei`；管理頁通用設定可修改，無效時區會拒絕儲存。連動中的通用生圖基本額度、加購額度及商店每日購買上限共用該時區的午夜。朋友卡卸載時還原通用生圖原日期函式。變更立即生效，不搬移舊交易日期，建議當日交易前設定。簽到、簽到狀態與卡片快取日期也使用此時區。

## 簽到隨機區間

`checkin_basic` 中的 `checkin_rice_min`／`checkin_rice_max` 預設 50／100，接受 0～1,000,000 的整數；`checkin_affection_min`／`checkin_affection_max` 預設 0.05／0.50，接受 0～1000、最多兩位小數。最低值不得大於最高值；相等表示固定獎勵。連續簽到與加持不突破區間上限。Favour 總好感度上限仍生效，卡片顯示實際入帳量。修改不重算已簽到的紀錄，商店另維持 200 白飯換 +1 好感度。
