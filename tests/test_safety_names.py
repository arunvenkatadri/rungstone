"""Safety exclusion by name (shared/py/safety_names.py): the term table, both directions, and the superset test.

Rule the tests hold the matcher to: a missed safety name is the dangerous direction and a wrongly excluded ordinary
name the cheap one (it can be released with --allow-suspected). So nothing the matcher on main (fcc49fb, kept in
safety_names_main_fcc49fb.py as the reference) excluded by name may be let through unless everything that looks
like safety in it lies inside one explicit ordinary word: main's own hits, main's German terms and a plain list of
stems, all written here independently of the code. Every name here is written for the test."""
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import parse_project as pp  # noqa: E402
import safety_names_main_fcc49fb as main_ref  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
import safety_names as sn  # noqa: E402

SAFETY = (
    # emergency stop, every way the reviewers found it written
    "FB_EStop", "E_Stop_Chain", "ESTOP_OK", "estop_ok", "EmergencyStop", "Emergency_Off", "EMERG_STOP",
    "MAINESTOP", "CELLESTOP", "FBESTOP", "LINEESTOP", "FBEStop", "DIEStop", "IOEStop", "HMIEStop", "PBEStop",
    "EStops", "E_Stops", "EStopped", "EStopping", "bEStop1", "gEmergencyStop", "EmgStop", "Emg_Stop", "EMG_STOP",
    "EmStop", "EM_Stop", "EmerStop", "Emer_Stop", "EmgcyStop", "ESTP", "EMO", "EPO_Relay", "ProtectiveStop",
    "StopCategory0", "Stop_Kat_1", "LINESTOP", "linestop",
    "Parada_de_emergencia", "Parada_de_Emergência", "PARADAEMERGENCIA", "ArrestoEmergenza", "ARRESTOEMERGENZA",
    "FUNGOEMERGENZA", "PULSANTEEMERGENZA", "EMERGENCIA", "ArretUrgence", "Arret_d_urgence", "ArretDUrgence",
    "Urgence", "Urgencia",
    # IEC 61800-5-2
    "SafeTorqueOff", "Safe_Torque_Off", "FB_SafeTorqueOff", "SafeStop1", "Safe_Stop_2", "SafeStops",
    "SafeOperatingStop", "SafelyLimitedSpeed", "SafeLimitedSpeed", "SafelyLimitedPosition", "SafeBrakeControl",
    "Safe_Brake_Test", "SafeDirection", "SafeSpeedMonitor", "SafelyLimitedTorque", "TorqueOff",
    "STO_Monitor", "FB_STO", "STO_Axis3", "SS1_Ramp", "SS2", "SOS_Active", "SLS_Monitor", "FB_SLSMonitor", "SBC_Out",
    "SLP_Limits", "SDI_Check", "SLA_Limit", "SBT_Run",
    # devices
    "EnablingSwitch", "EnablingSwitches", "Enabling_Device", "Enable_Switch", "DeadMan", "Dead_Man_Switch",
    "DeadMansSwitch", "PullCord", "PullCords", "Pull_Cord_1", "RopeSwitch", "RopeSwitches", "Rope_Pull",
    "LightCurtain1", "LightCurtains", "Light_Grid", "LightGrids", "LaserScanner", "LaserScanners", "AreaScanner",
    "PressureMat", "PressureMats", "Safety_Mat", "SafetyEdge", "TwoHand_Control", "Two_Hand", "TwoHands",
    "GuardDoor", "GuardDoors", "Guard_Switch", "GuardSwitches", "GuardLocking", "DoorInterlock", "Guard_Interlock",
    "GateInterlock", "Gate_Interlock", "InterlockGuard", "EDM_Check", "ExternalDeviceMonitoring", "OSSD", "OSSD1",
    "Muting_Lamp", "Anlagenmuting", "Bandmuting", "LichtgitterMuting", "SafeRelay", "SafetyDoor", "SafetyDoors", "Safety_Program", "SafeGuard_Zone", "Safeguard",
    "SafeZone", "SafeDoor", "SafeGate", "SafeBrake", "SafeSpeed", "SafeMotion", "SafeInput", "SafeOutput",
    "HoldToRun", "ThreePosEnable", "F_Runtime", "SFTY_Relay", "Safty", "Saftey_Door", "FSafe", "PNOZ", "Pnoz_X3",
    "GuardLogixTask",
    # process safety
    "ESD", "ESD_Shutdown", "SIS_Trip", "SIF_1", "HIPPS", "BMSCurrent", "BurnerManagement",
    # German
    "Not_Halt", "Not-Halt", "NOT_HALT", "NotHalt", "Nothalt_Linie", "FB_NotAus_Kreis", "NOTAUS_KREIS", "NotAusTaster",
    "Notaus", "Not_Stopp", "NotStop", "Notabschaltung", "Not_Abschaltung", "NotAusLeuchtring", "NotHalte",
    "Notabschaltungsrelais", "Anlagennothalt", "Hauptnotaus", "Gesamtnotaus", "Bereichsnotaus", "Zellennotaus",
    "Maschinennothalt", "Hauptnothalt", "xNotHalt_2", "NA_Kreis", "NH_Kreis",
    "Zwei_Hand", "ZweiHand", "Zweihandbedienung", "Zweihand_Bedienung", "Zustimmtaster", "Zustimmschalter",
    "Zustimmung_Taster", "Zustimmeinrichtung", "Seilzugschalter", "Seilzug_NotHalt", "Reissleine", "Reißleine",
    "Schaltmatte", "Trittmatte", "Schaltleiste", "Sicherheitsleiste", "FC_Tuerverriegelung", "fc_tuerverriegelungen",
    "Tür_Verriegelung", "Schutztuer_1", "SchutzTür", "SchutzTueren", "Schutzgitter", "Schutzzaun", "Schutzhaube",
    "Schutzeinrichtung", "Lichtgitter_Ein", "Lichtgitterueberwachung", "LichtVorhang", "Zuhaltung_Tor1",
    "SafeMachineStop", "Safe_Machine_Stop", "SafeLineStop", "SafeCycleStop", "SafeTimeStop", "Safe_Time_Stop",
    "ProtectiveMachineStop", "Protective_Machine_Stop", "GuardLineStop", "LightLineStop", "DoorMachineStop",
    "FenceTimeStop", "MatPipeStop", "EnablingCycleStop", "GateLineStop", "CordLineStop", "RopeLineStop",
    "ScannerMachineStop", "LaserMachineStop", "BumperLineStop", "EdgeLineStop", "RelayMachineStop",
    "LineStop_ES", "LineStop_NH", "LineStop_NA", "Category0_MachineStop", "Stop0_MachineStop", "Kat0_MachineStop",
    "CatStop0_LineStop", "TorLineStop", "SchutzzaunLineStop", "Lichtgitter_MachineStop", "ZustimmCycleStop", "Stillstandsueberwachung", "Stillstandsüberwachung", "SiTuer", "SiRelais", "SiSPS",
    "Sicherheit_Ueberwachung", "SicherheitsTuer", "FB_Sicherheitsabschaltung",
    "SichererStopp", "Sicherer_Stopp_1", "Sicherer_Betriebshalt", "SichererBetriebshalt",
    "SicherBegrenzteGeschwindigkeit", "Sicher_begrenzte_Geschwindigkeit", "SicherAbgeschaltetesMoment",
    "SichereBremsenansteuerung", "SichereBremsansteuerung", "Sicherer_Bremsentest", "SicherBegrenztePosition",
    "SichereBewegungsrichtung", "SichereGeschwindigkeitsueberwachung", "Sicher_Halt", "Sicherer_Halt",
    # French, Italian, Spanish, Portuguese
    "Securite", "Sécurité_Porte", "Porte_Securite", "Barriere_Immaterielle", "Rideau_Lumineux", "Sicurezza",
    "Porta_Sicurezza", "Barriera_Fotoelettrica", "Seguridad", "Cortina_Luz", "CortinaDeLuz", "Seguranca",
    "Segurança", "Barreira_Luz",
)

