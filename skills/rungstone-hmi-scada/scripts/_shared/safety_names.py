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

Every hit is found in the whole, untouched name, with its place (hits). Exceptions (ORDINARY_WORDS) are a short
list of explicit ordinary words, each with its reason. An exception never removes text: it cancels only the hits
that lie wholly inside its word (the e-stop letters inside LineStop), and it applies only when nothing that looks
like safety (SAFETY_LOOKING: safe, guard, protect, emerg, not, schutz, sicher...) appears anywhere else in the name.
So SafeMachineStop, GuardLineStop and SCHUTZTUERNOTAUSGANG stay excluded. Anything not on the list stays excluded: a
name that cannot be told apart from a safety term is taken for one (LINESTOP, xe_stop, EmergePB, Emergence), and
the engineer can release it (--allow-suspected). The cost of a wrong exclusion is a block left out of the analysis;
the cost of a missed one is safety logic analysed as ordinary code.

A few terms are narrowed, only where main did not exclude the name either: Not-Stop and Not-Halt do not take the
English endings when they stand as their own word (NotStopped, Not_Halted are "not stopped"; notstopped
written as one word stays excluded, as on main), a Not- term inside a word does not follow
"can" (Cannot_Halt), torque off and BP AU (French bouton poussoir d'arret d'urgence) stand as whole words only
(TorqueOffset, bpause_command), and urgenc does not take a y (urgency is English; urgence, urgencia are kept).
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
               "cat 1 stop+", "bp au", "au bp", "bouton au+",
               "stop kat 0", "stop kat 1")},
    {"group": "emergency stop (German)", "inflect": True,
     "source": "ISO 13850 Not-Halt and IEC 60204-1 Not-Aus; Not-Stopp, Notabschaltung and the NA/NH abbreviations "
               "are common practice",
     "terms": ("not aus+~", r"not halt(?!(?<=\shalt)(?:ed|ing))+~", r"not stop(?!(?<=\sstop)(?:ped|ping|pable))+~", r"not stopp(?!(?<=\sstopp)(?:ed|ing|able))+~", "not abschaltung+~", "na kreis+",
               "na taster+", "nh kreis+", "nh taster+")},
    {"group": "emergency stop (French, Italian, Spanish, Portuguese)", "inflect": True,
     "source": "the national-language versions of ISO 13850 (arret d'urgence, arresto di emergenza, parada de "
               "emergencia); the emerg* words are in the first group",
     "terms": ("arret urgence+", "arret d urgence+", "urgenc(?!y)+")},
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
               "safe motion+", "safe input+", "safe output+", "safe io+", "saf relay+", "torque off",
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

_NAME_WORD_RE = re.compile(r"[A-ZÀ-ÖØ-Þ]+(?![a-zß-öø-ÿ])|[A-ZÀ-ÖØ-Þ]?[a-zß-öø-ÿ]+|\d+")
# the second view: an all-caps run is one word even when lower-case letters follow (NOT_AUSs -> not aus s)
_CAPS_WORD_RE = re.compile(r"[A-ZÀ-ÖØ-Þ]{2,}|[A-ZÀ-ÖØ-Þ]?[a-zß-öø-ÿ]+|[A-ZÀ-ÖØ-Þ]|\d+")
_CHUNK_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]+")


def _letters(word):
    return re.sub(r"\([^)]*\)\??|[?*+~]", "", word)


def _split(term):
    m = re.match(r"^(.*?)([+*~]*)$", term)
    return m.group(1).split(), m.group(2)


def _inside_words(term, words):
    """A term may also start inside a word (xnot_aus, fbpull_cord, Hauptnotaus) unless it is an abbreviation or
    starts with a word of one or two letters (sto, sis, e stop, em stop, na kreis): those stand as whole words only."""
    return len(_letters(words[0])) >= 3 and (len(words) > 1 or term[-1] in "+*~")


def _not_after(words):
    # Not-Aus, Not-Halt and Not-Stop inside a longer word, but not after "can": Cannot_Halt is English
    return "(?<!can)" if words[0] == "not" else ""


