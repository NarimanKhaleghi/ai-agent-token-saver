import os
import unittest
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.tags = []
        self.external_scripts = []
        self.classes = set()

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if d.get("id"):
            self.ids.add(d["id"])
        if d.get("class"):
            self.classes.update(d["class"].split())
        if tag == "script" and d.get("src"):
            self.external_scripts.append(d["src"])
        self.tags.append(tag)


class DocsAndPagesTest(unittest.TestCase):
    def test_root_skill_guardrails(self):
        text = open(os.path.join(ROOT, "SKILL.md")).read()
        for phrase in ("AUDIT FIRST, READ-ONLY", "NO CHANGE WITHOUT EXPLICIT USER APPROVAL",
                       "NEVER DELETE DIRECTLY", "NEVER READ, PRINT, COPY OR TRANSMIT CREDENTIALS",
                       "NO HALLUCINATED EVIDENCE", "UNKNOWN IS NOT UNUSED",
                       "strongest model", "apply-plan", "rollback-plan"):
            self.assertIn(phrase, text, phrase)
        self.assertIn("name: ai-agent-token-saver", text)
        self.assertIn("scripts/bootstrap.sh", text)
        self.assertIn("never pipe remote scripts into a shell", text)

    def test_readmes_bilingual_and_honest(self):
        en = open(os.path.join(ROOT, "README.md")).read()
        fa = open(os.path.join(ROOT, "README.fa.md")).read()
        for t in (en, fa):
            self.assertIn("README.fa.md" if t is en else "README.md", t)
            self.assertIn("SKILL.md", t)
            self.assertIn("tokensaver adopt", t)
            self.assertIn("rollback-plan", t)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "scripts", "bootstrap.sh")))
        self.assertIn("scripts/bootstrap.sh", en)
        self.assertIn("scripts/bootstrap.sh", fa)
        self.assertIn("Self-optimizing", en)
        self.assertIn("Consent first", en)
        self.assertIn("خودبهینه‌ساز", fa)
        self.assertIn("اول اجازه", fa)
        # Real numbers present (not fabricated marketing)
        self.assertIn("-50.9%", en)
        self.assertIn("۵۰.۹", fa)
        self.assertIn("15/15", en)
        self.assertIn("۱۵/۱۵", fa)

    def test_html_self_contained_bilingual(self):
        p = os.path.join(ROOT, "docs", "index.html")
        text = open(p).read()
        parser = _Parser()
        parser.feed(text)
        self.assertIn("lang-en", parser.classes)
        self.assertIn("lang-fa", parser.classes)
        self.assertIn("langBtn", parser.ids)
        self.assertIn("themeBtn", parser.ids)
        self.assertEqual(parser.external_scripts, [], "HTML must not load external scripts")
        self.assertIn('property="og:title"', text)
        self.assertIn("rtl", text)
        self.assertIn("html.dir", text)
        self.assertNotIn("/blob/main/", text)
        for heading in ("how", "results", "agents", "safety"):
            self.assertIn(f'id="{heading}"', text)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "docs", ".nojekyll")))

    def test_adapters_cli_lists_all_supported(self):
        from tokensaver import adapters
        ids = {x["id"] for x in adapters.list_adapters()}
        for expected in ("opencode", "claude-code", "codex", "openclaw", "hermes", "zcode", "zed", "generic"):
            self.assertIn(expected, ids)
        self.assertTrue(next(x for x in adapters.list_adapters() if x["id"] == "opencode")["writable"])


if __name__ == "__main__":
    unittest.main()