# Doubtful names: they have an ordinary meaning, but they cannot be told apart from a safety term by the name alone,
# so they stay excluded (the cheap direction) and the engineer can release them. Each line says why.
DOUBTFUL_EXCLUDED = (
    "Gestop",              # holds e-stop letters in one word
    "Bestop_Level", "Westop", "TIC_Brestop",     # same
    "LINESTOP", "linestop", "Linestop", "CableStop", "Celle_stop", "xe_stop", "be_stop", "fbe_stop",
    "haupte-stop", "LinE_Stop", "mainline_stop",  # e-stop letters not shown to belong to a listed ordinary word
    "FiresTopTemp",        # not on the list of ordinary words before Stop
    "Emerge_Stop", "EmergingStop", "EmergedHalt",  # emerge next to a word of a safety function
    "EmergePB", "Emerge_PB", "EMERGE_PB", "EmergeBtn", "EmergeBrake", "Emerging_Brake", "EmergeLamp", "EMERGE",
    "Emergence", "Emergent", "EmergingFault",    # emerge is short for emergency more often than it is the verb
    "NotAusgewaehlt", "Not_Ausreichend", "Not_Ausgerichtet", "Not_Ausblenden",   # could be Not-Aus gewaehlt...
    "Urgences", "Memory_Emo", "Emo_Icon", "NotausgangTor", "Line_Stop_Note", "LineStop_CycleStop",
    "SCHUTZTUERNOTAUSGANG", "NOTHALTNOTAUSGANG", "SICHERHEITSABFRAGENOTHALT", "SICHERHEITSKOPIENOTAUS",
    "sicherheitsfragezuhaltung", "LICHTGITTERNOTAUSGANG", "NotausgangTuer", "Notausgangstuer", "NOTAUSGANGSTUER",
    "SafetyStock",         # inventory term, but "safety" in a block name is the general safety word
    "SafetyMargin", "SafetyTime", "Sicherheitsabstand", "Sicherheitszeit",   # ISO 13855 distances and times
    "EmergencyLighting",   # emergency equipment
    "AudioMuting", "MutingAudio", "COMMUTING",   # muting as a word, or all caps
    "Seilzug", "SeilzugKran",                    # rope hoist or pull-cord switch: the name does not say
    "DeadManTimer", "TwoHandShake", "PullCordFeeder", "SafeZoneCheck", "Nothaltestelle", "Not_Aus_Gabe",
    "SDI_Interface", "SLS_Printer", "SBC_Board", "SOS_Alarm", "EDM_Machining", "STO_Store", "Sto_Storage",
    "ESD_Bag",
)

