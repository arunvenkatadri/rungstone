"""Safety exclusion by name: one term table and one matcher for every Rungstone skill.

A heuristic on top of the structural signals each reader checks first (safety programs and tasks, safety
signatures, F-blocks, safety instructions, modules and data types): a block that is safety-rated is usually marked
that way in the export, and its name is only a second signal. A safety block with an unrelated name is not caught
by name.

Two nets, and a name is taken for safety when either catches it:

1. Words (SAFETY_TERMS). A name is split into words at _ - . spaces, digits and case changes (FB_NotAus_Kreis ->
   fb not aus kreis, SLSMonitor -> sls monitor, SS1 -> ss 1); words are lower-cased, with ae/oe/ue for umlauts,
   ss for sharp s and other accents dropped. A term matches its words written apart or run together (Not_Halt,
   NotHalt, Nothalt), ending at a word end. Term marks:
     "+"  the last word may run on (Zweihandbedienung, NOT_AUSKREIS, Notabschaltungen);
     "*"  the same, for terms whose last word is usually followed by more (GuardLocking);
     "~"  kept from the German list: these were the first terms allowed inside a longer word.
   Every term that is not an abbreviation and does not start with a one- or two-letter word may also start inside
   a word (Hauptnotaus, xnot_aus, fbpull_cord). Three views are searched: the words, the words with all-caps runs
   kept whole (NOT_AUSs), and each stretch of letters between separators with the terms run together (ZUHALTUNGs).
   Abbreviations (sto, sis, esd, ossd...) match only as whole words in the first view.
   Groups with "inflect" also take plural and inflected endings (GuardDoors, EStopped, SchutzTueren, NotHalte).
2. Letters (BROAD_RE). The substring patterns Rungstone used before the word table (parse_project.py's and
   pid_forms.py's), kept so that nothing they caught is let through: all-caps compounds (MAINESTOP, FBESTOP,
   PARADAEMERGENCIA) and acronyms run into a term (HMIEStop) cannot be split into words reliably.

Exceptions (ORDINARY_WORDS) are explicit words, not patterns, each with its reason. An exception removes only the
letters of the word it names; the rest of the name is matched again by both nets, and any hit there excludes the
name (SCHUTZTUERNOTAUSGANG: Notausgang is removed, Schutztuer is still found). Anything not on the list stays
excluded: a name that cannot be told apart from a safety term is taken for one (LINESTOP, linestop, xe_stop,
Celle_stop), and the engineer can release it (--allow-suspected). The cost of a wrong exclusion is a block left out
of the analysis; the cost of a missed one is safety logic analysed as ordinary code.
"""
import re
import unicodedata

_INFLECT = r"(?:s|es|ed|ing|ped|ping|e|en|n|er|ern)?"