def _term_alts(term, inflect):
    """The ways a term is matched in the word views, as (before, term) regexes on the lower-cased words joined by
    spaces: before is the start of the word a term may start inside (Haupt in Hauptnotaus), else empty."""
    words, marks = _split(term)
    end = (_INFLECT if inflect else "") + "(?= |$)"
    apart = " ?".join(words)
    # "+" and "*": the last word may run on (NOT_AUSKREIS, not_haltkreis, GuardLocking)
    alts = [("", apart if ("*" in marks or "+" in marks) else "(?:%s)%s" % (apart, end))]
    if "+" in marks:
        alts.append(("", "".join(words)))
    if _inside_words(term, words):
        inside = [alts[0][1]] + (["".join(words)] if marks else [])
        for before in ("[a-z]+", "[a-z]+?"):
            alts.extend((before + _not_after(words), "(?:%s)" % core) for core in inside)
    return alts


def _chunk_rx(term):
    """The term run together, anywhere inside one stretch of letters between separators (ZUHALTUNGs, SICHERHEITLINE)."""
    words, marks = _split(term)
    if not marks or not _inside_words(term, words):
        return None
    # in a stretch of letters a word end cannot be seen: the English endings are left out there whatever the case
    return _not_after(words) + re.sub(r"\(\?<=\\s\w+\)", "", "".join(words))


_ALL_TERMS = tuple((t, g["inflect"]) for g in SAFETY_TERMS for t in g["terms"])
# every term alternative on its own, for finding all hits with their places (see safety_term)
# (the hit is the term itself, not the start of the word it is inside: AnnotAusgabe's hit is notAus, which the
# Notausgabe exception holds)
_ALT_RXS = tuple((t, re.compile(r"(?<![^ ])%s(%s)" % a)) for t, inf in _ALL_TERMS for a in _term_alts(t, inf))
# the all-caps view leaves out abbreviations: SOSystem is SO + System, not SOS
_ALT_CAPS_RXS = tuple((t, rx) for t, rx in _ALT_RXS if _inside_words(t, _split(t)[0]))
_CHUNK_RXS = tuple((t, re.compile(c)) for t, _inf in _ALL_TERMS for c in [_chunk_rx(t)] if c)
# the same, joined, for the usual case of a name with no exception word in it
_TERMS_RX = re.compile(r"(?<![^ ])(%s)" % "|".join("(?:%s%s)" % a for t, inf in _ALL_TERMS
                                                   for a in _term_alts(t, inf)))
_TERMS_CAPS_RX = re.compile(r"(?<![^ ])(%s)" % "|".join("(?:%s%s)" % a for t, inf in _ALL_TERMS
                                                         if _inside_words(t, _split(t)[0]) for a in _term_alts(t, inf)))
_CHUNK_TERMS_RX = re.compile("(%s)" % "|".join(rx.pattern for _t, rx in _CHUNK_RXS))


def _fold(s):
    s = s.lower().replace("ü", "ue").replace("ä", "ae").replace("ö", "oe").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _view(name, rx, sep=" "):
    """The pieces rx finds in a name, folded and joined by sep, and for every letter of that text the place in
    the name it came from."""
    out, where = [], []
    for k, m in enumerate(rx.finditer(name or "")):
        if k and sep:
            out.append(sep)
            where.append(m.start())
        for i in range(m.start(), m.end()):
            f = _fold(name[i])
            out.append(f)
            where.extend([i] * len(f))
    return "".join(out), where


def name_words(name, rx=_NAME_WORD_RE):
    """The words of a name, lower-cased and folded as SAFETY_TERMS expects, joined by single spaces."""
    return _view(name, rx)[0]


def word_term(name):
    """The SAFETY_TERMS words a name holds, or None (no exceptions applied: see safety_term). Three views: the
    words of the name, the words with all-caps runs whole, and each stretch of letters between separators."""
    for rx, terms in ((_NAME_WORD_RE, _TERMS_RX), (_CAPS_WORD_RE, _TERMS_CAPS_RX)):
        m = terms.search(name_words(name, rx))
        if m:
            return m.group(1)
    for chunk in _CHUNK_RE.findall(name or ""):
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


def _every(rx, s, group=0):
    """Every match of rx in s, overlapping ones included: one search from each place after the last start."""
    pos = 0
    while pos <= len(s):
        m = rx.search(s, pos)
        if not m:
            return
        yield m.group(group), m.start(group), m.end(group)
        pos = m.start(group) + 1