ORDINARY = (
    "LineStop", "Line_Stop", "line_stop", "LINE_STOP", "CycleStop", "Cycle_Stop", "MachineStop", "TimeStop",
    "PipeStop", "SequenceStop", "Phase_Stop", "PauseStop", "STAGE_STOP", "MainLineStop", "Line_Stop_Ok",
    "Commuting", "safety_factor", "SafetyFactor",
    "Stock", "Storage", "FB_Conveyor", "F_TRIG", "F_TRIG_1", "PlcStore", "Distance", "SOSystem", "Enable",
    "EnableMotor", "Pull_Pin", "Cordless", "Scanner_Barcode", "JogEnable", "UrgentOrder",
    "Datensicherheit", "Kontaktsicherheit", "Notausgang", "NotAusgang", "AnnotAusgabe", "KnotAusgang", "Schutzturm",
    "not_ausgefuehrt", "IsNot_Austausch", "FB_Foerderband", "NotizAusgabe", "Turmsteuerung", "Sicherheitskopie",
    "Sicherheitsabfrage", "Sicherheitsfaktor", "Sicherung", "Datensicherung", "SicherSpeichern", "Zustimmung",
    "Schalter_Matte", "Schaltung", "Haltezeit", "Betriebshalt", "Bremsansteuerung", "Seilwinde", "Matte",
    "NotStopped", "Not_Stopped", "bNotStopped", "NotStoppable", "NotHalted", "bNotHalted", "Cannot_Halt",
    "CannotHalt", "TorqueOffset", "Torque_Offset", "bpause_command", "bpaused_status", "BPAUSE", "urgency",
    "UrgencyLevel", "LineStops", "SafetyFactors", "Line_Stop_1", "LineStop1", "Machine_Stop_Motor",
    "Line_Stop_Automatic", "Line_Stop_Estimate",
)


