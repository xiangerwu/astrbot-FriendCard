# 朋友卡快取排查

卡片圖片可以從當日簽到記錄重建。排查缺圖時先確認[商店時區](configuration.md)與當日記錄，再檢查圖片快取；請保留帳務資料庫。

[快取實作](../../checkin/cache.py) · [損壞圖片、並行寫入與跨日清理的回歸測試](../../tests/test_checkin_cache.py)
