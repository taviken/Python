from __future__ import annotations

import json
from pathlib import Path
import re


_REQUIRED_COLORS = {
    "background",
    "panel",
    "foreground",
    "muted",
    "accent",
    "button",
    "button_active",
    "selection",
    "heading",
    "border",
}
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
THEMES_FILE = Path(__file__).with_name("themes.json")


def load_themes(path: Path = THEMES_FILE) -> dict[str, dict[str, str]]:
    try:
        contents = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not load themes from {path}: {error}") from error

    if not isinstance(contents, dict) or not contents:
        raise ValueError("The theme file must contain at least one named theme.")

    themes: dict[str, dict[str, str]] = {}
    for name, colors in contents.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(colors, dict):
            raise ValueError("Each theme must have a non-empty name and a color dictionary.")
        missing = _REQUIRED_COLORS - colors.keys()
        if missing:
            raise ValueError(
                f"Theme {name!r} is missing colors: {', '.join(sorted(missing))}."
            )
        if any(
            not isinstance(colors[color], str)
            or not _HEX_COLOR.fullmatch(colors[color])
            for color in _REQUIRED_COLORS
        ):
            raise ValueError(f"Theme {name!r} colors must be six-digit hex values.")
        themes[name] = {key: colors[key] for key in _REQUIRED_COLORS}

    return themes
