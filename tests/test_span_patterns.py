"""SpanRegex refuses a pattern its quick first pass would read wrongly.

That pass tells an unclosed opener by the text of the whole match, so a span has to be the whole match: not in a
repetition, nothing before or after it in its alternative, and no alternative that matches an empty text. With
(?:<<q>>|x)+ the text x'abc would be read as if the quote were a match.

python3 -m unittest discover -s tests -p 'test_span_patterns.py'
"""
import ast
import glob
import importlib
import os
import random
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
OPS = os.path.join(ROOT, "skills", "rungstone-ops", "scripts")
HMI = os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts")
sys.path[:0] = [PLC, OPS, HMI]

from _shared import linear_re  # noqa: E402

Q = linear_re.SINGLE_QUOTED
P = linear_re.PAREN_COMMENT


class Refused(unittest.TestCase):
    def refused(self, words, *patterns, **kw):
        for p in patterns:
            with self.subTest(pattern=p):
                with self.assertRaisesRegex(ValueError, words) as e:
                    linear_re.SpanRegex(p, kw.get("flags", 0), q=Q)
                self.assertIn(p, str(e.exception))

    def test_span_in_a_repetition(self):
        self.refused("<<q>> is inside a repetition", "(?:<<q>>|x)+", "(?:<<q>>|x)*y", "(<<q>>)+?", "y|(?:<<q>>){2,3}",
                     "(?:a|(?P<s><<q>>))+", "y(?:<<q>>)?")

    def test_something_after_a_span(self):
        self.refused("something follows <<q>>", "<<q>>x", r"<<q>>\s*", "y|<<q>>$", "(?P<s><<q>>|y);", "(?:y|(?:<<q>>))(?=;)")

    def test_something_before_a_span(self):
        self.refused("something is matched before <<q>>", "x<<q>>", r"y|\s*<<q>>", "x(?P<s><<q>>|y)")

    def test_span_in_a_look_around_or_a_condition(self):
        self.refused("<<q>> is inside a look-around or a condition", "(?=<<q>>)x", "y|(?!<<q>>)x", "(?P<a>x)(?(a)<<q>>|y)")

    def test_alternative_that_matches_an_empty_text(self):
        self.refused("an alternative of it can match an empty text", "<<q>>|x*", "<<q>>|", "(?P<s><<q>>|y?)", r"<<q>>|\b", "<<q>>|(?=x)")

    def test_opener_that_matches_an_empty_text(self):
        with self.assertRaisesRegex(ValueError, "the opener of <<q>> can match an empty text"):
            linear_re.SpanRegex("<<q>>|x", q=linear_re.Span("'?", "[^']*'"))

    def test_span_used_twice(self):
        self.refused("<<q>> is used more than once", "<<q>>|x|<<q>>", "(?P<s><<q>>|y)|<<q>>")

    def test_verbose_pattern(self):
        self.refused("something follows <<q>>", "x | <<q>> y  # a note", flags=re.X)
        linear_re.SpanRegex("x | (?P<s> <<q>> )  # (<<q>>)+ in a note", re.X, q=Q)


