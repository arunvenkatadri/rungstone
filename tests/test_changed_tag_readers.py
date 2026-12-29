"""What a change reaches (diff_exports "affects"): every reader of a tag that changed logic writes is listed, whatever
the tag's scope and however the reader names it. Most cases listed no reader before, which reads as "nothing else uses
this"."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")


def routine(name, rungs):
    return '<Routine Name="%s" Type="RLL"><RLLContent>%s</RLLContent></Routine>' % (name, "".join(
        '<Rung Number="%d" Type="N"><Text><![CDATA[%s]]></Text></Rung>' % x for x in enumerate(rungs)))


def tag(name, dtype="BOOL", alias=None):
    return '<Tag Name="%s" %s/>' % (name, 'TagType="Alias" AliasFor="%s"' % alias if alias else
                                    'TagType="Base" DataType="%s"' % dtype)


COMMON = [tag("a"), tag("b"), tag("o")]
U = ('<DataType Name="U" Class="User"><Members><Member Name="Run" DataType="BOOL"/><Member Name="Stop" DataType="BOOL"/>'
     '</Members></DataType>')


def l5x(tags, programs, types="", aois=""):
    return ('<?xml version="1.0" encoding="UTF-8"?><RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.00" '
            'TargetName="C" TargetType="Controller"><Controller Use="Target" Name="C" ProcessorType="1756-L83E">'
            '<DataTypes>%s</DataTypes><AddOnInstructionDefinitions>%s</AddOnInstructionDefinitions><Tags>%s</Tags>'
            '<Programs>%s</Programs></Controller></RSLogix5000Content>' % (types, aois, "".join(COMMON + tags), "".join(
                '<Program Name="%s" MainRoutineName="Main"><Tags>%s</Tags><Routines>%s</Routines></Program>' % (
                    n, "".join(t), "".join(r)) for n, t, r in programs)))


def two(tags, ptags, write, read, **kw):
    """One rung of P/Main changes the contact in front of write; P/Rd reads."""
    return [l5x(tags, [("P", ptags, [routine("Main", [write % c]), routine("Rd", [read])])], **kw) for c in "ab"]


def aoi(rung, required="false"):
    return ('<AddOnInstructionDefinition Name="V" Class="User"><Parameters><Parameter Name="In" TagType="Base" '
            'DataType="BOOL" Usage="Input" Required="%s"/><Parameter Name="Out" TagType="Base" DataType="BOOL" '
            'Usage="Output" Required="%s"/></Parameters><LocalTags><LocalTag Name="loc" DataType="BOOL"/></LocalTags>'
            '<Routines>%s</Routines></AddOnInstructionDefinition>' % (required, required, routine("Logic", [rung])))


def st(body, decl="", kind="PROGRAM", name="P"):
    return "%s %s\nVAR\n o : BOOL; a : BOOL; b : BOOL;\n %s\nEND_VAR\n%s\nEND_%s\n" % (kind, name, decl, body, kind)


class Readers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def diff(self, old, new, ext=".L5X"):
        paths = []
        for side, text in (("old", old), ("new", new)):
            p = os.path.join(self.tmp, side, "u" + ext)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            paths.append(p)
        r = subprocess.run([sys.executable, os.path.join(PLC, "diff_exports.py")] + paths, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return {x["tag"]: x for x in json.loads(r.stdout)["affects"]}

    def check(self, name, want, versions, ext=".L5X"):
        hit = self.diff(versions[0], versions[1], ext)
        self.assertEqual(hit[name]["read_by"], want)

    def test_controller_and_program_tags(self):
        rungs = ("XIC(%s)OTE(L);", "XIC(L)OTE(o);")
        self.check("L", ["P/Rd rung 0"], two([tag("L")], [], *rungs))
        self.check("L", ["P/Rd rung 0"], two([], [tag("L")], *rungs))
        self.check("t", ["P/Rd rung 0 (.dn)"], two([], [tag("t", "TIMER")], "XIC(%s)TON(t,?,?);", "XIC(t.DN)OTE(o);"))

    def test_program_tag_in_l5k(self):
        text = ('IE_VER := 2.11;\nCONTROLLER C (ProcessorType := "1756-L83E")\n\tTAG\n\t\ta : BOOL := 0;\n\t\tb : BOOL := 0;\n'
                '\t\to : BOOL := 0;\n\tEND_TAG\n\tPROGRAM P (MAIN := "Main")\n\t\tTAG\n\t\t\tL : BOOL := 0;\n\t\tEND_TAG\n'
                '\t\tROUTINE Main\n\t\t\tN: XIC(%s)OTE(L);\n\t\tEND_ROUTINE\n\t\tROUTINE Rd\n\t\t\tN: XIC(L)OTE(o);\n'
                '\t\tEND_ROUTINE\n\tEND_PROGRAM\nEND_CONTROLLER\n')
        self.check("L", ["P/Rd rung 0"], [text % c for c in "ab"], ".L5K")

    def test_a_program_tag_hides_a_controller_tag_of_its_name(self):
        q = ("Q", [], [routine("Main", ["XIC(L)OTE(o);"])])
        both = [l5x([tag("L")], [("P", [tag("L")], [routine("Main", ["XIC(%s)OTE(L);" % c])]), q]) for c in "ab"]
        self.check("L", [], both)   # Q reads the controller's L, which P does not write
        # P is removed: the tag its logic wrote was its own
        self.check("L", [], [both[0], l5x([tag("L")], [q])])

    def test_added_and_removed_routines(self):
        rd = routine("Rd", ["XIC(L)OTE(o);"])
        v = [l5x([], [("P", [tag("L")], [rd] + extra)]) for extra in ([], [routine("New", ["XIC(a)OTE(L);"])])]
        self.check("L", ["P/Rd rung 0"], v)
        self.check("L", ["P/Rd rung 0"], v[::-1])

    def test_a_tag_of_another_program(self):
        rd = ("Q", [], [routine("Main", ["XIC(\\P.L)OTE(o);"])])
        self.check("L", ["Q/Main rung 0"], [l5x([], [("P", [tag("L")], [routine("Main", ["XIC(%s)OTE(L);" % c])]), rd])
                                            for c in "ab"])
        rd = ("P", [tag("L")], [routine("Main", ["XIC(L)OTE(o);"])])
        self.check("\\P.L", ["P/Main rung 0"], [l5x([], [rd, ("Q", [], [routine("Main", ["XIC(%s)OTE(\\P.L);" % c])])])
                                                for c in "ab"])

    def test_members(self):
        for tags, ptags in (([tag("m", "U")], []), ([], [tag("m", "U")])):
            self.check("m.Run", ["P/Rd rung 0 (.run)"], two(tags, ptags, "XIC(%s)OTE(m.Run);", "XIC(m.Run)OTE(o);", types=U))
            self.check("m.Run", [], two(tags, ptags, "XIC(%s)OTE(m.Run);", "XIC(m.Stop)OTE(o);", types=U))
            self.check("m.Run", ["P/Rd rung 0"], two(tags + [tag("n", "U")], ptags, "XIC(%s)OTE(m.Run);", "COP(m,n,1);", types=U))
        self.check("w.3", ["P/Rd rung 0"], two([tag("w", "DINT"), tag("d", "DINT")], [], "XIC(%s)OTE(w.3);", "MOV(w,d);"))
        self.check("w.3", [], two([tag("w", "DINT")], [], "XIC(%s)OTE(w.3);", "XIC(w.4)OTE(o);"))

    def test_aliases_both_ways(self):
        al = tag("Al", alias="L")
        self.check("Al", ["P/Rd rung 0 (as L)"], two([tag("L"), al], [], "XIC(%s)OTE(Al);", "XIC(L)OTE(o);"))
        self.check("L", ["P/Rd rung 0 (as Al)"], two([tag("L"), al], [], "XIC(%s)OTE(L);", "XIC(Al)OTE(o);"))
        self.check("L", ["P/Rd rung 0 (as Al)"], two([tag("L")], [al], "XIC(%s)OTE(L);", "XIC(Al)OTE(o);"))
        self.check("Al", ["P/Rd rung 0 (as m.Run)"], two([tag("m", "U"), tag("Al", alias="m.Run")], [], "XIC(%s)OTE(Al);",
                                                         "XIC(m.Run)OTE(o);", types=U))
        self.check("Al", [], two([tag("m", "U"), tag("Al", alias="m.Run")], [], "XIC(%s)OTE(Al);", "XIC(m.Stop)OTE(o);",
                                 types=U))

    def test_aoi_parameters(self):
        def aois(contacts, required, main, rd):
            return [l5x([], [("P", [tag("v", "V")], [routine("Main", [main]), routine("Rd", [rd])])],
                        aois=aoi("%s(In)OTE(Out);" % c, required)) for c in contacts]
        self.check("Out", ["P/Rd rung 0 (as v.Out)"], aois(("XIC", "XIO"), "false", "V(v);", "XIC(v.Out)OTE(o);"))
        # the output leaves through the operand of the call
        self.check("Out", ["P/Main rung 0 (as v.Out)"], aois(("XIC", "XIO"), "true", "V(v,a,o);", "NOP();"))
        # an input written from outside is read inside
        self.check("v.In", ["AOI:V/Logic rung 0 (as In)"], two([], [tag("v", "V")], "XIC(%s)OTE(v.In);", "V(v);",
                                                               aois=aoi("XIC(In)OTE(Out);")))

    def test_two_instances_are_kept_apart(self):
        self.check("v.In", [], two([], [tag("v", "V"), tag("w", "V")], "XIC(%s)OTE(v.In);", "XIC(w.In)OTE(o);",
                                   aois=aoi("NOP();")))

    def test_an_instruction_that_may_read(self):
        self.check("L", ["P/Rd rung 0 (may read: XYZ)"], two([], [tag("L")], "XIC(%s)OTE(L);", "XYZ(L,o);"))

    def test_structured_text(self):
        self.check("m.Run", ["P line 7 (.run)"], [st("m.Run := %s;\no := m.Run;" % c, "m : U;") for c in "ab"], ".st")
        fb = "FUNCTION_BLOCK F\nVAR_OUTPUT q : BOOL; END_VAR\nVAR a : BOOL; b : BOOL; END_VAR\nq := %s;\nEND_FUNCTION_BLOCK\n"
        self.check("q", ["P line 11 (as f.q)"], [fb % c + st("o := f.q;", "f : F;") for c in "ab"], ".st")
        self.check("q", ["P line 12 (as f.q)"], [fb % c + st("f(\n q => o);", "f : F;") for c in "ab"], ".st")
        self.check("q", ["P line 11 (as fs[2].q)"], [fb % c + st("o := fs[2].q;", "fs : ARRAY [0..3] OF F;")
                                                  for c in "ab"], ".st")

    def test_inherited_variables(self):
        fbs = ("FUNCTION_BLOCK B\nVAR\n x : BOOL; a : BOOL; b : BOOL;\nEND_VAR\nx := %s;\nEND_FUNCTION_BLOCK\n"
               "FUNCTION_BLOCK K EXTENDS B\nVAR\n o : BOOL;\nEND_VAR\no := x;\nEND_FUNCTION_BLOCK\n")
        self.check("x", ["K line 11", "P line 18 (as k1.x)"], [fbs % c + st("o := k1.x;", "k1 : K;") for c in "ab"], ".st")

    def test_a_tag_and_its_address(self):
        gvl = "VAR_GLOBAL\n G AT %MX0.3 : BOOL;\nEND_VAR\n"
        self.check("G", ["P line 10 (as %MX0.3)"], [gvl + st("G := %s;\no := %%MX0.3;" % c) + "" for c in "ab"], ".st")

    def test_siemens_instance_data_block(self):
        text = ('FUNCTION_BLOCK "P"\nVAR_OUTPUT\n L : BOOL;\nEND_VAR\nVAR\n a : BOOL;\n b : BOOL;\nEND_VAR\nBEGIN\n#L := #%s;\n'
                'END_FUNCTION_BLOCK\nDATA_BLOCK "P_DB"\n"P"\nBEGIN\nEND_DATA_BLOCK\nFUNCTION_BLOCK "Q"\nVAR\n o : BOOL;\nEND_VAR\n'
                'BEGIN\n#o := "P_DB".L;\nEND_FUNCTION_BLOCK\n')
        self.check("L", ['Q line 21 (as "P_DB".L)'], [text % c for c in "ab"], ".scl")

    def test_more_readers_than_are_listed_are_counted(self):
        v = [l5x([], [("P", [tag("L")], [routine("Main", ["XIC(%s)OTE(L);" % c]), routine("Rd", ["XIC(L)OTE(o);"] * 15)])])
             for c in "ab"]
        hit = self.diff(*v)["L"]
        self.assertEqual((len(hit["read_by"]), hit["read_by_more"]), (12, 3))
        for script, args in (("diff_exports.py", ["--md"]), ("change_report.py", ["--md"])):
            md = os.path.join(self.tmp, script + ".md")
            r = subprocess.run([sys.executable, os.path.join(PLC, script)] + [
                os.path.join(self.tmp, s, "u.L5X") for s in ("old", "new")] + args + [md], stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
            with open(md, encoding="utf-8") as f:
                self.assertIn("; and 3 more |", f.read(), r.stderr)


if __name__ == "__main__":
    unittest.main()
