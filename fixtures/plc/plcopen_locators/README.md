# Where a change is placed (PLCopen LD networks, execution order, globals, ST lines)

Written for Rungstone; names and logic are our own. `Line_before.xml` holds a program `Line` whose LD body has
three networks (each with its own rails), a program `Calc` in ST, and a configuration `Plant` with a resource
`CPU1` whose nameless `globalVars` list declares `Level_Sensor AT %IW2`, and configuration-level globals. Each
other file changes one thing against it:

| File | Change | What the report used to say |
|---|---|---|
| `Line_contact_added.xml` | contact `Guard` added in network 2 | "body 1: added contact Guard", no network |
| `Line_network_added.xml` | a new network 2 (`Flush` -> `Drain`) | one "added" per element, no network |
| `Line_order.xml` | coil `Pump (set)` executionOrderId 20 -> 35 | "order 1 -> 2" and "order 2 -> 1", Rungstone's positions |
| `Line_global.xml` | `Level_Sensor` %IW2 -> %IW4 | tag `:Level_Sensor`, scope `global`, no configuration or resource |
| `Line_st.xml` | `AND NOT Stop` removed, `100.0` -> `105.0`, `NOT Run_Prev` -> `Run_Prev` | the whole lines only |

`Shared_before.xml` is a separate project: a configuration `Cells` with resources `West` and `East`, each with
a `globalVars` list named `GVL_Cell` that declares `Jam_Limit` (4 in West, 6 in East). `Shared_west.xml` and
`Shared_east.xml` change one of the two to 9. Before the fix both lists had the scope `global:GVL_Cell`, so one
replaced the other: the West change gave exit 0 and no change at all.

`Single_east.xml` is `Shared_before.xml` with resource `West` left out, so East's `GVL_Cell` is the only list of
that name (scope `global:GVL_Cell`). `Single_east_west_added.xml` adds West's list back and changes East's
`Jam_Limit` 6 -> 9; `Single_east_changed.xml` is `Single_east.xml` with that change, the mirror (West removed while
East changes) when compared with `Shared_before.xml`. Before the fix, adding or removing the second list re-named
the first, so East's variable was listed as removed and added and its 6 -> 9 was not shown.

`Twin_before.xml` holds a program `P` with three LD networks; two of them drive coil `X`. In `Twin_rewired.xml`
the second `X` is fed by contact `D` instead of `B` and its executionOrderId goes 20 -> 35 (and `Y` 30 -> 25).
Before the fix the rewired coil lost its stored value when it was matched to its old self and read "position in
the execution order 2 -> 3".

`tests/test_change_locators.py` runs every pair.
