# 開發環境與本機除錯

## 前置條件

- Python 3.10 或更新版本
- AstrBot 本機開發環境
- Favour Ultra 已安裝並啟用，才能驗證好感度整合

需要的 Python 套件列於 [`requirements.txt`](../../requirements.txt)。朋友卡透過 AstrBot 的 HTML 轉圖片服務渲染；相關畫布約定見 [`t2i-rendering.md`](./t2i-rendering.md)。

## 本機插件位置

AstrBot 插件目錄通常位於：

```text
AstrBot/data/plugins/astrbot_plugin_friend_card
```

外掛執行資料由 `StarTools.get_data_dir("astrbot_plugin_friend_card")` 提供，不要把執行資料寫回原始碼目錄。

## 本機整合驗證

從獨立的 AstrBot 測試環境啟動框架並載入本插件，再驗證 `/签到`、`/签到状态` 與管理員商店流程。不要把測試插件指向正式 Bot 的資料目錄。

Favour Ultra 與本插件都會保存簽到相關資料。此 fork 使用新插件識別，不遷移原 `astrbot_plugin_get_px` 資料；不要同時啟用兩個插件，以免重複簽到。

## 主要目錄

```text
checkin/    # 簽到、Favour Ultra、朋友卡與商店
assets/     # 內建卡片資源
templates/  # 朋友卡 HTML 模板
tests/      # 簽到與商店回歸測試
docs/       # 使用與維護文件
```

入口與資料流程見 [`../project/architecture.md`](../project/architecture.md)。