def hits(name):
    """Every safety hit in a name, as (text, start, end) with start and end places in the name itself: each term
    alternative in each view, and BROAD_RE, at every place it matches. No exceptions applied."""
    n = name or ""
    for word_rx, rxs in ((_NAME_WORD_RE, _ALT_RXS), (_CAPS_WORD_RE, _ALT_CAPS_RXS)):
        s, where = _view(n, word_rx)
        for _t, rx in rxs:
            for text, a, b in _every(rx, s, 1):
                yield text, where[a], where[b - 1] + 1
    for m in _CHUNK_RE.finditer(n):
        s, where = _view(m.group(0), re.compile(r"."), sep="")
        for _t, rx in _CHUNK_RXS:
            for text, a, b in _every(rx, s):
                yield text, m.start() + where[a], m.start() + where[b - 1] + 1
    for text, a, b in _every(BROAD_RE, n, 1):
        yield text.lower(), a, b


# Exceptions. An exception never removes text from a name. It names an ordinary word and cancels only the hits that
# lie wholly inside that word (the e-stop hit "eStop" inside LineStop, "muting" inside Commuting); every other hit,
# found in the whole, untouched name, still excludes it. And it applies only when nothing that looks like safety
# (SAFETY_LOOKING) appears anywhere in the name outside that word: SafeMachineStop, GuardLineStop,
# Notausgang_NotHalt and Sicherheitskopie_Schutz stay excluded although Safe or Guard alone is not a term.

# Ordinary words ending in e that are written before Stop: the e is theirs, not an e-stop's. Only these, only with a
# separator (Line_Stop, LINE_STOP, line-stop) or a lower-case e followed by an upper-case S (LineStop); run together
# (LINESTOP, linestop, Linestop) they cannot be told apart from ESTOP and stay excluded. Every other word, letter or
# prefix before e_stop (xe_stop, be_stop, fbe_stop, Celle_stop, haupte-stop, CableStop) stays excluded.
STOP_WORDS = ("line", "cycle", "machine", "sequence", "phase", "pause", "stage", "time", "pipe")

# Letters that look like safety, as plain stems found anywhere in a name, any case. They are not terms (Safe alone,
# Guard alone and Not alone are ordinary words): they only keep an exception from applying.
SAFETY_LOOKING = ("safe", "safty", "saftey", "sfty", "guard", "protect", "emerg", "emg", "estp", "e-stop",
                  "e_stop", "e stop", "estop", "not", "schutz", "sicher", "secur", "sicur", "segur", "urgen",
                  "arret", "parad", "kill", "panic", "interlock", "curtain", "muting", "ossd", "zweihand", "twohand",
                  "two_hand", "zuhaltung", "verriegel", "lichtgitter", "pnoz", "torque", "pullcord", "pull_cord",
                  # protective devices and stop categories next to a stop word (GateLineStop, ScannerMachineStop,
                  # Category0_MachineStop), English and German
                  "light", "door", "gate", "fence", "scanner", "laser", "edge", "bumper", "cord", "rope", "enabling",
                  "relay", "licht", "tuer", "tür", "zaun", "matte", "leiste", "seil", "zustimm", "relais")
# the same, for words too short or common to find inside others: only as a whole word of the name (LineStop_ES)
SAFETY_LOOKING_WORDS = ("es", "nh", "na", "mat", "tor")
_SAFETY_LOOKING_RX = tuple(re.compile(re.escape(s), re.I) for s in SAFETY_LOOKING) + (
    re.compile(r"(?i)(?:cat(?:egory)?|kat(?:egorie)?)[-_ ]?[01](?![0-9])|stopp?[-_ ]?0(?![0-9])"),
    re.compile(r"(?:^|(?<=[^A-Za-z])|(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z]))(?i:%s)"
               r"(?=$|[^A-Za-z]|(?<=[a-z])[A-Z]|(?<=[A-Z])[A-Z][a-z])" % "|".join(SAFETY_LOOKING_WORDS)))


def _left_edge(n, i):
    return i == 0 or not n[i - 1].isalpha() or (n[i].isupper() and n[i - 1].islower())


def _right_edge(n, j):
    """A word visibly ends at j: a non-letter, the end, or a case change after a lower-case letter. In all-caps
    text run together (COMMUTINGX) a word end cannot be seen."""
    return j >= len(n) or not n[j].isalpha() or (n[j].isupper() and n[j - 1].islower())


