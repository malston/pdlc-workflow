"""Reads the conversations of a role from session-start.log, for wf-start and wf-pull.

hooks/print_rules.py writes that log, one line of JSON for each session start.
Import this by the rule in pdlc_profile.IMPORT_RULE.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime

SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@dataclass
class Conversation:
    session: str
    title: str
    folder: str | None
    time: datetime
    transcript: str

    def __str__(self):
        where = f" in {self.folder}" if self.folder else ""
        return f"the conversation of {self.title} logged{where} on {self.time.astimezone():%Y-%m-%d at %H:%M}"


def has_name(name, labels):
    """Whether this is one of the labels, or one that Claude Code numbered, as in `coderay-coordinator (2)`.

    It does that when a background session has the name already.
    """
    return isinstance(name, str) and re.sub(r" \([0-9]+\)$", "", name) in labels


def read_conversation(line, agent):
    """The Conversation of this agent in one line of session-start.log, or None if it holds none to resume.

    Older versions of the hook logged no session, and a write can be cut short.
    """
    try:
        entry = json.loads(line)
        found = Conversation(
            entry["session_id"], entry["session_title"], entry["cwd"],
            datetime.strptime(entry["time"], "%Y-%m-%dT%H:%M:%S%z"), entry["transcript_path"],
        )
        # A session gets a new id when it moves to the background, and again on a /clear there. The hook gets no agent for either.
        of_agent = entry["agent_type"] == agent or (entry["agent_type"] is None and entry["source"] in ("fork", "clear"))
        usable = SESSION_ID.fullmatch(found.session) and isinstance(found.transcript, str)
        return found if of_agent and usable else None
    except (ValueError, TypeError, KeyError):
        return None
