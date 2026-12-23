"""Optional offline test. Run explicitly with python -m test.render_smoke."""

import base64
import time
from unittest import TestCase, main

from src import visual, visual_models
from test import test_stage_media


class RenderSmoke(TestCase):
    def test_light_pipelines(self):
        for name in visual_models.LIGHT:
            folder = visual_models.ROOT / name
            self.assertTrue(
                all((folder / f).is_file() for f in visual_models.FILES[name]),
                "请先在模型中心安装 " + visual_models.REPOS[name],
            )
            self.addCleanup(visual_models.unload, name)
        fixture = test_stage_media.StageMedia("test_side")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        stage = fixture.p.results["presentation-director"]
        stage.update(time="早晨", weather="晴")

        def render(op):
            ref = fixture.create()
            self.addCleanup(lambda: fixture.call("play-close", **ref))

            def request(start):
                return fixture.call(
                    "play-image", **ref, back=0, line=1, operation=op, start=start
                )

            result = request(True)
            deadline = time.monotonic() + 600
            while result["state"] == "running" and time.monotonic() < deadline:
                time.sleep(0.75)
                result = request(False)
            self.assertEqual(result["state"], "ready", result.get("message"))
            self.assertEqual(request(False)["png"], result["png"])
            raw = base64.b64decode(result["png"], validate=True)
            self.assertEqual(visual.image(raw).size, (640, 360))
            return raw

        generated = render("generate")
        (fixture.g.root / "车站.png").write_bytes(generated)
        fixture.lib.scan()
        stage.update(time="傍晚", weather="雨")
        self.assertNotEqual(render("background"), generated)
        self.assertFalse(visual_models.loaded("turbo"))
        self.assertTrue(visual_models.loaded("pix2pix"))


if __name__ == "__main__":
    main()
