"""
line_match.py - difflib's line matching, for texts that repeat a line thousands of times.

difflib.SequenceMatcher looks at every place of each line in the other text, so a line repeated n times on both sides
costs n * n. LineMatcher gives the same matches: when a search would look at too many places, it finds the longest
common run with a suffix automaton of the second text instead, in time that grows with the two texts' length.
"""

import difflib

SCAN_LIMIT = 64     # places looked at per line, on average, before the automaton is used


class LineMatcher(difflib.SequenceMatcher):
    """SequenceMatcher(None, a, b, autojunk=False), with the same results."""

    def __init__(self, a, b):
        self.scan_limit = SCAN_LIMIT
        difflib.SequenceMatcher.__init__(self, None, a, b, autojunk=False)

    def find_longest_match(self, alo=0, ahi=None, blo=0, bhi=None):
        ahi = len(self.a) if ahi is None else ahi
        bhi = len(self.b) if bhi is None else bhi
        places = sum(len(self.b2j.get(self.a[i], ())) for i in range(alo, ahi))
        if places <= self.scan_limit * (ahi - alo + bhi - blo):
            return difflib.SequenceMatcher.find_longest_match(self, alo, ahi, blo, bhi)
        return longest_common_run(self.a, self.b, alo, ahi, blo, bhi)


def longest_common_run(a, b, alo, ahi, blo, bhi):
    """The longest run common to a[alo:ahi] and b[blo:bhi]; of several, the one first in a, then first in b."""
    # the suffix automaton of b[blo:bhi]: for each state its transitions, suffix link, longest length, and where in
    # b its runs first end
    step, link, length, first = [{}], [-1], [0], [-1]
    last = 0
    for j in range(blo, bhi):
        x, new = b[j], len(step)
        step.append({})
        link.append(0)
        length.append(length[last] + 1)
        first.append(j)
        p = last
        while p >= 0 and x not in step[p]:
            step[p][x] = new
            p = link[p]
        if p >= 0:
            q = step[p][x]
            if length[q] == length[p] + 1:
                link[new] = q
            else:
                clone = len(step)
                step.append(dict(step[q]))
                link.append(link[q])
                length.append(length[p] + 1)
                first.append(first[q])
                while p >= 0 and step[p].get(x) == q:
                    step[p][x] = clone
                    p = link[p]
                link[q] = link[new] = clone
        last = new
    state = size = best = 0
    besti, bestj = alo, blo
    for i in range(alo, ahi):
        x = a[i]
        while state and x not in step[state]:
            state = link[state]
            size = length[state]
        if x in step[state]:
            state = step[state][x]
            size += 1
        if size > best:
            best, besti, bestj = size, i - size + 1, first[state] - size + 1
    return difflib.Match(besti, bestj, best)
