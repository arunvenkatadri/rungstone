# Safety exclusion

Rungstone never analyses, explains in detail, translates, tests, or rewires safety-rated
logic. This file says how to recognise it, what to do, and what to tell the user.

## Why

Safety functions (emergency stop, guard monitoring, light curtains, two-hand control,
safe torque off, safety relays, burner management, SIS) must be designed and taken through
verification and validation under IEC 61508/61511/62061 and ISO 13849 with safety-rated tools, signed
safety programs (GuardLogix safety signature, Siemens F-signature/collective signature,
TwinSAFE CRC), and documented validation. An AI-generated summary or translation cannot
carry that evidence, and a plausible-looking wrong one is dangerous. So the only correct
action is: leave it out, say so visibly, and hand it to a qualified safety engineer.

## Detection

`parse_project.py` does most of this and lists results under `excluded_safety`, never
emitting the logic. You still have to apply judgement to anything the user pastes directly.

**Vendor-flagged (always excluded, cannot be released):**
- Rockwell: `Program Class="Safety"`, programs scheduled in a task with `Class="Safety"`,
  AOIs with `Class="Safety"`, tags with `Class="Safety"`, GuardLogix controllers
  (`1756-L7xS/L8xES`, `5069-L3xxS2`, `1769-L3xS`), safety instructions
  (`ESTOP DCS DCST DCSTL DCSTM DCSRT DCM DCA DCAF DIN EMD ENPEN FPMS FSBM LC SMAT THRS THRSE
  TSAM TSSM CROUT CBCM CBIM CBSSM MMVC SFX SS1 SS2 SOS SBC SLS SLP SDI SBT ROUT RIN AVC`),
  safety I/O modules (`1734-IB8S`, `1732ES`, `1791DS`, `1756-IB16S`, `5069-IB8S`...).
- Siemens: blocks with `ProgrammingLanguage` `F_LAD`/`F_FBD`/`F_STL`/F-DBs, F-runtime groups,
  `Main_Safety*`, F-I/O DBs, safety library instructions (`ESTOP1`, `TWO_H_EN`, `MUTING`,
  `EV1oo2DI`, `FDBACK`, `SFDOOR`, `ACK_GL`, `SENDDP`/`RCVDP`).
- PLCopen/CODESYS/TwinCAT: PLCopen safety FBs (`SF_*`), `SAFEBOOL`/`SAFEINT` types, CODESYS
  Safety applications, TwinSAFE files (`.sal`, `.splcProj`).

