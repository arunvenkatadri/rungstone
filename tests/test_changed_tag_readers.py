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

    def test_an_output_left_unconnected_is_not_a_reader(self):
        fb = "FUNCTION_BLOCK F\nVAR_OUTPUT q : BOOL; e : BOOL; END_VAR\nVAR a : BOOL; b : BOOL; END_VAR\nq := %s;\nEND_FUNCTION_BLOCK\n"
        for call in ("f(q => , e => );", "f(e => o, q =>);", "f(q => (* none *) , e => o);"):
            with self.subTest(call):
                self.check("q", ["P line 12 (as f.q)"], [fb % c + st(call + "\no := f.q;", "f : F;") for c in "ab"], ".st")
        self.check("Out", [], [l5x([], [("P", [tag("v", "V")], [routine("Main", ["V(v,a,?);"])])],
                                   aois=aoi("%s(In)OTE(Out);" % c, "true")) for c in ("XIC", "XIO")])

    def test_the_changed_rung_is_left_out_whatever_its_program_is_called(self):
        """The diff names a routine called as its program by one name (Main), the readers by both (Main/Main)."""
        for prog in ("Main", "P"):
            self.check("L", ["%s/Main rung 1" % prog], [l5x([tag("L", "DINT")], [(prog, [], [routine("Main", [
                "ZZZ(L,%d);" % n, "MOV(L,o);"])])]) for n in (1, 2)])

    def test_an_aoi_instance_reached_through_an_alias(self):
        def aois(tags):
            return [l5x(tags, [("P", [], [routine("Main", ["V(vs[1]);"]), routine("Rd", ["XIC(VA.Out)OTE(o);"])])],
                        aois=aoi("%s(In)OTE(Out);" % c)) for c in ("XIC", "XIO")]
        vs = '<Tag Name="vs" TagType="Base" DataType="V" Dimensions="3"/>'
        self.check("Out", ["P/Rd rung 0 (as VA.Out)"], aois([vs, tag("VA", alias="vs[1]")]))
        self.check("VA.In", ["AOI:V/Logic rung 0 (as In)"], two([vs, tag("VA", alias="vs[1]")], [], "XIC(%s)OTE(VA.In);",
                                                                "V(vs[1]);", aois=aoi("XIC(In)OTE(Out);")))

    def test_what_a_block_writes_through_its_in_out_or_output(self):
        fb = ("VAR_GLOBAL\n g : BOOL; h : BOOL;\nEND_VAR\nFUNCTION_BLOCK F\nVAR_IN_OUT r : BOOL; END_VAR\nVAR_INPUT i : BOOL; "
              "END_VAR\nVAR_OUTPUT q : BOOL; END_VAR\nVAR a : BOOL; b : BOOL; END_VAR\n%s := %s;\nEND_FUNCTION_BLOCK\n")
        body = "f(r := g, i := h, q => a);\no := g;\no := h;\no := a;"
        self.check("r", ["P line 16 (as g)", "P line 17 (as g)"], [fb % ("r", c) + st(body, "f : F;") for c in "ab"], ".st")
        self.check("q", ["P line 16 (as f.q)", "P line 19 (as a)"], [fb % ("q", c) + st(body, "f : F;") for c in "ab"], ".st")
        self.check("i", [], [fb % ("i", c) + st(body, "f : F;") for c in "ab"], ".st")   # an input is a copy

    def test_an_in_out_passed_on_by_an_outer_block(self):
        text = ("VAR_GLOBAL\n g : BOOL;\nEND_VAR\nFUNCTION_BLOCK F\nVAR_IN_OUT r : BOOL; END_VAR\nVAR a : BOOL; b : BOOL; END_VAR\n"
                "r := %s;\nEND_FUNCTION_BLOCK\nFUNCTION_BLOCK K\nVAR_IN_OUT s : BOOL; END_VAR\nVAR f : F; END_VAR\nf(r := s);\n"
                "END_FUNCTION_BLOCK\n")
        self.check("r", ["K line 12 (as s)", "P line 19 (as g)", "P line 20 (as g)"],
                   [text % c + st("k(s := g);\no := g;", "k : K;") for c in "ab"], ".st")

    def test_an_aoi_in_out(self):
        aois = aoi("XIC(%s)OTE(Out);", "true").replace('Usage="Output"', 'Usage="InOut"')
        self.check("Out", ["P/Main rung 0 (as v.Out)", "P/Main rung 1 (as L)"], [
            l5x([tag("L"), tag("M"), tag("c")], [("P", [tag("v", "V")], [routine("Main", [
                "V(v,a,L);", "XIC(L)OTE(o);", "XIC(M)OTE(o);"])])], aois=aois % c) for c in ("In", "c")])

    def test_spellings_of_one_address(self):
        gvl = "VAR_GLOBAL\n G AT %QX0.1 : BOOL;\nEND_VAR\n"
        for name in ("%QX0.1", "%qx0.1", "%Q0.1", "%q0.1"):
            self.check("G", ["P line 10 (as %s)" % name], [gvl + st("G := %s;\no := %s;" % (c, name)) for c in "ab"], ".st")
        for name in ("%QX0.10", "%QX1.1", "%IX0.1", "%QB0"):
            self.check("G", [], [gvl + st("G := %s;\no := %s;" % (c, name)) for c in "ab"], ".st")
        scl = 'FUNCTION "P" : Void\nVAR_TEMP\n a : BOOL;\n b : BOOL;\n o : BOOL;\nEND_VAR\nBEGIN\n%%Q0.1 := #%s;\n#o := %%q0.1;\nEND_FUNCTION\n'
        self.check("%Q0.1", ["P line 9"], [scl % c for c in "ab"], ".scl")

    def test_classic_instance_data_block(self):
        text = ("FUNCTION_BLOCK FB_M\nVAR_OUTPUT\n L : BOOL;\nEND_VAR\nVAR\n a : BOOL;\n b : BOOL;\nEND_VAR\nBEGIN\nL := %s;\n"
                "END_FUNCTION_BLOCK\nDATA_BLOCK DB_M1 FB_M\nBEGIN\nEND_DATA_BLOCK\nORGANIZATION_BLOCK OB1\nVAR_TEMP\n o : BOOL;\n"
                "END_VAR\nBEGIN\nFB_M.DB_M1(L => o);\no := DB_M1.L;\nEND_ORGANIZATION_BLOCK\n")
        for t in (text, text.replace("DB_M1 FB_M\n", "DB_M1\nFB_M\n").replace("BEGIN\nEND_DATA", "BEGIN END_DATA")):
            self.check("L", ["OB1 line 20 (as FB_M.DB_M1.L)", "OB1 line 21 (as DB_M1.L)"], [t % c for c in "ab"], ".scl")

    def test_a_data_block_with_its_own_variables_is_no_instance(self):
        text = ("FUNCTION_BLOCK FB_M\nVAR_OUTPUT\n L : BOOL;\nEND_VAR\nVAR\n a : BOOL;\n b : BOOL;\nEND_VAR\nBEGIN\nL := %s;\n"
                "END_FUNCTION_BLOCK\nDATA_BLOCK DB_M1\nSTRUCT\n L : BOOL;\nEND_STRUCT\nBEGIN\nEND_DATA_BLOCK\nORGANIZATION_BLOCK OB1\n"
                "VAR_TEMP\n o : BOOL;\nEND_VAR\nBEGIN\no := DB_M1.L;\nEND_ORGANIZATION_BLOCK\n")
        self.check("L", [], [text % c for c in "ab"], ".scl")

    def test_another_array_element_says_so(self):
        """An array is followed as a whole (COP and the like read past the element they name): the entry says when the
        element read is another one, or not known to be the same."""
        arr = '<Tag Name="Arr" TagType="Base" DataType="DINT" Dimensions="9"/>'
        for read, want in (("MOV(Arr[2],o);", "P/Rd rung 0"), ("COP(Arr,o,1);", "P/Rd rung 0"),
                           ("MOV(Arr[5],o);", "P/Rd rung 0 (another element: Arr[5])"),
                           ("MOV(Arr[k],o);", "P/Rd rung 0 (may be another element: Arr[k])"),
                           ("MOV(E2,o);", "P/Rd rung 0 (as E2)"), ("MOV(E5,o);", "P/Rd rung 0 (as E5) (another element)")):
            with self.subTest(read):
                self.check("Arr", [want], [l5x([arr, tag("k", "DINT"), tag("E2", alias="Arr[2]"), tag("E5", alias="Arr[5]")], [
                    ("P", [], [routine("Main", ["MOV(%s,Arr[2]);" % c]), routine("Rd", [read])])]) for c in "ab"])
        self.check("s", ["P line 7 (.x)", "P line 8 (.x) (another element: s[2].x)"], [
            st("s[1].x := %s;\no := s[1].x;\no := s[2].x;" % c, "s : ARRAY [0..3] OF U;") for c in "ab"], ".st")

    def test_one_name_in_several_scopes(self):
        """Level is a global, Mixer's own and Filler's own or the global: the readers of the one written, no other."""
        own = "PROGRAM %s\nVAR\n Level : REAL;\n Out : REAL;\nEND_VAR\nLevel := %s;\nOut := Level;\nEND_PROGRAM\n"
        uses = "PROGRAM %s\nVAR\n Out : REAL;\nEND_VAR\nLevel := %s;\nOut := Level;\nEND_PROGRAM\n"
        gvl = "VAR_GLOBAL\n Level : REAL;\nEND_VAR\n"
        for what, filler, values, want in (
                ("a global and a local", uses, (("1.0", "2.0"), ("3.0", "4.0")), ["Filler line 17", "Mixer line 10"]),
                ("the local only", uses, (("1.0", "2.0"), ("3.0", "2.0")), ["Mixer line 10"]),
                ("the global only", uses, (("1.0", "2.0"), ("1.0", "4.0")), ["Filler line 17"]),
                ("two locals", own, (("1.0", "2.0"), ("3.0", "4.0")), ["Filler line 18", "Mixer line 10"])):
            with self.subTest(what):
                self.check("Level", want, [gvl + own % ("Mixer", x) + filler % ("Filler", y) for x, y in values], ".st")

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
