"""Check the directory edition's text the way the plugin directory's automatic policy check reads it.

The portal refuses a version for "Commands or web addresses in the plugin's text" and names files only a few at a
time. This prints every line of the edition that any rule in build_directory.TEXT_RULES matches, so all of them
can be fixed in one pass. The rules match words, not meaning, like the portal's check.

    tools/check_directory_text.py           check the edition as tools/build_directory.py would build it
    tools/check_directory_text.py DIR       check the files in DIR (for example a checkout of the directory branch)

Exit status 0 when nothing matches, 1 otherwise. tools/build_directory.py runs the same rules and refuses to
build on any finding, so CI fails before a flagged edition reaches the directory branch.
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("build_directory", os.path.join(HERE, "build_directory.py"))
BUILD = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(BUILD)


def files_in(root):
    out = {}
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, root).replace(os.sep, "/")] = f.read()
    return out


def main(argv):
    files = files_in(argv[1]) if len(argv) > 1 else BUILD.contents()
    found = BUILD.text_findings(files)
    for path, line_no, rule, line in found:
        print("%s:%d: [%s] %s" % (path, line_no, rule, line[:120]))
    checked = len([p for p in files if p != "LICENSE" and not BUILD.is_image(p)])
    print("%d finding(s) in %d text file(s)" % (len(found), checked))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
