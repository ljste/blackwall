"""Regression checks for package replay and sampled display evidence."""
import json
import sys
import unittest
from hashlib import sha512
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory

if sys.version_info < (3, 14) or find_spec("PIL") is None:
    raise unittest.SkipTest("Plugin replay requires Python 3.14+ and Pillow")

from compression import zstd
from PIL import Image

from tools.plugin_replay.frames import compare_steps, difference, scrolled, visible
from tools.plugin_replay.host import Trace
from tools.plugin_replay.package import END_TAG, FILE_TAG, HEADER, Plugin, unmask
from tools.plugin_replay.scenario import Fault, Scenario


def bundle(path: str = "dist/index.html") -> bytes:
    manifest = json.dumps({"package_id": "test.plugin", "version": "1", "entrypoint": "index.html"}).encode()
    body = HEADER.pack(b"EHPK", 1, 1, 20, 2, 0)
    for name, text, compressed in [("app.json", manifest, True), (path, b"<html></html>", False)]:
        data = zstd.compress(text) if compressed else text
        body += pack("<IIIBBH", FILE_TAG, len(data), len(text), int(compressed), 183, len(name))
        body += unmask(name.encode()) + unmask(data)
    return body + pack("<I", END_TAG) + sha512(body).digest()


class ReplayTests(unittest.TestCase):
    def test_package_assets_and_manifest_from_bytes(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ehpk"
            path.write_bytes(bundle())
            app = Plugin.load(path)
            self.assertEqual(
                (app.package_id, app.version, app.assets[app.entry]), ("test.plugin", "1", b"<html></html>")
            )
            path.write_bytes(bundle()[:-1] + bytes([bundle()[-1] ^ 1]))
            with self.assertRaisesRegex(ValueError, "digest"):
                Plugin.load(path)
            path.write_bytes(bundle("dist/../other"))
            with self.assertRaisesRegex(ValueError, "relative"):
                Plugin.load(path)

    def test_fault_consumed_by_one_matching_write(self) -> None:
        trace = Trace()
        fault = Fault("delay", "reply", 150, "textContainerUpgrade")
        trace.arm(fault)
        self.assertIsNone(trace.record({"kind": "request", "method": "rebuildPageContainer"}))
        event = {"kind": "request", "method": fault.method}
        triggered = trace.record(event)
        assert triggered is not None
        self.assertEqual(triggered["stage"], "reply")
        self.assertIsNone(trace.record(event))

    def test_opaque_and_transparent_black_render_identically(self) -> None:
        buf = BytesIO()
        Image.new("RGBA", (576, 288), (1, 255, 1, 0)).save(buf, format="PNG")
        self.assertIsNone(visible(buf.getvalue()).getbbox())

    def test_scroll_checks_direction_and_real_content(self) -> None:
        before = Image.new("RGB", (8, 12))
        before.putpixel((2, 5), (0, 255, 0))
        after = Image.new("RGB", before.size)
        after.putpixel((2, 2), (0, 255, 0))
        region = (0, 0, 8, 12)
        self.assertTrue(scrolled(before, after, region, -3))
        self.assertFalse(scrolled(before, after, region, 3))
        self.assertFalse(scrolled(before, before, region, -3))
        self.assertFalse(scrolled(after, after, (4, 0, 8, 12), -3))
        self.assertEqual(difference(before, after, region), 2)

    def test_transient_difference_survives_equal_final_frames(self) -> None:
        step = {
            "name": "Swipe",
            "before": "0",
            "checks": {"advanced": True},
            "samples": [{"ms": 10, "frame": "0"}, {"ms": 80, "frame": "bounce"}, {"ms": 300, "frame": "1"}],
        }
        other = {
            **step,
            "samples": [{"ms": 9, "frame": "0"}, {"ms": 82, "frame": "0"}, {"ms": 299, "frame": "1"}],
        }
        result = compare_steps({"steps": [step]}, {"steps": [other]})[0]
        self.assertFalse(result["settled"])
        self.assertEqual(result["first_sample_difference"]["baseline"]["ms"], 80)
        self.assertEqual(compare_steps({"steps": [step]}, {"steps": [step]}), [])

    def test_every_prefix_is_replayed_and_invalid_checks_are_rejected(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.json"
            spec = {
                "name": "Test",
                "regions": {"body": [2, 4, 10, 20]},
                "steps": [{"name": "Change", "gestures": ["up", "down"], "change": "body"}],
            }
            path.write_text(json.dumps(spec))
            steps = Scenario.load(path).steps
            self.assertEqual([s.gesture for s in steps], ["up", "down"])
            self.assertEqual([s.change for s in steps], [None, "body"])
            spec["steps"][0]["shift_y"] = 20
            path.write_text(json.dumps(spec))
            with self.assertRaisesRegex(ValueError, "shift_y"):
                Scenario.load(path)
            spec["regions"]["body"] = [575, 0, 2, 10]
            path.write_text(json.dumps(spec))
            with self.assertRaisesRegex(ValueError, "outside"):
                Scenario.load(path)
