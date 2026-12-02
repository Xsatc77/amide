"""The fixed, named body areas a journal side effect can be marked on, with the shape each is drawn as.

Shapes are in the 320 x 440 space of the traced body outline (`_silhouette_shape` in app/routers/measurements.py) and are clipped to that outline
when drawn, so a rectangle that spills past the body never shows. "Left" and "Right" are the person's own sides: on the front view the person's left is
the viewer's right (larger x); on the back view it is the viewer's left (smaller x).
"""

from collections.abc import Iterable
from dataclasses import dataclass

WHOLE_BODY = "whole_body"
CENTRE = 320                                  # mirroring x about the outline's centre line (x = 160): x' = 320 - x


@dataclass(frozen=True)
class Area:
    key: str
    label: str
    view: str                                 # "front", "back" or "whole"
    shape: tuple                              # ("rect", x, y, w, h) | ("ellipse", cx, cy, rx, ry) | ("poly", "x,y x,y ...") | ("none",)


def _mirror(shape: tuple) -> tuple:
    if shape[0] == "rect":
        _, x, y, w, h = shape
        return ("rect", CENTRE - x - w, y, w, h)
    _, points = shape
    return ("poly", " ".join(f"{CENTRE - float(p.split(',')[0]):g},{p.split(',')[1]}" for p in points.split()))


def _pair(view: str, key: str, label: str, shape: tuple, left_is_larger_x: bool) -> list[Area]:
    """The person's left and right versions of one area; `shape` is the larger-x side's."""
    larger, smaller = _mirror(_mirror(shape)), _mirror(shape)
    left, right = (larger, smaller) if left_is_larger_x else (smaller, larger)
    return [Area(f"{key}_l", f"Left {label}", view, left), Area(f"{key}_r", f"Right {label}", view, right)]


def _front(key: str, label: str, shape: tuple) -> list[Area]:
    return _pair("front", key, label, shape, True)


def _back(key: str, label: str, shape: tuple) -> list[Area]:
    return _pair("back", key, label, shape, False)


AREAS: tuple[Area, ...] = tuple(
    [Area("head", "Head", "front", ("rect", 140, 4, 40, 24)),
     Area("face", "Face", "front", ("rect", 140, 28, 40, 32)),
     Area("neck", "Neck", "front", ("rect", 146, 60, 28, 20)),
     Area("chest", "Chest", "front", ("rect", 128, 80, 64, 52))]
    + _front("shoulder", "Shoulder", ("rect", 190, 72, 40, 40))
    + _front("upper_arm", "Upper Arm", ("rect", 196, 112, 38, 46))
    + _front("elbow", "Elbow", ("rect", 198, 158, 38, 22))
    + _front("forearm", "Forearm", ("rect", 198, 180, 38, 50))
    + _front("hand", "Hand", ("rect", 198, 230, 38, 30))
    + [Area("upper_abdomen", "Upper Abdomen", "front", ("rect", 124, 132, 72, 40)),
       Area("lower_abdomen", "Lower Abdomen", "front", ("rect", 124, 172, 72, 40))]
    + _front("hip", "Hip", ("rect", 160, 212, 50, 34))
    + _front("thigh", "Thigh", ("rect", 160, 246, 46, 92))
    + _front("knee", "Knee", ("rect", 160, 338, 46, 28))
    + _front("shin", "Shin", ("rect", 160, 366, 46, 50))
    + _front("foot", "Foot", ("rect", 160, 416, 46, 24))
    + [Area("back_of_head", "Back of Head", "back", ("rect", 140, 4, 40, 56)),
       Area("back_of_neck", "Back of Neck", "back", ("rect", 146, 60, 28, 20)),
       Area("upper_back", "Upper Back", "back", ("rect", 108, 76, 104, 62)),
       Area("lower_back", "Lower Back", "back", ("rect", 124, 138, 72, 74))]
    + _back("back_of_arm", "Back of Arm", ("poly", "214,96 236,100 236,262 202,262 196,164 210,132 214,96"))
    + _back("glute", "Glute", ("rect", 160, 212, 50, 40))
    + _back("back_of_thigh", "Back of Thigh", ("rect", 160, 252, 46, 88))
    + _back("calf", "Calf", ("rect", 160, 340, 46, 76))
    + [Area(WHOLE_BODY, "Whole Body", "whole", ("none",))]
)

_BY_KEY = {a.key: a for a in AREAS}


def area_keys() -> set[str]:
    return set(_BY_KEY)


def area_label(key: str) -> str:
    return _BY_KEY[key].label if key in _BY_KEY else key


def describe(keys: Iterable[str]) -> str:
    """The labels of the known keys among `keys`, in the list's order, joined for display."""
    wanted = set(keys)
    return ", ".join(a.label for a in AREAS if a.key in wanted)
