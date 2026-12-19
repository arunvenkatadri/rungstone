"""Safety exclusion by name: one term table and one matcher for every Rungstone skill.

A heuristic on top of the structural signals each reader checks first (safety programs and tasks, safety
signatures, F-blocks, safety instructions, modules and data types): a block that is safety-rated is usually marked
that way in the export, and its name is only a second signal. A safety block with an unrelated name is not caught
by name.

Two nets, and a name is taken for safety when either catches it:

1. Words (SAFETY_TERMS). A name is split into words at _ - . spaces, digits and case changes (FB_NotAus_Kreis ->
   fb not aus kreis, SLSMonitor -> sls monitor, SS1 -> ss 1); words are lower-cased, with ae/oe/ue for umlauts,
   ss for sharp s and other accents dropped. A term matches its words written apart or run together (Not_Halt,
   NotHalt, Nothalt), from a word start to a word end. Term marks:
     "+"  the term may also continue when it is written as one word (Zweihandbedienung, Notabschaltungen);
     "*"  the last word may continue however it is written (GuardLocking);
     "~"  the term may also stand inside a longer word (Hauptnotaus, Anlagennothalt).
   Groups with "inflect" also take plural and inflected endings (GuardDoors, EStopped, SchutzTueren, NotHalte).
2. Letters (BROAD_RE). The substring patterns Rungstone used before the word table (parse_project.py's and
   pid_forms.py's), kept so that nothing they
   caught is let through: all-caps compounds (MAINESTOP, FBESTOP, PARADAEMERGENCIA) and acronyms run into a term
   (HMIEStop) cannot be split into words reliably. A hit of this net is set aside only when ALLOWED says why the
   letters belong to another word; the list is short on purpose and every entry has its reason.

Where a name cannot be told apart, it is excluded: LINESTOP and linestop hold ESTOP, so they are taken for e-stops;
LineStop and Line_Stop are not, because the case change or the separator puts the e in "Line".

Words that start with a term but are ordinary are in SAFETY_TERMS_NOT. The cost of a wrong exclusion is a block left
out of the analysis that the engineer can release (--allow-suspected); the cost of a missed one is safety logic
analysed as ordinary code, so doubtful names are excluded.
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
               "emgcy stop+", "estp", "emo", "epo", "protective stop+", "stop category 0", "stop category 1",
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
               "safe motion+", "safe input+", "safe output+", "torque off+", "hold to run+", "three pos enable+",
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
     "terms": ("barriere immaterielle+", "rideau lumineux+", "barriera fotoelettrica+", "cortina luz+",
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

# Words that start with (or hold) a term but are ordinary. Matched at the start of the word the term is found in.
SAFETY_TERMS_NOT = (r"[a-z]*(?:notausgang|notausstieg|notausgabe)|sicherheits?(?:kopie|abfrage|faktor|frage)|"
                    r"safety ?factor|emergence|emergent|emerging|emerge[ds]?(?= |$)")

# Rungstone's substring patterns before the word table (see 2. above), case-insensitive: parse_project.py's and
# pid_forms.py's.
BROAD_RE = re.compile(
    r"(?i)(e[-_ ]?stop|emerg|safety|safe[-_ ]?(?:torque|stop|guard|zone)|(?:^|[^a-z])sto(?:[^a-z]|$)|"
    r"light[-_ ]?curtain|guard[-_ ]?(?:door|switch|lock|monitor)|two[-_ ]?hand|muting|safe[-_ ]?relay|"
    r"f[-_ ]?runtime|"
    # from pid_forms.py's own pattern, which the ops skill used for PID loops before this table
    r"burner[-_ ]?management|guard[-_ ]?logix)")

def _word_ends(n, i, rx):
    """rx matches at n[i:] and its match ends a word: at a non-letter, or at a case change after a lower-case letter
    (EmergingFault). In all-caps text (EMERGENCIA) a word end cannot be seen, so it does not end there."""
    m = re.match(rx, n[i:])
    if not m:
        return False
    j = i + m.end()
    return j >= len(n) or not n[j].isalpha() or (n[j].isupper() and n[j - 1].islower())


def _boundary_in(n, i, rx):
    """rx matches at n[i:] and the letters it matches hold a separator or a lower-to-upper case change."""
    m = re.match(rx, n[i:])
    if not m:
        return False
    seg = n[i:i + m.end()]
    return any(c in "-_ " for c in seg) or any(seg[k].isupper() and seg[k - 1].islower() for k in range(1, len(seg)))


# Why a BROAD_RE hit may be set aside: (name, test on the name and the hit's start, reason).
ALLOWED = (
    ("e of another word before Stop",
     lambda n, i: n[i] == "e" and i > 0 and n[i - 1].islower() and _boundary_in(n, i, r"(?i)e[-_ ]?stop"),
     "LineStop, Line_Stop, cycle_stop, MachineStop, FiresTop: a lower-case e inside a lower-case word, with a case "
     "change or a separator within the e-stop letters, belongs to that word. All-caps or run-together forms "
     "(LINESTOP, linestop, Westop) cannot be told apart from ESTOP and stay excluded"),
    ("emerge as a verb",
     lambda n, i: _word_ends(n, i, r"(?i:emerg(?:ence|ent|ing|ed|es|e))"),
     "Emergence, Emergent, EmergingFault: the English verb emerge, not emergency"),
    ("muting inside another word",
     lambda n, i: n[i] == "m" and (n[max(0, i - 3):i] in ("com", "Com") or n[max(0, i - 5):i] in ("trans", "Trans")),
     "Commuting, transmuting: the English words, written with a lower-case m. Every other word that holds muting "
     "(Anlagenmuting, AudioMuting) and all-caps COMMUTING stay excluded"),
    ("safety factor",
     lambda n, i: _word_ends(n, i, r"(?i:safety[-_ ]?factor)"),
     "safety_factor, SafetyFactor: a design margin in a calculation"),
)

_NAME_WORD_RE = re.compile(r"[A-ZÀ-ÖØ-Þ]+(?![a-zß-öø-ÿ])|[A-ZÀ-ÖØ-Þ]?[a-zß-öø-ÿ]+|\d+")


def _term_rx(term, inflect):
    marks = re.match(r"^(.*?)([+*~]*)$", term)
    body, marks = marks.group(1), marks.group(2)
    words = body.split()
    end = (_INFLECT if inflect else "") + "(?= |$)"
    alts = []
    if "*" in marks:
        alts.append(" ?".join(words))
    else:
        alts.append("(?:%s)%s" % (" ?".join(words), end))
    if "+" in marks:
        alts.append("".join(words))
    if "~" in marks:
        alts.append("[a-z]+" + "".join(words))
    return "|".join(alts)


_TERMS_RX = re.compile(r"(?:^| )(%s)" % "|".join("(?:%s)" % _term_rx(t, g["inflect"])
                                                   for g in SAFETY_TERMS for t in g["terms"]))
_TERMS_NOT_RX = re.compile(SAFETY_TERMS_NOT)


def name_words(name):
    """The words of a name, lower-cased and folded as SAFETY_TERMS expects, joined by single spaces."""
    s = " ".join(w.lower().replace("ü", "ue").replace("ä", "ae").replace("ö", "oe").replace("ß", "ss")
                 for w in _NAME_WORD_RE.findall(name or ""))
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def word_term(name):
    """The SAFETY_TERMS words a name holds, or None."""
    s = name_words(name)
    pos = 0
    while True:
        m = _TERMS_RX.search(s, pos)
        if not m:
            return None
        if not _TERMS_NOT_RX.match(s, m.start(1)):
            return m.group(1)
        pos = m.start(1) + 1


def why_not(name):
    """For a name the broad net or a word term catches but safety_term() does not take: the ALLOWED or
    SAFETY_TERMS_NOT entry that sets it aside. None when no entry applies."""
    labels = [allowed_reason(name, m.start(1) + re.search(r"[A-Za-z]", m.group(1)).start())
              for m in BROAD_RE.finditer(name or "")]
    if labels and all(labels):
        return labels[0]
    s = name_words(name)
    for m in re.finditer(r"(?:^| )([a-z])", s):
        if _TERMS_NOT_RX.match(s, m.start(1)):
            return "ordinary word that starts with a term (SAFETY_TERMS_NOT)"
    return None


def allowed_reason(name, start):
    """Why the BROAD_RE hit at `start` in `name` is not a safety term, or None."""
    for label, test, _reason in ALLOWED:
        if test(name, start):
            return label
    return None


def broad_term(name):
    """The first BROAD_RE hit in a name that ALLOWED does not set aside, or None."""
    for m in BROAD_RE.finditer(name or ""):
        hit = m.group(1)
        i = m.start(1) + re.search(r"[A-Za-z]", hit).start()   # "sto" brings the character before it
        if not allowed_reason(name, i):
            return name[i:m.end(1)].lower()
    return None


def safety_term(name):
    """The safety term a name holds (words first, then the broad net), or None."""
    return word_term(name) or broad_term(name)
