# 維護規則

本文件記錄目前 `astrbot_plugin_friend_card` 的維護約定。業務細節放在 `docs/project/` 或 `docs/user/`，不要堆入 `AGENTS.md`。

## 範圍與文件同步

- 插件只維護簽到、朋友卡與簽到商店。
- 指令、權限、設定、獎勵、卡片或資料格式改變時，同步更新 README 與對應文件。
- `_conf_schema.json` 是設定來源；更新欄位時同步 `README.md` 和 [`configuration.md`](../project/configuration.md)。
- 更新資料格式或 SQLite schema 時，在 CHANGELOG 說明影響與相容方式。

## 模組邊界

- `main.py` 負責 AstrBot 生命週期、指令註冊、設定讀取與元件裝配。
- `checkin/` 負責簽到、商店、朋友卡、問候與 Favour Ultra 整合。
- 保持實作最小化，不新增未要求的功能或抽象。

## 權限與好感度

- 一般使用者可使用簽到、簽到狀態與 Discord 商店；管理員預覽仍需 AstrBot 管理員權限。
- 好感度可選「自己」或「搭配其他插件」（目前支援 Favour Ultra）；外部模式失敗時不得偷偷切換來源。
- 簽到白飯與好感度可設定最低／最高值，預設 50–100 白飯、0.05–0.50 好感度；含連續簽到與加持的最終獎勵不得超過設定上限。Favour 總上限可降低實際入帳，卡片以紀錄的實際入帳值為準。
- 簽到唯一記錄與 Favour Ultra 更新必須維持原子性；重複簽到不得重複發獎。

## 資料與卡片

- 執行資料使用 `StarTools.get_data_dir("astrbot_plugin_friend_card")`；不要在插件目錄建立執行態資料。
- 本 fork 有獨立插件識別；首次複製舊資料前須先停用舊簽到，保留原始資料庫與備份。
- SQLite schema 變更須有遷移與備份，不要在啟動時刪除或重建資料庫。
- Discord 卡片以 PNG 附件放入 Embed 主圖，其他平台以普通圖片傳送；兩面各 1500×945，正反面並排，中間 80 px 透明間距，完整畫布 3080×945。清晰與極致檔位沿用同一版型縮放。
- 模板與字型資源需自包含；卡片外的圓角區域保持透明。

## 日誌與依賴

- 使用 `from astrbot.api import logger`，不加入 Python `logging` 回退，也不吞掉未知例外。
- `requirements.txt` 只保留簽到流程實際使用的套件。新增依賴前先確認標準庫或現有套件無法解決。
- 保持外部輸入與本機背景路徑的驗證，勿在日誌寫入敏感設定。

## 驗證與交付

- 依 [`testing.md`](./testing.md) 執行與改動相關的檢查；未實際執行的檢查不得描述為已通過。
- 確認指令、權限、設定 schema、README、使用文件和 CHANGELOG 彼此一致。
- 未獲明確授權，不提交、不推送、不部署，也不操作正式 Bot 資料。
