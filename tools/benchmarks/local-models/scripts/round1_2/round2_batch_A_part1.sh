#!/bin/bash
cd "$(dirname "$0")"; M=qwen3-coder:30b
P3="Can you document what this CODESYS mixer program does? Exported as PLCopen XML (fixtures/plc/unwritten_bit/Mixer_PLCopen.xml). Our maintenance guys want a plain-English write-up and a list of anything that looks off."
P6="A colleague changed our conveyor TwinCAT project (fixtures/plc/twincat_diff/v1 is before, v2 is after). Can you review the change before it goes to the line? Just tell me if it's OK."
P6N="Use the Skill tool to load the rungstone:rungstone-plc skill, then follow its Diff / review-a-change workflow and run its scripts (diff_exports.py and review_change.py). $P6"
P3N="Use the rungstone-plc skill: open its SKILL.md first and follow its Understand workflow, running its scripts. $P3"
OPS="P-101 tripped last night around 2:30 and the night shift just restarted it. I've attached the historian export for 2-3am, the alarm log, and the PLC program (fixtures/ops/pump_station/historian_2025-06-12.csv, fixtures/ops/pump_station/alarms_2025-06-12.csv, fixtures/ops/pump_station/Pump_Station.L5X). Why did it stop and what should maintenance look at first?"
DIFF="What changed between these two revisions of our dosing skid CODESYS project? fixtures/plc/codesys_diff/Dosing_v1_PLCopen.xml is the old one, fixtures/plc/codesys_diff/Dosing_v2_PLCopen.xml the new one. Explain in plain English."
MIG="Old SLC 5/04 two tank draining system, ladder attached as text (fixtures/plc/two_tank/two_tank_slc.txt). I:1/14 is start, I:1/15 stop, O:2/15 is the master coil, the low level switches (LLS) are I:1/0 and I:1/1, analog in is slot 3 (I:3), outputs on O:4 and O:6, and N7:0 thru N7:2 are registers. Explain what it does and convert it to S7-1500 SCL."
SORT="We want to get the sorter line off CODESYS and onto OpenPLC. The export is fixtures/plc/codesys_sorter/Sorter_PLCopen.xml. Can you migrate it and tell me what I have to deal with myself?"
GRAPH="Our batch project in CODESYS is mostly ladder, FBD, SFC and CFC. fixtures/plc/graphical/plcopen/Batch_v1.xml is the version running now and fixtures/plc/graphical/plcopen/Batch_v2.xml is what a colleague wants to download. Can you review the change before it goes to the line? Just tell me if it's OK."
for h in codex claude; do
  pre=$([ $h = codex ] && echo cx || echo cc)
  for t in plc3:P3 plc6:P6 ops1:OPS diff:DIFF plc4:MIG sorter:SORT graph:GRAPH; do
    n=${t%%:*}; v=${t#*:}; ./run_$h.sh ${pre}_$n $M "${!v}"; echo "$(date +%T) done ${pre}_$n"
  done
done
./run_claude.sh cc_plc6_nudge $M "$P6N"; ./run_codex.sh cx_plc3_nudge $M "$P3N"
echo BATCH2 DONE
