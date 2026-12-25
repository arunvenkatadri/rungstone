# SimaticML start values

Written for Rungstone; names and values are our own. `DB_Line_before.xml` is one global data block whose members
hold `<StartValue>` elements in the shapes a TIA Portal export uses: a plain member, members of a structure four
levels deep, an array, a two-dimensional array, an array of structures (the index on each leaf member), a UDT
member (its own `<Sections>`), and a member with no start value. Each other file changes one thing against it:

| File | Change |
|---|---|
| `DB_Line_plain.xml` | `FillSetpoint` 42.5 -> 48.0 |
| `DB_Line_nested.xml` | `Conveyor.Speed` 120 -> 95 |
| `DB_Line_deep.xml` | `Conveyor.Limits.Ramp.Accel.Time` T#2S -> T#500MS (five levels down) |
| `DB_Line_array.xml` | `RecipeSteps[1]` 20 -> 25 |
| `DB_Line_grid.xml` | the start value moves from `Grid[1,0]` to `Grid[0,1]` |
| `DB_Line_struct_array.xml` | `Stations[2].Enabled` false -> true |
| `DB_Line_udt.xml` | `Pump.MinFlow` 3.0 -> 4.5 |
| `DB_Line_added.xml` | `Conveyor.JamDelay` gets a start value, T#3S |
| `DB_Line_removed.xml` | `CipEnabled` loses its start value |
| `DB_Line_constant.xml` | `Conveyor.Speed` keeps 120 but is now written with `ConstantName="LINE_SPEED"` |

Before Rungstone compared start values, `diff`, `review` and `what-changed` said each pair had no differences
and exited 0. `tests/test_siemens_start_values.py` runs every pair.
