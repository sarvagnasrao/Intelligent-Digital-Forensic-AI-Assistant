"""Semantic colour palettes for the IDFA interface.

One stylesheet (``professional.qss``) is shared by every theme. It refers to
colours by token (``@bg-primary``, ``@text-muted``, ...) and this module supplies
the value each token takes in a given theme. Adding a theme therefore means
adding a ``Palette`` here rather than forking 850 lines of QSS.

Token names map to field names by replacing ``-`` with ``_``, so ``@bg-primary``
resolves to ``Palette.bg_primary``.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Palette:
    """Every colour the interface uses, named for its role rather than its hue."""

    # --- surfaces ---------------------------------------------------------
    bg_primary: str  # application background, sidebar
    bg_secondary: str  # header bars, menus, status bar
    bg_tertiary: str  # hover states, progress tracks, separators
    bg_card: str  # cards, table headers
    bg_input: str  # text fields, combo boxes
    bg_disabled: str  # disabled controls
    bg_elevated: str  # raised hints

    # --- text -------------------------------------------------------------
    text_primary: str
    text_secondary: str
    text_muted: str
    text_strong: str
    text_value: str
    text_hint: str
    text_disabled: str
    text_link: str
    text_link_hover: str
    text_inverse: str
    on_accent: str

    # --- borders ----------------------------------------------------------
    border_subtle: str
    border_default: str
    border_strong: str
    scrollbar: str

    # --- accent -----------------------------------------------------------
    accent: str  # focus rings, active indicators, progress
    accent_strong: str  # selected rows, badges, chat bubbles
    accent_check: str  # checked checkbox/radio fill (must suit a white mark)
    accent_hover: str
    accent_pressed: str
    calendar_selection: str
    button_bg: str
    button_text: str

    # --- status -----------------------------------------------------------
    danger: str
    danger_hover: str
    danger_pressed: str
    success_solid: str
    success_solid_hover: str
    success_text: str

    success_bg: str
    success_fg: str
    error_bg: str
    error_fg: str
    warning_bg: str
    warning_fg: str
    info_bg: str
    info: str

    # --- AI service banner ------------------------------------------------
    ai_bg: str
    ai_border: str
    ai_ok_bg: str
    ai_ok_border: str
    ai_ok_fg: str
    ai_error_bg: str
    ai_error_border: str
    ai_error_fg: str
    ai_partial_bg: str
    ai_partial_border: str
    ai_partial_fg: str

    # --- ink and brass ----------------------------------------------------
    rail: str
    spine: str
    brass: str
    brass_tint: str
    file: str
    entity: str
    good: str
    bad: str
    faint: str
    seal_border: str
    seal_bg: str

    def tokens(self) -> dict[str, str]:
        """Token name (as written in QSS) to colour value."""
        return {key.replace("_", "-"): value for key, value in asdict(self).items()}


DARK = Palette(
    bg_primary="#10141c",
    bg_secondary="#171d28",
    bg_tertiary="#1f2735",
    bg_card="#171d28",
    bg_input="#0d1118",
    bg_disabled="#131822",
    bg_elevated="#28313f",
    text_primary="#e9edf4",
    text_secondary="#8e9bb0",
    text_muted="#8e9bb0",
    text_strong="#e9edf4",
    text_value="#c5cedd",
    text_hint="#8e9bb0",
    text_disabled="#5c687d",
    text_link="#e0ad5b",
    text_link_hover="#eabb72",
    text_inverse="#10141c",
    on_accent="#10141c",
    border_subtle="#222a39",
    border_default="#2b3547",
    border_strong="#3a465c",
    scrollbar="#2b3547",
    accent="#e0ad5b",
    accent_strong="#2c2519",
    accent_check="#8a5a12",
    accent_hover="#eabb72",
    accent_pressed="#c8963f",
    calendar_selection="#8a5a12",
    button_bg="#1f2735",
    button_text="#e9edf4",
    danger="#ee7d72",
    danger_hover="#f29a91",
    danger_pressed="#d9655a",
    success_solid="#7fca97",
    success_solid_hover="#98d6ac",
    success_text="#7fca97",
    success_bg="#14261d",
    success_fg="#7fca97",
    error_bg="#2d1a1a",
    error_fg="#ee7d72",
    warning_bg="#2c2519",
    warning_fg="#e0ad5b",
    info_bg="#17272b",
    info="#63c1bd",
    ai_bg="#1f2735",
    ai_border="#2b3547",
    ai_ok_bg="#14261d",
    ai_ok_border="#2f5741",
    ai_ok_fg="#7fca97",
    ai_error_bg="#2d1a1a",
    ai_error_border="#6d3a35",
    ai_error_fg="#ee7d72",
    ai_partial_bg="#2c2519",
    ai_partial_border="#6e5730",
    ai_partial_fg="#e0ad5b",
    rail="#0b0f16",
    spine="#0d1118",
    brass="#e0ad5b",
    brass_tint="#2c2519",
    file="#63c1bd",
    entity="#a99bec",
    good="#7fca97",
    bad="#ee7d72",
    faint="#5c687d",
    seal_border="#2f5741",
    seal_bg="#14261d",
)

LIGHT = Palette(
    bg_primary="#f4f6f9",
    bg_secondary="#ffffff",
    bg_tertiary="#eaeef4",
    bg_card="#ffffff",
    bg_input="#ffffff",
    bg_disabled="#eef1f6",
    bg_elevated="#eaeef4",
    text_primary="#171d28",
    text_secondary="#556278",
    text_muted="#556278",
    text_strong="#171d28",
    text_value="#34405a",
    text_hint="#556278",
    text_disabled="#8b96a8",
    text_link="#8a5a12",
    text_link_hover="#6f480d",
    text_inverse="#ffffff",
    on_accent="#ffffff",
    border_subtle="#e3e8f0",
    border_default="#d3dae5",
    border_strong="#bcc6d6",
    scrollbar="#c5cedb",
    accent="#8a5a12",
    accent_strong="#f6ead3",
    accent_check="#8a5a12",
    accent_hover="#74490c",
    accent_pressed="#5f3c0a",
    calendar_selection="#8a5a12",
    button_bg="#eaeef4",
    button_text="#171d28",
    danger="#b4332a",
    danger_hover="#97281f",
    danger_pressed="#7d2019",
    success_solid="#1f7a45",
    success_solid_hover="#186238",
    success_text="#1f7a45",
    success_bg="#e6f4ec",
    success_fg="#1c6e3f",
    error_bg="#fbeae8",
    error_fg="#a82e25",
    warning_bg="#f6ead3",
    warning_fg="#7d5110",
    info_bg="#e1f0f0",
    info="#0f6f6b",
    ai_bg="#eaeef4",
    ai_border="#d3dae5",
    ai_ok_bg="#e6f4ec",
    ai_ok_border="#8cc3a3",
    ai_ok_fg="#1c6e3f",
    ai_error_bg="#fbeae8",
    ai_error_border="#e0a29c",
    ai_error_fg="#a82e25",
    ai_partial_bg="#f6ead3",
    ai_partial_border="#d9bd85",
    ai_partial_fg="#7d5110",
    rail="#e6eaf1",
    spine="#eef1f6",
    brass="#8a5a12",
    brass_tint="#f6ead3",
    file="#0f6f6b",
    entity="#5b45b0",
    good="#1f7a45",
    bad="#b4332a",
    faint="#8b96a8",
    seal_border="#8cc3a3",
    seal_bg="#e6f4ec",
)

THEMES: dict[str, Palette] = {"dark": DARK, "light": LIGHT}

# The theme currently rendered. Stored here rather than in ThemeManager so that
# tokens.py can resolve ``Color.X`` without importing the widget layer.
_current: str = "dark"


def current_theme() -> str:
    return _current


def set_current_theme(name: str) -> str:
    """Point the process at a theme, falling back to dark for unknown names."""
    global _current
    _current = name if name in THEMES else "dark"
    return _current


def current_palette() -> Palette:
    return THEMES[_current]
