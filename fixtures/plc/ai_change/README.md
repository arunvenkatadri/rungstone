# Press cell: a change to review

Two exports of a small press cell, before and after an edit, for `change_report.py`
(`/rungstone:what-changed`, `python3 -m rungstone what-changed`). Written for Rungstone; not taken from a
vendor, customer or third-party project.

- `Press_Cell_PLCopen.xml` (CODESYS-style PLCopen XML): in `PRG_Press` (Structured Text) the door condition
  is gone from the press-down logic and the dwell timer went from 2 s to 5 s; in `LD_Infeed` (ladder) a jog
  contact was added in parallel with the start contact and the guard interlock contact was removed; a recipe
  member went from INT to SINT; two global variables were added.
- `FB_Lamp_LD.TcPOU`: a TwinCAT native ladder POU. Its graphical body is a serialized object archive that
  Rungstone does not read, so the report can only say that it changed.
- `Press_Cell.project`: stands in for a binary CODESYS project archive (not readable).
- `Press_HMI_Screen.xml`: an HMI screen in a format the PLC reader does not read.
