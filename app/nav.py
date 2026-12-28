"""The map of the whole app: five groups, the tabs inside each, and which URL belongs to which tab.

Pages do not choose their own navigation. The base template asks `build()` for the current group and
tab from the request path (and the `tab` query part of the old Body page), so every page, including
ones not listed here such as an edit form, is shown under the group it belongs to.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    href: str
    prefixes: tuple[str, ...]
    flag: str | None = None          # shown only when the page says this flag applies (e.g. "apple")


@dataclass(frozen=True)
class NavGroup:
    key: str
    label: str
    icon: str                        # inline SVG shapes, 24x24, stroke currentColor
    items: tuple[NavItem, ...]


@dataclass(frozen=True)
class NavView:
    groups: tuple[NavGroup, ...]
    group: NavGroup | None
    item: NavItem | None
    items: tuple[NavItem, ...]       # the current group's tabs that apply to this page


def _i(key, label, href, *prefixes, flag=None):
    return NavItem(key, label, href, prefixes or (href,), flag)


GROUPS: tuple[NavGroup, ...] = (
    NavGroup("today", "Today", '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>', (
        _i("today", "Today", "/today"),
        _i("dashboard", "Dashboard", "/dashboard", "/dashboard", "/progress"),
    )),
    NavGroup("plan", "Plan", '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>', (
        _i("protocols", "Protocols", "/protocols"),
        _i("calendar", "Calendar", "/calendar"),
        _i("library", "Library", "/library"),
        _i("stacks", "Goal Stacks", "/library/stacks"),
        _i("notes", "My Notes", "/library/learning"),
        _i("calculator", "Calculator", "/calculator"),
    )),
    NavGroup("track", "Track", '<path d="M3 17l5-6 4 4 4-8 5 7"/><path d="M3 21h18"/>', (
        _i("body", "Body", "/measurements?tab=measurements", "/body"),
        _i("food", "Food", "/measurements?tab=food", "/food"),
        _i("journal", "Journal", "/measurements?tab=journal", "/journal"),
        _i("labs", "Labs", "/measurements?tab=labs", "/labs"),
        _i("apple", "Apple Health", "/measurements?tab=apple", flag="apple"),
        _i("workouts", "Workouts", "/workouts", "/workouts", "/fitness-test"),
    )),
    NavGroup("supplies", "Supplies", '<path d="M5 8h14l-1 12H6L5 8z"/><path d="M9 8a3 3 0 016 0"/>', (
        _i("stock", "Stock", "/inventory"),
        _i("orders", "Orders", "/inventory/orders"),
        _i("spending", "Spending", "/inventory/spending"),
        _i("vendors", "Vendors", "/vendors"),
    )),
    NavGroup("more", "More", '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>', (
        _i("settings", "Settings", "/settings", "/settings", "/backup", "/account"),
        _i("learn", "Learn", "/learn"),
        _i("links", "Links", "/links"),
        _i("about", "About", "/about"),
    )),
)

# the old Body page served several tabs under one path; its tab name picks the item
_MEASUREMENT_TABS = {"food": "food", "macros": "food", "journal": "journal", "labs": "labs", "apple": "apple"}

_BY_KEY = {item.key: (group, item) for group in GROUPS for item in group.items}


def _owns(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def _find(path: str, tab: str | None):
    if path == "/measurements":
        return _BY_KEY[_MEASUREMENT_TABS.get(tab or "", "body")]
    best, best_len = None, -1
    for group in GROUPS:
        for item in group.items:
            for prefix in item.prefixes:
                if _owns(path, prefix) and len(prefix) > best_len:
                    best, best_len = (group, item), len(prefix)
    return best


def build(path: str, tab: str | None = None, flags: frozenset[str] = frozenset()) -> NavView:
    found = _find(path, tab)
    if found is None:
        return NavView(GROUPS, None, None, ())
    group, item = found
    shown = tuple(i for i in group.items if i.flag is None or i.flag in flags)
    return NavView(GROUPS, group, item, shown)