SAFETY_TERMS = (
    {"group": "emergency stop", "inflect": True,
     "source": "ISO 13850 emergency stop and IEC 60204-1 emergency switching off; e-stop, emerg* (emergency, and "
               "emergencia, emergenza, emergência) and the short forms below are common practice, not the standards' "
               "wording",
     "terms": ("e stop+", "emergency stop+", "emergency off+", "emerg+", "emg stop+", "em stop+", "emer stop+",
               "emgcy stop+", "estp", "emo", "epo", "protective stop+", "stop category 0", "stop category 1", "stop cat 0", "stop cat 1", "cat 0 stop+",
               "cat 1 stop+", "bp au+", "au bp+", "bouton au+",
               "stop kat 0", "stop kat 1")},
    {"group": "emergency stop (German)", "inflect": True,
     "source": "ISO 13850 Not-Halt and IEC 60204-1 Not-Aus; Not-Stopp, Notabschaltung and the NA/NH abbreviations "
               "are common practice",
     "terms": ("not aus+~", "not halt+~", "not stop+~", "not stopp+~", "not abschaltung+~", "na kreis+",
               "na taster+", "nh kreis+", "nh taster+")},
    {"group": "emergency stop (French, Italian, Spanish, Portuguese)", "inflect": True,
     "source": "the national-language versions of ISO 13850 (arret d'urgence, arresto di emergenza, parada de "
               "emergencia); the emerg* words are in the first group",
     "terms": ("arret urgence+", "arret d urgence+", "urgenc+")},
    {"group": "drive safety functions", "inflect": True,
     "source": "IEC 61800-5-2 safety sub-functions, English names",
     "terms": ("safe torque off*", "safe torque*", "safe stop+", "safe operating stop+", "safe(ly)? limited speed+",
               "safe(ly)? limited position+", "safe(ly)? limited acceleration+", "safe(ly)? limited torque+",
               "safe(ly)? limited increment+", "safe brake control+", "safe brake test+", "safe direction+",
               "safe speed monitor*", "safe speed range+", "safe acceleration range+", "safe torque range+",
               "safe motor temperature+", "safe cam+")},
    {"group": "drive safety abbreviations", "inflect": False,
     "source": "IEC 61800-5-2 abbreviations, as whole words. Left out because they are also ordinary PLC words: "
               "SSR (solid-state relay), SAR (shift arithmetic right), STR (string), SLT, SLI, SMT, SCA, SSM. Kept "
               "although they have ordinary meanings too (SDI serial interface, SLS laser sintering, SOS message, "
               "SBC board computer): a block named only so is excluded and can be released",
     "terms": ("sto", "ss 1", "ss 2", "sos", "sls", "slp", "sdi", "sbc", "sbt", "sla")},
    {"group": "drive safety functions (German)", "inflect": True,
     "source": "DIN EN 61800-5-2 German names of the safety sub-functions",
     "terms": ("sicher(e|er|es|en)? abgeschaltet(e|er|es|en)? moment+", "sicher(e|er|es|en)? stopp?+",
               "sicher(e|er|es|en)? betriebshalt+",
               "sicher(e|er|es|en)? begrenzt(e|er|es|en)? (geschwindigkeit|position|beschleunigung|moment|schrittmass)+",
               "sicher(e|er|es|en)? (geschwindigkeits|beschleunigungs|momenten)bereich+",
               "sicher(e|er|es|en)? brems*", "sicher(e|er|es|en)? bewegungsrichtung+",
               "sicher(e|er|es|en)? geschwindigkeitsueberwachung+", "sicher(e|er|es|en)? motortemperatur+",
               "sicher(e|er|es|en)? nocken+")},
    {"group": "protective devices", "inflect": True,
     "source": "IEC 61496 (light curtains and grids, laser and area scanners, OSSD, muting), ISO 13856 (pressure "
               "mats and edges), IEC 60204-1 (enabling device, two-hand control), ISO 14119 (guard interlocking, "
               "guard locking), ISO 12100 (safeguard), ISO 13849-1 (external device monitoring)",
     "terms": ("light curtain+", "light grid+", "laser scanner+", "area scanner+", "ossd", "muting+",
               "pressure mat+", "pressure edge+", "safety edge+", "enabling switch+", "enabling device+",
               "two hand+", "guard door+", "guard switch+", "guard lock*", "guard monitor*", "guard interlock+",
               "door interlock+", "gate interlock+", "interlock guard+", "safeguard+", "external device monitoring+",
               "edm")},
    {"group": "protective devices, common practice", "inflect": True,
     "source": "common practice in PLC code, not a standard's term",
     "terms": ("enable switch+", "dead man+", "dead mans+", "pull cord+", "pull wire+", "rope switch+", "rope pull+",
               "safe guard+", "safe zone+", "safe relay+", "safe door+", "safe gate+", "safe brake+", "safe speed+",
               "safe motion+", "safe input+", "safe output+", "safe io+", "saf relay+", "torque off+",
               "cable pull+", "kill switch+", "panic button+", "hold to run+", "three pos enable+",
               "three position enable+")},
    {"group": "protective devices (German)", "inflect": True,
     "source": "the German versions of IEC 61496, ISO 13856, IEC 60204-1 and ISO 14119 (Lichtgitter, Schaltmatte, "
               "Schaltleiste, Zustimmeinrichtung, Zweihandschaltung, Zuhaltung, trennende Schutzeinrichtung); "
               "Seilzug, Reissleine, Schutzzaun, Schutzhaube, Stillstandsueberwachung and the Si- abbreviations are "
               "common practice. Seilzug alone is also a rope hoist: it is excluded and can be released",
     "terms": ("zwei hand+~", "zustimm taster+", "zustimm schalter+", "zustimm einrichtung+",
               "zustimmung(s)? (taster|schalter|einrichtung)+", "seil zug+", "reiss leine+", "schalt matte+",
               "tritt matte+", "schalt leiste+", "licht gitter+~", "licht vorhang+~", "schutz tuer+~",
               "schutz gitter+~", "schutz zaun+~", "schutz haube+", "schutz einrichtung+", "tuer verriegelung+~",
               "zuhaltung+~", "stillstands? ueberwachung+", "si tuer+", "si relais+", "si sps+")},
    {"group": "protective devices (French, Italian, Spanish, Portuguese)", "inflect": True,
     "source": "the national-language versions of IEC 61496 (barriere immaterielle, rideau lumineux, barriera "
               "fotoelettrica, cortina de luz, barreira de luz)",
     "terms": ("barriere immaterielle+", "barrage immateriel+", "rideau lumineux+", "barriera fotoelettrica+", "cortina luz+",
               "cortina de luz+", "barreira luz+", "barreira de luz+")},
    {"group": "general safety words", "inflect": True,
     "source": "common practice: the word safety in a block name, in the languages seen in PLC code, and its usual "
               "misspellings and abbreviations. Not a term from any one standard",
     "terms": ("safety+", "sfty+", "safty+", "saftey+", "sicherheit+", "securite+", "sicurezza+", "seguridad+",
               "seguranca+")},
    {"group": "process safety", "inflect": False,
     "source": "IEC 61511 (SIS, SIF), ESD, HIPPS and burner management (NFPA 85/86, EN 746-2); ESD is also "
               "electrostatic discharge: excluded and can be released",
     "terms": ("sis", "sif", "esd", "hipps", "bms", "burner management+", "f block+", "failsafe+", "fail safe+")},
    {"group": "vendor names", "inflect": False,
     "source": "vendor product names, not standard terms: Siemens F-Runtime and the older SINAMICS name sicherer Halt "
               "(for STO), Rockwell GuardLogix, Pilz PNOZ, F-Safe",
     "terms": ("f runtime+", "sicher(e|er|es|en)? halt+", "guard logix+", "pnoz+", "f safe+")},
)