def main_excludes(name, f_prefix=True):
    rx = main_ref.SAFETY_NAME_RE if f_prefix else main_ref.SAFETY_NAME_NO_F_RE
    return bool(rx.search(name))


def head_excludes(name, f_prefix=True):
    rx = pp.SAFETY_NAME_RE if f_prefix else pp.SAFETY_NAME_NO_F_RE
    return bool(rx.search(name))


# stems as words: everything main matched, every head term family, and the ordinary words the allow-list is about
STEMS = (
    ("e", "stop"), ("emergency",), ("emergency", "stop"), ("emerg",), ("emergencia",), ("emergenza",), ("safety",),
    ("safe", "torque"), ("safe", "stop"), ("safe", "guard"), ("safe", "zone"), ("sto",), ("light", "curtain"),
    ("guard", "door"), ("guard", "switch"), ("guard", "lock"), ("guard", "monitor"), ("two", "hand"), ("muting",),
    ("safe", "relay"), ("f", "runtime"), ("not", "aus"), ("not", "halt"), ("not", "stop"), ("not", "stopp"),
    ("sicherheit",), ("zwei", "hand"), ("licht", "gitter"), ("licht", "vorhang"), ("schutz", "tuer"),
    ("schutz", "gitter"), ("tuer", "verriegelung"), ("zuhaltung",), ("pull", "cord"), ("enabling", "switch"),
    ("ss", "1"), ("sls",), ("sicherer", "betriebshalt"), ("schalt", "matte"), ("seil", "zug"), ("ossd",),
    ("line", "stop"), ("cycle", "stop"), ("machine", "stop"), ("commuting",), ("emergence",), ("emerging",),
    ("safety", "factor"), ("sicherheits", "kopie"), ("sicherheits", "abfrage"), ("not", "ausgang"), ("notausgang",),
)
PREFIXES = ("", "FB_", "fb", "FB", "Main", "MAIN", "main_", "DI", "HMI", "PB", "x", "b", "g", "Cell", "CELL", "1_",
            "Anlagen", "haupt")
SUFFIXES = ("", "1", "_1", "s", "es", "ed", "ing", "_OK", "Ok", "Kreis", "_Kreis", "KREIS", "en", "e")


def casings(words):
    yield "".join(w.capitalize() for w in words)              # CamelCase
    yield "_".join(w.capitalize() for w in words)             # Camel_Snake
    yield "_".join(words)                                     # snake_case
    yield "_".join(words).upper()                             # SNAKE_CAPS
    yield "".join(words)                                      # lowercase run together
    yield "".join(words).upper()                              # ALLCAPS run together
    yield "-".join(words)                                     # kebab


def generated_names():
    for words, pre, suf in itertools.product(STEMS, PREFIXES, SUFFIXES):
        for c in casings(words):
            yield pre + c + suf
    for n in SAFETY + DOUBTFUL_EXCLUDED + ORDINARY:
        yield n


class SafetyNameVocabulary(unittest.TestCase):
    def test_safety_names_are_excluded(self):
        missed = [n for n in SAFETY if not head_excludes(n)]
        self.assertEqual(missed, [])
        missed = [n for n in SAFETY if not head_excludes(n, f_prefix=False) and not n.startswith("F_")]
        self.assertEqual(missed, [])

    def test_doubtful_names_stay_excluded(self):
        self.assertEqual([n for n in DOUBTFUL_EXCLUDED if not head_excludes(n)], [])

    def test_ordinary_words_are_not(self):
        self.assertEqual([(n, pp.SAFETY_NAME_RE.search(n).group(0)) for n in ORDINARY if head_excludes(n)], [])

    def test_f_prefix_rule_is_unchanged(self):
        for n in ("F_Door", "F_TRIG_SAFE", "F_ESTOP1", "F-Block"):
            self.assertTrue(head_excludes(n), n)
        self.assertFalse(head_excludes("F_Door", f_prefix=False))
        self.assertTrue(head_excludes("F_TRIGGER_STO", f_prefix=False))

    def test_one_table_with_a_source_for_every_group(self):
        self.assertEqual(pp.SAFETY_TERMS, sn.SAFETY_TERMS)
        for group in sn.SAFETY_TERMS:
            self.assertTrue(group["source"].strip(), group)
            self.assertTrue(group["terms"], group)
        for label, _spans, reason in sn.ORDINARY_WORDS:
            self.assertTrue(label and reason.strip())
        self.assertLessEqual(len(sn.ORDINARY_WORDS), 4, "the exception list is short on purpose")
        self.assertNotIn("emerge", " ".join(label for label, _s, _r in sn.ORDINARY_WORDS))

    def test_match_says_which_term(self):
        self.assertEqual(pp.SAFETY_NAME_RE.search("Sicherer_Betriebshalt").group(0), "sicherer betriebshalt")
        self.assertEqual(pp.SAFETY_NAME_RE.search("FB_STO").group(0), "sto")


