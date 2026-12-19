#!/bin/bash
cd "$(dirname "$0")"
OPS="P-101 tripped last night around 2:30 and the night shift just restarted it. I've attached the historian export for 2-3am, the alarm log, and the PLC program (fixtures/ops/pump_station/historian_2025-06-12.csv, fixtures/ops/pump_station/alarms_2025-06-12.csv, fixtures/ops/pump_station/Pump_Station.L5X). Why did it stop and what should maintenance look at first?"
DIFF="What changed between these two revisions of our dosing skid CODESYS project? fixtures/plc/codesys_diff/Dosing_v1_PLCopen.xml is the old one, fixtures/plc/codesys_diff/Dosing_v2_PLCopen.xml the new one. Explain in plain English."
MIG="Old SLC 5/04 two tank draining system, ladder attached as text (fixtures/plc/two_tank/two_tank_slc.txt). I:1/14 is start, I:1/15 stop, O:2/15 is the master coil, the low level switches (LLS) are I:1/0 and I:1/1, analog in is slot 3 (I:3), outputs on O:4 and O:6, and N7:0 thru N7:2 are registers. Explain what it does and convert it to S7-1500 SCL."
./run_codex.sh cx_ops1 qwen3:32b "$OPS"
./run_codex.sh cx_diff qwen3:32b "$DIFF"
./run_codex.sh cx_plc4 qwen3:32b "$MIG"
./run_claude.sh cc_ops1 qwen3:32b "$OPS"
./run_claude.sh cc_diff qwen3:32b "$DIFF"
./run_claude.sh cc_plc4 qwen3:32b "$MIG"
echo BATCH DONE
