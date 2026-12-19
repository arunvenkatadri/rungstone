"""File rules shared by the experimental writers: a draft goes only to a new file the user names."""
import os


def refuse_existing(path, inputs, what="output"):
    """None, or why PATH may not be written: it exists (a dangling symlink counts), or it is one of the inputs
    (compared after resolving links)."""
    if os.path.lexists(path):
        return "%s already exists; give a new file name (nothing is overwritten)" % path
    real = os.path.realpath(path)
    for i in inputs:
        if i and os.path.realpath(i) == real:
            return "the %s must be a new file, not an input" % what
    return None
