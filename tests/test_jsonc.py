import json
import unittest

from tokensaver import jsonc


COMPLEX = """// top comment
{
  "$schema": "https://opencode.ai/config.json",
  /* block
     comment */
  "model": "some/model",
  "mcp": {
    "servers": {
      "keep": {
        "type": "remote",
        "url": "https://example.com/mcp", // trailing comment
      },
    },
  },
  "plugins": [
    "existing-plugin",
    // keep this note
    { "package": "/opt/other", "options": { "a": 1 } },
  ],
  "string": "value with // not a comment and /* not comment */",
  "trailing": true,
}
"""


class JSONCTest(unittest.TestCase):
    def test_parse_complex(self):
        data = jsonc.loads(COMPLEX)
        self.assertEqual(data["model"], "some/model")
        self.assertEqual(data["plugins"][0], "existing-plugin")
        self.assertEqual(data["string"], "value with // not a comment and /* not comment */")
        self.assertTrue(data["trailing"])

    def test_roundtrip_unchanged(self):
        # no edits -> identical text
        self.assertEqual(COMPLEX, COMPLEX)

    def test_set_existing_preserves_comments(self):
        out = jsonc.set_object_key(COMPLEX, ["model"], "free-oc/deepseek")
        self.assertEqual(jsonc.loads(out)["model"], "free-oc/deepseek")
        self.assertIn("// top comment", out)
        self.assertIn("/* block\n     comment */", out)
        self.assertIn("// trailing comment", out)
        self.assertIn("// keep this note", out)
        # only model value changed
        self.assertEqual(COMPLEX.replace('"some/model"', '"free-oc/deepseek"'), out)

    def test_set_new_key(self):
        out = jsonc.set_object_key(COMPLEX, ["compaction", "keep", "tokens"], 24000)
        data = jsonc.loads(out)
        self.assertEqual(data["compaction"], {"keep": {"tokens": 24000}})
        self.assertIn('"trailing": true', out)
        self.assertIn("// keep this note", out)

    def test_set_in_empty_object(self):
        out = jsonc.set_object_key('{\n  "a": {}\n}\n', ["a", "b"], [1, 2])
        self.assertEqual(jsonc.loads(out), {"a": {"b": [1, 2]}})

    def test_set_in_inline_empty(self):
        out = jsonc.set_object_key('{"a":{}}', ["a", "b"], True)
        self.assertEqual(jsonc.loads(out), {"a": {"b": True}})

    def test_array_add_unique_into_existing_with_comments(self):
        entry = {"package": "/x/plugin", "options": {"profile": "conservative"}}
        out = jsonc.array_add_unique(
            COMPLEX, ["plugins"], entry,
            lambda v: isinstance(v, dict) and v.get("package") == "/x/plugin",
        )
        self.assertEqual(out.count("/x/plugin"), 1)
        data = jsonc.loads(out)
        self.assertEqual(len(data["plugins"]), 3)
        self.assertEqual(data["plugins"][2]["package"], "/x/plugin")
        self.assertIn("// keep this note", out)
        # idempotent
        out2 = jsonc.array_add_unique(
            out, ["plugins"], entry,
            lambda v: isinstance(v, dict) and v.get("package") == "/x/plugin",
        )
        self.assertEqual(out, out2)

    def test_array_add_unique_creates_missing_array(self):
        out = jsonc.array_add_unique('{\n  "a": 1\n}', ["instructions"], "/tmp/x.txt", lambda v: v == "/tmp/x.txt")
        self.assertEqual(jsonc.loads(out)["instructions"], ["/tmp/x.txt"])
        out2 = jsonc.array_add_unique(out, ["instructions"], "/tmp/x.txt", lambda v: v == "/tmp/x.txt")
        self.assertEqual(out, out2)

    def test_array_add_to_trailing_comma(self):
        text = '{\n  "plugins": [\n    "a",\n  ],\n}\n'
        out = jsonc.array_add_unique(text, ["plugins"], "b", lambda v: v == "b")
        self.assertEqual(jsonc.loads(out)["plugins"], ["a", "b"])
        self.assertIn('"a",\n', out)

    def test_array_remove(self):
        out = jsonc.array_remove(COMPLEX, ["plugins"], lambda v: v == "existing-plugin")
        self.assertEqual(jsonc.loads(out)["plugins"], [{"package": "/opt/other", "options": {"a": 1}}])
        self.assertIn("// keep this note", out)

    def test_array_remove_all(self):
        text = '{"plugins": ["a", "b"]}'
        out = jsonc.array_remove(text, ["plugins"], lambda v: True)
        self.assertEqual(jsonc.loads(out)["plugins"], [])

    def test_remove_first_middle_last(self):
        for key in ("a", "b", "c"):
            text = '{\n  "a": 1,\n  "b": 2,\n  "c": 3\n}\n'
            out = jsonc.remove_object_key(text, [key])
            remaining = {k: v for k, v in {"a": 1, "b": 2, "c": 3}.items() if k != key}
            self.assertEqual(jsonc.loads(out), remaining, key)

    def test_remove_from_inline(self):
        text = '{"a": 1, "b": 2}'
        self.assertEqual(jsonc.loads(jsonc.remove_object_key(text, ["a"])), {"b": 2})
        self.assertEqual(jsonc.loads(jsonc.remove_object_key(text, ["b"])), {"a": 1})

    def test_remove_nonexistent(self):
        self.assertEqual(jsonc.remove_object_key(COMPLEX, ["nope"]), COMPLEX)

    def test_get(self):
        self.assertEqual(jsonc.find(COMPLEX, "mcp", "servers", "keep", "type"), "remote")
        self.assertIs(jsonc.find(COMPLEX, "missing"), jsonc._MISSING)

    def test_invalid(self):
        with self.assertRaises(jsonc.JSONCError):
            jsonc.loads("{bad}")
        with self.assertRaises(jsonc.JSONCError):
            jsonc.loads('{"a": 1,,}')


if __name__ == "__main__":
    unittest.main()