class Accepted(unittest.TestCase):
    def test_forms_that_are_read_right(self):
        for p in ("<<q>>", "<<p>>|<<q>>", "x+|(?P<s><<q>>)", "(?P<c><<p>>|//[^\\n]*)|(?P<s>(?=['(])(?:<<q>>|y))|z",
                  r"\(\*|[(<+*]|<<q>>"):
            with self.subTest(pattern=p):
                spans = {"p": P, "q": Q}
                rx = linear_re.SpanRegex(p, **dict((n, s) for n, s in spans.items() if "<<%s>>" % n in p))
                plain = re.compile(p.replace("<<q>>", Q.opener + Q.rest).replace("<<p>>", P.opener + P.rest))
                for text in ("x'a'", "xx'a", "'a'(*b*)//c\nz'", "(*a'b'", "y'q'(*"):
                    self.assertEqual([m.span() for m in rx.finditer(text)], [m.span() for m in plain.finditer(text)])

    def same(self, pattern, texts, **spans):
        rx = linear_re.SpanRegex(pattern, **spans)
        for n, s in spans.items():
            pattern = pattern.replace("<<%s>>" % n, "(?:%s%s)" % (s.opener, s.rest))
        plain = re.compile(pattern)
        for text in texts:
            want = [m.span() for m in plain.finditer(text)]
            self.assertEqual([m.span() for m in rx.finditer(text)], want, (pattern, text))
            sc = rx.scanner(text)
            self.assertEqual([m and m.span() for m in (sc.match(i) for i in range(len(text)))],
                             [m and m.span() for m in (plain.match(text, i) for i in range(len(text)))], (pattern, text))

    def test_an_alternative_that_takes_the_opener_of_a_span(self):
        # after the comment that is never closed, 'x is matched by the first alternative: the string is not unclosed
        self.same("'x|<<q>>|<<p>>", ["(* 'x 'a'", "(*'x'a''b'", "'x (* 'a' 'x'"], q=Q, p=P)

    def test_a_look_around_before_a_span(self):
        self.same("(?<=a)<<q>>|<<p>>", ["(* 'b' a'c'", "(*'a'b'c' a'"], q=Q, p=P)

    def test_two_spans_that_open_at_one_place(self):
        line = linear_re.Span("'", "[^'\n]*'", "[^'\n]*")
        other = linear_re.Span("['~]", "[^#\n]*#", "[^#\n]*")
        self.same("<<a>>|<<b>>|<<p>>", ["(* ~x\n'y#", "(* 'x\n'y# 'z'", "~ (* '\n~a#'b'"], a=line, b=other, p=P)

    def test_random_patterns_and_texts(self):
        """Whatever check accepts is read as re reads it."""
        rnd = random.Random(11)
        line = linear_re.Span("'", "[^'\n]*'", "[^'\n]*")
        plain = ["'x", "'", "\\(", "\\(\\*", "x+", "[a'(]", "a", "(?=')..", "\\*\\)", "\\s"]
        before = ["", "", "", "(?<=a)", "(?!'x)", "\\b", "(?<!x)"]
        for _ in range(400):
            alts = rnd.sample(plain, rnd.randint(0, 3)) + [rnd.choice(before) + n for n in ("<<q>>", "<<p>>")]
            rnd.shuffle(alts)
            if rnd.random() < .3:
                alts = ["(?P<g>%s)" % "|".join(alts[:2])] + alts[2:]
            texts = ["".join(rnd.choice(["'", "'", "(*", "*)", "x", "a", " ", "\n", "$", "("]) for _ in range(rnd.randint(1, 14)))
                     for _ in range(25)]
            self.same("|".join(alts), texts, q=rnd.choice([Q, line]), p=P)

    def test_every_pattern_in_the_tree(self):
        """Each SpanRegex the scripts make is a module constant, so importing the module checks it; here they are
        counted against the source, so that one made anywhere else is not missed."""
        total = 0
        for path in sorted(glob.glob(os.path.join(ROOT, "skills", "*", "scripts", "*.py"))
                           + glob.glob(os.path.join(PLC, "_shared", "*.py"))):
            name = os.path.basename(path)[:-3]
            with open(path, encoding="utf-8") as f:
                calls = [n for n in ast.walk(ast.parse(f.read())) if isinstance(n, ast.Call)
                         and getattr(n.func, "attr", getattr(n.func, "id", "")) in ("SpanRegex", "block_regex")]
            if name == "linear_re" or not calls:
                continue
            mod = importlib.import_module(("_shared." if os.path.basename(os.path.dirname(path)) == "_shared" else "") + name)
            made = [v for v in vars(mod).values() if isinstance(v, linear_re.SpanRegex)]
            with self.subTest(module=name):
                self.assertEqual(len(made), len(calls))
                for rx in made:
                    rx.check()
            total += len(made)
        self.assertGreaterEqual(total, 23)


if __name__ == "__main__":
    unittest.main()
