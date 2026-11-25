# 朋友卡

目前版本：**v0.5.2**。每日簽到、三頁按鈕商店與通用時區管理。

![小鯨魚朋友卡](assets/intro.png)

<img src="logo.png" width="112" alt="朋友卡圖示">

`astrbot_plugin_friend_card` 是一個只保留每日簽到、朋友卡與簽到商店的 AstrBot 本機插件。好感度可選「自己」或「搭配其他插件」（目前支援 Favour Ultra）；白飯與簽到記錄由本插件管理。

本插件使用獨立資料目錄。首次載入且新資料庫不存在時，會在舊插件簽到已關閉的前提下複製原資料庫，保留原庫及 `checkin.before-migration.sqlite3` 備份。舊插件可繼續提供 Pixiv，但其簽到指令必須停用，避免重複發獎。

簽到支援 aiocqhttp 與 Discord；三頁按鈕商店使用 Discord。已以 AstrBot 4.29.4 驗證原生按鈕事件與 Embed 發送。

倉庫：[astrbot-FriendCard](https://github.com/xiangerwu/astrbot-FriendCard)。既有朋友卡資料庫建立後，可解除安裝 get_px；簽到、白飯及外部 Favour 主資料仍各自保留。

## 專屬管理頁

在 AstrBot「插件」找到「朋友卡」，開啟「朋友卡管理」（dashboard）。頁面直接內嵌於 AstrBot，沿用登入權限，支援明暗主題與手機版。

- 查看簽到總覽、最近 200 筆紀錄及成員資料；成員白飯與紀錄可排序，不顯示全體白飯總額。
- 增加／扣除白飯，保留交易紀錄；重送相同操作不重複扣款。
- 在通用設定管理時區（預設台北時間），調整簽到設定、好感度來源；儲存後只重載朋友卡插件。
- 設定白飯換好感度的價格、增加量與上架開關。預設不上架，預填 100 白飯換 0.10 好感；Discord 使用 `/商店 好感` 購買，普通成員可使用。這是額外購買，不改變每日簽到獎勵上限。
- 上傳背景商品草稿並保存名稱與預定價格。背景購買、上架及套用尚未開放；圖片不會改動現有卡片。

背景支援 PNG／JPEG／WebP，最多 5 MB、2000 萬像素。原圖存於插件資料目錄 `background_drafts/`。管理頁「下載資料備份」包含簽到與管理表資料，不含背景圖片或外部 Favour 資料庫。

## 使用

搭配 Favour Ultra 時需先啟用它；選擇「自己」時可獨立使用。

一般使用者可使用：

| 指令 | 作用 |
| --- | --- |
| `/签到` 或 `/簽到` | 每日簽到並傳送朋友卡；也可直接傳送純文字「签到」。 |
| `/签到状态` 或 `/簽到狀態` | 查看簽到狀態、白飯與目前來源的好感度朋友卡。 |
| `/商店` | 開啟 Discord 三頁商店，使用按鈕切頁與購買。 |

上述簽到、狀態及 Discord 商店指令對一般使用者開放。管理指令要求 AstrBot 管理員權限，完整列表見[指令參考](docs/user/commands.md)。

每天首次簽到發放白飯和 **0.05–0.50** 的基礎好感度。加持可以增加當日獎勵，但最終增量不超過 **0.50**，且受 Favour Ultra 自身上限約束。Favour Ultra 不可用時不會回退到本機舊好感度。

## 朋友卡

卡片以 PNG 普通圖片傳送。`省流量` 為 **2500 × 945**：左側卡片為 **1500 × 945**，右側 **1000 px** 為透明留白。`清晰` 為 **3250 × 1228**，`極致` 為 **4500 × 1701**；三檔均縮放同一版式，圓角外保持透明。

卡片使用插件內建橫幅，也可指定本機背景圖片，並可選擇顯示使用者頭像。問候預設使用本地文案，也支援一言 API 和 AstrBot 文字模型；遠端或模型失敗時回退本地文案。

## Discord Embed 商店

- `/商店`：顯示 Embed 商品目錄與自己的白飯。
- `/商店 好感`：購買一份好感度，價格與增加量由管理頁設定（預填 100 白飯／0.10 好感）。
- `/商店 生圖 2`：購買 2 張通用生圖額度（預設每張 75 白飯、每日最多買 10 張）。省略張數使用設定的預設值。
- `/簽到商店`、`/签到商店` 也是入口別名。背景僅保留商品草稿，尚未開放購買。

商店分為「好感度／生圖額度／卡片背景」三頁，分類按鈕在同一則訊息切頁。點擊購買按鈕直接買一份好感度或一張生圖額度，按鈕購買收據僅本人可見；也可沿用上述指令。每個商店僅限開啟者操作，按鈕沿用 AstrBot 原生事件與使用者攔截流程。先簽到建立朋友卡資料再購買。上架開關在管理頁設定；商品價格或內容更新後，舊按鈕會先刷新頁面，不直接扣款。

卡片背景採分階段設計、分階段開放；目前第三頁為「準備中」，保留管理頁草稿，具體階段與商品另行確認後實作。

白飯扣款與好感度入帳共用交易；生圖額度權益也直接保存在同一筆 SQLite 交易，重送同一則訊息或同一筆按鈕互動不會重複扣款；另一次點擊是新購買。好感度依「自己／Favour Ultra」設定結算，仍受外部上限限制；每日簽到的 0.05～0.50 上限不變。

生圖額度連動 `astrbot_plugin_image_generation` v1.8.5 與現有個人額度補丁（`get_usage_scope`、`usage_scope`），按使用者跨頻道共用；只在通用時區當日有效。保留原始使用量、黑名單、白名單、管理員豁免、冷卻與預留額度規則；無限額成員不扣款購買。生成失敗沿用對方釋放預留機制。朋友卡須保持載入，才能套用購買的額度；重載會重新連接，跨日自動到期。舊 `checkin_omnidraw` 設定鍵僅為保留既有設定，實際不連接萬象畫卷。

管理頁「通用設定」可設定 `checkin_shop_timezone`（IANA 時區），預設 `Asia/Taipei`。簽到、連動中的通用生圖基本額度、加購額度及每日購買上限統一於此時區午夜換日。修改時區會立即調整日期基準，既有交易不搬移；建議當日交易前設定。

## 設定

| 設定 | 作用 |
| --- | --- |
| `general.checkin_shop_timezone` | 通用時區，預設 `Asia/Taipei`；簽到與額度於午夜換日。 |
| `checkin_affection_source` | 自己／搭配其他插件；兩種餘額分開，切換不自動同步。 |
| `checkin_affection_plugin` | 目前支援 Favour Ultra。 |
| `checkin_enabled` | 啟用簽到。 |
| `checkin_bot_name` | 卡片角色名稱。 |
| `checkin_card_quality_tier` | `省流量`、`清晰`、`极致` 三檔輸出尺寸。 |
| `checkin_avatar_enabled` | 是否嘗試顯示使用者頭像。 |
| `checkin_greeting_mode` | `local`、`hitokoto` 或 `ai`。 |
| `checkin_hitokoto_categories` | 一言 API 的分類範圍。 |
| `checkin_hitokoto_timeout` | 一言 API 請求逾時。 |
| `checkin_ai_greeting_provider_id` | 可選的問候文字模型。 |
| `checkin_ai_greeting_prompt` | AI 問候提示詞。 |
| `checkin_ai_greeting_timeout` | AI 問候逾時。 |
| `checkin_custom_background` | 可選本機卡片背景路徑。 |
| `checkin_theme_cost` | 非預設主題價格。 |
| `checkin_omnidraw_link_enabled` | 是否連接通用生圖的每日額度狀態（沿用舊設定鍵）。 |
| `checkin_omnidraw_quota_cost` | 生圖額度單價。 |
| `checkin_omnidraw_quota_default` | 購買額度時的預設張數。 |
| `checkin_omnidraw_quota_daily_max` | 每日購買上限，`0` 表示不限。 |
| `network_proxy_url` | 可選插件請求代理。 |
| `request_timeout` | 頭像請求逾時。 |

欄位預設值和限制見 [`_conf_schema.json`](./_conf_schema.json) 與[設定說明](docs/project/configuration.md)。

## 文件

- [指令參考](docs/user/commands.md)
- [簽到與商店說明](docs/user/checkin.md)
- [專案概覽](docs/project/overview.md)
- [架構說明](docs/project/architecture.md)
- [設定說明](docs/project/configuration.md)
- [開發與驗證](docs/dev/README.md)
- [更新日誌](CHANGELOG.md)

## 來源與授權

本插件以 [astrbot_plugin_get_px](https://github.com/shitianyaa/astrbot_plugin_get_px) 的簽到與商店程式碼為基礎裁剪而成。原作者與授權資訊見倉庫中的 [`LICENSE`](./LICENSE)。