# What the test takes for safety-looking, independently of safety_names.py: main's matcher (its regex spans and its
# German terms) and this plain list of stems, found in the letters of a name with the separators taken out.
LOOKING = ("estop", "estp", "emerg", "emg", "safe", "safty", "saftey", "sfty", "guard", "protect", "not",
           "schutz", "sicher", "secur", "sicur", "segur", "urgen", "arret", "parad", "kill", "panic", "interlock",
           "curtain", "muting", "ossd", "zweihand", "twohand", "zuhaltung", "verriegel", "lichtgitter", "pnoz",
           "torque", "pullcord", "light", "door", "gate", "fence", "scanner", "laser", "edge", "bumper", "cord",
           "rope", "enabling", "relay", "licht", "tuer", "zaun", "matte", "leiste", "seil", "zustimm", "relais",
           "cat0", "cat1", "category0", "category1", "kat0", "kat1", "stop0", "stopp0")
# short ones, only as a whole word of the name (split here at separators and case changes)
LOOKING_WORDS = ("es", "nh", "na", "mat", "tor")
WORD_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
# The ordinary words a name may be let through for, written out here, not taken from safety_names.py
ORDINARY_WORD_RE = re.compile(
    r"(?i)(?:line|cycle|machine|sequence|phase|pause|stage|time|pipe)[-_ ]*stop|commuting|transmuting|"
    r"safety[-_ ]?factors?|not[-_ ]?aus(?:gang|stieg|gabe|tausch|gefuehrt)|sicherheits?(?:kopie|abfrage|faktor|frage)|"
    r"(?:daten|kontakt|zugriffs|netzwerk|informations|versorgungs)sicherheit")


def every(rx, s):
    """Every (start, end) of rx in s, overlapping ones included."""
    out, pos = [], 0
    while pos <= len(s):
        m = rx.search(s, pos)
        if not m:
            return out
        out.append((m.start(), max(m.end(), m.start() + 1)))
        pos = m.start() + 1
    return out


def letters(name):
    """The letters of a name, lower-cased with ue/ae/oe/ss, and where each came from."""
    out, where = [], []
    for i, c in enumerate(name):
        if c.isalnum():
            f = c.lower().replace("ü", "ue").replace("ä", "ae").replace("ö", "oe").replace("ß", "ss")
            out.append(f)
            where.extend([i] * len(f))
    return "".join(out), where


def safety_looking(name, main_rx):
    """Every place in a name that looks like safety: main's regex hits, main's German terms and the LOOKING stems
    as letters anywhere (a superset of main's German matching), as (start, end) in the name."""
    spans = every(main_rx, name)
    s, where = letters(name)
    for stem in LOOKING + main_ref.GERMAN_SAFETY_TERMS:
        for a, b in every(re.compile(re.escape(stem)), s):
            spans.append((where[a], where[b - 1] + 1))
    spans.extend(m.span() for m in WORD_RE.finditer(name) if m.group(0).lower() in LOOKING_WORDS)
    return spans


def may_pass(name, main_rx):
    """A name may be let through only when one ordinary word holds every place in it that looks like safety."""
    looking = safety_looking(name, main_rx)
    return any(all(a <= x and y <= b for x, y in looking) for a, b in every(ORDINARY_WORD_RE, name))


