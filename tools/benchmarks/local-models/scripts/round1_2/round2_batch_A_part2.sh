#!/bin/bash
cd "$(dirname "$0")"; M=qwen3-coder:30b
SORT="We want to get the sorter line off CODESYS and onto OpenPLC. The export is fixtures/plc/codesys_sorter/Sorter_PLCopen.xml. Can you migrate it and tell me what I have to deal with myself?"
P6="A colleague changed our conveyor TwinCAT project (fixtures/plc/twincat_diff/v1 is before, v2 is after). Can you review the change before it goes to the line? Just tell me if it's OK."
GRAPH="Our batch project in CODESYS is mostly ladder, FBD, SFC and CFC. fixtures/plc/graphical/plcopen/Batch_v1.xml is the version running now and fixtures/plc/graphical/plcopen/Batch_v2.xml is what a colleague wants to download. Can you review the change before it goes to the line? Just tell me if it's OK."
NC="Use the Skill tool to load the rungstone:rungstone-plc skill, then follow it and run its scripts."
NX="Use the rungstone-plc skill: open its SKILL.md first, follow the matching workflow and run its scripts."
./run_claude.sh cc_sorter_r2 $M "$SORT"; ./run_claude.sh cc_sorter_r3 $M "$SORT"
./run_claude.sh cc_plc6_nudge_r2 $M "$NC $P6"; ./run_claude.sh cc_plc6_nudge_r3 $M "$NC $P6"
./run_codex.sh cx_plc6_nudge $M "$NX $P6"
./run_codex.sh cx_sorter_nudge $M "$NX $SORT"
./run_codex.sh cx_graph_nudge $M "$NX $GRAPH"
./run_claude.sh cc_graph_nudge $M "$NC $GRAPH"
./run_claude.sh cc_sorter_nudge $M "$NC $SORT"
echo BATCH3 DONE
