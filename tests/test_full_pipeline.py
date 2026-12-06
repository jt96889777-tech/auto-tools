import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path
from threading import Event
from unittest.mock import patch

from app.core.pipeline import Pipeline
from tests.helpers import profile
from tests.test_enricher_and_cache import FakeLLM


def source_file(root, weight="0.4kg"):
    path = root / "source.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["货号", "商品标题", "类目", "拿货价", "包装重量", "包装尺寸", "上架日期"])
        writer.writerow(["1", "亚克力收纳盒", "家居", "¥25-39", weight, "25*18*12cm", date.today()])
        writer.writerow(["2", "充电发光模型", "模型", 50, "0.4kg", "25*18*12cm", date.today()])
        writer.writerow(["3", "超大收纳盒", "家居", 50, "11kg", "25*18*12cm", date.today()])
    return path


class PipelineTests(unittest.TestCase):
    def test_offline_end_to_end_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = source_file(root)
            llm = FakeLLM()
            pipeline = Pipeline(profile(), root / "data", demo=True, llm=llm)
            products = pipeline.run(source, root / "out", "fast")
            self.assertEqual([p.status for p in products], ["review", "rejected", "rejected"])
            self.assertEqual(set(products[0].images), {"main", "dimension", "scene"})
            self.assertEqual(llm.calls, 1)
            self.assertTrue((root / "out/demo_preview.xlsx").exists())
            self.assertFalse((root / "out/ozon_products.xlsx").exists())
            pipeline.run(source, root / "out2", "fast")
            self.assertEqual(llm.calls, 1)

    def test_estimated_weight_stays_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = source_file(root, weight="")
            llm = FakeLLM(); result = Pipeline(profile(), root / "data", demo=True, llm=llm).run(source, root / "out")
            self.assertEqual(result[0].weight_g, 500)
            self.assertTrue(any(w.startswith("estimated_weight") for w in result[0].warnings))
            self.assertEqual(llm.calls, 1)

    def test_pricing_fail_does_not_call_cloud(self):
        class NeverLLM:
            cache_key = "never"
            def enrich(self, p): raise AssertionError("不应调用 LLM")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = source_file(root)
            config = profile(); config.pricing.max_price_rub = 100
            result = Pipeline(config, root / "data", demo=False, llm=NeverLLM()).run(source, root / "out", "fast")
            self.assertEqual(result[0].status, "pricing_fail")
            self.assertNotIn("error", [p.status for p in result])

    def test_cancellation_has_full_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = source_file(root); event = Event(); event.set()
            result = Pipeline(profile(), root, demo=True, cancel=event).run(source, root / "out")
            self.assertTrue(all(p.status == "cancelled" for p in result))
            self.assertTrue((root / "out/run_report.json").exists())
            self.assertFalse((root / "out/demo_preview.xlsx").exists())

    def test_provider_failure_does_not_discard_remaining_rows(self):
        class BrokenLLM:
            cache_key = "broken"
            def enrich(self, p): raise RuntimeError("key=top-secret failed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = source_file(root)
            result = Pipeline(profile(), root, {"llm_api_key": "top-secret"}, demo=True, llm=BrokenLLM()).run(source, root / "out")
            self.assertEqual(result[0].status, "error")
            self.assertEqual(len(result), 3)
            self.assertNotIn("top-secret", (root / "out/run_report.json").read_text(encoding="utf-8"))

    def test_simulated_cloud_chain_exports_only_ready_with_public_urls(self):
        from app.core.models import VisionResult
        from app.core.providers.image_mock import MockImageProvider
        from openpyxl import load_workbook
        class ReferenceImage(MockImageProvider):
            is_mock = False
            cache_key = "fake-live-image"
        class ClearVision:
            cache_key = "fake-vision"
            def inspect(self, path): return VisionResult(role="clean_subject")
        class PublicStorage:
            def upload(self, image): return "https://cdn.example.com/" + image.name
        def fake_download(engine, url, path):
            MockImageProvider().generate(None, "main", None, path, "")
            return path
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = source_file(root)
            source.write_text(source.read_text(encoding="utf-8-sig").replace("上架日期", "上架日期,图片链接").replace(date.today().isoformat(), date.today().isoformat() + ",https://source.example.com/a.jpg"), encoding="utf-8-sig")
            pipeline = Pipeline(profile(), root / "data", llm=FakeLLM(), image=ReferenceImage(), vision=ClearVision(), storage=PublicStorage())
            with patch("app.core.image_engine.ImageEngine.download", fake_download): result = pipeline.run(source, root / "out", "fast")
            self.assertEqual(result[0].status, "ready")
            self.assertEqual(result[0].warnings, [])
            book = load_workbook(root / "out/ozon_products.xlsx")
            self.assertEqual(book.active.max_row, 2)
            self.assertEqual(book.active["E2"].value.splitlines()[0], "https://cdn.example.com/dimension.jpg")
            book.close()
