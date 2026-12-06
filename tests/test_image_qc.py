import tempfile
import unittest
from pathlib import Path
from threading import Event

from PIL import Image

from app.core.dimension_composer import compose_dimensions, font
from app.core.image_engine import Cancelled, ImageEngine
from app.core.image_layout import OUTPUT_SIZE, fit_portrait
from app.core.image_qc import inspect_image, inspect_suite
from app.core.image_text_localizer import render_translations, validate_blocks
from app.core.models import TextBlock, VisionResult
from app.core.providers.image_mock import MockImageProvider
from tests.helpers import product


class ImageTests(unittest.TestCase):
    def test_blank_broken_small_and_bad_border(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.jpg"
            Image.new("RGB", (1024, 1024), "white").save(path)
            self.assertIn("blank_or_solid_image", inspect_image(path))
            Image.new("RGB", (100, 100), "red").save(path)
            self.assertIn("low_resolution", inspect_image(path))
            self.assertIn("main_border_not_white", inspect_image(path, "main"))
            path.write_text("broken", encoding="utf-8")
            self.assertEqual(inspect_image(path), ["image_decode_failed"])

    def test_mock_suite_dimensions_and_cache(self):
        class Counter(MockImageProvider):
            def __init__(self): self.calls = 0
            def generate(self, *args): self.calls += 1; return super().generate(*args)
        with tempfile.TemporaryDirectory() as tmp:
            provider = Counter(); engine = ImageEngine(provider, Path(tmp))
            p = product(); engine.run(p)
            self.assertEqual(inspect_suite(p.images), [])
            self.assertEqual(provider.calls, 2)
            engine.run(product()); self.assertEqual(provider.calls, 2)
            for path in p.images.values():
                with Image.open(path) as image: self.assertEqual(image.size, OUTPUT_SIZE)

    def test_qc_retries_once(self):
        class Flaky(MockImageProvider):
            def __init__(self): self.calls = 0
            def generate(self, p, role, source, output, prompt):
                self.calls += 1
                if self.calls == 1:
                    Image.new("RGB", (1024, 1024), "white").save(output)
                    return output
                return super().generate(p, role, source, output, prompt)
        with tempfile.TemporaryDirectory() as tmp:
            provider = Flaky(); ImageEngine(provider, Path(tmp)).run(product())
            self.assertEqual(provider.calls, 3)

    def test_retry_failure_is_terminal(self):
        class Blank(MockImageProvider):
            def __init__(self): self.calls = {}
            def generate(self, p, role, source, output, prompt):
                self.calls[role] = self.calls.get(role, 0) + 1
                Image.new("RGB", (1024, 1024), "white").save(output)
                return output
        with tempfile.TemporaryDirectory() as tmp:
            provider = Blank()
            with self.assertRaises(ValueError): ImageEngine(provider, Path(tmp)).run(product())
            self.assertEqual(provider.calls, {"main": 2, "scene": 2})

    def test_translation_locks_numbers_and_bounds(self):
        invalid = VisionResult(role="dimension_chart", blocks=[TextBlock(bbox=(5, 5, 400, 100), action="translate", source="长度25cm", translated="Длина 28 см")])
        with self.assertRaises(ValueError): validate_blocks(invalid, (1024, 1024))
        invalid.blocks[0].translated = "Длина 25 см"
        validate_blocks(invalid, (1024, 1024))
        invalid.blocks[0].translated = "Длина 25 кг"
        with self.assertRaises(ValueError): validate_blocks(invalid, (1024, 1024))
        invalid.blocks[0].translated = "Длина 25 см"
        invalid.blocks[0].bbox = (-1, 5, 400, 100)
        with self.assertRaises(ValueError): validate_blocks(invalid, (1024, 1024))

    def test_cyrillic_font_and_local_render(self):
        self.assertGreater(font(30).getlength("Размеры"), 10)
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "src.jpg", Path(tmp) / "out.jpg"
            Image.new("RGB", (1024, 1024), "#eeeeee").save(src)
            blocks = VisionResult(role="dimension_chart", blocks=[TextBlock(bbox=(10, 10, 700, 100), action="translate", source="580颗粒", translated="580 деталей"),
                TextBlock(bbox=(10, 110, 700, 200), action="drop", source="厂家直销")])
            render_translations(src, blocks, out)
            self.assertTrue(out.exists())
            with Image.open(out) as image:
                self.assertEqual(image.size, OUTPUT_SIZE)
                self.assertEqual(image.getpixel((25, 541)), (255, 255, 255))

    def test_square_outputs_are_adapted_without_stretching(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "square.jpg"
            Image.new("RGB", (1024, 1024), "#235678").save(path)
            self.assertIn("aspect_ratio_not_3_4", inspect_image(path))
            fit_portrait(path)
            with Image.open(path) as image:
                self.assertEqual(image.size, OUTPUT_SIZE)
                self.assertEqual(image.getpixel((100, 100)), (255, 255, 255))
                self.assertNotEqual(image.getpixel((864, 1152)), (255, 255, 255))
            self.assertNotIn("aspect_ratio_not_3_4", inspect_image(path))

    def test_missing_dimensions_block_composer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.jpg"
            Image.new("RGB", (1024, 1024), "white").save(path)
            with self.assertRaises(ValueError): compose_dimensions(product(length_cm=None), path, path)

    def test_suite_requires_scene_and_dimensions(self):
        self.assertEqual(set(inspect_suite({})), {"missing_main", "missing_scene", "missing_dimension"})

    def test_cancellation(self):
        event = Event(); event.set()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(Cancelled): ImageEngine(MockImageProvider(), Path(tmp), cancel=event).run(product())