# Rungstone's substring patterns before the word table (see 2. above), case-insensitive: parse_project.py's and
# pid_forms.py's.
BROAD_RE = re.compile(
    r"(?i)(e[-_ ]?stop|emerg|safety|safe[-_ ]?(?:torque|stop|guard|zone)|(?:^|[^a-z])sto(?:[^a-z]|$)|"
    r"light[-_ ]?curtain|guard[-_ ]?(?:door|switch|lock|monitor)|two[-_ ]?hand|muting|safe[-_ ]?relay|"
    r"f[-_ ]?runtime|"
    # from pid_forms.py's own pattern, which the ops skill used for PID loops before this table
    r"burner[-_ ]?management|guard[-_ ]?logix|"
    # vendor relay names the word splitter cannot split (PNOZmulti reads as "pno zmulti")
    r"pnoz)")

# Ordinary words ending in e that are written before Stop: the e is theirs, not an e-stop's. Only these, only with a
# separator (Line_Stop, LINE_STOP, line-stop) or a lower-case e followed by an upper-case S (LineStop); run together
# (LINESTOP, linestop, Linestop) they cannot be told apart from ESTOP and stay excluded. Every other word, letter or
# prefix before e_stop (xe_stop, be_stop, fbe_stop, Celle_stop, haupte-stop, CableStop) stays excluded.
STOP_WORDS = ("line", "cycle", "machine", "sequence", "phase", "pause", "stage", "time", "pipe")
# Words that, anywhere in a name, keep the emerge exception from applying (Emerge_Stop, EmergingStop, EmergedHalt)
EMERGE_BLOCKERS = ("stop", "halt", "aus", "off", "abschalt", "arret", "parad", "switch", "schalt", "button",
                   "taster", "kreis", "circuit", "relay", "relais", "shutdown", "trip")


def _stop_word_spans(n):
    for m in re.finditer(r"(?i)(%s)([-_ ]+stop|stop)" % "|".join(STOP_WORDS), n):
        word, rest = m.group(1), m.group(2)
        if not _left_edge(n, m.start()):
            continue
        if rest[0] in "-_ " or (word[-1] == "e" and rest[0] == "S"):
            if word.islower() or word.isupper() and rest[0] in "-_ " or word[0].isupper() and word[1:].islower():
                yield m.start(), m.end()


