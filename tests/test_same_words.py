"""Every place that introduces Rungstone says what it is in the same words, and gives the same install commands.

The sentence and the commands are read by people, plugin directories and AI assistants. llms.txt at the top of the
repository is the copy to serve from the website; its links are absolute, and each must name a file that exists here.

python3 -m unittest discover -s tests -p 'test_same_words.py'
"""
import importlib.util
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WHAT = ("PLC code review from exported project files: compares two exports of a project and asks review questions "
        "about what changed in the logic.")
HEADLINE = "# Open-source PLC code review for Claude and Codex."
CLAUDE = "/plugin marketplace add arunvenkatadri/rungstone\n/plugin install rungstone@rungstone\n"
CODEX = "codex plugin marketplace add arunvenkatadri/rungstone\ncodex plugin add rungstone@rungstone\n"
BLOB = "https://github.com/arunvenkatadri/rungstone/blob/main/"
TASK_PAGES = ("diff-two-l5x-files.md", "review-a-tia-portal-export-change.md", "diff-structured-text.md")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def flat(text):
    return re.sub(r"\s+", " ", text)


def tool(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SameWords(unittest.TestCase):

    def test_what_it_is(self):
        market = json.loads(read(".claude-plugin", "marketplace.json"))
        codex = tool("build_codex")
        for name, text in (("README.md", read("README.md")), ("llms.txt", read("llms.txt")),
                           ("plugin.json", json.loads(read(".claude-plugin", "plugin.json"))["description"]),
                           ("marketplace.json", market["description"]),
                           ("marketplace.json plugin", market["plugins"][0]["description"]),
                           ("Codex listing", codex.LISTING["longDescription"]), ("Codex README", codex.readme("0")),
                           ("Grok README", tool("build_grok").readme("0")),
                           ("directory listing", tool("build_directory").DESCRIPTION)):
            self.assertIn(WHAT, flat(text), name)

    def test_no_offer_and_no_promise(self):
        """Pro and Cloud cannot be bought yet: no price anywhere a reader sees them, and the README says so.
        llms.txt is outside the folders tests/test_wording_lint.py reads, so its wording is checked here."""
        readme, llms = read("README.md"), read("llms.txt")
        section = readme.split("## Rungstone Pro and Rungstone Cloud", 1)[1].split("\n## ", 1)[0]
        self.assertIn("coming soon", flat(section))
        for text in (section, llms):
            self.assertNotRegex(text, r"(?i)\$\s?\d|per (?:site|month|year)|\bbuy\b")
        self.assertNotRegex(llms, r"(?i)\b(?:verified|certified|secure|guarante\w+|safe to|offline|gemini)\b")
        for text in (readme, llms) + tuple(read("docs", "how-to", p) for p in TASK_PAGES):
            self.assertIn("the AI provider processes the files the assistant reads", flat(text))

    def test_headline_opens_the_readme(self):
        lines = [l for l in read("README.md").splitlines() if l.strip()]
        self.assertEqual(lines[1], HEADLINE)  # line 0 is the banner image

    def test_install_commands(self):
        for name in ("README.md", "llms.txt") + tuple("docs/how-to/" + p for p in TASK_PAGES):
            text = read(*name.split("/"))
            self.assertIn(CLAUDE, text, name)
            self.assertIn(CODEX, text, name)

    def test_llms_txt_links_exist(self):
        links = re.findall(r"\]\(([^)]+)\)", read("llms.txt"))
        self.assertTrue(links)
        for link in links:
            self.assertTrue(link.startswith(BLOB), link)
            path, _, anchor = link[len(BLOB):].partition("#")
            self.assertTrue(os.path.isfile(os.path.join(ROOT, path)), link)
            if anchor:
                slugs = [re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-")
                         for h in re.findall(r"^#+ (.*)$", read(path), re.M)]
                self.assertIn(anchor, slugs, link)


if __name__ == "__main__":
    unittest.main()
