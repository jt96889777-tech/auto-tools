import json
import re
import tempfile
import unittest
from pathlib import Path

from app.core.enricher import Enricher
from app.core.models import Enrichment
from app.core.profile_manager import export_profile, load_profile, strip_secrets
from tests.helpers import product, profile


class FakeLLM:
    cache_key = "text-v1"
    def __init__(self): self.calls = 0
    def enrich(self, p):
        self.calls += 1
        return Enrichment(compliance_risk="safe", compliance_reason="", title_ru="Контейнер для хранения", scene_prompt="Storage box on a desk, no text", estimated_weight_g=400 if p.weight_g is None else None)


class EnricherTests(unittest.TestCase):
    def test_cache_and_configuration_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            llm = FakeLLM(); runner = Enricher(llm, Path(tmp))
            runner.enrich(product()); runner.enrich(product())
            self.assertEqual(llm.calls, 1)
            llm.cache_key = "text-v2"; runner.enrich(product())
            self.assertEqual(llm.calls, 2)
            runner.enrich(product(weight_g=None))
            self.assertEqual(llm.calls, 3)

    def test_corrupt_cache_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            llm = FakeLLM(); runner = Enricher(llm, Path(tmp)); runner.enrich(product())
            next(Path(tmp).glob("*.json")).write_text("broken", encoding="utf-8")
            runner.enrich(product()); self.assertEqual(llm.calls, 2)

    def test_profile_roundtrip_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "home.ozonprofile"
            export_profile(profile(), path)
            self.assertEqual(load_profile(path), profile())
            value = json.loads(path.read_text(encoding="utf-8")); value["profile"]["pricing"]["min_profit_cny"] = 0
            path.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaises(ValueError): load_profile(path)

    def test_nested_secret_scrubbing(self):
        value = {"profile_name": "demo", "api_key": "sensitive", "nested": [{"AWS_SECRET_ACCESS_KEY": "x", "model": "a", "accessKeyId": "y", "ozon_client_id": "z"}]}
        self.assertEqual(strip_secrets(value), {"profile_name": "demo", "nested": [{"model": "a"}]})
        self.assertEqual(strip_secrets("https://user:secret@example.com/v1?api_key=xxx&model=a"), "https://example.com/v1?model=a")

    def test_bad_config_is_rejected(self):
        from pydantic import ValidationError
        config = profile().model_dump()
        config["pricing"]["carriers"][0]["step_weight_g"] = 0
        with self.assertRaises(ValidationError): type(profile()).model_validate(config)
        config = profile().model_dump(); config["filters"]["reject_patterns"] = ["["]
        with self.assertRaises(re.error): type(profile()).model_validate(config)
