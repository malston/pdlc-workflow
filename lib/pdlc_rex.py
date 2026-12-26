"""How Rex describes a terminal block, and the program in front in it.

wf-session and wf-inbox share it, so both name a program the same way.
wf-session runs it with whatever python3 is on PATH, so keep the syntax valid
on Python 3.7.
"""

# The flavor of a terminal block. Only these can say what they run.
TERMINAL = "com.superlogical.terminal.shell"


def program_in_front(process):
    """The name of the program in front, by the rule Rex names a process with, or None.

    process is what `rex block call ... process` prints, read as JSON. None
    means that Rex did not say.
    """
    try:
        front = process["foreground"]
        return (front.get("script") or front.get("argv0") or front.get("name")).split("/")[-1] or None
    except (KeyError, TypeError, AttributeError):
        return None