def _stop_word_spans(n):
    for m in re.finditer(r"(?i)(%s)([-_ ]+stop|stop)" % "|".join(STOP_WORDS), n):
        word, rest = m.group(1), m.group(2)
        if not _left_edge(n, m.start()):
            continue
        if rest[0] in "-_ " or (word[-1] == "e" and rest[0] == "S"):
            if word.islower() or word.isupper() and rest[0] in "-_ " or word[0].isupper() and word[1:].islower():
                yield m.start(), m.end()


def _word_spans(rx):
    def spans(n):
        for m in re.finditer(rx, n):
            if _left_edge(n, m.start()) and _right_edge(n, m.end()):
                yield m.start(), m.end()
    return spans


def _anywhere_spans(rx):
    def spans(n):
        for m in re.finditer(rx, n):
            yield m.start(), m.end()
    return spans


# (label, spans(name) -> the (start, end) of each ordinary word found, reason). There is no exception for emerge:
# in a PLC name Emerge, EmergePB, Emerge_Brake are short for emergency far more often than the English verb, so
# Emergence, Emergent and EmergingFault stay excluded.
ORDINARY_WORDS = (
    ("ordinary word before Stop", _stop_word_spans,
     "Line, Cycle, Machine, Sequence, Phase, Pause, Stage, Time and Pipe end in e: LineStop, Cycle_Stop and "
     "MACHINE_STOP are sequence and line stops. Only these words, starting a word, and only when a separator or a "
     "case change shows where the word ends. It cancels only the e-stop hit inside the word"),
    ("commuting, transmuting", _word_spans(r"(?:[Cc]om|[Tt]rans)muting"),
     "the English words, written with a lower-case m; it cancels only the muting hit inside the word. "
     "Anlagenmuting, AudioMuting and COMMUTING stay excluded"),
    ("safety factor", _word_spans(r"(?i:safety[-_ ]?factors?)"),
     "safety_factor, SafetyFactor: a design margin in a calculation; it cancels only the safety hit inside it"),
    ("German ordinary compounds",
     _anywhere_spans(r"(?i)not[-_ ]?aus(?:gang(?!s?[-_ ]?(?:t(?:ue|ü)r|tor|door|gate))|stieg|gabe|tausch|"
                     r"gef(?:ue|ü)hrt)|sicherheits?(?:kopie|abfrage|faktor|frage)|"
                     r"(?:daten|kontakt|zugriffs|netzwerk|informations|versorgungs)sicherheit"),
     "Notausgang (emergency exit), Notausstieg (escape hatch), Notausgabe, not_ausgefuehrt (not executed), "
     "Not_Austausch (no exchange), Sicherheitskopie (backup copy), Sicherheitsabfrage (confirmation prompt), "
     "Sicherheitsfaktor, Sicherheitsfrage, and Daten-, Kontakt-, Zugriffs-, Netzwerk-, Informations- and "
     "Versorgungssicherheit (data, contact, access, network, information and supply security). It cancels only "
     "the Not-Aus or Sicherheit hit inside the word. A Notausgang door or gate (NotausgangTuer, NotausgangTor) is "
     "not an exception: emergency-exit doors in guard fences are often monitored"),
)


def exceptions(name):
    """The ORDINARY_WORDS that apply to a name, as (label, start, end): an ordinary word with nothing that looks
    like safety (SAFETY_LOOKING) anywhere in the name outside it."""
    n = name or ""
    out = []
    for label, spans, _reason in ORDINARY_WORDS:
        for a, b in spans(n):
            outside = any(not (a <= s and e <= b) for rx in _SAFETY_LOOKING_RX for _t, s, e in _every(rx, n))
            if not outside:
                out.append((label, a, b))
    return out


def safety_term(name):
    """The safety term a name holds, or None. A hit is cancelled only when it lies wholly inside an ordinary word
    that applies (see exceptions); any other hit excludes the name."""
    applied = exceptions(name)
    if not applied:
        return word_term(name) or broad_term(name)
    for text, a, b in hits(name):
        if not any(x <= a and b <= y for _label, x, y in applied):
            return text
    return None


def why_not(name):
    """The ORDINARY_WORDS entries that cancelled a hit in a name the matcher lets through (for reports; tests do
    not rely on it)."""
    if safety_term(name):
        return []
    applied = exceptions(name)
    return sorted({label for text, a, b in hits(name) for label, x, y in applied if x <= a and b <= y})
