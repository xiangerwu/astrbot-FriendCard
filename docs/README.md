# 文件索引

使用者說明以根目錄的 [README](../README.md) 為入口。

## 專案

- [概覽](project/overview.md)：功能、指令與資料邊界。
- [架構](project/architecture.md)：簽到、Favour Ultra、朋友卡與商店流程。
- [設定](project/configuration.md)：設定 schema 與欄位語意。
- [快取與冪等](project/cache-and-dedupe.md)：每日簽到記錄和朋友卡快取。

## 開發

- [開發文件索引](dev/README.md)
- [指令參考](user/commands.md)
- [簽到與商店](user/checkin.md)
- [白飯工廠手冊](user/rice-factory.md)

## 推薦閱讀順序

- 使用插件：先看[指令參考](user/commands.md)，再看[簽到與商店說明](user/checkin.md)。
- 維護程式：先看[專案概覽](project/overview.md)與[架構說明](project/architecture.md)，再讀[維護規則](dev/maintenance.md)。
- 調整設定：對照 [`_conf_schema.json`](../_conf_schema.json) 與[設定說明](project/configuration.md)。
