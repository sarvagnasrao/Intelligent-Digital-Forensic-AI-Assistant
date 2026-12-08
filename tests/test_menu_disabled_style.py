"""A disabled menu entry must not look like one that can be clicked."""
import re

from app.ui.theme.manager import theme_dir


def test_disabled_menu_items_are_dimmed():
    qss = (theme_dir() / "professional.qss").read_text(encoding="utf-8")
    rule = re.search(r"QMenu::item:disabled[^{]*\{([^}]*)\}", qss)

    assert rule and "color: @text-disabled" in rule.group(1)
