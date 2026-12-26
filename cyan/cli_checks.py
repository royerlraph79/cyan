"""
Pre-parse sanity checks on the command line itself.

argparse resolves a repeated option by silently keeping the last one. That is
the wrong default for cyan: every value-taking flag here names a file or a
piece of app metadata, so a repeat is never a deliberate override — it means
two commands got glued together (a stray trailing backslash continues the
line into the next one) or a flag was pasted twice. Letting the last value win
sends cyan at the wrong input and writes the wrong bundle id without a word.
"""

import sys
from argparse import ArgumentParser
from typing import Optional

from cyan.colors import val

__all__ = ["check_for_repeats"]

# One occurrence of an option: the exact spelling used, and its value.
_Use = tuple[str, Optional[str]]


def _looks_numeric(token: str) -> bool:
    """True for `-9` / `-1.5`, which are values rather than option clusters."""
    return all(c in "0123456789." for c in token[1:])


def _option_table(parser: ArgumentParser) -> dict[str, tuple[str, bool]]:
    """Map every option spelling to its (dest, takes_value)."""
    table: dict[str, tuple[str, bool]] = {}

    for action in parser._actions:
        # store_true/help/version declare nargs=0; a plain store leaves it None.
        takes_value = action.nargs != 0
        for option in action.option_strings:
            table[option] = (action.dest, takes_value)

    return table


def _find_long(name: str, table: dict[str, tuple[str, bool]]) -> Optional[tuple[str, bool]]:
    """Look up a long option, including the unique abbreviations argparse allows."""
    if name in table:
        return table[name]

    matches = [option for option in table if option.startswith(name)]
    return table[matches[0]] if len(matches) == 1 else None


def _occurrences(argv: list[str], table: dict[str, tuple[str, bool]]) -> dict[str, list[_Use]]:
    """
    Record where each option was used, walking argv the way argparse does.

    Handles `--long value`, `--long=value`, `-x value`, `-xvalue` and clustered
    short flags such as `-wudgrf`, where only the final letter takes a value.
    """
    seen: dict[str, list[_Use]] = {}
    index = 0

    while index < len(argv):
        token = argv[index]
        index += 1

        if token == "--":
            break

        if token.startswith("--") and len(token) > 2:
            name, sep, inline = token.partition("=")
            entry = _find_long(name, table)
            if entry is None:
                continue

            dest, takes_value = entry
            value: Optional[str] = inline if sep else None

            if takes_value and not sep:
                value = argv[index] if index < len(argv) else None
                index += 1

            seen.setdefault(dest, []).append((name, value))
            continue

        if not token.startswith("-") or len(token) == 1 or _looks_numeric(token):
            continue

        for position, letter in enumerate(token[1:], start=1):
            entry = table.get(f"-{letter}")
            if entry is None:
                break

            dest, takes_value = entry
            if not takes_value:
                seen.setdefault(dest, []).append((f"-{letter}", None))
                continue

            # The rest of the cluster is this flag's value, else the next token.
            rest = token[position + 1:]
            if rest:
                value = rest
            else:
                value = argv[index] if index < len(argv) else None
                index += 1

            seen.setdefault(dest, []).append((f"-{letter}", value))
            break

    return seen


def check_for_repeats(parser: ArgumentParser, argv: Optional[list[str]] = None) -> None:
    """Abort with a readable message when a value-taking option is repeated."""
    argv = sys.argv[1:] if argv is None else argv
    table = _option_table(parser)
    takes_value = {dest: needs for dest, needs in table.values()}

    for dest, uses in _occurrences(argv, table).items():
        if len(uses) < 2 or not takes_value.get(dest):
            continue

        flags = " / ".join(sorted({flag for flag, _ in uses}))
        shown = " then ".join(val(value if value is not None else "(no value)") for _, value in uses)

        parser.error(
            f"{flags} was given {len(uses)} times — {shown}.\n"
            "Only the last one would be used, so cyan is refusing to guess. "
            "If you meant to run a second command, check for a stray trailing "
            "backslash: it continues the line and glues the next command onto this one."
        )
