import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from opencode_config import CustomizedAgent, _parse, remove_agents, update_agents  # noqa: E402

DESIRED = {"explore": {"model": "new", "steps": 60}, "general": {"model": "g"}}
RELEASED = {"explore": [{"model": "old", "limit": 1}, {"model": "older"}], "general": []}


def update(text):
    return update_agents(text.encode(), DESIRED, RELEASED).decode()


def remove(text):
    return remove_agents(text.encode(), DESIRED, RELEASED).decode()


class OpencodeConfigTests(unittest.TestCase):
    def test_parser_accepts_jsonc_and_rejects_malformed_text(self):
        text = '/* a */ {"u": "http://x/*y*/", // c\n "l": [1, {"b": null,},], "e": {}, } // end'
        self.assertEqual(_parse(text).value, {"u": "http://x/*y*/", "l": [1, {"b": None}], "e": {}})
        for bad in ("", "{", "[]", "{,}", '{"a" 1}', '{"a": 1 "b": 2}', '{"a": 1} x', "{a: 1}",
                    '{"a": 1,, "b": 2}', '{"a": 1, "a": 2}', '{"a": 1 /* open', "[" * 100000):
            with self.subTest(bad=bad[:20]), self.assertRaises(ValueError):
                _parse(bad)

    def test_edits_give_the_right_values_in_every_layout(self):
        """Result stays valid, holds the wanted values, and keeps the rest."""
        extra = {"mcp": {"x": [1, 2]}, "theme": "é"}
        old_agents = (
            None,
            {},
            {"explore": {"model": "old", "limit": 1}},
            {"explore": {"limit": 1, "keep": True, "model": "old"}, "mine": {"model": "m"}},
            {"general": {"model": "g", "keep": 1}, "explore": {"model": "older"}},
            {"general": {"model": "g"}, "explore": {"model": "new", "steps": 60}},
        )
        for agents in old_agents:
            for order in ("first", "last"):
                config = dict(extra) if agents is None else (
                    {"agents": agents, **extra} if order == "first" else {**extra, "agents": agents}
                )
                for indent in (None, 2, "\t"):
                    for newline in ("\n", "\r\n"):
                        text = json.dumps(config, indent=indent, ensure_ascii=False).replace("\n", newline)
                        with self.subTest(text=text):
                            updated = update(text)
                            result = json.loads(updated)
                            expected = json.loads(text)
                            slot = expected.setdefault("agents", {})
                            for name, settings in DESIRED.items():
                                kept = {k: v for k, v in slot.get(name, {}).items() if k == "keep"}
                                slot[name] = {**kept, **settings}
                            self.assertEqual(result, expected)
                            self.assertEqual(update(updated), updated)
                            if indent is not None and newline == "\r\n":
                                self.assertNotIn("\n", updated.replace("\r\n", ""))

                            for name in DESIRED:
                                slot[name] = {k: v for k, v in slot[name].items() if k == "keep"}
                                if not slot[name]:
                                    del slot[name]
                            if not slot:
                                del expected["agents"]
                            self.assertEqual(json.loads(remove(updated)), expected)

    def test_comments_and_trailing_commas_survive_added_members(self):
        self.assertEqual(
            update('{\n  "a": 1 // one, two\n  // tail\n}\n'),
            '{\n  "a": 1, // one, two\n  // tail\n  "agents": {\n    "explore": {\n'
            '      "model": "new",\n      "steps": 60\n    },\n'
            '    "general": {\n      "model": "g"\n    }\n  }\n}\n',
        )
        text = '{\n  "agents": {\n    "general": {"model": "g"}, // g\n  },\n}\n'
        self.assertEqual(_parse(update(text)).value, {"agents": DESIRED})
        self.assertIn("// g\n", update(text))

    def test_values_that_match_no_complete_release_are_customized(self):
        for explore in ({"model": "mine"}, {"model": "older", "limit": 1}, {"model": "older", "steps": 9},
                        {"steps": 60}, "text"):
            text = json.dumps({"agents": {"explore": explore}})
            for edit in (update, remove):
                with self.subTest(explore=explore, edit=edit.__name__), self.assertRaises(CustomizedAgent):
                    edit(text)

    def test_agent_with_only_personal_fields_can_be_installed_and_uninstalled(self):
        text = '{"agents": {"explore": {"temperature": 0.2}, "general": {}}}'
        self.assertEqual(remove(text), text)
        agents = json.loads(update(text))["agents"]
        self.assertEqual(agents["explore"], {"temperature": 0.2, **DESIRED["explore"]})
        self.assertEqual(agents["general"], DESIRED["general"])

    def test_byte_order_mark_is_accepted_and_kept(self):
        current = "\ufeff" + json.dumps({"agents": DESIRED})
        self.assertEqual(update(current), current)
        self.assertTrue(update('\ufeff{"a": 1}').startswith('\ufeff{"a": 1, "agents"'))

    def test_field_dropped_by_a_release_is_removed(self):
        released = {"explore": [{"model": "new", "steps": 60, "limit": 1}]}
        text = '{"agents": {"explore": {"model": "new", "steps": 60, "limit": 1}, "general": {"model": "g"}}}'
        updated = update_agents(text.encode(), DESIRED, released)
        self.assertEqual(json.loads(updated), {"agents": DESIRED})

    def test_uninstall_keeps_every_comment(self):
        text = """{
  "a": 1, // c1
  "agents" /* c2 */: // c3
  {
    // c4
    "explore": /* c5 */ {
      "model": /* c6 */ "new", // c7
      "steps": // c8
        60 /* c9 */
    }, /* c10 */
    "general": /* c11 */ {"model": "g"} // c12
  } // c13
}
"""
        for source in (text, text.replace("\n", "\r\n"),
                       '{"agents": /* c1 */ {"general": // c2\n{"model": "g"}}}',
                       '{"a": 1, "agents": /* c1 */ {"explore": /* c2 */ {"model": "older"}}}'):
            with self.subTest(source=source):
                result = remove(source)
                value = _parse(result).value
                self.assertEqual(value.pop("a", 1), 1)
                for agent in value.get("agents", {}).values():
                    self.assertEqual(agent, {})
                for number in range(1, 14):
                    if f"c{number}" in source:
                        self.assertRegex(result, rf"c{number}\b")

    def test_blank_line_before_the_closing_brace_stays(self):
        self.assertTrue(update('{\n  "a": 1\n\n}\n').endswith("}\n\n}\n"))

    def test_uninstall_leaves_a_config_without_managed_agents_unchanged(self):
        for text in ("{}", '{"agents": {"mine": {}}}', '{ "mcp": {} } // x'):
            self.assertEqual(remove(text), text)


if __name__ == "__main__":
    unittest.main()
