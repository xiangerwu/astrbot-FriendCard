# 測試與檢查

## 基本檢查

在插件目錄執行：

```bash
python -m json.tool _conf_schema.json
python -m compileall -q main.py checkin
```

## 回歸測試

以下命令以隔離環境安裝插件測試所需套件：

```bash
uv run --no-project --python 3.12 --with astrbot --with pytest --with pytest-asyncio --with aiohttp-socks==0.12.0 --with Pillow --with lunar-python --with opencc-python-reimplemented==0.1.7 --with aiofiles --with discord.py python -m pytest tests -q
```

改動簽到時，確認涵蓋首次簽到、重複簽到、白飯與 Favour Ultra 結算、自訂獎勵區間、加持後設定上限與外部總上限、商店購買與失敗處理。改動朋友卡時，檢查 PNG 透明區、三種尺寸與快取命中。改動權限或設定時，確認一般使用者與管理員路徑及 `_conf_schema.json`。

## 手動整合驗證

在隔離 AstrBot 實例中確認：

1. Favour Ultra 正常啟用時，普通使用者可簽到並查詢狀態。
2. 普通使用者可使用 Discord 商店，管理員預覽仍需權限。
3. 簽到卡按設定輸出 PNG；Favour Ultra 未就緒時不改用舊本機好感度。
4. 啟用生圖額度連動後，正確顯示通用生圖的每日限制；Embed 商店指令可用，舊主題指令未註冊。

不要將測試實例連到正式 Bot 資料目錄；兩個插件並存時只允許 friend-card 的簽到入口啟用。
