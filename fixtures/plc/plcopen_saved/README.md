# A saved parse holds no declaration text

Written for Rungstone; names and logic are our own. `Dosing_before.xml` declares a global `Max_Shots : INT := 12`
in resource `Plant/CPU1`, read by program `Dose`. `Dosing_after.xml` changes only its initial value to 20.

Comparing the two exports reports the change under Declarations. `rungstone parse --json` writes no declaration
text, so comparing two saved parses cannot see it: before the fix that comparison said nothing about it and
exited 0 while its Not compared list said PLCopen initial values are compared. Now each side read from a saved
parse is named as read in part, with what it lacks. `tests/test_saved_parse.py` runs both.
