# 架構導覽

從 [AstrBot 入口](../../main.py) 追蹤指令註冊與元件組裝。[簽到流程](../../checkin/application.py) 串接帳務與朋友卡；[管理頁 API](../../checkin/manager_api.py) 供[儀表板](../../pages/dashboard/)呼叫。

切換本機與 Favour Ultra 模式前，請先確認希望沿用哪一份餘額。兩個來源各自保存好感度。首次安裝時，舊簽到需先停用；資料庫複製與備份條件見[遷移實作](../../checkin/migration.py)及[遷移測試](../../tests/test_migration_modes.py)。