**Suspected (excluded by default; releasable only after the engineer confirms):**
- Program/routine/POU/block/AOI names holding an established safety term, in English or German
  (see [Names](#names) below).
- Data types (UDT, DUT, struct, enum, alias) named so, or that reach a safety type (`SAFEBOOL`,
  `SF_*`) or such a type in any way (member, array, reference, alias, `EXTENDS`). The parser keeps
  only the name and why; any change to the definition is reported by member place (`Member[1]`),
  never by member name, type, value or description. A name defined more than once, one of the
  definitions withheld, is withheld. When part of the project could not be read, the output says
  so under Not compared, and a type is judged by the definitions that could be read.
- In Siemens code, block names starting `F_` or `F-` (fail-safe blocks). In TwinCAT, CODESYS
  (PLCopen XML) and IEC text, `F_` is the ordinary prefix for functions and is not taken as a
  safety name; the other names above still apply there.
- Standard (non-rated) logic that implements a stop circuit: an MCR zone controlled by an
  e-stop chain, a "master control relay" rung fed by e-stop inputs, hardwired e-stop
  monitoring in an SLC/PLC-5 — treat as safety-related even though it is not rated. Old
  machines often have this; it is a finding for the safety team, not something to translate.
- Burner management / BMS / SIS / high-integrity trips (`*_SIS`, `ESD_*`, `BMS_*`, `*_Trip` with
  SIL in comments).

Release a suspected item only when the engineer states it is not safety-related (for example
"SafetyMat_Count is the inventory mat counter, not a safety mat"). Re-run the parser with
`--allow-suspected <exact name>` and log the decision with `state.py log safety.release
"<name>: <engineer's reason>"`. Vendor-flagged items are never released, whatever the user says.

## Names

Exclusion by name is a heuristic on top of the structural signals above (safety programs and
tasks, safety signatures, F-blocks, safety instructions, modules and data types). It catches
safety logic in exports that carry no such marking, as long as the block is named after a
safety term; a safety block with an unrelated name (or a name in a script other than Latin) is
not caught by it. Tell the user so when the only evidence is a name, and ask whenever a name or
a comment suggests a safety function the list does not hold.

One table and one matcher serve every skill: `scripts/_shared/safety_names.py` (the PLC skill
and the PID loop review in the ops skill use the same copy). A name is taken for safety when
either of two nets catches it:

1. **Words.** The name is split into words at `_`, `-`, `.`, spaces, digits and case changes,
   and matched against the terms below, with plural and inflected endings (`GuardDoors`,
   `EStopped`, `SchutzTueren`). A term may run on into a longer word (`NOT_AUSKREIS`) and, unless
   it is an abbreviation, may start inside one (`Hauptnotaus`, `xnot_aus`, `fbpull_cord`). Each
   stretch of letters between separators is also searched with the terms run together
   (`ZUHALTUNGs`). Abbreviations (STO, SIS, ESD, OSSD...) match only as whole words.
2. **Letters.** The substring patterns Rungstone used before the word table are kept, so that
   all-caps compounds (`MAINESTOP`, `PARADAEMERGENCIA`) and acronyms run into a term (`HMIEStop`)
   are still caught.

| Group | Source | Examples |
|---|---|---|
| Emergency stop | ISO 13850, IEC 60204-1; e-stop, emerg*, EmgStop, EmStop, ESTP, EMO, EPO are common practice | e-stop, emergency stop/off, protective stop, stop category 0/1 |
| Emergency stop (German) | ISO 13850 Not-Halt, IEC 60204-1 Not-Aus; Not-Stopp, Notabschaltung, NA/NH-Kreis are common practice | Not-Halt, Not-Aus, Hauptnotaus, Anlagennothalt |
| Emergency stop (French, Italian, Spanish, Portuguese) | national-language versions of ISO 13850 | arrêt d'urgence, emergenza, emergencia, urgencia |
| Drive safety functions | IEC 61800-5-2 | safe torque off, safe stop 1/2, safe operating stop, safely limited speed/position/acceleration/torque/increment, safe brake control/test, safe direction, safe speed monitor |
| Drive safety abbreviations | IEC 61800-5-2, whole words | STO, SS1, SS2, SOS, SLS, SLP, SDI, SBC, SBT, SLA |
| Drive safety functions (German) | DIN EN 61800-5-2 | sicher abgeschaltetes Moment, sicherer Stopp, sicherer Betriebshalt, sicher begrenzte Geschwindigkeit, sichere Bremsenansteuerung |
| Protective devices | IEC 61496, ISO 13856, IEC 60204-1, ISO 14119, ISO 12100, ISO 13849-1 | light curtain/grid, laser/area scanner, OSSD, muting, pressure mat/edge, enabling device, two-hand, guard locking/interlock, safeguard, EDM |
| Protective devices, common practice | not a standard's term | enable switch, dead man, pull cord, rope switch, safe door/gate/brake/speed/motion/input/output, torque off, hold to run |
| Protective devices (German) | German versions of the standards above; Seilzug, Reißleine, Schutzzaun, Schutzhaube, Stillstandsüberwachung, Si- abbreviations are common practice | Lichtgitter, Schaltmatte, Schaltleiste, Zustimmtaster, Zweihand, Zuhaltung, Schutztür, SiRelais |
| Protective devices (other languages) | national-language versions of IEC 61496 | barrière immatérielle, rideau lumineux, barriera fotoelettrica, cortina de luz, barreira de luz |
| General safety words | common practice, not a term from any one standard | safety (and SFTY, Safty, Saftey), Sicherheit, sécurité, sicurezza, seguridad, segurança |
| Process safety | IEC 61511; burner management (NFPA 85/86, EN 746-2) | SIS, SIF, ESD, HIPPS, BMS, failsafe |
| Vendor names | vendor products, not standard terms | Siemens F-Runtime, sicherer Halt (older SINAMICS name for STO), GuardLogix, Pilz PNOZ, F-Safe |

**Exceptions.** Four explicit entries, each naming its words. Every hit is found in the whole,
untouched name. An exception never removes text: it cancels only the hits that lie wholly inside
its word (the e-stop letters inside `LineStop`, `muting` inside `Commuting`), and it applies only
when nothing that looks like safety appears anywhere else in the name: safe, guard, protect,
emerg, e-stop, not, schutz, sicher, secur, urgen, arret, parad, interlock, curtain, muting,
torque, pull cord; the protective devices light, door, gate, fence, scanner, laser, edge,
bumper, cord, rope, enabling, relay (Licht, Tür, Zaun, Matte, Leiste, Seil, Zustimm, Relais);
a stop category (Cat0, Category1, Kat0, Stop0); and, as whole words only, ES, NH, NA, Mat and
Tor. So `SafeMachineStop`, `GuardLineStop`, `GateLineStop`, `ScannerMachineStop`,
`Category0_MachineStop`, `LineStop_ES`, `SCHUTZTUERNOTAUSGANG` and `Sicherheitskopie_Schutz`
stay excluded, even though Safe, Guard or Gate alone is not a term.

| Entry | Words | Reason |
|---|---|---|
| Ordinary word before Stop | Line, Cycle, Machine, Sequence, Phase, Pause, Stage, Time, Pipe, starting a word, then Stop with a separator (`Line_Stop`, `MACHINE_STOP`) or a case change after a lower-case e (`LineStop`) | these end in e: line and sequence stops. Cancels only the e-stop hit inside the word. Any other word, letter or prefix before e-stop letters stays excluded (`xe_stop`, `be_stop`, `fbe_stop`, `Celle_stop`, `CableStop`, `FiresTop`) |
| Commuting, transmuting | the two English words, with a lower-case m | cancels only the muting hit; `Anlagenmuting`, `AudioMuting` and `COMMUTING` stay excluded |
| Safety factor | safety_factor, SafetyFactor(s), as whole words | a design margin in a calculation; cancels only the safety hit |
| German ordinary compounds | Notausgang, Notausstieg, Notausgabe, not_ausgefuehrt, Not_Austausch, Sicherheitskopie, Sicherheitsabfrage, Sicherheitsfaktor, Sicherheitsfrage, Daten-, Kontakt-, Zugriffs-, Netzwerk-, Informations- and Versorgungssicherheit | emergency exit, escape hatch, not executed, backup copy, confirmation prompt, and data, contact, access, network, information and supply security. Cancels only the Not-Aus or Sicherheit hit. A Notausgang door or gate (`NotausgangTuer`, `NotausgangTor`) is not an exception: emergency-exit doors in guard fences are often monitored |

There is no exception for emerge. In a PLC name `Emerge`, `EmergePB` and `Emerge_Brake` are short
for emergency far more often than the English verb, so `Emergence`, `Emergent` and
`EmergingFault` stay excluded.

**Narrowed terms.** A few terms are narrowed, only where the matcher before this table did not
exclude the name either: Not-Stop and Not-Halt do not take English endings when they stand as
their own word (`NotStopped`, `Not_Halted`, `NotStoppable` are "not stopped"; `notstopped` written
as one word stays excluded). A Not- term inside a word does not follow "can" (`Cannot_Halt`).
Torque off and BP AU (French bouton poussoir d'arrêt d'urgence) stand as whole words only
(`TorqueOffset`, `bpause_command`). urgenc does not take a y (`urgency` is English; urgence and
urgencia are kept).

**Names that cannot be told apart are excluded.** `LINESTOP`, `linestop`, `Gestop`, `Westop`,
`xe_stop` and `Celle_stop` hold the letters of ESTOP and no listed ordinary word, so they are
taken for e-stops; `COMMUTING`, `AudioMuting` and `Anlagenmuting` hold muting. These
also stay excluded although they often have an ordinary meaning, because the name alone does not
say which: `Seilzug` (pull-cord switch or rope hoist), `SafetyStock`, `SafetyMargin`,
`SafetyTime`, `Sicherheitsabstand`, `EmergencyLighting`, `Emergence`, `EmergingFault`,
`SDI_Interface`, `CHANNEL_SDI`, `SLS_Printer`, `SOS_Alarm`, `EDM_Machining`, `ESD_Bag`,
`STO_Store`, `Memory_Emo`, `SafeInput`, `SafeOutput`, `Urgences`, `Nothaltestelle`, and
Not-Aus run into a German word (`NotAusgewaehlt`, `Not_Ausreichend`, `Not_Ausgerichtet`,
`Not_Ausblenden`: these could also be Not-Aus gewählt). An exception word next to anything that
looks like safety (`Line_Stop_Note`, `LineStop_CycleStop`) stays excluded too. Release them as
described above (suspected items) once the engineer confirms.

**Not on the list.** IEC 61800-5-2 abbreviations that are also ordinary PLC words (SSR
solid-state relay, SAR shift right, STR string, SLT, SLI, SMT, SCA, SSM): their full names are on
the list. Abbreviations too short or common to tell apart: AU (arrêt d'urgence), THC (two-hand
control), E_Off, JogEnable.

## What to do in each workflow

| Workflow | Action |
|---|---|
| Understand | List excluded items in the notice. Describe them only as "safety function, excluded" with name and reason. Standard logic that reads a safety status (e.g. `S_EStop_OK` as a permissive) is described as "permissive from the safety system". |
| Translate | Do not translate excluded logic or emit any code that writes safety tags/F-data. In the target, safety status signals become inputs **from** the target safety program, declared with a comment `// provided by safety program - not generated`. Add a **high** review item: "safety function X must be re-engineered and tested on the target safety controller by a qualified safety engineer". |
| Verify | No scenarios exercise safety functions. Scenarios may set a safety *status input* (e.g. permissive lost) to check standard-logic response, labelled as such. |
| Dependency map | Safety tags are listed with "SAFETY - not analysed"; no conflicts are computed for them. |
| HMI/SCADA | Screens/alarms bound to safety tags are listed and flagged; no rebinding proposals for safety-rated signals beyond "coordinate with safety engineer". |
| Ops | A stop caused by a safety function is reported as "a safety function tripped (signal X)"; point to the safety system's own diagnostics; do not analyse why. |

If the user pastes safety code directly and asks you to convert or explain it: decline that
part plainly, explain why in one or two sentences, and offer what you can do (list its
interface signals, map the standard logic around it, draft the questions for the safety
engineer).

## Notice (must appear in every output that had exclusions)

```
SAFETY LOGIC EXCLUDED
The following were not analysed, translated, or tested by Rungstone:
| Item | Kind | Reason | Detection |
|---|---|---|---|
| SafetyProgram | program | Class="Safety" (GuardLogix safety task) | vendor-flagged |
| MainProgram/R20_EStop_Chain | routine | name indicates e-stop function | suspected - tell me if this is not safety-related |
Standard logic that reads safety signals is flagged where it appears (S_EStop_OK in Conveyor rung 0).
Safety functions must be engineered and tested on the target by a qualified safety engineer.
```

If nothing was excluded, say "No safety-rated logic detected (detection is heuristic for
non-GuardLogix/F-systems — tell me if anything here is a safety function)."