def _left_edge(n, i):
    return i == 0 or not n[i - 1].isalpha() or (n[i].isupper() and n[i - 1].islower())


def _right_edge(n, j):
    """A word visibly ends at j: a non-letter, the end, or a case change after a lower-case letter. In all-caps
    text run together (EMERGENCIA) a word end cannot be seen."""
    return j >= len(n) or not n[j].isalpha() or (n[j].isupper() and n[j - 1].islower())


def _word_spans(rx, guard=None):
    def spans(n):
        if guard and not guard(n):
            return
        for m in re.finditer(rx, n):
            if _left_edge(n, m.start()) and _right_edge(n, m.end()):
                yield m.start(), m.end()
    return spans


def _anywhere_spans(rx):
    def spans(n):
        for m in re.finditer(rx, n):
            yield m.start(), m.end()
    return spans


# (label, spans(name) -> the (start, end) of each ordinary word found, reason)
ORDINARY_WORDS = (
    ("ordinary word before Stop", _stop_word_spans,
     "Line, Cycle, Machine, Sequence, Phase, Pause, Stage, Time and Pipe end in e: LineStop, Cycle_Stop and "
     "MACHINE_STOP are sequence and line stops. Only these words, starting a word, and only when a separator or a "
     "case change shows where the word ends"),
    ("emerge as a verb",
     _word_spans(r"(?i:emerg(?:ence|ent|ing|ed|es|e))",
                 guard=lambda n: not any(b in n.lower() for b in EMERGE_BLOCKERS)),
     "Emergence, Emergent, EmergingFault: the English verb emerge, not emergency; not applied when the name also "
     "holds stop, halt, aus or another word of a safety function (Emerge_Stop stays excluded)"),
    ("commuting, transmuting", _word_spans(r"(?:[Cc]om|[Tt]rans)muting"),
     "the English words, written with a lower-case m; Anlagenmuting, AudioMuting and COMMUTING stay excluded"),
    ("safety factor", _word_spans(r"(?i:safety[-_ ]?factor)"),
     "safety_factor, SafetyFactor: a design margin in a calculation"),
    ("German ordinary compounds",
     _anywhere_spans(r"(?i)not[-_ ]?aus(?:gang(?!s?[-_ ]?t(?:ue|ü)r)|stieg|gabe|tausch|gef(?:ue|ü)hrt)|sicherheits?(?:kopie|abfrage|faktor|frage)|"
                     r"(?:daten|kontakt|zugriffs|netzwerk|informations|versorgungs)sicherheit"),
     "Notausgang (emergency exit), Notausstieg (escape hatch), Notausgabe, not_ausgefuehrt (not executed), "
     "Not_Austausch (no exchange), Sicherheitskopie (backup copy), "
     "Sicherheitsabfrage (confirmation prompt), Sicherheitsfaktor, Sicherheitsfrage, and Daten-, Kontakt-, "
     "Zugriffs-, Netzwerk-, Informations- and Versorgungssicherheit (data, contact, access, network, information "
     "and supply security). Only these letters are "
     "removed: the rest of the name is matched again (SCHUTZTUERNOTAUSGANG stays excluded), and a Notausgang door "
     "(NotausgangTuer, Notausgangstuer) is not removed: emergency-exit doors in guard fences are often monitored"),
)


def masked(name):
    """The name with every ORDINARY_WORDS span replaced by spaces, and the labels of the entries that applied."""
    n = name or ""
    chars, used = list(n), []
    for label, spans, _reason in ORDINARY_WORDS:
        for a, b in spans(n):
            chars[a:b] = " " * (b - a)
            used.append(label)
    return "".join(chars), used


_NAME_WORD_RE = re.compile(r"[A-ZÀ-ÖØ-Þ]+(?![a-zß-öø-ÿ])|[A-ZÀ-ÖØ-Þ]?[a-zß-öø-ÿ]+|\d+")
# the second view: an all-caps run is one word even when lower-case letters follow (NOT_AUSs -> not aus s)
_CAPS_WORD_RE = re.compile(r"[A-ZÀ-ÖØ-Þ]{2,}|[A-ZÀ-ÖØ-Þ]?[a-zß-öø-ÿ]+|[A-ZÀ-ÖØ-Þ]|\d+")