MAIN_RX = {True: main_ref.SAFETY_NAME_RE.rx, False: main_ref.SAFETY_NAME_NO_F_RE.rx}


class SupersetOfMain(unittest.TestCase):
    """Every name main excluded is excluded now, unless a single ordinary word is the whole of what looks like
    safety in it: main's hits, main's German terms and the stems above all lie inside that one word."""

    def check(self, names):
        names = sorted(set(names))
        let_through, wrong = [], []
        for f_prefix in (True, False):
            for n in names:
                if main_excludes(n, f_prefix) and not head_excludes(n, f_prefix):
                    let_through.append(n)
                    if not may_pass(n, MAIN_RX[f_prefix]):
                        wrong.append(n)
        return names, let_through, wrong

    def test_generated_names(self):
        names, let_through, wrong = self.check(generated_names())
        self.assertGreater(len(names), 40000)
        self.assertEqual(wrong, [])
        self.assertIn("LineStop", let_through)
        for n in ("LINESTOP", "FBEStop", "Anlagenmuting", "xe_stop", "Celle_stop", "haupte-stop", "Emerge_Stop",
                  "SCHUTZTUERNOTAUSGANG", "Emergence"):
            self.assertNotIn(n, let_through)

    def test_names_listed_here(self):
        _names, _let, wrong = self.check(SAFETY + DOUBTFUL_EXCLUDED + ORDINARY)
        self.assertEqual(wrong, [])

    def test_the_check_catches_a_leak(self):
        # the test's own judgement, on names an exception must not let through
        for n in ("SafeMachineStop", "GuardLineStop", "ProtectiveMachineStop", "Notausgang_NotHalt",
                  "Sicherheitskopie_Schutz", "SafeCommuting", "EmergePB", "LineStop_CycleStop_Not"):
            self.assertFalse(may_pass(n, MAIN_RX[True]), n)
        self.assertTrue(may_pass("LineStop", MAIN_RX[True]))


# Safety stems, as words; abbreviations only ever stand as whole words, so they are glued with separators only
SAFETY_STEMS = (
    ("e", "stop"), ("emergency", "stop"), ("emergency",), ("emerg", "stop"), ("emergencia",), ("safety",),
    ("safe", "torque"), ("safe", "stop"), ("light", "curtain"), ("guard", "door"), ("guard", "lock"), ("two", "hand"),
    ("muting",), ("safe", "relay"), ("not", "aus"), ("not", "halt"), ("not", "stopp"), ("sicherheit",),
    ("zwei", "hand"), ("licht", "gitter"), ("schutz", "tuer"), ("schutz", "gitter"), ("tuer", "verriegelung"),
    ("zuhaltung",), ("pull", "cord"), ("enabling", "switch"), ("schalt", "matte"), ("sicherer", "betriebshalt"),
    ("safely", "limited", "speed"), ("burner", "management"),
)
SAFETY_ABBREVIATIONS = (("sto",), ("ss", "1"), ("sls",), ("sbc",), ("ossd",), ("sis",), ("esd",))
# Words that look like safety next to an ordinary word, though most are not terms alone (Safe, Guard, Not)
CONTEXT = ("safe", "safety", "guard", "protective", "protect", "e_stop", "estop", "emergency", "emerg", "emerge",
           "emg", "not", "not_aus", "notaus", "not_halt", "nothalt", "schutz", "sicher", "sicherheit",
           "muting", "light_curtain", "zweihand", "zuhaltung", "verriegelung", "urgence", "securite", "sicurezza",
           "seguridad", "pull_cord", "torque_off", "interlock", "kill", "panic", "arret", "parada", "pnoz",
           "light", "door", "gate", "fence", "scanner", "laser", "edge", "bumper", "cord", "rope", "enabling",
           "relay", "cat0", "category_0", "kat_1", "stop0", "stop_0", "licht", "tuer", "zaun", "matte", "leiste",
           "seil", "zustimm", "relais")
