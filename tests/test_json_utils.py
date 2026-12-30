import unittest

from ai.json_utils import parse_json_object


class JsonUtilsTests(unittest.TestCase):
    def test_parses_valid_json_object(self):
        self.assertEqual(parse_json_object('{"count": 3}'), {"count": 3})

    def test_rejects_nan_and_infinity_constants(self):
        for raw in ('{"value": NaN}', '{"value": Infinity}', '{"value": -Infinity}'):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(ValueError, "非标准 JSON 数值"):
                    parse_json_object(raw)

    def test_rejects_overflowing_json_float_values(self):
        with self.assertRaisesRegex(ValueError, "超出范围"):
            parse_json_object('{"value": 1e999}')

    def test_rejects_non_object_json(self):
        with self.assertRaisesRegex(ValueError, "顶层必须是对象"):
            parse_json_object('[1, 2, 3]')


if __name__ == "__main__":
    unittest.main()
