# Twins in a PLCopen LD body: a network put in front of copies of itself

Written for Rungstone; names and logic are our own. `Mix_before.xml` holds a program `Mix` whose LD body has
two networks, each with its own left rail: `Run` -> coil `Agitator` (localIds 10-12) and `Run` -> coil `Heater`
(20-22). Each other file adds one network `Run` -> `Agitator`, a copy of the first, and changes nothing else:

| File | Where the new network is | Its localIds | The others' localIds |
|---|---|---|---|
| `Mix_inserted.xml` | in front | 30-32 | kept |
| `Mix_inserted_middle.xml` | between the two | 30-32 | kept |
| `Mix_inserted_renumbered.xml` | in front | 1-3 | renumbered 4-9 in document order |

The change is three elements and two wires added. Before the fix, twins (elements with the same kind, operand
and connections) were paired in document order, so the new network in front took the first network's numbers
and the report said six wires added and two removed, with unchanged elements "moved". `tests/test_twins.py`
runs each pair.