def _letters(word):
    return re.sub(r"\([^)]*\)\??|[?*+~]", "", word)


def _inside_words(term, words):
    """A term may also start inside a word (xnot_aus, fbpull_cord, Hauptnotaus) unless it is an abbreviation or
    starts with a word of one or two letters (sto, sis, e stop, em stop, na kreis): those stand as whole words only."""
    return len(_letters(words[0])) >= 3 and (len(words) > 1 or term[-1] in "+*~")


def _term_rx(term, inflect):
    marks = re.match(r"^(.*?)([+*~]*)$", term)
    body, marks = marks.group(1), marks.group(2)
    words = body.split()
    end = (_INFLECT if inflect else "") + "(?= |$)"
    apart = " ?".join(words)
    # "+" and "*": the last word may run on (NOT_AUSKREIS, not_haltkreis, GuardLocking)
    alts = [apart if ("*" in marks or "+" in marks) else "(?:%s)%s" % (apart, end)]
    if "+" in marks:
        alts.append("".join(words))
    if _inside_words(term, words):
        alts.append("[a-z]+(?:%s)" % alts[0])
        if "+" in marks or "~" in marks or "*" in marks:
            alts.append("[a-z]+" + "".join(words))
    return "|".join(alts)


def _chunk_rx(term):
    """The term run together, anywhere inside one stretch of letters between separators (ZUHALTUNGs, SICHERHEITLINE)."""
    marks = re.match(r"^(.*?)([+*~]*)$", term)
    words = marks.group(1).split()
    if not marks.group(2) or not _inside_words(term, words):
        return None
    return "".join(words)


_TERMS_RX = re.compile(r"(?:^| )(%s)" % "|".join("(?:%s)" % _term_rx(t, g["inflect"])
                                                   for g in SAFETY_TERMS for t in g["terms"]))
# the all-caps view leaves out abbreviations: SOSystem is SO + System, not SOS
_TERMS_CAPS_RX = re.compile(r"(?:^| )(%s)" % "|".join("(?:%s)" % _term_rx(t, g["inflect"])
                                                        for g in SAFETY_TERMS for t in g["terms"]
                                                        if _inside_words(t, re.match(r"^(.*?)[+*~]*$", t).group(1).split())))
_CHUNK_TERMS_RX = re.compile("(%s)" % "|".join(x for g in SAFETY_TERMS for t in g["terms"] for x in [_chunk_rx(t)] if x))


def name_words(name, rx=_NAME_WORD_RE):
    """The words of a name, lower-cased and folded as SAFETY_TERMS expects, joined by single spaces."""
    s = " ".join(w.lower().replace("ü", "ue").replace("ä", "ae").replace("ö", "oe").replace("ß", "ss")
                 for w in rx.findall(name or ""))
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _fold(s):
    s = s.lower().replace("ü", "ue").replace("ä", "ae").replace("ö", "oe").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def word_term(name):
    """The SAFETY_TERMS words a name holds, or None (no exceptions applied: see safety_term). Two views: the words
    of the name, and each stretch of letters between separators run together."""
    for rx, terms in ((_NAME_WORD_RE, _TERMS_RX), (_CAPS_WORD_RE, _TERMS_CAPS_RX)):
        m = terms.search(name_words(name, rx))
        if m:
            return m.group(1)
    for chunk in re.split(r"[^0-9A-Za-zÀ-ÖØ-öø-ÿ]+", name or ""):
        m = _CHUNK_TERMS_RX.search(_fold(chunk))
        if m:
            return m.group(1)
    return None


def broad_term(name):
    """The first BROAD_RE hit in a name, or None (no exceptions applied: see safety_term)."""
    m = BROAD_RE.search(name or "")
    if not m:
        return None
    hit = m.group(1)
    return hit[re.search(r"[A-Za-z]", hit).start():].lower()   # "sto" brings the character before it


def safety_term(name):
    """The safety term a name holds, or None: the ordinary words are removed, then both nets run on the rest."""
    rest, _used = masked(name)
    return word_term(rest) or broad_term(rest)


def why_not(name):
    """The ORDINARY_WORDS entries that removed letters from a name (for reports; tests do not rely on it)."""
    return masked(name)[1]
