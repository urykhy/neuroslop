"""Semantic colors shared by the editor and terminal result renderer."""

import os
import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

from prompt_toolkit.styles import Style

from .errors import ClientError


@dataclass(frozen=True)
class Token:
    hex: str
    ansi: int | None
    bold: bool = False
    italic: bool = False


DEFAULT_TOKENS = {
    "bg.primary": Token("#000000", None),
    "fg.primary": Token("#D4D4D4", 7),
    "ui.border": Token("#444444", 8),
    "ui.muted": Token("#666666", 8, italic=True),
    "ui.header": Token("#3DDBD9", 14, bold=True),
    "syntax.keyword": Token("#78A9FF", 12, bold=True),
    "syntax.function": Token("#82AAFF", 4),
    "data.string": Token("#87A987", 2),
    "data.number": Token("#BE95FF", 13),
    "data.boolean": Token("#FF7EB6", 5),
    "data.null": Token("#5C6370", 8, italic=True),
    "status.success": Token("#87A987", 2),
    "status.error": Token("#EE5396", 9, bold=True),
}
ANSI_NAMES = tuple("ansi" + name for name in (
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "gray",
    "brightblack", "brightred", "brightgreen", "brightyellow", "brightblue", "brightmagenta",
    "brightcyan", "white",
))


@dataclass(frozen=True)
class Theme:
    tokens: dict[str, Token]
    background: bool = False  # Leave a transparent terminal transparent unless requested.

    @classmethod
    def load(cls, path: Path | None):
        explicit = path is not None
        if path is None:
            config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
            if not config.is_absolute():
                config = Path.home() / ".config"
            path = config / "sqlc" / "theme.toml"
        try:
            with path.expanduser().open("rb") as file:
                data = tomllib.load(file)
        except FileNotFoundError:
            if explicit:
                raise ClientError(f"theme file not found: {path}") from None
            return DEFAULT_THEME
        except (OSError, ValueError) as exc:
            raise ClientError(f"cannot read theme {path}: {exc}") from None
        try:
            return cls.from_config(data)
        except ClientError as exc:
            raise ClientError(f"{path}: {exc}") from None

    @classmethod
    def from_config(cls, data):
        if data.keys() - {"background", "tokens"}:
            raise ClientError("theme accepts only 'background' and 'tokens'")
        background = data.get("background", False)
        if not isinstance(background, bool):
            raise ClientError("theme background must be true or false")
        overrides = data.get("tokens", {})
        if not isinstance(overrides, dict):
            raise ClientError("theme tokens must be a table")
        tokens = DEFAULT_TOKENS.copy()
        for name, spec in overrides.items():
            if name not in tokens:
                raise ClientError(f"unknown theme token {name!r}")
            if not isinstance(spec, dict) or spec.keys() - {"hex", "ansi", "bold", "italic"}:
                raise ClientError(f"{name}: expected hex, ansi, bold or italic fields")
            token = replace(tokens[name], **spec)
            if not isinstance(token.hex, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", token.hex):
                raise ClientError(f"{name}: hex must be a #RRGGBB color")
            if token.ansi == "default":
                token = replace(token, ansi=None)
            if token.ansi is not None and (type(token.ansi) is not int or not 0 <= token.ansi <= 15):
                raise ClientError(f"{name}: ansi must be 0–15 or 'default'")
            if not isinstance(token.bold, bool) or not isinstance(token.italic, bool):
                raise ClientError(f"{name}: bold and italic must be true or false")
            tokens[name] = token
        return cls(tokens, background)


DEFAULT_THEME = Theme(DEFAULT_TOKENS)


def color_depth(mode, depth, stream):
    if mode == "never" or (mode == "auto" and (
        "NO_COLOR" in os.environ or not stream.isatty() or os.environ.get("TERM") == "dumb"
    )):
        return "none"
    if depth != "auto":
        return depth
    if (os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit") or
            os.environ.get("TERM", "").endswith(("-direct", "-truecolor"))):
        return "truecolor"
    return "ansi"


class Palette:
    def __init__(self, theme=DEFAULT_THEME, depth="none"):
        self.depth = depth
        self.theme = theme
        self.prefixes = {}
        for name, token in theme.tokens.items():
            if depth == "none" or name == "bg.primary":
                continue
            params = [code for active, code in ((token.bold, "1"), (token.italic, "3")) if active]
            params.extend(self._sgr_color(token, background=False))
            if theme.background:
                params.extend(self._sgr_color(theme.tokens["bg.primary"], background=True))
            self.prefixes[name] = "\x1b[" + ";".join(params) + "m"

    def _sgr_color(self, token, *, background):
        if self.depth == "truecolor":
            rgb = [str(int(token.hex[i:i + 2], 16)) for i in (1, 3, 5)]
            return ["48" if background else "38", "2", *rgb]
        if token.ansi is None:
            return ["49" if background else "39"]
        fg = 30 + token.ansi if token.ansi < 8 else 90 + token.ansi - 8
        return [str(fg + 10 if background else fg)]

    def paint(self, name, text):
        prefix = self.prefixes.get(name)
        return f"{prefix}{text}\x1b[0m" if prefix and text else text

    def editor_style(self):
        def color(token):
            if self.depth == "truecolor":
                return token.hex
            return ANSI_NAMES[token.ansi] if token.ansi is not None else "default"

        def style(name):
            if self.depth == "none":
                return ""
            token = self.theme.tokens[name]
            return (f"fg:{color(token)}" + (" bold" if token.bold else " nobold")
                    + (" italic" if token.italic else " noitalic"))

        base = style("fg.primary")
        menu_bg = "bg:default"
        if self.theme.background and self.depth != "none":
            menu_bg = "bg:" + color(self.theme.tokens["bg.primary"])
            base += " " + menu_bg
        return Style.from_dict({
            "": base,
            **{name: style(name) for name in self.theme.tokens if name != "bg.primary"},
            "bottom-toolbar": "noreverse " + style("ui.muted"),
            "completion-menu": menu_bg + " " + style("fg.primary"),
            "completion-menu.completion": style("fg.primary"),
            "completion-menu.completion.current": menu_bg + " reverse " + style("ui.header"),
        })


PLAIN = Palette()