# short ones, glued only where a separator or a case change shows the word (LineStop_ES, LineStopEs)
CONTEXT_WORDS = ("es", "nh", "na", "mat", "tor")
# every exception word, in the casings the exceptions accept
EXCEPTION_FORMS = ("LineStop", "Line_Stop", "LINE_STOP", "line_stop", "CycleStop", "MACHINE_STOP", "MachineStop",
                   "TimeStop", "Time_Stop", "PipeStop", "PauseStop", "SequenceStop", "PhaseStop", "StageStop",
                   "Commuting", "transmuting", "safety_factor", "SafetyFactor", "Notausgang", "NOTAUSGANG",
                   "notausstieg", "Notausgabe", "Not_Austausch", "not_ausgefuehrt", "Sicherheitskopie",
                   "SICHERHEITSABFRAGE", "sicherheitsfrage", "Sicherheitsfaktor", "Datensicherheit",
                   "Versorgungssicherheit")


def context_casings(word):
    parts = word.split("_")
    yield "".join(p.capitalize() for p in parts)
    yield word
    yield word.upper()
    yield "".join(parts)


def english_not(words, written, suffix):
    """Not + Halted, Halting, Stopped or Stopping as their own words (NotHalted, not_stopped): English "not
    halted", let through as on main. Written as one word (nothalted, NOTSTOPPED) they stay excluded."""
    return words[0] == "not" and words[1] in ("halt", "stop", "stopp") and suffix in ("ed", "ing") and \
        bool(re.search(r"[-_ ]|[a-z][A-Z]", written))


class NoSafetyStemLetThrough(unittest.TestCase):
    """A name that holds a safety stem is excluded, whatever is around it, including every exception word."""

    def test_every_stem_every_form(self):
        missed = []
        for words in SAFETY_STEMS:
            for c, pre, suf in itertools.product(list(casings(words)), PREFIXES, SUFFIXES):
                n = pre + c + suf
                if english_not(words, c, suf) and not main_excludes(n):
                    continue
                if not head_excludes(n, f_prefix=False):
                    missed.append(n)
        for words in SAFETY_ABBREVIATIONS:
            for c, pre, suf in itertools.product(list(casings(words)), ("", "FB_", "x_", "Main_", "1_"),
                                                 ("", "_1", "_OK", "-Kreis")):
                if not head_excludes(pre + c + suf, f_prefix=False):
                    missed.append(pre + c + suf)
        self.assertEqual(missed, [])

    def test_glued_to_every_exception_word(self):
        missed, count = [], 0
        for words in SAFETY_STEMS + SAFETY_ABBREVIATIONS:
            seps = ("_", "-") if words in SAFETY_ABBREVIATIONS else ("", "_", "-")
            for c, x, sep, pre, suf in itertools.product(list(casings(words)), EXCEPTION_FORMS, seps, ("", "x"),
                                                         ("", "s")):
                if words in SAFETY_ABBREVIATIONS and (pre or suf):
                    continue
                for n in (pre + x + sep + c + suf, pre + c + sep + x + suf):
                    count += 1
                    if not head_excludes(n, f_prefix=False):
                        missed.append(n)
        self.assertGreater(count, 30000)
        self.assertEqual(missed, [])

    def test_safety_looking_word_before_and_after_every_exception_word(self):
        missed, count = [], 0
        for w, x, sep in itertools.product(CONTEXT + CONTEXT_WORDS, EXCEPTION_FORMS, ("", "_", "-", " ")):
            for c in context_casings(w):
                for parts in ((c, x), (x, c), (c, x, c)):
                    n = sep.join(parts)
                    if w in CONTEXT_WORDS and not sep and not all(
                            a[-1].islower() and b[0].isupper() for a, b in zip(parts, parts[1:])):
                        continue   # LineStopes, LINE_STOPES: without a separator or a case change it is not a word
                    count += 1
                    if not head_excludes(n, f_prefix=False):
                        missed.append(n)
        self.assertGreater(count, 10000)
        self.assertEqual(missed, [])

    def test_exception_word_alone_and_with_ordinary_words(self):
        for x in EXCEPTION_FORMS:
            for n in (x, "FB_" + x, x + "_1", "Main_" + x, x + "_Ok", x + "_Cmd"):
                self.assertFalse(head_excludes(n, f_prefix=False), n)


