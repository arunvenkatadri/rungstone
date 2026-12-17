---
description: Package approved deliverables for the vendor IDE with a manifest (blocked while any high-risk review item is open)
argument-hint: "[files to export; default: the latest translated files in out/]"
---
Export approved Rungstone deliverables: $ARGUMENTS

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/rungstone-plc/scripts/_shared/state.py" gate-export`. If it reports blocked, list the open high-risk items and the stale decisions (files changed after the engineer decided) and stop - the engineer must approve, edit or reject them first.
2. Otherwise run `python3 "${CLAUDE_PLUGIN_ROOT}/skills/rungstone-plc/scripts/_shared/export.py" <files>` and show the export folder, the MANIFEST summary, any warnings (such as "Not simulated against these exact files") and any open medium/low items. Export only files recorded with `state.py output`. If export refuses because an output or a source changed after it was recorded or reviewed, show the file and both hashes and let the engineer decide; never record a file again just to get past the check.
3. Remind the user: import the files into the vendor IDE, compile, and test before going online with the controller. Rungstone never downloads to a controller.
