# How do I review a change to a Siemens TIA Portal export?

## Answer

In TIA Portal, export the changed blocks before and after the change, as SimaticML `.xml` or SCL source, and give
Rungstone both files or both folders. `diff` lists what changed in each network, and `review` turns the change into
questions for the engineer who owns it.

In Claude Code:

```
/plugin marketplace add arunvenkatadri/rungstone
/plugin install rungstone@rungstone
/rungstone:review before.xml after.xml
```

In a terminal, for Codex; then ask Codex "Use Rungstone to review the change from before.xml to after.xml":

```
codex plugin marketplace add arunvenkatadri/rungstone
codex plugin add rungstone@rungstone
```

With either assistant, the AI provider processes the files the assistant reads.

Without an AI model, get a copy of the repository and run the command line from its top folder (Python 3.9 or later,
nothing else to add): `python3 -m rungstone review before.xml after.xml`.

```
git clone https://github.com/arunvenkatadri/rungstone
cd rungstone
```

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The two files are fixtures written for Rungstone: a LAD function block
in which a jam alarm contact was removed, a network was added and a timer preset was changed.

```sh
python3 -m rungstone diff fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v2.xml
```

Output (exit code 1: there are changes; 0 means no differences in what Rungstone reads and compares; the "Not
compared" list is trimmed):

````text
# Changes: `FB_Conveyor_LAD_v1.xml` -> `FB_Conveyor_LAD_v2.xml`

1 routine(s) changed (1 rung/line changes), 0 added, 0 removed; 0 tag(s) added, 0 removed, 0 changed; 0 data type change(s); 0 declaration(s) changed; 0 task change(s); 0 I/O mapping change(s); 0 AOI definition change(s).

## What the changes reach

| Tag written by changed logic | Changed in | Also read by |
|---|---|---|
| `"RunLamp"` | `FB_Conveyor network 1.1,2.1,3.1` | nothing else |
| `JamTimer` | `FB_Conveyor network 1.1,2.1,3.1` | nothing else |
| `Motor` | `FB_Conveyor network 1.1,2.1,3.1` | `FB_Conveyor network 1`; `FB_Conveyor network 2` |

## Logic changes

### `FB_Conveyor`
Graph changes (element by element, wire by wire):
- network 1: `1 element, 3 wires`
  - removed `contact #JamAlarm`
  - wire added: `contact #Stop.out -> coil #Motor.in`
  - wire removed: `contact #JamAlarm.out -> coil #Motor.in`
  - wire removed: `contact #Stop.out -> contact #JamAlarm.in`
  - input `coil #Motor.in` now comes from: `(#Start OR #Motor) AND NOT #Stop` (was: `(#Start OR #Motor) AND NOT #Stop AND NOT #JamAlarm`)
- network 2 `added` (`3 elements, 2 wires`)
- network 3: `1 element, 1 parameter`
  - changed `block #JamTimer`: `parameter PT T#3S -> T#5S`


**Changed network 1.1-3.1** (writes: `"RunLamp"`, `JamTimer`, `Motor`)
```diff
- 1.1: #Motor := (#Start OR #Motor) AND NOT #Stop AND NOT #JamAlarm
- 2.1: TON #JamTimer(IN := #Jam, PT := T#3S, <time_type> Time)
+ 1.1: #Motor := (#Start OR #Motor) AND NOT #Stop
+ 2.1: "RunLamp" := #Motor
+ 3.1: TON #JamTimer(IN := #Jam, PT := T#5S, <time_type> Time)
```

[... 10 lines trimmed ...]
````

The questions about the same change:

```sh
python3 -m rungstone review fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v2.xml
```

Output (exit code 1: there are questions; trimmed after the second one):

````text
# Review questions: `fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml` -> `fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v2.xml`

Rungstone read this change and lists what an engineer would usually ask about it. These are questions, not findings: nothing here says the change is right or wrong. The engineer who owns the change answers them and decides.

## The change

- `FB_Conveyor`: 1 change(s); graph: network 1: `1 element, 3 wires`; network 2: `3 elements, 2 wires`; network 3: `1 element, 1 parameter`

## Graphical logic not shown as text

**Q1** (`FB_Conveyor`): ``The graphical (LAD) logic of `FB_Conveyor` changed (network 1: 1 element, 3 wires; network 2: 3 elements, 2 wires; network 3: 1 element, 1 parameter). The questions above come from rules over the exported graph and can miss a change. Has someone compared both versions network by network in the vendor software?``

## Conditions that no longer gate something

**Q2** (`FB_Conveyor network 1`): `` `#JamAlarm` was removed from this network. Was dropping it as a condition intended, and what now stops the outputs it gated when it is not met? ``
```diff
- network 1: 1 element, 3 wires
  - removed contact #JamAlarm
  - wire added: contact #Stop.out -> coil #Motor.in
  - wire removed: contact #JamAlarm.out -> coil #Motor.in
  - wire removed: contact #Stop.out -> contact #JamAlarm.in
  - input coil #Motor.in now comes from: (#Start OR #Motor) AND NOT #Stop (was: (#Start OR #Motor) AND NOT #Stop AND NOT #JamAlarm)
```

[... 63 lines trimmed ...]
````

For two folders of exports, give the folders instead of the files. For exports kept in git, see
[How do I review PLC changes in git?](review-plc-changes-in-git.md).

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:review fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v2.xml
```

`/rungstone:diff` with the same two files gives the diff. In Codex, ask in plain words, for example "Use Rungstone to
review the change from FB_Conveyor_LAD_v1.xml to FB_Conveyor_LAD_v2.xml".

## What Rungstone does not read or do here

- A TIA Portal project (`.ap*`) is binary and cannot be read: export the blocks first.
- LAD and FBD networks are compared element by element and wire by wire. SCL, STL and GRAPH inside SimaticML are
  experimental.
- Fail-safe (F-) blocks that Rungstone detects are left out and named in the report. Detection, by structural marking
  or name, can miss a block.
- Rungstone never connects to TIA Portal or to a CPU, so it cannot compare an export with what is running.
- The questions come from rules and can miss a change. No questions does not mean the change is right. See the README's
  [Limits](../../README.md#limits).

## Next

[How do I read a TIA Portal export without TIA Portal?](read-a-tia-portal-export-without-tia-portal.md)
