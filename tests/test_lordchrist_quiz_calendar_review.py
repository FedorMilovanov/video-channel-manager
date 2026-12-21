from datetime import date, timedelta


def _julian_jdn(year: int, month: int, day: int) -> int:
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083


def _gregorian_for_julian(year: int, month: int, day: int) -> date:
    # Both dates refer to the same day number; 2000-01-01 Gregorian is JDN 2451545.
    return date(2000, 1, 1) + timedelta(days=_julian_jdn(year, month, day) - 2451545)


def test_christmas_year_labels_and_2100_boundary() -> None:
    assert _gregorian_for_julian(2099, 12, 25) == date(2100, 1, 7)
    assert _gregorian_for_julian(2100, 2, 15) == date(2100, 2, 28)
    assert _gregorian_for_julian(2100, 2, 16) == date(2100, 3, 1)
    assert _gregorian_for_julian(2100, 3, 1) == date(2100, 3, 15)
    assert _gregorian_for_julian(2100, 12, 25) == date(2101, 1, 8)
