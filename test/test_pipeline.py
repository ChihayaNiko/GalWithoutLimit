import unittest

from server import FIXTURE
from src.demo import DemoAgents, EXAMPLES
from src.pipeline import generate_scene


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.demo = DemoAgents()
        self.instruction = EXAMPLES[1]["instruction"]
        self.intent = self.demo.interpret({"instruction": self.instruction})
        self.draft = self.demo.write({"intent": self.intent})

    def test_offline_illustrations(self):
        for example, asset in zip(EXAMPLES, ("waiting-room", "platform", "waiting-room")):
            with self.subTest(asset=asset):
                result = generate_scene(self.demo, FIXTURE, example["instruction"])
                self.assertEqual(result["status"], "approved")
                self.assertEqual(result["scene"]["asset"]["id"], asset)

    def test_unknown_asset_is_blocked(self):
        self.demo.write = lambda context: {**self.draft, "assetId": "unknown"}
        result = generate_scene(self.demo, FIXTURE, self.instruction)
        self.assertEqual(result["status"], "rejected")
        self.assertIsNone(result["scene"])
        self.assertEqual([entry["issues"][0]["type"] for entry in result["attempts"]], ["asset", "asset"])

    def test_no_illustration_is_valid(self):
        self.demo.write = lambda context: {**self.draft, "assetId": None}
        self.demo.audit = lambda context: []
        result = generate_scene(self.demo, FIXTURE, self.instruction)
        self.assertEqual(result["status"], "approved")
        self.assertIsNone(result["scene"]["asset"])

