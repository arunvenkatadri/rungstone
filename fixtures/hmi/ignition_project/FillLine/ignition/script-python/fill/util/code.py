"""Fill line helpers (written for Rungstone tests)."""


def reset_batches():
    system.tag.writeBlocking(["[default]Line3/ResetCmd"], [True])


def preset():
    return system.tag.readBlocking(["[default]Line3/Fill/TimerPreset"])[0].value
