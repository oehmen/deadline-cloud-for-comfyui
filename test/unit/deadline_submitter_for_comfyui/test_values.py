# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""The values the value nodes produce, from their widgets, without ComfyUI."""

import pytest

from deadline.comfyui_submitter import values

# KSampler's seed is 64 bits.
MAX_SEED = 2**64 - 1


@pytest.mark.parametrize(
    "start, end, step, expected",
    [
        (1, 4, 1, [1, 2, 3, 4]),
        # The end is included when a step lands on it.
        (1, 10, 3, [1, 4, 7, 10]),
        (1, 9, 3, [1, 4, 7]),
        (5, 5, 1, [5]),
        # From start toward end, counting down when start is past end.
        (4, 1, 1, [4, 3, 2, 1]),
        (MAX_SEED - 2, MAX_SEED, 1, [MAX_SEED - 2, MAX_SEED - 1, MAX_SEED]),
        (-(2**63), -(2**63) + 2, 2, [-(2**63), -(2**63) + 2]),
    ],
)
def test_int_ranges_include_their_end(start, end, step, expected):
    assert values.int_values("Range", start, end, step, "") == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("42, 1234, 9001", [42, 1234, 9001]),
        # Blanks around commas are ignored.
        (" 1 ,2,   3 ", [1, 2, 3]),
        ("7", [7]),
        # Every seed KSampler takes, read exactly, which a JavaScript number couldn't hold.
        (f"0, {MAX_SEED}", [0, MAX_SEED]),
        ("-5, 5", [-5, 5]),
        # Empty items are skipped, as Text Values skips blank lines.
        ("1,,2,", [1, 2]),
        ("3, 1", [3, 1]),
    ],
)
def test_int_lists_are_comma_separated(text, expected):
    assert values.int_values("List", 0, 0, 1, text) == expected


def test_the_other_modes_widgets_are_ignored():
    assert values.int_values("Range", 1, 2, 1, "not, numbers") == [1, 2]
    assert values.int_values("List", 9, 1, 0, "4, 5") == [4, 5]
    assert values.float_values("List", 9.0, 1.0, 0.0, "4, 5") == [4.0, 5.0]


@pytest.mark.parametrize(
    "start, end, step, expected",
    [
        # Exactly 7 values, the end included.
        (5.0, 8.0, 0.5, [5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0]),
        # No drift from adding 0.1 again and again, which would give 0.30000000000000004 and
        # leave out the end.
        (0.1, 0.5, 0.1, [0.1, 0.2, 0.3, 0.4, 0.5]),
        (0.0, 1.0, 0.1, [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]),
        (8.0, 5.0, 1.5, [8.0, 6.5, 5.0]),
        (1.0, 2.0, 0.3, [1.0, 1.3, 1.6, 1.9]),
    ],
)
def test_float_ranges_dont_drift(start, end, step, expected):
    result = values.float_values("Range", start, end, step, "")
    assert result == expected
    assert all(isinstance(value, float) for value in result)


def test_float_lists_are_comma_separated_floats():
    result = values.float_values("List", 0.0, 0.0, 1.0, "5, 6.5, 8")
    assert result == [5.0, 6.5, 8.0]
    assert all(isinstance(value, float) for value in result)


@pytest.mark.parametrize(
    "value, shown",
    [(5, "5.0"), (5.0, "5.0"), (6.5, "6.5"), (0.1, "0.1"), (-2.25, "-2.25"), (12.0, "12.0")],
)
def test_floats_always_show_a_decimal(value, shown):
    assert values.format_float(value) == shown


@pytest.mark.parametrize(
    "text, expected",
    [
        # Prompts contain commas, so only line breaks separate them.
        ("a red car, studio\na red car, rain", ["a red car, studio", "a red car, rain"]),
        ("one\r\ntwo\rthree", ["one", "two", "three"]),
        # Blank lines are skipped.
        ("one\n\ntwo\n", ["one", "two"]),
        # Lines keep their own spaces.
        ("  indented  \nnext", ["  indented  ", "next"]),
        ("only", ["only"]),
    ],
)
def test_text_values_are_one_per_line(text, expected):
    assert values.text_values(text) == expected


def test_combinations_change_the_first_list_slowest():
    """Seed 1 with each cfg, then seed 2, as one list per input."""
    assert values.combinations([[1, 2], [5.0, 6.5, 8.0]]) == [
        [1, 1, 1, 2, 2, 2],
        [5.0, 6.5, 8.0, 5.0, 6.5, 8.0],
    ]
    assert values.combinations([["a"], [1, 2], ["x", "y"]]) == [
        ["a", "a", "a", "a"],
        [1, 1, 2, 2],
        ["x", "y", "x", "y"],
    ]
    assert values.combinations([[3, 1]]) == [[3, 1]]
    assert values.combinations([]) == []


