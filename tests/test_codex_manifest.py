"""The Codex package's manifest against OpenAI's final-submission limits
(https://developers.openai.com/plugins/deploy/submission-errors), checked on the package as built:

- brandColor at least 2:1 contrast against white, brandColorDark at least 2:1 against #212121 (WCAG 2 relative
  luminance), both six-digit hex;
- displayName and shortDescription at most 30 characters, longDescription at most 4,000, developerName at most 80,
  description at most 1,024, at most 25 keywords;
- capabilities: a list of at most 20 non-empty one-line strings of at most 120 characters;
- defaultPrompt: at most 3, each one line, at most 128 characters, unique after Unicode and whitespace
  normalisation, and no @mention;
- name lowercase letters, digits and single hyphens, at most 64; each plugin-name:skill-name at most 64; each skill
  description at most 1,024;
- icon and logo: paths starting ./, square PNG of 48 to 4,096 pixels, under 5 MiB;
- no hooks, no apps (.app.json or an `apps` field) and no MCP server configuration.

python3 -m unittest discover -s tests -p 'test_codex_manifest.py'
"""
import json
import os
import re
import struct
import subprocess
import sys
import unicodedata
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "dist", "codex", "rungstone")


def luminance(hex_colour):
    out = []
    for i in (1, 3, 5):
        c = int(hex_colour[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR", path
    return struct.unpack(">II", head[16:24])


def frontmatter(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, path
    out = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        if k and not k.startswith(" "):
            out[k.strip()] = v.strip().strip('"')
    return out


def one_line(s):
    return isinstance(s, str) and s.strip() != "" and "\n" not in s and "\r" not in s


class CodexManifest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "build_codex.py")], capture_output=True,
                           text=True, timeout=300)
        assert p.returncode == 0, p.stdout + p.stderr
        with open(os.path.join(PLUGIN, ".codex-plugin", "plugin.json"), encoding="utf-8") as f:
            cls.m = json.load(f)
        cls.i = cls.m["interface"]

    def test_contrast_formula(self):
        self.assertAlmostEqual(contrast("#FFFFFF", "#000000"), 21.0)
        self.assertAlmostEqual(contrast("#777777", "#777777"), 1.0)
        self.assertLess(contrast("#00F1FE", "#FFFFFF"), 2)  # the colour OpenAI refused on white

    def test_brand_colours_have_contrast(self):
        for key, against in (("brandColor", "#FFFFFF"), ("brandColorDark", "#212121")):
            colour = self.i[key]
            self.assertRegex(colour, r"^#[0-9A-Fa-f]{6}$", key)
            self.assertGreaterEqual(contrast(colour, against), 2.0, "%s %s on %s" % (key, colour, against))

    def test_listing_lengths(self):
        self.assertLessEqual(len(self.i["displayName"]), 30)
        self.assertLessEqual(len(self.i["shortDescription"]), 30)
        self.assertLessEqual(len(self.i["longDescription"]), 4000)
        self.assertTrue(one_line(self.i["developerName"]))
        self.assertLessEqual(len(self.i["developerName"]), 80)
        self.assertLessEqual(len(self.m["description"]), 1024)
        self.assertLessEqual(len(self.m.get("keywords", [])), 25)

    def test_capabilities(self):
        caps = self.i["capabilities"]
        self.assertIsInstance(caps, list)
        self.assertLessEqual(len(caps), 20)
        for c in caps:
            self.assertTrue(one_line(c), c)
            self.assertLessEqual(len(c), 120, c)

    def test_default_prompts(self):
        prompts = self.i["defaultPrompt"]
        self.assertLessEqual(len(prompts), 3)
        seen = set()
        for p in prompts:
            self.assertTrue(one_line(p), p)
            self.assertLessEqual(len(p), 128, p)
            self.assertNotIn("@", p)
            key = " ".join(unicodedata.normalize("NFKC", p).split()).casefold()
            self.assertNotIn(key, seen, p)
            seen.add(key)

    def test_names(self):
        name = self.m["name"]
        self.assertRegex(name, r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(name), 64)
        skills = os.path.join(PLUGIN, "skills")
        dirs = sorted(os.listdir(skills))
        self.assertTrue(dirs)
        for d in dirs:
            fm = frontmatter(os.path.join(skills, d, "SKILL.md"))
            self.assertEqual(fm.get("name"), d)
            self.assertLessEqual(len("%s:%s" % (name, fm["name"])), 64)
            self.assertTrue(fm.get("description"))
            self.assertLessEqual(len(fm["description"]), 1024, d)

    def test_icons(self):
        for key in ("composerIcon", "logo"):
            path = self.i[key]
            self.assertTrue(path.startswith("./"), path)
            full = os.path.join(PLUGIN, path[2:])
            w, h = png_size(full)
            self.assertEqual(w, h, path)
            self.assertTrue(48 <= w <= 4096, (path, w))
            self.assertLess(os.path.getsize(full), 5 * 1024 * 1024)

    def test_no_hooks_apps_or_mcp(self):
        for key in ("hooks", "apps", "mcpServers"):
            self.assertNotIn(key, self.m)
        for dp, dns, fns in os.walk(PLUGIN):
            self.assertNotIn("hooks", dns, dp)
            for fn in fns:
                self.assertFalse(fn.endswith(".app.json") or fn in (".mcp.json", "mcp.json", "hooks.json"),
                                 os.path.join(dp, fn))


if __name__ == "__main__":
    unittest.main()
