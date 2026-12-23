# How do I write unit tests for a CODESYS or TwinCAT function block?

## Answer

Give `tests` the export, the function block's name, a scenarios file (inputs over time) and a framework, and it
writes a test suite whose expected values come from Rungstone's scan-cycle simulator: CfUnit for CODESYS,
TcUnit `.TcPOU` for TwinCAT, or plain IEC ST for any runtime. The expected values describe what the block does
today (simulated, not hardware-tested), so the tests catch a later change in behaviour rather than prove the
behaviour right.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The export and the scenarios file are fixtures written for
Rungstone.

```sh
python3 -m rungstone tests --program fixtures/plc/codesys_palletizer/Palletizer_PLCopen.xml --entry FB_LayerCounter --scenarios fixtures/plc/codesys_palletizer/tests/scenarios_layercounter.json --framework cfunit --out .rungstone/examples/tests
```

Output (exit code 0):

````text
# Unit tests for `FB_LayerCounter` (cfunit)

Expected values come from the scan-cycle simulator: simulated, not hardware-tested.

Files written:

- `.rungstone/examples/tests/FB_LayerCounter_Tests_cfunit.st`

| Test | Cycles | Asserts |
|---|---|---|
| `S1` | `61` | `21` |
| `S2` | `41` | `4` |
| `S3` | `91` | `27` |
````

The file opens with the steps to add it to a CODESYS project. `--framework tcunit` writes a TwinCAT `.TcPOU`
and `--framework plain` a plain ST test program.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:tests fixtures/plc/codesys_palletizer/Palletizer_PLCopen.xml FB_LayerCounter cfunit fixtures/plc/codesys_palletizer/tests/scenarios_layercounter.json
```

Without a scenarios file, the assistant writes one first (normal cycle, each input edge, resets, limits) and
shows it before generating. Codex plugins have no slash commands: ask in plain words, for example "Use Rungstone
to write CfUnit tests for FB_LayerCounter".

## What Rungstone does not read or do here

- Rungstone writes the tests; it does not run them in the vendor runtime. Load them into the project and run
  them there.
- Expected values come from the simulator, which models standard instructions only; vendor-specific
  instructions (PID, motion, messaging) show as "not run". See the README's [Limits](../../README.md#limits).
- Unit tests are for ST and SCL blocks; safety-rated blocks are excluded.

## Next

[How do I use Claude or Codex with PLC code without connecting to the PLC?](use-claude-or-codex-with-plc-code-without-connecting-to-the-plc.md)
