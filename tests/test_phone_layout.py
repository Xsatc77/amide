"""The phone layout: tap targets a thumb can hit, stacked tables, the main button across the page."""

import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")


def _phone_rules():
    """Every rule inside a (max-width: 720px) block, as (selector list, body)."""
    rules = []
    for chunk in CSS.split("@media (max-width: 720px) {")[1:]:
        depth, end = 1, 0
        for i, ch in enumerate(chunk):
            depth += (ch == "{") - (ch == "}")
            if depth == 0:
                end = i
                break
        rules += re.findall(r"([^{}]+)\{([^{}]*)\}", chunk[:end])
    return rules


def _has(selector, declaration):
    return any(selector in [s.strip() for s in sel.split(",")] and re.search(declaration, body) for sel, body in _phone_rules())


def test_buttons_tabs_and_fields_are_at_least_44px_tall_on_a_phone():
    for selector in (".btn", ".tab", ".wk-tab", ".subnav a", ".field select", '.field input:not([type="checkbox"]):not([type="radio"])'):
        assert _has(selector, r"min-height:\s*44px"), selector


def test_tables_that_label_their_cells_stack_as_cards_on_a_phone():
    assert _has(".inv-table td", r"display:\s*flex") and _has(".inv-table thead", r"display:\s*none")


def test_the_main_button_of_a_page_head_runs_the_width_of_the_phone():
    assert _has(".page-head > .btn-primary:not(.btn-add)", r"width:\s*100%")
    assert _has(".page-head", r"flex-wrap:\s*wrap")


def test_the_protocol_import_form_opens_inside_the_phone_screen():
    assert _has(".import-protocol", r"flex-basis:\s*100%") and _has(".import-form", r"min-width:\s*0")
