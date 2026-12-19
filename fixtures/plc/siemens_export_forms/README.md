# SimaticML export forms

Written for Rungstone. Each file reproduces an element structure that public TIA Portal exports (V14 SP1 to V21)
use and that Rungstone used to drop or misread. Names, logic and values are our own.

| File | Form |
|---|---|
| `FB_Level_SCL.xml` | SCL calls as `<Access Scope="Call">` holding `<Instruction>` (a named instruction, a nested instruction, an FB instance after its operand) and `<CallInfo>` with tokens and `<Parameter>` elements |
| `FC_Analog_STL.xml` | STL `CALL` of an instruction (`<TemplateValue>`, parameters without a section) and of a block (`<Parameter Section>` Input, InOut, Output); `EMPTY_LINE` and `COMMENT` marker tokens; instruction names `A` and `Assign` |
| `OB_Cell_LAD.xml` | LAD call with an InOut parameter wired from an operand; an `Add` box with `<AutomaticTyped>` |
| `FB_Press_GRAPH.xml` | GRAPH with `<PreOperations><PermanentOperation>`, `<Interlocks><Interlock>` and `<Supervisions><Supervision>` (with an alarm text), including empty condition networks |
