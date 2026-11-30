package main

import (
	"strings"
	"testing"
	"time"
)

func scheduleSettingsOf(vars map[string]string) (ScheduleSettings, error) {
	return scheduleSettingsFrom(func(name string) string { return vars[name] })
}

func TestScheduleSettings(t *testing.T) {
	t.Run("the defaults are on, 30 s and 60 s", func(t *testing.T) {
		s, err := scheduleSettingsOf(nil)
		if err != nil {
			t.Fatal(err)
		}
		if !s.Enabled || s.Min != 30*time.Second || s.Max != 60*time.Second || s.MinText != "30s" || s.MaxText != "60s" {
			t.Errorf("%+v", s)
		}
	})
	t.Run("off switches the schedule off", func(t *testing.T) {
		s, err := scheduleSettingsOf(map[string]string{"EXAMPLES_SCHEDULE": "off"})
		if err != nil || s.Enabled {
			t.Errorf("%+v, %v", s, err)
		}
	})
	refused := func(t *testing.T, vars map[string]string, variable string) {
		t.Helper()
		_, err := scheduleSettingsOf(vars)
		if err == nil || !strings.HasPrefix(err.Error(), variable+": ") {
			t.Errorf("%v: got %v, want an error naming %s", vars, err, variable)
		}
	}
	t.Run("a switch that is neither on nor off is refused", func(t *testing.T) {
		refused(t, map[string]string{"EXAMPLES_SCHEDULE": "maybe"}, "EXAMPLES_SCHEDULE")
	})
	t.Run("a duration that is none is refused", func(t *testing.T) {
		refused(t, map[string]string{"EXAMPLES_SCHEDULE_MIN": "abc"}, "EXAMPLES_SCHEDULE_MIN")
	})
	t.Run("a minimum above the maximum is refused", func(t *testing.T) {
		refused(t, map[string]string{"EXAMPLES_SCHEDULE_MIN": "90s", "EXAMPLES_SCHEDULE_MAX": "60s"},
			"EXAMPLES_SCHEDULE_MIN")
	})
	t.Run("milliseconds and seconds are read", func(t *testing.T) {
		s, err := scheduleSettingsOf(map[string]string{"EXAMPLES_SCHEDULE_MIN": "500ms", "EXAMPLES_SCHEDULE_MAX": "2s"})
		if err != nil || s.Min != 500*time.Millisecond || s.Max != 2*time.Second {
			t.Errorf("%+v, %v", s, err)
		}
	})
}
