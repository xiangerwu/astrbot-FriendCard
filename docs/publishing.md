# 朋友卡打包與發布

安裝識別名為 `astrbot_plugin_friend_card`。朋友卡的插件作者為 `xiangerwu`；上游程式碼的版權署名保留於 MIT 授權檔。版本在 `metadata.yaml`、`main.py`、中文 README 及版本契約測試保持一致，玩家可從 CHANGELOG 查閱變更。

1. 在朋友卡倉庫根目錄用專案測試環境執行 `python -m pytest -q tests`。確認中英文 README 的圖片和文件連結可讀。
2. 核對暫存差異，只提交這次發布的內容。從提交打包，避免工作樹中的資料庫、開發稿或憑證進入 ZIP。
3. 用 PowerShell 建立本地安裝包。檔名取自已提交的 metadata，壓縮檔內保留插件目錄與執行期資源。

```powershell
$version = ((git show HEAD:metadata.yaml | Select-String '^version:').Line -split ':',2)[1].Trim()
New-Item -ItemType Directory -Force Progress | Out-Null
git archive --format=zip --prefix=astrbot_plugin_friend_card/ --output="Progress/astrbot_plugin_friend_card-$version.zip" HEAD -- .astrbot-plugin __init__.py main.py metadata.yaml _conf_schema.json requirements.txt tw_output.py checkin pages templates assets logo.png README.md README.en.md CHANGELOG.md LICENSE docs
```

4. 檢查 ZIP 可解壓、包含根目錄圖示、卡片範本、管理頁、玩家手冊與授權。將提交推送至 GitHub。使用者可在 AstrBot WebUI 的插件頁上傳 ZIP；以倉庫網址安裝時，AstrBot 需能讀取倉庫。
5. 若要登錄 AstrBot 市場，需提供可公開讀取的倉庫並另外提交審核。Git 推送本身不會建立 GitHub Release 或市場條目。

## 發布美術

`logo.png` 是透明背景的方形人物頭像，取自原橫幅藍髮角色的造型，保留鯨魚髮夾，中英文 README 共用 `assets/intro.png`。原版人物橫幅保留在頁首。另存的玩法插畫 `assets/friend-card-release.png` 以簽到章、徽章及飯碗介紹玩法。新版圖示與玩法插畫由 ImageGen 於 2026-12-06 產生。
