"""Reads inbox.toml, the inbox's own settings, for wf-inbox and wf-start --inbox.

The file sits beside the registry, outside every repo, since it names the
owner's folders. Import this by the rule in pdlc_profile.IMPORT_RULE. Every
error is a pdlc_profile.ProfileError whose message names the file and the fix.
"""

import os
from dataclasses import dataclass
from pathlib import Path

import pdlc_profile

NEEDED = """\
kit = "<kit>"                               # the claude-kit kit it starts under
tasks = "<folder of your beads task list>"  # a full path, or one that starts with ~
"""
# An unknown key is an error, so a misspelled `closed` cannot pass unseen.
LISTS = ("open_screens", "closed", "may_compare")
KEYS = ("kit", "tasks", *LISTS)


@dataclass(frozen=True)
class Settings:
    kit: str
    tasks: Path  # as written, so a link in it is still there to check
    open_screens: tuple[Path, ...]  # folders with no profile whose screens may be read
    closed_labels: tuple[str, ...]  # sessions whose screens are never read
    closed_folders: tuple[Path, ...]
    closed_missing: tuple[int, ...]  # the numbers of the closed entries that lead to no folder
    may_compare: tuple[str, ...]  # protected variables whose value may be compared with session folders


def settings_path() -> Path:
    """inbox.toml, beside the registry."""
    return pdlc_profile.registry_path().with_name("inbox.toml")


def load_settings() -> Settings:
    """The settings in inbox.toml. Raises ProfileError if it is missing or anything in it is wrong."""
    path = settings_path()
    if not path.exists():
        raise pdlc_profile.ProfileError(
            f"there is no {path}. Create it with these two lines, filled in:\n\n{NEEDED}\n"
            "docs/setup.md, under \"Optional: the inbox\", has the other keys."
        )

    def refused(where, why):
        """The value itself stays out of the message: it could be the path of a protected folder."""
        return pdlc_profile.ProfileError(f"{path}: {where} {why}")

    data = pdlc_profile._read_toml(path)
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise pdlc_profile.ProfileError(f"{path}: unknown key {unknown[0]!r}; expected one of {', '.join(KEYS)}")
    for key in ("kit", "tasks"):
        if key not in data:
            raise pdlc_profile.ProfileError(f"{path}: `{key}` is missing")
    kit = data["kit"]
    if not isinstance(kit, str) or not kit or kit.startswith("-"):
        raise pdlc_profile.ProfileError(f"{path}: `kit` must be the name of a kit, got {kit!r}")
    for key in LISTS:
        entries = data.get(key, [])
        if not isinstance(entries, list) or not all(isinstance(e, str) for e in entries):
            raise pdlc_profile.ProfileError(f"{path}: `{key}` must be a list of strings")
        if not all(e.strip() for e in entries):
            raise pdlc_profile.ProfileError(f"{path}: `{key}` has an empty entry")
        for number, entry in enumerate(entries, 1):  # either one would match nothing, and nobody would see it
            if entry != entry.strip():
                raise refused(f"{key} entry {number}", "has spaces around it")
            if not entry.isprintable():
                raise refused(f"{key} entry {number}", "has a character that does not show")

    def folder(value, key, expand=pdlc_profile._resolved):
        try:
            return expand(value, key)
        except pdlc_profile.ProfileError:
            raise refused(key, "is not the full path of a folder, or one that starts with ~") from None

    labels, folders, missing = [], [], []
    for number, entry in enumerate(data.get("closed", []), 1):
        if entry.startswith(("/", "~")):
            folders.append(folder(entry, f"closed entry {number}"))
            if not os.path.isdir(folders[-1]):  # Path.is_dir can raise
                missing.append(number)
        elif "/" in entry:  # taken as a label, a half-written path would close nothing
            raise refused(f"closed entry {number}", "is neither a label nor the full path of a folder. Start a folder with / or ~.")
        else:
            labels.append(entry)
    names = data.get("may_compare", [])
    for number, name in enumerate(names, 1):
        if not pdlc_profile.VARIABLE_NAME.fullmatch(name):
            raise refused(f"may_compare entry {number}", "is not the name of a variable")
    return Settings(
        kit,
        folder(data["tasks"], "tasks", pdlc_profile._expand),
        tuple(folder(entry, f"open_screens entry {n}") for n, entry in enumerate(data.get("open_screens", []), 1)),
        tuple(labels),
        tuple(folders),
        tuple(missing),
        tuple(names),
    )
