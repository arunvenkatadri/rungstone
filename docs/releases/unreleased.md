# Rungstone, not yet released

Notes for the changes since v0.2.0, for the next release. They cover pull requests #73 to #84, combined in #85. The
tests behind each item are named in those pull requests.

> **Not for use on a production system without review and testing by a qualified engineer.** Provided as is,
> without warranty.

## What changed

**Compare again.** Several forms of change were reported as no change by every release up to v0.2.0. If you compared
or reviewed projects that hold any of the forms below, run them again.

**Declarations that name several variables** (`a, b : BOOL;`) were skipped without a message in every text format, and
so were declarations with a pragma before the name, a comment before the colon, or a comment after them that ends on a
later line. They are now read in full.

**Commented-out declarations** were read as variables, commenting a variable out was not reported as a removal, and a
variable next to a comment over several lines could be missing.

**Commented-out code** was read as code. `review` now asks about logic that a change comments out, on one line or over
several, as it does about deleted logic. It also asks when only the condition around a write is deleted or commented
out, and when a write moves out of its block. `check`, `deps` and `motion` no longer report on code inside `/* */` or
nested comments.

**Changed conditions.** `review` now asks when the condition a write or call depends on changes in structured text
(ST, SCL, TwinCAT, and the ST in PLCopen and L5X files): a term added or removed, another operator or number, a `NOT`,
another `THEN`, `ELSIF`, `ELSE` or `CASE` branch, a changed `CASE` label, a `RETURN`, `EXIT`, `CONTINUE`, `JMP` or
`GOTO` added or removed before it, or a condition added to a stop. A pragma that decides whether code is compiled
(`{IF defined (SIM)}`, `{ELSIF}`, `{ELSE}`, `{END_IF}`, and a `{define}` or `{undefine}` in the same body) counts as
such a condition. It also asks when a text constant that is written changes (`sMode := 'AUTO';` to `sMode := 'MAN';`),
when the value given to an input of a call changes, such as two inputs swapped (`fbM(Enable := Guard, Run := Start)`
to `fbM(Enable := Start, Run := Guard)`), and when a second write of the same target is added under another condition,
which can act as a bypass. The question shows the condition before and after, and says when the write now runs in more
or in fewer cases. A condition written in another way that means the same, such as other spacing, brackets that change
nothing, or nested `IF`s for an `AND`, raises none. Expect more questions than before, and exit code 1 where `review`
gave 0. Ladder rungs already raised a question for these changes. `diff --json` has a new field for this in a changed
routine, `conditions`.

**Code before a global variable list** in an ST, CODESYS `.exp` or SCL file was not analysed, and coverage still read
complete. It is now read.

**SCL names written with `#`** were not seen by `review`, so a removed interlock on `#Guard` raised no question. It
does now.

**Text that no reader takes** is listed under "not read", in text sources with its line numbers: unknown blocks and
sections, statements outside blocks, blocks that are never ended, text hidden by a comment that never closes, and
unknown parts of PLCopen, TwinCAT and IEC 61499 files.

**Folders and git revisions** follow one rule in `diff`, `review`, `what-changed` and `changelog-draft`. A changed
project file they do not take from a folder, such as ladder text in a `.txt` or any `.csv` that is not an event log,
is listed as not compared. Documents, images, dot files and backups are only named, and so is a `.txt` that no reader
recognises. `--exclude GLOB` leaves paths out.

**TIA Portal exports and I/O lists:** block numbers and properties, call parameter and constant types, retain
settings, and every column of an I/O list are compared.

**SCL, ST, STL and PLCopen:** a start value in an SCL data block after certain blocks, a renamed empty data block, a
renamed configuration, a changed CODESYS property type, and a change only in the plain-text copy of a PLCopen
interface are compared.

**Moved addresses:** `review` asks about a changed `AT` address of a block's own variable. Names that share one
address get a warning.

**Readers of a changed tag:** the "What the changes reach" table now finds readers of Rockwell program tags, aliases,
AOI and function block outputs, struct members and addresses, where it said "nothing else". It counts the readers
beyond the 12 it lists.

**Tags with one name in several scopes:** `logic_trace` no longer picks one. It answers `ambiguous` with the
candidates, and coverage is partial until you give the scope.

