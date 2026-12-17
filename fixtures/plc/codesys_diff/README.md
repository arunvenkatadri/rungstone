# CODESYS diff fixture

Two PLCopen XML exports of the same small dosing skid, written for Rungstone's tests (original
content). From v1 to v2: the day-tank-low condition no longer stops the pump, the no-flow timer goes
from 10 s to 20 s, the dose target initial value goes from 25.0 to 40.0, `ST_Dose.iBatches` goes from
INT to DINT, the MainTask interval goes from 10 ms to 20 ms, and the low-level switch moves from
%IX0.1 to %IX0.2.
