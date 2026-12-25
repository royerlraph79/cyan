"""
ANSI styling for cyan's console output.

Every user-facing line opens with a bracketed status mark, and `val()`
highlights the payload of a message — a name, path, version or count — so it
stands out on its own instead of needing quotes around it.

Color is emitted only when stdout is a real terminal. It is suppressed by the
NO_COLOR convention (https://no-color.org), by CLICOLOR=0, and for TERM=dumb.
FORCE_COLOR=1 overrides all of those, e.g. when piping into a pager.

Palette notes — tuned for a dark terminal whose default text is already green
(Terminal.app "Homebrew" and friends):

  * The bright codes (9x) are used throughout. The normal row (3x) renders as
    dark navy / olive / maroon on these profiles, which is close to unreadable
    on black — normal blue in particular all but disappears.
  * Success stays green so it blends into the body text on purpose: the common
    case should be quiet, and the eye scans for the lines that are *not* green.
  * WARN is U+F071 (nf-fa-warning), a Nerd Font Private Use Area glyph. This
    assumes the terminal font is a Nerd Font build — FiraCode Nerd Font Mono
    draws it at exactly one cell, monochrome, so it takes the ANSI color.

    PUA glyphs only exist inside the patched font. If this output is ever read
    somewhere else — a log file, an editor with a different font, another
    machine over SSH, a pasted bug report — U+F071 has no glyph there and
    renders as tofu. Set _MARK_WARN back to the standard "⚠" (U+26A0) in that
    case: it is absent from Fira Code too, but falls back to Menlo at one cell
    and renders everywhere.

  * Both U+F071 and U+26A0 are East-Asian-Width Ambiguous. They occupy one cell
    unless Terminal → Profiles → Advanced → "Unicode East Asian Ambiguous
    characters are wide" is enabled, which would misalign every marker.
"""

import os
import sys
from typing import Any

# ─── Mark Glyphs ──────────────────────────────────────────────
# Swap these if your terminal font has richer symbol coverage.

_MARK_OK = "✓"
_MARK_INFO = "?"
_MARK_WARN = ""  # nf-fa-warning (Nerd Font PUA)
_MARK_ERR = "!"
_MARK_STEP = "*"
_MARK_PROMPT = "<"
_MARK_BULLET = "•"


def _supported() -> bool:
    """Decide once whether it is safe to emit escape sequences."""
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("CLICOLOR") == "0":
        return False
    if os.environ.get("TERM") == "dumb":
        return False

    return sys.stdout.isatty()


ENABLED = _supported()

_RESET = "\033[0m"


def paint(text: Any, code: str) -> str:
    """Wrap `text` in an SGR code, or pass it through when color is off."""
    if not ENABLED:
        return f"{text}"

    return f"\033[{code}m{text}{_RESET}"


def val(text: Any) -> str:
    """Highlight the payload of a message — a name, path, version or count."""
    return paint(text, "96")


# ─── Status Marks ─────────────────────────────────────────────

OK = paint(f"[{_MARK_OK}]", "92")          # bright green  — completed an action
INFO = paint(f"[{_MARK_INFO}]", "37")      # light grey    — already in the desired state
WARN = paint(f"[{_MARK_WARN}]", "93")      # bright yellow — overrode, skipped or repaired
ERR = paint(f"[{_MARK_ERR}]", "91")        # bright red    — failed
STEP = paint(f"[{_MARK_STEP}]", "94")      # bright blue   — long-running step, in progress
PROMPT = paint(f"[{_MARK_PROMPT}]", "95")  # bright magenta— awaiting input
BULLET = paint(_MARK_BULLET, "37")         # light grey    — item beneath a summary line
