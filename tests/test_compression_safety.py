import unittest

from memory.memory_manager import validate_compressed_summary, SUMMARY_REQUIRED_FIELDS


def valid_summary():
    value = {key: [] for key in SUMMARY_REQUIRED_FIELDS}
    value["world_state"] = {}
    return value


class CompressionSafetyTests(unittest.TestCase):
    def test_rejects_non_object_output(self):
        with self.assertRaises(ValueError):
            validate_compressed_summary([], [])

    def test_rejects_missing_required_fields(self):
        with self.assertRaisesRegex(ValueError, "缺少必要字段"):
            validate_compressed_summary({"world_state": {}}, [])

    def test_rejects_wrong_collection_types(self):
        value = valid_summary()
        value["characters"] = {}
        with self.assertRaisesRegex(ValueError, "characters"):
            validate_compressed_summary(value, [])

    def test_rejects_non_object_character_entries(self):
        value = valid_summary()
        value["characters"] = ["角色被错误压缩成字符串"]
        with self.assertRaisesRegex(ValueError, "只能包含对象"):
            validate_compressed_summary(value, [])

    def test_restores_all_original_hard_rules(self):
        rules = [
            {"title": "身份规则", "content": "父亲是主角的养父。"},
            {"title": "世界规则", "content": "地下室仪式不能随意重复。"},
        ]
        value = valid_summary()
        value["protected_hard_rules"] = [{"title": "模型自行添加", "content": "额外内容"}]
        result = validate_compressed_summary(value, rules)
        for rule in rules:
            self.assertIn(rule, result["protected_hard_rules"])
        self.assertEqual(len(result["protected_hard_rules"]), 3)

    def test_does_not_mutate_original_rule_list(self):
        rules = [{"title": "固定设定", "content": "不能改写"}]
        value = valid_summary()
        result = validate_compressed_summary(value, rules)
        result["protected_hard_rules"].append({"title": "new", "content": "new"})
        self.assertEqual(len(rules), 1)


if __name__ == "__main__":
    unittest.main()
