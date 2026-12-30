# Test files for the experimental .ACD input

Ten public projects, each published as a Studio 5000 `.ACD` and an `.L5X` of the same project.
`tests/test_acd_source.py` checks that an `.ACD` compared with the `.L5X` of the same project gives no logic difference.

| Files | Studio 5000 | Controller | Rungs and lines equal | Source | Licence |
|---|---|---|---|---|---|
| `converter_test` | 32.02 | 1756-L83E | 20 | [.ACD](https://github.com/tnunnink/LogixConverter/blob/cb009056e90ba95d7cf83652c00246bceeea84ea/LogixConverter.LogixSdk.Tests/Files/Test.ACD), [.L5X](https://github.com/tnunnink/LogixConverter/blob/cb009056e90ba95d7cf83652c00246bceeea84ea/LogixConverter.LogixSdk.Tests/Files/Test.L5X) | [MIT](licences/tnunnink-MIT.txt), © 2026 Timothy Nunnink |
| `with_aoi` | 34.01 | 1756-L85E | 10 | [.ACD](https://github.com/hutcheb/acd/blob/75b95955026ec58495b35b86cb091547ed2e2907/resources/ACDTestsWithAOI.ACD), [.L5X](https://github.com/hutcheb/acd/blob/75b95955026ec58495b35b86cb091547ed2e2907/resources/ACDTestsWithAOI.L5X) | [Apache-2.0](licences/hutcheb-acd-Apache-2.0.txt), hutcheb/acd authors |
| `empty` | 34.01 | 1756-L85E | 0 | [.ACD](https://github.com/hutcheb/acd/blob/75b95955026ec58495b35b86cb091547ed2e2907/resources/ACDTestsEmptyRedundant.ACD), [.L5X](https://github.com/hutcheb/acd/blob/75b95955026ec58495b35b86cb091547ed2e2907/resources/ACDTestsEmptyRedundant.L5X) | [Apache-2.0](licences/hutcheb-acd-Apache-2.0.txt), hutcheb/acd authors |
| `aoi_lab` | 35.03 | 1756-L85E | 11 | [.ACD](https://github.com/tractian/rung/blob/f63d628bcb2b0cf0955fe80a09193774ddb8057d/tests/fixtures/third_party/acd/studio5000emulator/AOILab.ACD), [.L5X](https://github.com/tractian/rung/blob/f63d628bcb2b0cf0955fe80a09193774ddb8057d/tests/fixtures/third_party/acd/studio5000emulator/AOILab.L5X) | [MIT](licences/votecoffee-MIT.txt), © 2026 votecoffee |
| `conveyor_demo` | 35.03 | 1756-L85E | 10 | [.ACD](https://github.com/tractian/rung/blob/f63d628bcb2b0cf0955fe80a09193774ddb8057d/tests/fixtures/third_party/acd/studio5000emulator/ConveyorDemo.ACD), [.L5X](https://github.com/tractian/rung/blob/f63d628bcb2b0cf0955fe80a09193774ddb8057d/tests/fixtures/third_party/acd/studio5000emulator/ConveyorDemo.L5X) | [MIT](licences/votecoffee-MIT.txt), © 2026 votecoffee |
| `cicd_example` | 37.00 | 1756-L85E | 18 | [.ACD](https://github.com/tractian/rung/blob/f63d628bcb2b0cf0955fe80a09193774ddb8057d/tests/fixtures/third_party/acd/ra-logix-cicd/ExampleForCICD_L85E.ACD), [.L5X](https://github.com/tractian/rung/blob/f63d628bcb2b0cf0955fe80a09193774ddb8057d/tests/fixtures/third_party/acd/ra-logix-cicd/ExampleForCICD_L85E.L5X) | [MIT](licences/ra-logix-cicd-MIT.txt), © 2024 Rockwell Automation |
| `golf_ball` | 36.03 | 1769-L24ER-QB1B | 716 | [.ACD](https://github.com/isaacsgober/plc-projects/blob/febfd0468e17caf10c5c4a4d389a7428dacd35e0/GolfBall/PLC/GolfBallv0_3.ACD), [.L5X](https://github.com/isaacsgober/plc-projects/blob/febfd0468e17caf10c5c4a4d389a7428dacd35e0/GolfBall/PLC/GolfBallv0_3.L5X) | [MIT](licences/isaacsgober-MIT.txt), © 2026 Isaac S Gober |
| `two_pos_actuator` | 36.03 | 1769-L24ER-QB1B | 434 | [.ACD](https://github.com/isaacsgober/logix-aoi-lib/blob/cc3b07f00cfced471d492474030f8c69087ea81b/Tests/TwoPosActuator/TwoPosActuator_Test.ACD), [.L5X](https://github.com/isaacsgober/logix-aoi-lib/blob/cc3b07f00cfced471d492474030f8c69087ea81b/Tests/TwoPosActuator/TwoPosActuator_Test.L5X) | [MIT](licences/isaacsgober-MIT.txt), © 2026 Isaac S Gober |
| `simple_example` | 37.00 | 5069-L306ERM | 156 | [.ACD](https://github.com/zwood16/py_l5x/blob/9d520d61ac3512cfee48301a3936a951243799a6/tests/fixtures/simple_example.ACD), [.L5X](https://github.com/zwood16/py_l5x/blob/9d520d61ac3512cfee48301a3936a951243799a6/tests/fixtures/simple_example.L5X) | [MIT](licences/zwood16-MIT.txt), © 2026 zwood16 |
| `safety_example` | 37.00 | 5069-L310ERMS3 | 169 | [.ACD](https://github.com/zwood16/py_l5x/blob/73466a0aeb7c082f182d9082bb9921b2dba42b87/tests/fixtures/example.ACD), [.L5X](https://github.com/zwood16/py_l5x/blob/73466a0aeb7c082f182d9082bb9921b2dba42b87/tests/fixtures/example.L5X) | [MIT](licences/zwood16-MIT.txt), © 2026 zwood16 |

`originals.json` holds the SHA-256 of every original. `safety_example` is a safety project, so Rungstone refuses it; its
rungs and lines were compared by the test only, without the two source-protected routines.

Every link is pinned to a commit whose repository carries the licence named in the table. Notes on that:

- `aoi_lab`, `conveyor_demo` and `cicd_example` are linked where tractian/rung keeps copies; the licence is that of the
  project they come from, votecoffee/Studio5000Emulator and RAHenning/ra-logix-cicd.
- `golf_ball`: the project was first published without a licence (17 November 2026). The link is to the commit that added
  the MIT licence (20 November 2026), which holds the same two files, byte for byte.
- `safety_example`: later versions of this project contain text from a vendor's sample projects that is under other terms.
  Do not update this pair without checking for that. Every pair here was searched for vendor licence notices and sample
  text on 30 December 2026: none has any.

## What was changed

The originals are not here: an `.ACD` is 2 to 5 MB. `tools/acd_reduce.py` made each `.ACD` file here from its original. It
is a new file in the same container with only the records the reader looks at: rungs and their order, structured text, and
the objects they name. Every byte the reader does not look at is zero, and encrypted rungs are cut to the mark that says
they are encrypted. The tool writes a file only when it reads exactly as the original does.

Each `.L5X.gz` is the whole export, packed, with the values of `Owner`, `CreatedBy` and `EditedBy` emptied (names of
people). `conveyor_demo.L5X` and `aoi_lab.L5X` were not written by Studio 5000's own export, by their look; the other
eight were.

So the small files do not show how the reader deals with what a real project also holds: unused and free records, room
left after objects, the other members. The check on the originals does. With them in a folder (nothing is downloaded):

    python3 tools/acd_reduce.py check FOLDER

## What the format description rests on

Rockwell publishes none. No Rockwell software was used and no code was copied. Two Apache-2.0 projects describe parts of
it, and Rungstone's own code was written with their documentation as a guide:

- [hutcheb/acd](https://github.com/hutcheb/acd): the container, the record framing, the object tree.
- [tractian/rung](https://github.com/tractian/rung) (`crates/rung-acd`): the rung regions, their order in `RegnLink.Dat`,
  the mark of encrypted text.

The declared lengths and counts, the routine type, the structured text records and the safety marks were found by
comparing the files above, and 14 versions of the `golf_ball` project (13 of them published before its licence, so only
read, never copied here), with their exports.

## Not known

- An online edit that is still pending: no file here has one. A structured text routine with one is refused. For ladder
  the mark is not known, so a rung is refused when a byte that is zero in every known file is not, or when its
  `RUNG_EDIT_TYPE` is not the one value known.
- Whether the mark of a safety program is the same in other projects: one project here has it.
- No count of rungs per routine was found in the file. Three other numbers are checked against each other instead: the
  rungs the file declares, the links that give their order, and the rungs found in routines.
- Versions and controllers that are not in the table.
