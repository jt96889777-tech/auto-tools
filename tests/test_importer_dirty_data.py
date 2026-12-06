import csv
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from app.core.importer import MappingRequired, clean_date, clean_dimensions, clean_images, clean_price, clean_unit, header_fingerprint, import_products
from tests.helpers import profile


class ImporterTests(unittest.TestCase):
    def test_price_policies(self):
        for policy, expected in [("max", 39), ("min", 25.8), ("avg", 32.4)]:
            with self.subTest(policy=policy): self.assertAlmostEqual(clean_price("¥25.80 - 39.00元", policy), expected)

    def test_weight_units(self):
        for text, expected in [("0.45kg", 450), ("约320克", 320), ("3.5kg", 3500), ("2斤", 1000)]:
            with self.subTest(text=text): self.assertEqual(clean_unit(text, "weight"), expected)
        self.assertEqual(clean_unit(1.2, "weight", "重量(kg)"), 1200)

    def test_dimensions(self):
        self.assertEqual(clean_dimensions("120*40*30cm"), (120, 40, 30))
        self.assertEqual(clean_dimensions("250×180×120mm"), (25, 18, 12))
        self.assertEqual(clean_dimensions("1.2x0.4x0.3m"), (120, 40, 30))

    def test_images(self):
        self.assertEqual(clean_images('["//example.org/a.jpg", "https://example.org/b.jpg"]'), ["https://example.org/a.jpg", "https://example.org/b.jpg"])
        self.assertEqual(len(clean_images("https://a.org/a|https://b.org/b\nhttps://a.org/a")), 2)

    def test_unknown_values(self):
        self.assertIsNone(clean_price("面议"))
        self.assertIsNone(clean_unit("待称重", "weight"))
        self.assertIsNone(clean_unit("-4kg", "weight"))
        self.assertIsNone(clean_date("2026-02-31"))

    def test_gb18030_csv_preamble(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.csv"
            path.write_text("1688导出\n商品标题,拿货价,包装重量,包装尺寸\n收纳盒,¥25-39,0.4kg,25*18*12cm\n", encoding="gb18030")
            items = import_products(path)
            self.assertEqual(items[0].cost_cny, 39)
            self.assertEqual(items[0].weight_g, 400)
            self.assertEqual(items[0].dimensions, (25, 18, 12))

    def test_xlsx_finds_data_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.xlsx"
            book = Workbook(); book.active.append(["说明文档"])
            sheet = book.create_sheet("数据")
            sheet.append(["商品标题", "采购价", "重量(kg)", "尺寸"])
            sheet.append(["花盆", 45, 1.2, "30x20x20cm"])
            book.save(path); book.close()
            self.assertEqual(import_products(path)[0].weight_g, 1200)

    def test_mapping_required_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.csv"; path.write_text("神秘名称,金额\n收纳盒,39\n", encoding="utf-8")
            with self.assertRaises(MappingRequired): import_products(path)
            config = profile().importer
            config.column_mapping = {"title": "神秘名称", "cost_cny": "金额"}
            self.assertEqual(import_products(path, config)[0].cost_cny, 39)

    def test_duplicate_sku_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.csv"; path.write_text("货号,商品标题,采购价\n1,收纳盒,39\n1,挂钩,28\n", encoding="utf-8")
            items = import_products(path)
            self.assertEqual(len(items), 2)
            self.assertEqual(items[1].status, "error")

    def test_remembers_multiple_unknown_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.csv", Path(tmp) / "b.csv"
            a.write_text("物品,批量金额\n收纳盒,39\n", encoding="utf-8")
            b.write_text("货品,原始金额\n挂钩,29\n", encoding="utf-8")
            config = profile().importer
            config.mapping_presets = {header_fingerprint(["物品", "批量金额"]): {"title": "物品", "cost_cny": "批量金额"},
                                      header_fingerprint(["货品", "原始金额"]): {"title": "货品", "cost_cny": "原始金额"}}
            self.assertEqual(import_products(a, config)[0].title, "收纳盒")
            self.assertEqual(import_products(b, config)[0].cost_cny, 29)
            self.assertEqual(import_products(a, config)[0].cost_cny, 39)
