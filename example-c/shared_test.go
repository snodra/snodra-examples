package main

import (
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"testing"

	snodra "github.com/snodra/snodra-messaging-go"
)

func TestInventoryAnswersWithServiceAndInstance(t *testing.T) {
	shared := newShared("example-c", "c1")
	ctx := context.Background()
	first, err := shared.inventory(ctx, Inventory{Item: "widget"})
	if err != nil {
		t.Fatal(err)
	}
	want := InventoryLevel{Service: "example-c", Instance: "c1", Item: "widget", Count: 5, Answered: 1}
	if first != want {
		t.Errorf("first answer %+v, want %+v", first, want)
	}
	second, _ := shared.inventory(ctx, Inventory{Item: "gadget"})
	if second.Answered != 2 || second.Item != "gadget" || second.Count != 5 {
		t.Errorf("second answer %+v: answered counts this one too, count is fixed", second)
	}
}

// collect runs the Rows handler into a slice, as a StreamWriter would send the rows.
func collect(service, instance string, q Rows) ([]Row, error) {
	var rows []Row
	err := streamRows(context.Background(), service, instance, q, func(_ context.Context, row Row) error {
		rows = append(rows, row)
		return nil
	})
	return rows, err
}

func numbers(rows []Row) []int64 {
	ns := []int64{}
	for _, r := range rows {
		ns = append(ns, r.N)
	}
	return ns
}

func TestRowsStreamsCountAndFailsAtRow(t *testing.T) {
	rows, err := collect("example-c", "c1", Rows{Count: 3})
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(numbers(rows), []int64{1, 2, 3}) {
		t.Errorf("rows %v", numbers(rows))
	}
	if rows[0].Service != "example-c" || rows[0].Instance != "c1" {
		t.Errorf("row %+v does not name the service and instance", rows[0])
	}

	rows, err = collect("example-c", "c1", Rows{Count: 0})
	if err != nil || len(rows) != 0 {
		t.Errorf("count 0: %v rows, %v", numbers(rows), err)
	}

	rows, err = collect("example-c", "c1", Rows{Count: 10, FailAt: 3})
	if err == nil || err.Error() != "Rows failed at row 3" {
		t.Fatalf("failAt 3: error %v", err)
	}
	if !reflect.DeepEqual(numbers(rows), []int64{1, 2}) {
		t.Errorf("failAt 3 streamed %v, want the rows before it", numbers(rows))
	}

	// A failAt past the count never fails.
	rows, err = collect("example-c", "c1", Rows{Count: 2, FailAt: 5})
	if err != nil || len(rows) != 2 {
		t.Errorf("failAt past count: %v rows, %v", numbers(rows), err)
	}
}

func TestRowsStopsWhenTheWriterFails(t *testing.T) {
	gone := errors.New("the caller stopped reading")
	sent := 0
	err := streamRows(context.Background(), "example-c", "c1", Rows{Count: 10}, func(context.Context, Row) error {
		sent++
		if sent == 2 {
			return gone
		}
		return nil
	})
	if !errors.Is(err, gone) || sent != 2 {
		t.Errorf("sent %d, error %v", sent, err)
	}
}

// emitted records what the counters hand to the subscriptions.
type emitted struct {
	matches []func(WatchCounter) bool
	updates []CounterChanged
}

func (e *emitted) Emit(match func(WatchCounter) bool, update CounterChanged) int {
	e.matches = append(e.matches, match)
	e.updates = append(e.updates, update)
	return 1
}

func TestCounterSubscriptionEmitsIncrement(t *testing.T) {
	shared := newShared("example-c", "c1")
	updates := &emitted{}
	shared.updates = updates

	initial, err := shared.counterInitial(context.Background(), WatchCounter{Name: "visits"})
	if err != nil {
		t.Fatal(err)
	}
	if initial != (Counter{Service: "example-c", Instance: "c1", Name: "visits", Value: 0}) {
		t.Errorf("initial %+v, want 0 for a name nobody incremented", initial)
	}

	one := shared.increment("visits")
	two := shared.increment("visits")
	other := shared.increment("other")
	if one.Value != 1 || two.Value != 2 || other.Value != 1 {
		t.Errorf("values %d %d %d", one.Value, two.Value, other.Value)
	}
	want := []CounterChanged{
		{Service: "example-c", Instance: "c1", Name: "visits", Value: 1},
		{Service: "example-c", Instance: "c1", Name: "visits", Value: 2},
		{Service: "example-c", Instance: "c1", Name: "other", Value: 1},
	}
	if !reflect.DeepEqual(updates.updates, want) {
		t.Errorf("emitted %+v", updates.updates)
	}
	match := updates.matches[0]
	if !match(WatchCounter{Name: "visits"}) || match(WatchCounter{Name: "other"}) {
		t.Error("an update of visits must reach the subscriptions of visits only")
	}
	current, _ := shared.counterInitial(context.Background(), WatchCounter{Name: "visits"})
	if current.Value != 2 {
		t.Errorf("current %+v", current)
	}
}

func TestOpenSubscriptionsCountsWhatTheInstanceServes(t *testing.T) {
	shared := newShared("example-c", "c1")
	shared.served = func() int { return 3 }
	count, err := shared.openSubscriptions(context.Background(), OpenSubscriptions{Scope: "all"})
	if err != nil {
		t.Fatal(err)
	}
	if count != (SubscriptionCount{Service: "example-c", Instance: "c1", Open: 3}) {
		t.Errorf("count %+v", count)
	}
}

func TestScatterPartHasAResultOrAnErrorWithTheHubCodeName(t *testing.T) {
	level := InventoryLevel{Service: "example-c", Instance: "c1", Item: "widget", Count: 5, Answered: 1}
	ok, _ := json.Marshal(partView(snodra.Part[InventoryLevel]{Service: "example-c", Instance: "id-1", Value: level}))
	if string(ok) != `{"service":"example-c","instance":"id-1","result":{"service":"example-c","instance":"c1",`+
		`"item":"widget","count":5,"answered":1},"error":null}` {
		t.Errorf("ok part %s", ok)
	}
	failed, _ := json.Marshal(partView(snodra.Part[InventoryLevel]{
		Service: "example-d", Instance: "id-2",
		Err: &snodra.Error{Code: snodra.CodeHandlerDisconnected, Message: "gone"},
	}))
	if string(failed) != `{"service":"example-d","instance":"id-2","result":null,`+
		`"error":{"code":"HANDLER_DISCONNECTED","message":"gone"}}` {
		t.Errorf("failed part %s", failed)
	}
	unreadable, _ := json.Marshal(partView(snodra.Part[InventoryLevel]{Service: "x", Instance: "y", Err: errors.New("bad json")}))
	if string(unreadable) != `{"service":"x","instance":"y","result":null,`+
		`"error":{"code":"ERROR_CODE_UNSPECIFIED","message":"bad json"}}` {
		t.Errorf("unreadable part %s", unreadable)
	}
}
