"""The fixed list of named body areas a side effect can be marked on."""

import re

from app.journal.body_areas import AREAS, WHOLE_BODY, area_keys, area_label, describe

FRONT = [
    "Head", "Face", "Neck", "Chest", "Left Shoulder", "Right Shoulder", "Left Upper Arm", "Right Upper Arm", "Left Elbow", "Right Elbow",
    "Left Forearm", "Right Forearm", "Left Hand", "Right Hand", "Upper Abdomen", "Lower Abdomen", "Left Hip", "Right Hip",
    "Left Thigh", "Right Thigh", "Left Knee", "Right Knee", "Left Shin", "Right Shin", "Left Foot", "Right Foot",
]
BACK = [
    "Back of Head", "Back of Neck", "Upper Back", "Lower Back", "Left Back of Shoulder", "Right Back of Shoulder", "Left Back of Upper Arm",
    "Right Back of Upper Arm", "Left Back of Elbow", "Right Back of Elbow", "Left Back of Forearm", "Right Back of Forearm", "Left Back of Hand",
    "Right Back of Hand", "Left Glute", "Right Glute", "Left Back of Thigh", "Right Back of Thigh", "Left Calf", "Right Calf",
    "Left Heel", "Right Heel",
]
SIDE = ["Side of Head", "Side of Neck", "Underarm", "Upper Ribs", "Lower Ribs", "Waist", "Side of Hip", "Outer Thigh", "Outer Knee",
        "Outer Lower Leg", "Ankle and Foot"]


def test_keys_are_unique_lowercase_slugs():
    keys = [a.key for a in AREAS]
    assert len(keys) == len(set(keys))
    assert all(re.fullmatch(r"[a-z_]+", k) for k in keys)
    assert keys and area_keys() == set(keys)


def test_front_and_back_lists_match_the_spec():
    assert sorted(a.label for a in AREAS if a.view == "front") == sorted(FRONT)
    assert sorted(a.label for a in AREAS if a.view == "back") == sorted(BACK)
    whole = [a for a in AREAS if a.view == "whole"]
    assert [(a.key, a.label) for a in whole] == [(WHOLE_BODY, "Whole Body")]


def test_every_shape_lies_inside_the_outline_box():
    for a in AREAS:
        kind = a.shape[0]
        if kind == "rect":
            _, x, y, w, h = a.shape
            assert 0 <= x and 0 <= y and x + w <= 320 and y + h <= 440 and w > 0 and h > 0, a.key
        elif kind == "ellipse":
            _, cx, cy, rx, ry = a.shape
            assert cx - rx >= 0 and cy - ry >= 0 and cx + rx <= 320 and cy + ry <= 440, a.key
        elif kind == "poly":
            pts = [tuple(float(n) for n in p.split(",")) for p in a.shape[1].split()]
            assert len(pts) >= 3 and all(0 <= x <= 320 and 0 <= y <= 440 for x, y in pts), a.key
        else:
            assert kind == "none" and a.key == WHOLE_BODY


def test_left_and_right_are_the_persons_own_sides():
    """On the front view a person's left is the viewer's right (larger x); on the back view it is the viewer's left."""
    def centre(key):
        a = next(a for a in AREAS if a.key == key)
        return a.shape[1] + a.shape[3] / 2 if a.shape[0] == "rect" else None
    assert centre("thigh_l") > 160 > centre("thigh_r")
    assert centre("glute_l") < 160 < centre("glute_r")


def test_describe_orders_by_the_list_and_skips_unknown_keys():
    assert describe(["lower_back", "nope", "head"]) == "Head, Lower Back"
    assert describe([]) == ""


def test_area_label_of_an_unknown_key_is_the_key():
    assert area_label("knee_l") == "Left Knee" and area_label("nope") == "nope"


def test_each_side_view_has_its_zones_with_ribs():
    for view, who in (("left_side", "Left"), ("right_side", "Right")):
        assert [a.label for a in AREAS if a.view == view] == [f"{who} {name}" for name in SIDE]


def test_the_back_of_the_arm_is_split_so_each_part_can_be_pinpointed():
    for side in ("l", "r"):
        parts = [next(a for a in AREAS if a.key == f"{key}_{side}") for key in ("back_shoulder", "back_of_arm", "back_of_elbow", "back_of_forearm", "back_of_hand")]
        assert all(a.shape[0] == "rect" for a in parts)
        for above, below in zip(parts, parts[1:]):
            assert above.shape[2] + above.shape[4] <= below.shape[2], (above.key, below.key)
