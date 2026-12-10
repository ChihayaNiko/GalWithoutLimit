# ainovel-cli

来源 https://github.com/voocel/ainovel-cli/tree/25bd75ccf9a413c86d8ee853a6406ff7914d7b51

Apache-2.0 许可证保留在 `ainovel/LICENSE`。GalWithoutLimit 对启动入口增加了可选的 `GALWITHOUTLIMIT_AINOVEL_CONFIG`，供 Python 传入单独的运行配置。规划、正文生成、连续性检查和评审仍由上游实现执行。

集成启动时通过 `GALWITHOUTLIMIT_AINOVEL_SKILLS` 加载四个角色的补充指令，并启用 DeepSeek 调用熔断。调度、模型适配协议和存档格式沿用上游。
