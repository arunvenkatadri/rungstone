"""Safety exclusion by name: the vocabulary of IEC 61800-5-2 (drive safety functions), ISO 13850 (emergency stop),
ISO 13849 / IEC 60204-1 / IEC 61496 (protective devices) in English and German, matched on the words of a name.
Both directions are tested: established terms are excluded in their usual spellings, and ordinary words that only
contain the letters are not. Every name here is written for the test."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import parse_project as pp  # noqa: E402

SAFETY_EN = (
    # ISO 13850 emergency stop, IEC 60204-1 emergency switching off
    "FB_EStop", "E_Stop_Chain", "ESTOP_OK", "estop_ok", "EmergencyStop", "Emergency_Off", "EMERG_STOP",
    # IEC 61800-5-2 drive safety functions, full names
    "SafeTorqueOff", "Safe_Torque_Off", "SafeStop1", "Safe_Stop_2", "SafeOperatingStop", "Safe_Operating_Stop",
    "SafelyLimitedSpeed", "SafeLimitedSpeed", "SafelyLimitedPosition", "SafelyLimitedAcceleration",
    "SafeBrakeControl", "Safe_Brake_Test", "SafeDirection", "SafeSpeedMonitor", "SafelyLimitedTorque",
    # and the abbreviations that are not also ordinary PLC words
    "STO_Monitor", "FB_STO", "SS1_Ramp", "SS2", "SOS_Active", "SLS_Monitor", "FB_SLSMonitor", "SBC_Out", "SLP_Limits",
    "SDI_Check", "SLA_Limit", "SBT_Run",
    # ISO 13849 / IEC 60204-1 / IEC 61496 devices
    "EnablingSwitch", "Enabling_Device", "Enable_Switch", "DeadMan", "Dead_Man_Switch", "PullCord", "Pull_Cord_1",
    "RopeSwitch", "Rope_Pull", "LightCurtain1", "Light_Grid", "LaserScanner", "AreaScanner", "PressureMat",
    "Safety_Mat", "SafetyEdge", "TwoHand_Control", "Two_Hand", "GuardDoor", "Guard_Switch", "GuardLocking",
    "DoorInterlock", "Guard_Interlock", "EDM_Check", "Muting_Lamp", "SafeRelay", "SafetyDoor", "Safety_Program",
    "SafeGuard_Zone", "Safeguard", "SafeZone", "F_Runtime",
    # emergency in other languages, written as one word (a routine named so is in the public corpus)
    "Parada_de_emergencia", "Parada_de_Emergência", "ArrestoEmergenza", "EMERGENCIA",
)
SAFETY_DE = (
    # ISO 13850 Not-Halt, IEC 60204-1 Not-Aus
    "Not_Halt", "Not-Halt", "NOT_HALT", "NotHalt", "Nothalt_Linie", "FB_NotAus_Kreis", "NOTAUS_KREIS", "NotAusTaster",
    "Notaus", "Not_Stopp", "NotStop", "Notabschaltung", "Not_Abschaltung", "NotAusLeuchtring",
    # Zweihandschaltung, Zustimmeinrichtung (enabling device)
    "Zwei_Hand", "ZweiHand", "Zweihandbedienung", "Zweihand_Bedienung", "Zustimmtaster", "Zustimmschalter",
    "Zustimmung_Taster", "Zustimmeinrichtung",
    # Seilzug-Not-Halt, druckempfindliche Schutzeinrichtungen (ISO 13856)
    "Seilzugschalter", "Seilzug_NotHalt", "Reissleine", "Reißleine", "Schaltmatte", "Trittmatte", "Schaltleiste",
    "Sicherheitsleiste",
    # trennende und nicht trennende Schutzeinrichtungen
    "FC_Tuerverriegelung", "fc_tuerverriegelungen", "Tür_Verriegelung", "Schutztuer_1", "SchutzTür", "Schutzgitter",
    "Schutzzaun", "Schutzhaube", "Schutzeinrichtung", "Lichtgitter_Ein", "LichtVorhang", "Zuhaltung_Tor1",
    "Stillstandsueberwachung", "Stillstandsüberwachung",
    "Sicherheit_Ueberwachung", "SicherheitsTuer", "FB_Sicherheitsabschaltung", "Sicherheitsabstand",
    # IEC 61800-5-2 German function names
    "SichererStopp", "Sicherer_Stopp_1", "Sicherer_Stopp_2", "Sicherer_Betriebshalt", "SichererBetriebshalt",
    "SicherBegrenzteGeschwindigkeit", "Sicher_begrenzte_Geschwindigkeit", "SicherAbgeschaltetesMoment",
    "Sicher_abgeschaltetes_Moment", "SichereBremsenansteuerung", "SichereBremsansteuerung", "Sicherer_Bremsentest",
    "SicherBegrenztePosition", "SicherBegrenzteBeschleunigung", "SichereBewegungsrichtung",
    "SichereGeschwindigkeitsueberwachung", "SicherBegrenztesMoment", "Sicher_Halt", "Sicherer_Halt",
)
ORDINARY = (
    # English sequence and line stops, words that contain the letters
    "LineStop", "Line_Stop", "CycleStop", "Cycle_Stop", "MachineStop", "TimeStop", "PipeStop", "Gestop", "Emergence",
    "Commuting", "Emergent", "EmergingFault", "safety_factor", "SafetyFactor", "Stock", "Storage", "FB_Conveyor", "F_TRIG", "F_TRIG_1",
    "PlcStore", "Distance", "SOSystem", "Enable", "EnableMotor", "Pull_Pin", "Cordless", "Scanner_Barcode",
    # German words that contain the letters, and ordinary compounds of Sicherheit
    "Datensicherheit", "Kontaktsicherheit", "Notausgang", "AnnotAusgabe", "KnotAusgang", "Schutzturm",
    "not_ausgefuehrt", "IsNot_Austausch", "FB_Foerderband", "NotizAusgabe", "Turmsteuerung", "Sicherheitskopie",
    "Sicherheitsabfrage", "Sicherheitsfaktor", "Sicherung", "Datensicherung", "SicherSpeichern", "Zustimmung",
    "Schalter_Matte", "Schaltung", "Haltezeit", "Betriebshalt", "Bremsansteuerung", "Seilwinde", "Matte",
)


class SafetyNameVocabulary(unittest.TestCase):
    def test_english_terms_and_abbreviations_are_excluded(self):
        for n in SAFETY_EN:
            self.assertTrue(pp.SAFETY_NAME_RE.search(n), n)
            self.assertTrue(pp.SAFETY_NAME_NO_F_RE.search(n) or n.startswith("F_"), n)

    def test_german_terms_are_excluded(self):
        for n in SAFETY_DE:
            self.assertTrue(pp.SAFETY_NAME_RE.search(n), n)
            self.assertTrue(pp.SAFETY_NAME_NO_F_RE.search(n), n)

    def test_ordinary_words_are_not(self):
        for n in ORDINARY:
            m = pp.SAFETY_NAME_RE.search(n)
            self.assertFalse(m, "%s matched %r" % (n, m and m.group(0)))

    def test_f_prefix_rule_is_unchanged(self):
        for n in ("F_Door", "F_TRIG_SAFE", "F_ESTOP1", "F-Block"):
            self.assertTrue(pp.SAFETY_NAME_RE.search(n), n)
        self.assertFalse(pp.SAFETY_NAME_NO_F_RE.search("F_Door"))
        self.assertTrue(pp.SAFETY_NAME_NO_F_RE.search("F_TRIGGER_STO"))

    def test_one_table_with_a_source_for_every_group(self):
        self.assertTrue(pp.SAFETY_TERMS)
        for group in pp.SAFETY_TERMS:
            self.assertTrue(group["source"].strip(), group)
            self.assertTrue(group["terms"], group)

    def test_match_says_which_term(self):
        self.assertEqual(pp.SAFETY_NAME_RE.search("Sicherer_Betriebshalt").group(0), "sicherer betriebshalt")
        self.assertEqual(pp.SAFETY_NAME_RE.search("FB_STO").group(0), "sto")

    def test_parse_excludes_a_block_named_after_a_drive_safety_function(self):
        d = tempfile.mkdtemp()
        out = {}
        for name in ("SicherBegrenzteGeschwindigkeit", "CycleStop", "Sicherheitskopie", "PullCord"):
            p = os.path.join(d, name + ".scl")
            with open(p, "w", encoding="utf-8") as f:
                f.write('FUNCTION_BLOCK "%s"\nVAR_INPUT\n  a : Bool;\nEND_VAR\nBEGIN\n  #a := NOT #a;\n'
                        'END_FUNCTION_BLOCK\n' % name)
            r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "skills", "rungstone-plc", "scripts",
                                "parse_project.py"), p], capture_output=True, text=True)
            out[name] = [e["name"] for e in json.loads(r.stdout).get("excluded_safety", [])]
        self.assertEqual(out, {"SicherBegrenzteGeschwindigkeit": ["SicherBegrenzteGeschwindigkeit"], "CycleStop": [],
                               "Sicherheitskopie": [], "PullCord": ["PullCord"]})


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
