package main

import (
	"context"
	"encoding/json"
	"strings"
	"testing"

	snodra "github.com/snodra/snodra-messaging-go"
)

func note(key, text string) AuditNote {
	return AuditNote{Key: key, Text: text, At: "2026-11-30T12:00:00.123Z"}
}

func texts(notes []AuditNote) []string {
	out := []string{}
	for _, n := range notes {
		out = append(out, n.Text)
	}
	return out
}

func TestAuditFailsOnFailPrefix(t *testing.T) {
	audit := newAudit()
	ctx := context.Background()
	err := audit.handle(ctx, note("k1", "fail-1"))
	if err == nil || !strings.Contains(err.Error(), "fail-1 fails on purpose") {
		t.Fatalf("a fail- note: %v", err)
	}
	if len(audit.handledNotes()) != 0 {
		t.Error("a failed note is not recorded as handled")
	}
	if err := audit.handle(ctx, note("k2", "not-fail-1")); err != nil {
		t.Errorf("only a prefix fails: %v", err)
	}
}

func TestAPoisonNoteFailsOnlyWhileTheSwitchIsOn(t *testing.T) {
	audit := newAudit()
	ctx := context.Background()
	if err := audit.handle(ctx, note("k1", "poison-1")); err != nil {
		t.Fatal(err)
	}
	audit.setFailing(true)
	if !audit.isFailing() {
		t.Fatal("the switch is not on")
	}
	if err := audit.handle(ctx, note("k1", "poison-2")); err == nil {
		t.Error("poison-2 did not fail while the switch is on")
	}
	if err := audit.handle(ctx, note("k2", "fine")); err != nil {
		t.Error(err)
	}
	audit.setFailing(false)
	if err := audit.handle(ctx, note("k1", "poison-2")); err != nil {
		t.Error(err)
	}
	got := texts(audit.handledNotes())
	if strings.Join(got, ",") != "poison-1,fine,poison-2" {
		t.Errorf("handled %v", got)
	}
}

func TestANoteIsNotifiedOnceHoweverOftenItIsAttempted(t *testing.T) {
	audit := newAudit()
	ctx := context.Background()
	for _, n := range []AuditNote{note("k1", "fail-1"), note("k1", "fail-1"), note("k2", "hello")} {
		if err := audit.notify(ctx, n); err != nil {
			t.Fatal(err)
		}
	}
	if len(audit.notifiedNotes()) != 2 {
		t.Errorf("notified %v", audit.notifiedNotes())
	}
	if len(audit.handledNotes()) != 0 {
		t.Error("notifying handles nothing")
	}
}

func TestAResetIsShownWithItsTargetAndRanges(t *testing.T) {
	audit := newAudit()
	ctx := context.Background()
	reset := func(target snodra.ResetTarget) snodra.ResetContext {
		return snodra.ResetContext{
			Processor: "audit", OperationID: "op-1", Target: target,
			Ranges: []snodra.ReplayRange{{Source: "snodra.events", Segment: "1", From: "3", Until: "9"}},
		}
	}
	for _, target := range []snodra.ResetTarget{
		snodra.ResetEarliest{},
		snodra.ResetPositions{Positions: []snodra.SegmentPosition{{Segment: "0", Position: "12"}, {Segment: "1", Position: "3"}}},
		snodra.ResetTimestamp{TimestampMs: 1700},
		snodra.ResetLatest{},
	} {
		if err := audit.reset(ctx, reset(target)); err != nil {
			t.Fatal(err)
		}
	}
	data, _ := json.Marshal(audit.resetViews())
	var views []map[string]any
	_ = json.Unmarshal(data, &views)
	first, _ := json.Marshal(views[0])
	if string(first) != `{"operationId":"op-1","ranges":[{"from":3,"partition":1,"until":9}],"target":"earliest"}` {
		t.Errorf("first reset %s", first)
	}
	if views[1]["target"] != "offsets {0=12, 1=3}" || views[2]["target"] != "timestamp 1700" ||
		views[3]["target"] != "latest" {
		t.Errorf("targets %v %v %v", views[1]["target"], views[2]["target"], views[3]["target"])
	}
}

func TestTheListsAreEmptyNotNull(t *testing.T) {
	audit := newAudit()
	for name, v := range map[string]any{
		"handled": audit.handledNotes(), "notified": audit.notifiedNotes(), "resets": audit.resetViews(),
	} {
		data, _ := json.Marshal(v)
		if string(data) != "[]" {
			t.Errorf("%s: %s", name, data)
		}
	}
}
