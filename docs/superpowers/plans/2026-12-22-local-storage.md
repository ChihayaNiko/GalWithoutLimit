# 本地持久化实施计划

依据 [数据持久化设计](../../persistence.md)。沿用本机 Python、SQLite 与 GWL v1。所有验证使用临时目录，保留现有游戏目录及旧浏览器值。

- [x] src/storage.py 与 src/worldlines.py：用 test/test_storage.py 建立旧库、异常迁移、分支独立及备份恢复测试，再实现版本闸门、共享日志和独立恢复目录。
- [x] src/game_library.py：先测旧目录、重定位及扫描不完整，再实现持久身份和保守同步。
- [x] src/reading.py、src/play.py 与网页：先测跨版本游标、请求去重、路线和草稿，再接入播放器及编辑器。
- [x] src/evolution.py 与世界线：先对照完整回放，再接入可丢弃的记忆检查点及跨库清理。
- [x] 验收 GWL 兼容、断电回滚、浏览器恢复、分支成本与全量测试。GWL 解析与救援遵循同一工作区的独立开发。
