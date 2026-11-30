package main

import (
	"regexp"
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

func TestScheduleRound(t *testing.T) {
	t.Run("a round's value is the service, the process's run and the round", func(t *testing.T) {
		v := roundValue("example-c", newRun(), 7)
		if !regexp.MustCompile(`^example-c-[0-9a-f]{6}-r7$`).MatchString(v) {
			t.Errorf("%q", v)
		}
	})
	t.Run("two runs differ", func(t *testing.T) {
		runs := map[string]bool{}
		for range 20 {
			runs[newRun()] = true
		}
		if len(runs) < 2 {
			t.Errorf("%v", runs)
		}
	})
	t.Run("the toy value carries the partner prefix on example-a and example-b only", func(t *testing.T) {
		v := "example-a-3fa9c1-r4"
		cases := []struct {
			service string
			r       int64
			want    string
		}{
			{"example-a", 4, "webhook-" + v}, {"example-b", 5, "poll-" + v}, {"example-b", 6, "topic-" + v},
			{"example-a", 7, v}, {"example-c", 4, v},
		}
		for _, c := range cases {
			if got := toyValue(c.service, v, c.r); got != c.want {
				t.Errorf("%s round %d: %q, want %q", c.service, c.r, got, c.want)
			}
		}
	})
	t.Run("the story value carries the partner prefix by r mod 4", func(t *testing.T) {
		cases := map[int64]string{4: "webhook-x", 5: "poll-x", 6: "topic-x", 7: "x"}
		for r, want := range cases {
			if got := storyValue("x", r); got != want {
				t.Errorf("round %d: %q, want %q", r, got, want)
			}
		}
	})
}
