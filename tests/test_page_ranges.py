# -*- coding: utf-8 -*-
import pytest

from fastprint.models import PageRangeMode
from fastprint.page_ranges import PageRangeError, parse_page_range


def test_parse_all_and_first():
    assert parse_page_range(PageRangeMode.ALL, "", 4) == [0, 1, 2, 3]
    assert parse_page_range(PageRangeMode.FIRST, "", 4) == [0]


def test_parse_custom_ranges_and_deduplication():
    assert parse_page_range(PageRangeMode.CUSTOM, "1-3, 5, 8-10", 12) == [0, 1, 2, 4, 7, 8, 9]
    assert parse_page_range(PageRangeMode.CUSTOM, "-3, 2, 9-", 10) == [0, 1, 2, 8, 9]
    assert parse_page_range(PageRangeMode.CUSTOM, "3, 1, 2, 1", 5) == [2, 0, 1]


@pytest.mark.parametrize(
    "custom,total",
    [
        ("", 5),
        ("   ", 5),
        ("0", 5),
        ("-0", 5),
        ("6", 5),
        ("1-6", 5),
        ("4-2", 5),
        ("abc", 5),
        ("1--3", 5),
        ("1, , 3", 5),
    ],
)
def test_parse_custom_invalid_raises_vietnamese_error(custom: str, total: int):
    with pytest.raises(PageRangeError):
        parse_page_range(PageRangeMode.CUSTOM, custom, total)


def test_parse_zero_pages_raises():
    with pytest.raises(PageRangeError):
        parse_page_range(PageRangeMode.ALL, "", 0)
    with pytest.raises(PageRangeError):
        parse_page_range(PageRangeMode.FIRST, "", 0)
