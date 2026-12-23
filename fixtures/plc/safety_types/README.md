# Safety-named data types

Written for Rungstone's tests (`tests/test_safety_type_definitions.py`). Each file defines data types whose
name suggests a safety function, a type with a `SAFEBOOL` member, and types that hold one of these, next to
ordinary types. `v2` changes one member of each safety-named type (a type, a description or an enumeration
value) and one member of three ordinary types.

| File | Format |
|---|---|
| `Press_Cell.L5X` | Rockwell L5X (a hidden member, a member description, a type holding a safety type) |
| `Stamp_Cell.L5K` | Rockwell L5K |
| `ST_EStopChain.TcDUT` | TwinCAT DUT |
| `Cell_Types.st` | IEC structured text: struct, holder, `SAFEBOOL` member, enumeration |
| `Stop_Types.udt` | Siemens SCL source, with an `F_` type |
| `Filler_PLCopen.xml` | CODESYS PLCopen XML |