def test_value_nodes_have_a_limit_on_their_values():
    """A node makes at most as many values, or combinations, as a job has tasks, locally too."""
    limit = values.MAX_VALUES
    assert len(values.int_values("Range", 1, limit, 1, "")) == limit
    with pytest.raises(ValueError, match="^More than 10,000 values$"):
        values.int_values("Range", 1, limit + 1, 1, "")
    with pytest.raises(ValueError):
        values.int_values("Range", 0, 2**64 - 1, 1, "")
    with pytest.raises(ValueError):
        values.float_values("Range", 0.0, 1e15, 1e-9, "")
    with pytest.raises(ValueError, match="^More than 10,000 combinations$"):
        values.combinations([list(range(101)), list(range(100))])


# Each node says what's wrong in a few words that fit on it.
NO_VALUES = "Type at least one value"
BAD_SETTINGS = "Check the node's settings"


@pytest.mark.parametrize(
    "make, args, message",
    [
        (values.int_values, ("List", 0, 0, 1, ""), NO_VALUES),
        (values.int_values, ("List", 0, 0, 1, " , ,"), NO_VALUES),
        (values.float_values, ("List", 0.0, 0.0, 1.0, ""), NO_VALUES),
        (values.text_values, ("\n \n",), NO_VALUES),
        (values.int_values, ("List", 0, 0, 1, "1, 1.5"), "'1.5' isn't a valid value"),
        (values.int_values, ("List", 0, 0, 1, "abc"), "'abc' isn't a valid value"),
        (values.int_values, ("List", 0, 0, 1, "1 2"), "'1 2' isn't a valid value"),
        (values.int_values, ("List", 0, 0, 1, "0x10"), "'0x10' isn't a valid value"),
        # Past the 64-bit numbers seeds use.
        (values.int_values, ("List", 0, 0, 1, str(2**64)), f"'{2**64}' isn't a valid value"),
        (
            values.int_values,
            ("List", 0, 0, 1, str(-(2**63) - 1)),
            f"'{-(2**63) - 1}' isn't a valid value",
        ),
        (values.int_values, ("Range", 2**64 - 1, 2**64, 1, ""), f"'{2**64}' isn't a valid value"),
        (values.float_values, ("List", 0.0, 0.0, 1.0, "five"), "'five' isn't a valid value"),
        (values.float_values, ("List", 0.0, 0.0, 1.0, "nan"), "'nan' isn't a valid value"),
        (values.float_values, ("List", 0.0, 0.0, 1.0, "-inf"), "'-inf' isn't a valid value"),
        (values.float_values, ("List", 0.0, 0.0, 1.0, "1e999"), "'1e999' isn't a valid value"),
        # Two tasks with the same value would write files with the same names.
        (values.int_values, ("List", 0, 0, 1, "1, 2, 1"), "'1' is repeated"),
        (values.int_values, ("List", 0, 0, 1, "7, +7"), "'7' is repeated"),
        (values.float_values, ("List", 0.0, 0.0, 1.0, "5, 5.0"), "'5.0' is repeated"),
        (values.float_values, ("List", 0.0, 0.0, 1.0, "0, -0"), "'0.0' is repeated"),
        # What the widgets themselves don't allow, from API or hand-edited workflows.
        (values.int_values, ("Range", 1, 4, 0, ""), BAD_SETTINGS),
        (values.int_values, ("Range", 1, 4, -1, ""), BAD_SETTINGS),
        (values.int_values, ("Range", 1.5, 4, 1, ""), BAD_SETTINGS),
        (values.int_values, ("Range", 1, "4", 1, ""), BAD_SETTINGS),
        (values.int_values, ("Range", True, 4, 1, ""), BAD_SETTINGS),
        (values.int_values, ("range", 1, 2, 1, "1"), BAD_SETTINGS),
        (values.int_values, ("List", 0, 0, 1, 7), BAD_SETTINGS),
        (values.float_values, ("Range", 5.0, 8.0, 0.0, ""), BAD_SETTINGS),
        (values.float_values, ("Range", 5.0, 8.0, -0.5, ""), BAD_SETTINGS),
        (values.float_values, ("Range", "5", 8.0, 0.5, ""), BAD_SETTINGS),
        (values.float_values, ("Pair", 5.0, 8.0, 0.5, ""), BAD_SETTINGS),
        (values.text_values, (None,), BAD_SETTINGS),
    ],
)
def test_invalid_widgets_are_refused_with_what_to_change(make, args, message):
    with pytest.raises(ValueError) as raised:
        make(*args)
    assert str(raised.value) == message
