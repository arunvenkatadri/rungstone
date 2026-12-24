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

`tests/test_change_locators.py` runs every pair.
