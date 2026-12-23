# 轻量绘图接入

1. 在 test/test_art.py 和 test/test_center_routes.py 验证默认路由、权重清单、推理参数和可选旧模型。更新 src/visual_weights.json、src/visual_models.py、src/model_center.py。仅下载 FP16 所需组件，校验摘要。
2. 在 src/art.py 接入本地标签转换和两套推理管线。播放器按次选用轻量或原模型。通过 test/art.test.mjs 验证切换后不会显示上一套的结果。
3. 更新 docs/media.md，运行 Python 全套回归、Node 测试和浏览器检查。单独记录真实权重验证范围。
