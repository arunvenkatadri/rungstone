"""
not_read_texts.py - the sentences parse_project.py lists under not read: what was not read, and what to do about it.
"""

SFC_TEXT_NOT_READ = ("Textual Sequential Function Chart (IEC 61131-3 INITIAL_STEP / STEP / TRANSITION; experimental "
                     "check, not checked against a document): Rungstone does "
                     "not read the textual SFC form, so its logic is not read (not analysed as Structured Text). "
                     "Export the chart as PLCopen XML, which is read, or check it in the vendor tool.")
NOT_ST_NOT_READ = ("Body not recognised as %s: Rungstone's %s reader could not read %d of its %d statements (for "
                   "example: %s), so its logic was not read rather than analysed in part. If it is another language, "
                   "export it in a form Rungstone reads.")
UNENDED_NOT_READ = ("%d block(s) in this body are never ended (%s), so which statements belong to them is not known. "
                    "Each was skipped up to its first ';', which leaves out its first statement; the statements after "
                    "that were read as if they stood outside it.%s Check the source.")
NESTED_NOT_READ = ("Code nested too deeply for Rungstone's %s reader to follow (near line %s), so its logic was not read. "
                   "Split the nested statement or expression into several to have it read.")
BLOCKS_MISSING_NOT_READ = ("%d block(s) in this file end with END_... but have no header Rungstone could find (other "
                           "text before the header on its line hides it), so they were not read.")
TEXT_BEFORE_NOT_READ_UNQUOTED = ("Text before the first block header was not read (%d characters, not quoted: they "
                                 "belong to the first block, whose definition may be withheld as safety-related). If "
                                 "it holds a block, put its header at the start of a line.")
UNIT_NOT_READ = ("Unit structure (UNIT / INTERFACE / IMPLEMENTATION with USES and forward declarations; experimental "
                 "check, not checked against a document): Rungstone does not read this dialect's unit structure, so "
                 "what the unit itself declares (its uses and interface) was not read. The functions and function "
                 "blocks in it are read as Structured Text where the ST reader can read them.")
IL_NOT_READ = ("Instruction List (IL) body: Rungstone has no IL reader, so its logic is not read (not analysed as "
               "Structured Text). Rewrite it in ST or check it in the vendor tool.")
FOLDER_NOT_READ = ("Program %s is used as a folder (UseAsFolder), so the controller does not execute its routines "
                   "(Rockwell 1756-RM014E p.197); this routine is not analysed as live logic.")
L5K_NOTE = ("L5K reader: the format was checked against Rockwell's Import/Export manual (1756-RM014E, November "
            "2026), and on two real exports the model matched the .L5X export of the same project. FBD and SFC "
            "routines, add-on instruction definitions and online edits are read from .L5X only, so the .L5X "
            "export is the fuller path.")
TEXT_NOT_READ = ("Text no reader takes%s: it is outside the blocks, declaration sections and statements Rungstone "
                 "reads, so it was not read and a change in it is not found. It is not quoted, as it may belong to a "
                 "block that is withheld as safety-related. Check it in the vendor tool.")
UNCLOSED_NOT_READ = ("The comment or pragma that opens on line %d is never closed, so all text after it is part of it and "
                     "was not read as code or declarations; a change in it is not found. Close it, or check the file in "
                     "the vendor tool.")
PLAIN_DISAGREES = ("The export holds this interface twice, as XML elements and as plain text, and the two do not agree "
                   "(%s). Rungstone lists the variables of the XML elements. Which of the two an import uses is for the "
                   "vendor tool: check it there, or export again.")
S7200_NOT_READ = ("S7-200 (STEP 7-Micro/WIN) statement list: \"Network n\" lines and one instruction per line "
                  "without ';' (the STL form in the S7-200 System Manual, A5E00307987-04). Rungstone has no reader for "
                  "it, so nothing in this file was read or analysed (it is not read as SCL or as S7-300/400 STL).")
LIBRARY_LIST_NOT_READ = ("CODESYS V2.3 library reference (experimental check: LIBRARY ... END_LIBRARY with NumOfPOUs, not "
                        "checked against a document): it lists the library's POU names only, with no code or "
                        "declarations, so there is nothing in it to read. Give Rungstone the library's own export.")
MNEMONIC_NOT_READ = ("Instruction or mnemonic list (experimental check: the mnemonic set is not checked against vendor "
                     "documentation). One instruction per line, with no SOR ... EOR rungs and no "
                     "INSTRUCTION(operand) form): Rungstone reads Rockwell ladder neutral text and RSLogix 500 ASCII "
                     "only, so nothing in this file was read or analysed.")
