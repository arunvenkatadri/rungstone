# A saved parse holds no declaration text

Written for Rungstone; names and logic are our own. `Dosing_before.xml` declares a global `Max_Shots : INT := 12`
in resource `Plant/CPU1`, read by program `Dose`. `Dosing_after.xml` changes only its initial value to 20.

Comparing the two exports reports the change under Declarations. `rungstone parse --json` writes no declaration
text, so comparing two saved parses cannot see it. Before the fix that comparison exited 0 from diff, review and
what-changed (and with `--exit-zero`), with coverage `complete`. Now what each side lacks is recorded as not read:
coverage is `partial`, the report starts with "Not everything was analysed", and every command exits 1, also with
`--exit-zero`. `tests/test_saved_parse.py` runs both, and the same for Rockwell tag data and SimaticML start values.
