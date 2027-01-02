"""Wave AC regression tests for landing page 320px reflow and keyboard-accessible scroll regions.

Covers:
- [e3fb33e2] Landing page code cards prevent 320px horizontal overflow (WCAG 1.4.10)
- [15d61c79] Scrollable code blocks and Starlight tables expose keyboard focus (WCAG 2.1.1)
"""

from __future__ import annotations

from pathlib import Path

SITE_DIR = Path(__file__).resolve().parents[1] / "site"


def test_code_card_grid_prevents_320px_overflow_and_exposes_keyboard_focus() -> None:
    component = (SITE_DIR / "src" / "components" / "CodeCardGrid.astro").read_text(encoding="utf-8")
    assert "min-w-0" in component
    assert 'tabindex="0"' in component
    assert "overflow-x-auto" in component
    assert "max-w-full" in component

    index_page = (SITE_DIR / "src" / "pages" / "index.astro").read_text(encoding="utf-8")
    assert "import CodeCardGrid from '../components/CodeCardGrid.astro';" in index_page
    assert "@mcptoolshop/site-theme/components/CodeCardGrid.astro" not in index_page


def test_global_css_constrains_grid_children_for_reflow() -> None:
    global_css = (SITE_DIR / "src" / "styles" / "global.css").read_text(encoding="utf-8")
    assert ".grid > *" in global_css
    assert "min-width: 0;" in global_css


def test_starlight_config_enables_keyboard_focus_on_tables_and_code_without_rehype_plugins() -> None:
    astro_config = (SITE_DIR / "astro.config.mjs").read_text(encoding="utf-8")
    assert "rehypePlugins" not in astro_config
    assert ".sl-markdown-content table, .sl-markdown-content pre" in astro_config
    assert "setAttribute('tabindex', '0')" in astro_config


def test_starlight_custom_css_styles_focus_visible_for_scrollable_regions() -> None:
    custom_css = (SITE_DIR / "src" / "styles" / "starlight-custom.css").read_text(encoding="utf-8")
    assert '.sl-markdown-content table[tabindex="0"]:focus-visible' in custom_css
    assert '.sl-markdown-content pre[tabindex="0"]:focus-visible' in custom_css
