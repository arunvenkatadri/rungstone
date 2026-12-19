"""Rungstone's safety-name matcher as it was on main at fcc49fb, before the shared term table: the reference the
superset test in test_safety_names.py compares the current matcher with. Kept unchanged on purpose; do not edit."""
import re

SAFETY_NAME_RE = re.compile(
    r"(?i)(e[-_ ]?stop|emerg|safety|safe[-_ ]?(torque|stop|guard|zone)|"
    r"(?:^|[^a-z])sto(?:[^a-z]|$)|light[-_ ]?curtain|guard[-_ ]?(door|switch|lock|monitor)|"
    r"two[-_ ]?hand|muting|safe[-_ ]?relay|f[-_ ]?runtime|^f_(?!trig(?:_?\d+)?$)|^f-)"
)
# ^f_ is the Siemens F-block prefix; F_TRIG (and instance names F_TRIG0, F_TRIG_1) is the IEC 61131-3 standard
# falling-edge block, so it is not taken for one. F_TRIG_SAFE and other F_ names still are.
# The same list without the F_ / F- prefix.  In Siemens code (STEP 7 Safety) an F_ or F- name marks a
# fail-safe block; in TwinCAT and CODESYS F_ is the ordinary prefix for any FUNCTION (an independent run over
# real TwinCAT projects found it excluded every ordinary function).  Formats that are not Siemens use this one.
_F_PREFIX_ALT = r"|^f_(?!trig(?:_?\d+)?$)|^f-)"
assert SAFETY_NAME_RE.pattern.endswith(_F_PREFIX_ALT), "SAFETY_NAME_RE changed: update _F_PREFIX_ALT"
SAFETY_NAME_NO_F_RE = re.compile(SAFETY_NAME_RE.pattern[:-len(_F_PREFIX_ALT)] + ")")

# German safety terms, matched on the words of a name: a name is split at _ - . spaces, digits and lower-to-upper
# case changes (FB_NotAus_Kreis -> fb not aus kreis; NOTAUS_KREIS -> notaus kreis), ü/ä/ö written ue/ae/oe.
# A term is found as one word or as consecutive words (Not_Halt, Not-Halt, NotHalt, Nothalt), and the compounds
# that start with it in one word (Nothaltkreis, Sicherheitstuer, Zweihandbedienung). Positive evidence only: a word that
# merely contains a term (Datensicherheit, Notausgang, Schutzturm, AnnotAusgabe) is not matched.
GERMAN_SAFETY_TERMS = ("notaus", "nothalt", "notstop", "notstopp", "sicherheit", "zweihand", "lichtgitter", "lichtvorhang",
                       "schutztuer", "schutzgitter", "tuerverriegelung", "zuhaltung")
# compounds of a term that are not safety functions (Notausgang: emergency exit; Notausstieg: escape hatch)
GERMAN_SAFETY_NOT = ("notausgang", "notausstieg", "notausgabe")
_NAME_WORD_RE = re.compile(r"[A-ZÄÖÜ]+(?![a-zäöüß])|[A-ZÄÖÜ]?[a-zäöüß]+")


def german_safety_term(name):
    """The German safety term a block or tag name holds as words (see GERMAN_SAFETY_TERMS), or None. Over
    several words a term must match exactly (Not + Halt); one word may also continue it (Zweihandbedienung)."""
    words = [w.lower().replace("ü", "ue").replace("ä", "ae").replace("ö", "oe")
             for w in _NAME_WORD_RE.findall(name or "")]
    for i, w in enumerate(words):
        if not w.startswith(GERMAN_SAFETY_NOT):
            for t in GERMAN_SAFETY_TERMS:
                if w.startswith(t):
                    return t
        joined = w
        for nxt in words[i + 1:i + 3]:
            joined += nxt
            if joined in GERMAN_SAFETY_TERMS:
                return joined
    return None


class _GermanTerm(object):
    def __init__(self, term):
        self.term = term

    def group(self, *_):
        return self.term


class _SafetyNames(object):
    """SAFETY_NAME_RE's English and F-prefix patterns, plus the German terms matched as words."""

    def __init__(self, rx):
        self.rx = rx
        self.pattern = rx.pattern

    def search(self, name):
        m = self.rx.search(name)
        if m:
            return m
        t = german_safety_term(name)
        return _GermanTerm(t) if t else None


SAFETY_NAME_RE = _SafetyNames(SAFETY_NAME_RE)
SAFETY_NAME_NO_F_RE = _SafetyNames(SAFETY_NAME_NO_F_RE)
