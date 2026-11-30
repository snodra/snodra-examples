"""The built-in schedule's settings and round values (example_d.schedule)."""

import re

import pytest

from example_d.schedule import ScheduleSettings, new_run, round_value, story_value, toy_value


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


def test_a_round_value_is_the_service_the_run_and_the_round() -> None:
    assert re.fullmatch(r"example-d-[0-9a-f]{6}-r7", round_value("example-d", new_run(), 7))


def test_two_runs_differ() -> None:
    assert len({new_run() for _ in range(20)}) > 1


def test_the_toy_value_carries_the_partner_prefix_on_example_a_and_example_b_only() -> None:
    v = "example-a-3fa9c1-r4"
    assert toy_value("example-a", v, 4) == f"webhook-{v}"
    assert toy_value("example-b", v, 5) == f"poll-{v}"
    assert toy_value("example-b", v, 6) == f"topic-{v}"
    assert toy_value("example-a", v, 7) == v
    assert toy_value("example-d", v, 4) == v


def test_the_story_value_carries_the_partner_prefix_by_r_mod_4() -> None:
    assert story_value("x", 4) == "webhook-x"
    assert story_value("x", 5) == "poll-x"
    assert story_value("x", 6) == "topic-x"
    assert story_value("x", 7) == "x"
