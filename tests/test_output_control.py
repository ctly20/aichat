import unittest

from ai.output_control import enforce_output, output_warnings, sanitize_narration
from ai.prompt_manager import SYSTEM_PROMPT


class OutputControlTests(unittest.TestCase):
    def test_fixed_system_prompt_uses_real_line_breaks(self):
        self.assertNotIn(String.raw`\n【`, SYSTEM_PROMPT)

    def test_adds_system_prefix(self):
        self.assertEqual(
            sanitize_narration("窗外传来三声敲门。"),
            "【系统】世界推进\n窗外传来三声敲门。"
        )

    def test_preserves_existing_system_prefix(self):
        value = "【系统】世界推进\n走廊里的灯光轻轻闪烁。"
        self.assertEqual(sanitize_narration(value), value)

    def test_removes_internal_thought_block_and_code_fence(self):
        value = "分析过程：这段内容不应展示。\n\n" + chr(96) * 3 + "text\n【系统】世界推进\n门开了。\n" + chr(96) * 3
        cleaned = sanitize_narration(value)
        self.assertNotIn("分析过程", cleaned)
        self.assertNotIn(chr(96) * 3, cleaned)
        self.assertIn("门开了。", cleaned)

    def test_empty_internal_output_is_rejected(self):
        cleaned, warnings = enforce_output("<think>internal reasoning</think>")
        self.assertEqual(cleaned, "")
        self.assertIn("empty_output", warnings)

    def test_detects_player_agency_override(self):
        warnings = output_warnings("【系统】世界推进\n你毫不犹豫地走进房间。")
        self.assertIn("possible_player_agency_override", warnings)

    def test_removes_assistant_style_opening(self):
        cleaned = sanitize_narration("作为一个AI，我可以帮助你。\n远处响起钟声。")
        self.assertNotIn("作为一个AI", cleaned)
        self.assertIn("远处响起钟声。", cleaned)


if __name__ == "__main__":
    unittest.main()
