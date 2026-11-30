"""The built-in schedule's settings (example_d.schedule)."""

import pytest

from example_d.schedule import ScheduleSettings


def test_the_defaults_are_on_30_s_and_60_s() -> None:
    settings = ScheduleSettings.from_env({})
    assert settings.enabled is True
    assert (settings.min, settings.max) == (30.0, 60.0)
    assert (settings.min_text, settings.max_text) == ("30s", "60s")


def test_off_switches_the_schedule_off() -> None:
    assert ScheduleSettings.from_env({"EXAMPLES_SCHEDULE": "off"}).enabled is False


def test_a_switch_that_is_neither_on_nor_off_is_refused() -> None:
    with pytest.raises(ValueError, match=r"^EXAMPLES_SCHEDULE: "):
        ScheduleSettings.from_env({"EXAMPLES_SCHEDULE": "maybe"})


def test_a_duration_that_is_none_is_refused() -> None:
    with pytest.raises(ValueError, match=r"^EXAMPLES_SCHEDULE_MIN: "):
        ScheduleSettings.from_env({"EXAMPLES_SCHEDULE_MIN": "abc"})


def test_a_minimum_above_the_maximum_is_refused() -> None:
    with pytest.raises(ValueError, match=r"^EXAMPLES_SCHEDULE_MIN: "):
        ScheduleSettings.from_env({"EXAMPLES_SCHEDULE_MIN": "90s", "EXAMPLES_SCHEDULE_MAX": "60s"})


def test_milliseconds_and_seconds_are_read() -> None:
    settings = ScheduleSettings.from_env({"EXAMPLES_SCHEDULE_MIN": "500ms", "EXAMPLES_SCHEDULE_MAX": "2s"})
    assert (settings.min, settings.max) == (0.5, 2.0)