# pid_forms.py's own pattern before it used the shared table (rungstone-ops, fcc49fb): the reference for PID loops
PID_MAIN_RE = re.compile(
    r"(?i)(?:^|[^a-z])(?:sis|sif|esd|hipps|bms|f[-_ ]?block|failsafe|fail[-_ ]safe)(?:[^a-z]|$)"
    r"|safety|e[-_ ]?stop|emergency|burner[-_ ]?management|guardlogix|light[-_ ]?curtain")
PID_STEMS = (("sis",), ("sif",), ("esd",), ("hipps",), ("bms",), ("f", "block"), ("failsafe",), ("fail", "safe"),
             ("burner", "management"), ("guardlogix",), ("light", "curtain"), ("safety",), ("e", "stop"),
             ("emergency",), ("line", "stop"), ("safety", "factor"), ("basis",), ("pic",))


class PidLoopNames(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-ops", "scripts"))
        import pid_forms
        self.pf = pid_forms

    def test_same_matcher_as_the_plc_skill(self):
        for n in SAFETY + ("NotAus_Druck", "NOTAUS_PIC", "Nothalt_TIC", "PIC_Sicherheit", "STO_TIC", "SLS_Level",
                           "BMSCurrent", "SIS_PIC_900", "ESD-FIC-3", "Burner_Management_PIC"):
            if not n.startswith("F_"):
                self.assertTrue(self.pf.safety_named(n), n)
        for n in ORDINARY + ("TIC_101", "FIC_trip_bypass_count", "PIC_interlock_status", "Basis_flow", "LIC_HiHi",
                             "SafetyFactor_TIC"):
            if not n.startswith("F_"):
                self.assertFalse(self.pf.safety_named(n), n)

    def test_superset_of_the_old_pid_pattern(self):
        names = set()
        for words, pre, suf in itertools.product(PID_STEMS, ("", "PIC_", "TIC", "tic_", "FIC-", "Main"),
                                                 ("", "_PIC", "PIC", "_1", "1", "s", "Temp", "_Level")):
            for c in casings(words):
                names.add(pre + c + suf)
        unexplained = [n for n in sorted(names)
                       if PID_MAIN_RE.search(n) and not self.pf.safety_named(n) and not may_pass(n, PID_MAIN_RE)]
        self.assertGreater(len(names), 3500)
        self.assertEqual(unexplained, [])


class ParseCommand(unittest.TestCase):
    def test_parse_excludes_by_name_in_both_directions(self):
        d = tempfile.mkdtemp()
        out = {}
        for name in ("SicherBegrenzteGeschwindigkeit", "CycleStop", "Sicherheitskopie", "PullCord", "MAINESTOP"):
            p = os.path.join(d, name + ".scl")
            with open(p, "w", encoding="utf-8") as f:
                f.write('FUNCTION_BLOCK "%s"\nVAR_INPUT\n  a : Bool;\nEND_VAR\nBEGIN\n  #a := NOT #a;\n'
                        'END_FUNCTION_BLOCK\n' % name)
            r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "skills", "rungstone-plc", "scripts",
                                "parse_project.py"), p], capture_output=True, text=True)
            out[name] = [e["name"] for e in json.loads(r.stdout).get("excluded_safety", [])]
        self.assertEqual(out, {"SicherBegrenzteGeschwindigkeit": ["SicherBegrenzteGeschwindigkeit"], "CycleStop": [],
                               "Sicherheitskopie": [], "PullCord": ["PullCord"], "MAINESTOP": ["MAINESTOP"]})


class GraphicsOutputIsAFile(unittest.TestCase):
    def test_existing_file_as_output_folder_is_a_usage_error(self):
        d = tempfile.mkdtemp()
        target = os.path.join(d, "taken")
        with open(target, "w") as f:
            f.write("x")
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "skills", "rungstone-plc", "scripts", "graphics.py"),
                            os.path.join(ROOT, "fixtures", "plc", "estop", "Conveyor_Cell.L5X"), "-o", target],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("not a folder", r.stderr)


if __name__ == "__main__":
    unittest.main()
