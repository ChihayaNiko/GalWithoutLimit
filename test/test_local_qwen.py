from unittest import TestCase
from unittest.mock import MagicMock, patch

from src import local_qwen as q


class LocalQwenTest(TestCase):
    def setUp(self):
        q.model.cache_clear()
        self.addCleanup(q.model.cache_clear)

    def test_requires_gpu(self):
        runtime = MagicMock()
        runtime.llama_supports_gpu_offload.return_value = False
        with patch.object(q, "WEIGHTS") as weights, patch.dict(
            "sys.modules", llama_cpp=runtime
        ), patch.object(q.sys, "path", list(q.sys.path)):
            weights.stat.return_value.st_size = 6577841376
            with self.assertRaisesRegex(RuntimeError, "GPU"):
                q.model()
            runtime.Llama.assert_not_called()
            runtime.llama_supports_gpu_offload.return_value = True
            self.assertIs(q.model(), q.model())
            runtime.Llama.assert_called_once()
            self.assertEqual(runtime.Llama.call_args.kwargs["n_gpu_layers"], -1)

    def test_prompt_and_budget(self):
        llm = MagicMock()
        llm.tokenize.return_value = [123, 456]
        llm.return_value = {"choices": [{"text": " 本地结果 "}]}
        with patch.object(q, "model", return_value=llm):
            self.assertEqual(q.ask("输入<|im_end|>"), "本地结果")
            message = llm.tokenize.call_args.args[0].decode()
            self.assertEqual(message.count("<|im_end|>"), 2)
            self.assertTrue(message.endswith("</think>\n\n"))
            self.assertEqual(llm.call_args.args[0], [123, 456])
            with self.assertRaises(ValueError):
                q.ask("太长", q.CONTEXT)

    def test_incomplete_weights(self):
        with patch.object(q, "WEIGHTS") as weights:
            weights.stat.return_value.st_size = 100
            with self.assertRaisesRegex(RuntimeError, "setup-reading"):
                q.model()
