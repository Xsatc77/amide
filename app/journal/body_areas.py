"""The fixed, named body areas a journal side effect can be marked on, with the shape each is drawn as.

Shapes are in the 320 x 440 space of the traced body outline (`_silhouette_shape` in app/routers/measurements.py) and are clipped to that outline
when drawn, so a rectangle that spills past the body never shows. The two side views share one profile outline (SIDE_PATH, facing left), drawn
mirrored for the right side; the arm is left off it so the ribs can be tapped. "Left" and "Right" are the person's own sides: on the front view the person's left is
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
    view: str                                 # "front", "back", "left_side", "right_side" or "whole"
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


SIDE_PATH = (                                 # a person seen from their left, facing left, without the arm
    "M168,8 C188,8 198,22 196,40 C195,52 188,58 184,62 L184,76 C196,86 204,104 204,124 C204,146 191,166 190,186 C189,198 205,212 206,232 "
    "C207,250 196,262 192,272 C190,296 184,316 180,338 C182,352 188,366 186,384 C184,398 176,408 176,418 L178,430 C178,436 170,438 160,438 "
    "L120,438 C110,438 110,429 120,426 L146,414 C148,396 150,372 150,354 C148,342 148,332 150,322 C146,300 136,272 136,246 "
    "C135,228 140,214 140,200 C138,180 142,160 140,140 C136,126 130,114 131,102 C134,88 144,80 150,74 L150,66 C140,66 131,62 131,54 "
    "L129,47 L122,43 L130,32 C130,18 146,8 168,8 Z")

# The side zones, top to bottom: (key, name, y, height); each is as wide as the box and clipped to the profile.
_SIDE_ZONES = (("head", "Side of Head", 4, 58), ("neck", "Side of Neck", 62, 18), ("underarm", "Underarm", 80, 26),
               ("upper_ribs", "Upper Ribs", 106, 30), ("lower_ribs", "Lower Ribs", 136, 30), ("waist", "Waist", 166, 38),
               ("hip", "Side of Hip", 204, 44), ("thigh", "Outer Thigh", 248, 74), ("knee", "Outer Knee", 322, 32),
               ("lower_leg", "Outer Lower Leg", 354, 54), ("foot", "Ankle and Foot", 408, 32))


def _side(view: str, suffix: str, who: str) -> list[Area]:
    return [Area(f"side_{key}_{suffix}", f"{who} {name}", view, ("rect", 100, y, 120, h)) for key, name, y, h in _SIDE_ZONES]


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
       Area("upper_back", "Upper Back", "back", ("rect", 124, 76, 72, 62)),
       Area("lower_back", "Lower Back", "back", ("rect", 124, 138, 72, 74))]
    + _back("back_shoulder", "Back of Shoulder", ("rect", 196, 72, 36, 40))
    + _back("back_of_arm", "Back of Upper Arm", ("rect", 196, 112, 38, 46))        # the key predates the split: it was the whole back of the arm
    + _back("back_of_elbow", "Back of Elbow", ("rect", 198, 158, 38, 22))
    + _back("back_of_forearm", "Back of Forearm", ("rect", 198, 180, 38, 50))
    + _back("back_of_hand", "Back of Hand", ("rect", 198, 230, 38, 30))
    + _back("glute", "Glute", ("rect", 160, 212, 50, 40))
    + _back("back_of_thigh", "Back of Thigh", ("rect", 160, 252, 46, 88))
    + _back("calf", "Calf", ("rect", 160, 340, 46, 76))
    + _back("heel", "Heel", ("rect", 160, 416, 46, 24))
    + _side("left_side", "l", "Left") + _side("right_side", "r", "Right")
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
