import unittest

from core.context_estimator import estimate_tokens, usage_report
from core.context_builder import _query_terms, _relevance


class ContextMemoryV2Tests(unittest.TestCase):
    def test_injected_tokenizer_is_used(self):
        calls = []
        def counter(value):
            calls.append(value)
            return 7
        self.assertEqual(estimate_tokens("测试文本", token_counter=counter), 7)
        self.assertEqual(calls, ["测试文本"])

    def test_unknown_local_model_uses_explicit_heuristic(self):
        report = usage_report(
            {"world": "父亲在地下室留下线索。"},
            context_window=8192,
            output_reserve=1024,
            model_id="Qwen3.5-4B-GGUF",
        )
        self.assertTrue(report["estimated"])
        self.assertEqual(report["method"], "heuristic")
        self.assertGreater(report["sections"]["world"], 0)

    def test_usage_report_reserves_output_tokens(self):
        report = usage_report({"a": "hello"}, 4096, 1024)
        self.assertEqual(report["budget"], 3072)
        self.assertIn("should_compress", report)
        self.assertIn("must_compress", report)

    def test_chinese_query_uses_character_bigrams(self):
        terms = _query_terms("地下室父亲")
        self.assertIn("地下", terms)
        self.assertIn("下室", terms)
        self.assertIn("父亲", terms)

    def test_scene_relevance_prefers_matching_context(self):
        query = "父亲 地下室 仪式"
        relevant = _relevance(query, "父亲曾在地下室进行仪式")
        unrelated = _relevance(query, "厨房里摆着一束鲜花")
        self.assertGreater(relevant, unrelated)


if __name__ == "__main__":
    unittest.main()
