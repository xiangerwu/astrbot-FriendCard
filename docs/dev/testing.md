# 自動檢查與整合驗證

在插件目錄安裝好 uv、Python 與 Node.js 後，執行完整檢查：

```sh
uvx pre-commit run --all-files --hook-stage manual
```

此命令執行 Ruff、設定 JSON 解析、Python 編譯、管理頁 JavaScript 語法檢查及 pytest。舊插件簽到入口的整合測試另會讀取同層工作區的 `../private_plugins/astrbot_plugin_get_px/main.py`。獨立複製此倉庫時，該測試需要一併提供原始舊插件。

驗證實際服務時，在[獨立測試實例](setup.md)以一般帳號開啟 Discord 商店，用管理員帳號[預覽卡片](t2i-rendering.md)。涉及 Favour Ultra 或生圖額度時，啟用相對應的插件，對照實際入帳或當日額度。