**Exit codes** changed, so check your CI jobs. `diff`, `review`, `what-changed` and `check` exit with 1 where they
exited with 0 when something is listed as not read, and that now includes a changed project file that was not
compared. `--exit-zero` does not hide this. When there is nothing Rungstone can read on either side, `diff`, `review`,
`what-changed` and `changelog-draft` exit with 3. A changed README, image or other document no longer makes
`what-changed` exit with 1. `parse_hmi`, `verify_bindings`, `migrate_tags` and `retarget` exit with 3 when no input is
an HMI export.

**Speed and stability:** files with thousands of unclosed comments, blank lines, repeated lines or unended blocks no
longer take minutes, several crashes are fixed, commands can run at the same time on one `.rungstone` folder, and the
same inputs give the same output, with one exception by design: the keys that stand for safety-named types in `parse`
output are new in every run.

## Known limits

- STEP 7 STL source: only `//` is read as a comment, as STEP 7 defines it. Text in `(* *)` or `/* */` is read as code.
- Statements of a function block that follow its methods are listed as not read.
- Outside SCL, `(* text (* more *)` is read as a nested comment that never closes, and what follows is listed as not
  read.
- A global list after a block is named after that block, so moving the list behind another block shows it as removed
  and added.
- TIA SimaticML: when one difference in a block is shown, others in the same block that Rungstone only lists may be
  left out, such as a second changed member of a data block or a GRAPH transition language. A member type four structs
  deep, a section name and the block type of a call are listed, not shown.
- A comparison saved with `diff --json` and given to `review --diff` may still raise a question about a start value in
  a commented-out declaration.
- L5K: a line that holds only a no-break space after `END_CONTROLLER` is listed as not read. In text sources so is a
  line that holds only a DOS end-of-file byte, a soft hyphen or a word joiner.
- A project file that cannot be opened stops `diff` and `review` with exit code 3; `what-changed` lists it. Another
  file that cannot be opened is described as differing in its bytes.
- `review` compares the conditions of structured text as they are written. It does not know the values of variables or
  which of two comparisons includes the other. These changes to structured text can raise no question, so read the
  `diff` as well:
  - a changed number that is written and is no part of a condition or a call (`Limit := 80;` to `Limit := 800;`);
  - two outputs of a function block call swapped (`fbM(Q => Motor, Err => Lamp)` to `fbM(Q => Lamp, Err => Motor)`);
  - another instance in an array of function blocks called (`fbs[1](...)` to `fbs[2](...)`);
  - a second call of the same function block added, also when it writes an output that is already written elsewhere;
  - statements put in another order, when each keeps its own condition;
  - a change only in the number of spaces inside a text constant, which `diff` does not show either;
  - a text used as the array index of what is written that changes only in letter case (`Tab['A'] := x;` to
    `Tab['a'] := x;`);
  - a conditional pragma (`{IF defined (SIM)}` to `{END_IF}`) around a declaration.
- Conditional pragmas around code were checked in ST and TwinCAT files. In SCL only this project's own tests cover them,
  and they were not checked in PLCopen XML or in the ST inside L5X files.
- `review` can ask about a condition that means the same: a value written in another way (`80` to `080` or `INT#80`,
  `16#0A` to `10`, `1.0` to `1.00`, `T#1s` to `T#1000ms`, `BY 1` added to a `FOR`), or the order of the terms when
  more than 14 different ones are involved.
- In SLC 500 ladder text `review` asks one general question about a changed rung (part of it was not read), and does
  not name the condition that changed.
- A changed `.csv` that no reader recognises, anywhere in the compared folder or repository, is listed as not compared
  and gives exit code 1 on every run until you leave it out, for example with `--exclude '*.csv'` or `--exclude docs`.
  This also applies to trend, recipe or parts list exports kept beside the project.
- A `.txt` that no reader recognises counts as a document, also when it holds ST or STL statements without a block
  header. It is named as changed and does not change the exit code.
- With two git revisions only the changed files are read. A file that did not change and cannot be read gives exit
  code 1 for two folders and is not listed for two revisions.
- PLC source in a folder named `.rungstone` is compared by `what-changed` for two folders, and only listed when its
  bytes differ by the other commands and in git mode. A change of spaces there is listed by those and is no change to
  `what-changed`.
- `--exclude` names every path it left out for two folders, and for two revisions only those that changed. Coverage
  stays complete when a changed project file is left out this way.
