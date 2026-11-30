package main

// The shared queries (contracts/messages.md, "Shared queries"), which all four services serve, and their caller side
// (contracts/http.md, "Shared queries"):
//
//   - examples.Inventory (HandleQuery, Shared): GET /inventory sends it as a point query, GET /scatter/inventory as a
//     scatter-gather to every live instance of every service;
//   - examples.Rows (HandleStream, Shared): GET /stream/rows streams it from one instance and collects it;
//   - examples.WatchCounter (HandleSubscription, Shared) on in-memory counters: GET /subscribe/counter subscribes,
//     POST /counters/{name}/increment adds one to this instance's counter and emits the change;
//   - examples.OpenSubscriptions (HandleQuery, Shared): GET /subscribe/open gathers it from every instance.

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	snodra "github.com/snodra/snodra-messaging-go"
)

const (
	// inventoryCount is example-c's fixed InventoryLevel.count.
	inventoryCount = 5
	// gatherDeadline is the deadline of a whole scatter-gather.
	gatherDeadline = 3 * time.Second
	// streamIdleTimeout is the stream's idle timeout: the hub ends it with TIMEOUT when no row arrives within it.
	streamIdleTimeout = 5 * time.Second
)

// counterEmitter hands a counter's change to the subscriptions this instance serves: snodra.Updates.
type counterEmitter interface {
	Emit(match func(WatchCounter) bool, update CounterChanged) int
}

// Shared is this instance's side of the shared queries.
type Shared struct {
	service, instance string
	answered          atomic.Int64

	mu       sync.Mutex
	counters map[string]int64
	// updates reaches the open WatchCounter subscriptions; served counts the subscriptions served now.
	updates counterEmitter
	served  func() int
}

func newShared(service, instance string) *Shared {
	return &Shared{service: service, instance: instance, counters: map[string]int64{}}
}

// registerShared registers the four shared queries' handlers on app, all four shared.
func registerShared(app *snodra.App, shared *Shared) error {
	if err := snodra.HandleQuery(app, shared.inventory, snodra.Shared()); err != nil {
		return err
	}
	err := snodra.HandleStream(app, func(ctx context.Context, q Rows, w *snodra.StreamWriter[Row]) error {
		return streamRows(ctx, shared.service, shared.instance, q, w.Send)
	}, snodra.Shared())
	if err != nil {
		return err
	}
	updates, err := snodra.HandleSubscription[WatchCounter, Counter, CounterChanged](app, shared.counterInitial,
		snodra.Shared())
	if err != nil {
		return err
	}
	shared.updates = updates
	shared.served = app.SubscriptionsServed
	return snodra.HandleQuery(app, shared.openSubscriptions, snodra.Shared())
}

// inventory answers examples.Inventory.
func (s *Shared) inventory(_ context.Context, q Inventory) (InventoryLevel, error) {
	return InventoryLevel{
		Service: s.service, Instance: s.instance, Item: q.Item, Count: inventoryCount, Answered: s.answered.Add(1),
	}, nil
}

// streamRows streams the rows 1..count of service / instance through send, one at a time (send waits for the
// caller's credit). With failAt > 0 it fails on reaching that row: HANDLER_ERROR "Rows failed at row <n>".
func streamRows(ctx context.Context, service, instance string, q Rows,
	send func(context.Context, Row) error) error {
	for n := int64(1); n <= q.Count; n++ {
		if q.FailAt > 0 && n == q.FailAt {
			return fmt.Errorf("Rows failed at row %d", n)
		}
		if err := send(ctx, Row{Service: service, Instance: instance, N: n}); err != nil {
			return err
		}
	}
	return nil
}

// counterInitial is the initial result of a WatchCounter subscription: the current value of this instance's counter
// (0 for a name nobody incremented).
func (s *Shared) counterInitial(_ context.Context, q WatchCounter) (Counter, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return Counter{Service: s.service, Instance: s.instance, Name: q.Name, Value: s.counters[q.Name]}, nil
}

// increment adds one to this instance's counter name and emits the change to every subscription of that name it
// serves. The emit happens under the lock (it never waits for a hub stream), so the increments of one counter are
// emitted in the order of their values.
func (s *Shared) increment(name string) Counter {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.counters[name]++
	counter := Counter{Service: s.service, Instance: s.instance, Name: name, Value: s.counters[name]}
	if s.updates != nil {
		s.updates.Emit(func(q WatchCounter) bool { return q.Name == name }, CounterChanged(counter))
	}
	return counter
}

// openSubscriptions answers examples.OpenSubscriptions: the subscriptions this instance serves now.
func (s *Shared) openSubscriptions(context.Context, OpenSubscriptions) (SubscriptionCount, error) {
	open := 0
	if s.served != nil {
		open = s.served()
	}
	return SubscriptionCount{Service: s.service, Instance: s.instance, Open: int64(open)}, nil
}

func (s *server) sharedRoutes(mux *http.ServeMux) {
	mux.Handle("GET /inventory", endpoint(s.pointInventory))
	mux.Handle("GET /scatter/inventory", endpoint(s.scatterInventory))
	mux.Handle("GET /stream/rows", endpoint(s.streamRows))
	mux.Handle("GET /subscribe/counter", endpoint(s.subscribeCounter))
	mux.Handle("POST /counters/{name}/increment", endpoint(s.incrementCounter))
	mux.Handle("GET /subscribe/open", endpoint(s.subscribeOpen))
}

func (s *server) pointInventory(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	item, err := p.text("item", "widget")
	if err != nil {
		return 0, nil, err
	}
	level, err := snodra.Query[InventoryLevel](r.Context(), s.app, Inventory{Item: item})
	if err != nil {
		return 0, nil, err
	}
	return http.StatusOK, level, nil
}

// PartError is a failed part of a gather: the hub error code name and its message.
type PartError struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

// InventoryPart is one part of GET /scatter/inventory: what the hub says about the target, then its result or its
// error.
type InventoryPart struct {
	Service  string          `json:"service"`
	Instance string          `json:"instance"`
	Result   *InventoryLevel `json:"result"`
	Error    *PartError      `json:"error"`
}

// partView is part as GET /scatter/inventory shows it. A part that failed at its target has the target's code; one
// whose answer could not be read has none.
func partView(part snodra.Part[InventoryLevel]) InventoryPart {
	view := InventoryPart{Service: part.Service, Instance: part.Instance}
	if part.Err == nil {
		level := part.Value
		view.Result = &level
		return view
	}
	var hub *snodra.Error
	if errors.As(part.Err, &hub) {
		view.Error = &PartError{Code: hub.Code.String(), Message: hub.Message}
	} else {
		view.Error = &PartError{Code: "ERROR_CODE_UNSPECIFIED", Message: part.Err.Error()}
	}
	return view
}

// InventoryGather is GET /scatter/inventory's answer.
type InventoryGather struct {
	Parts    []InventoryPart `json:"parts"`
	Failed   int             `json:"failed"`
	TimedOut int             `json:"timedOut"`
}

func (s *server) scatterInventory(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	item, err := p.text("item", "widget")
	if err != nil {
		return 0, nil, err
	}
	maxResults, err := p.integer("maxResults", 0, 0)
	if err != nil {
		return 0, nil, err
	}
	return answer(s.scatter(r.Context(), item, maxResults))
}

// scatter sends examples.Inventory for item as a scatter-gather: GET /scatter/inventory, and the built-in schedule.
func (s *server) scatter(ctx context.Context, item string, maxResults int64) (InventoryGather, error) {
	options := []snodra.SendOption{snodra.Timeout(gatherDeadline)}
	if maxResults > 0 {
		options = append(options, snodra.MaxResults(clampUint32(maxResults)))
	}
	gathered, err := snodra.Gather[InventoryLevel](ctx, s.app, Inventory{Item: item}, options...)
	if err != nil {
		return InventoryGather{}, err
	}
	if gathered.Targets == 0 {
		return InventoryGather{}, &snodra.Error{Code: snodra.CodeNoHandler, Message: "no instance serves examples.Inventory"}
	}
	result := InventoryGather{Parts: []InventoryPart{}, Failed: gathered.Failed, TimedOut: gathered.TimedOut}
	for _, part := range gathered.Parts {
		result.Parts = append(result.Parts, partView(part))
	}
	return result, nil
}

// RowsResult is GET /stream/rows's answer: the rows in arrival order, their number, and the service of the first row.
type RowsResult struct {
	Rows    []Row   `json:"rows"`
	Count   int     `json:"count"`
	Service *string `json:"service"`
}

func (s *server) streamRows(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	count, err := p.integer("count", 10, 0)
	if err != nil {
		return 0, nil, err
	}
	credit, err := p.integer("credit", 64, 1)
	if err != nil {
		return 0, nil, err
	}
	maxResults, err := p.integer("maxResults", 0, 0)
	if err != nil {
		return 0, nil, err
	}
	take, err := p.integer("take", 0, 0)
	if err != nil {
		return 0, nil, err
	}
	failAt, err := p.integer("failAt", 0, 0)
	if err != nil {
		return 0, nil, err
	}
	return answer(s.collectRows(r.Context(), RowsRequest{
		Count: count, Credit: credit, MaxResults: maxResults, Take: take, FailAt: failAt,
	}))
}

// RowsRequest is what GET /stream/rows asks for (its parameters, read).
type RowsRequest struct {
	Count, Credit, MaxResults, Take, FailAt int64
}

// collectRows streams examples.Rows from one instance and collects it: GET /stream/rows, and the built-in schedule.
func (s *server) collectRows(ctx context.Context, q RowsRequest) (RowsResult, error) {
	options := []snodra.SendOption{snodra.Timeout(streamIdleTimeout), snodra.InitialCredit(clampUint32(q.Credit))}
	if q.MaxResults > 0 {
		options = append(options, snodra.MaxResults(clampUint32(q.MaxResults)))
	}
	rows := []Row{}
	// Breaking out of the loop (take) cancels the stream at the hub, which cancels the handler.
	for row, err := range snodra.Stream[Row](ctx, s.app, Rows{Count: q.Count, FailAt: q.FailAt}, options...) {
		if err != nil {
			return RowsResult{}, err
		}
		rows = append(rows, row)
		if q.Take > 0 && int64(len(rows)) >= q.Take {
			break
		}
	}
	result := RowsResult{Rows: rows, Count: len(rows)}
	if len(rows) > 0 {
		result.Service = &rows[0].Service
	}
	return result, nil
}

// CounterWatch is GET /subscribe/counter's answer.
type CounterWatch struct {
	Initial  Counter          `json:"initial"`
	Updates  []CounterChanged `json:"updates"`
	Complete bool             `json:"complete"`
}

// subscribeCounter subscribes to the counter name, collects the initial result and up to `updates` updates, and
// closes the subscription in every case. timeoutMs bounds the initial result and, separately, the wait for the
// updates.
func (s *server) subscribeCounter(r *http.Request) (int, any, error) {
	p, err := readParams(r)
	if err != nil {
		return 0, nil, err
	}
	name, err := p.text("name", "")
	if err != nil {
		return 0, nil, err
	}
	wanted, err := p.integer("updates", 1, 0)
	if err != nil {
		return 0, nil, err
	}
	timeoutMs, err := p.integer("timeoutMs", 10_000, 1)
	if err != nil {
		return 0, nil, err
	}
	timeout := time.Duration(min(timeoutMs, int64(24*time.Hour/time.Millisecond))) * time.Millisecond

	return answer(s.watchCounter(r.Context(), name, wanted, timeout, func() {}))
}

// watchCounter subscribes to the counter name, calls opened once the initial result is in (the subscription is open),
// collects up to wanted updates within timeout, and closes the subscription in every case: GET /subscribe/counter,
// and the built-in schedule.
func (s *server) watchCounter(ctx context.Context, name string, wanted int64, timeout time.Duration,
	opened func()) (CounterWatch, error) {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	sub, err := snodra.Subscribe[Counter, CounterChanged](ctx, s.app, WatchCounter{Name: name}, snodra.Timeout(timeout))
	if err != nil {
		return CounterWatch{}, err
	}
	opened()
	updates, failure := collectUpdates(sub, int(min(wanted, 1<<20)), timeout)
	if failure != nil {
		return CounterWatch{}, failure
	}
	return CounterWatch{Initial: sub.Initial, Updates: updates, Complete: int64(len(updates)) == wanted}, nil
}

// collectUpdates reads up to wanted updates of sub within timeout and closes sub. failure is the error the
// subscription ended with before enough updates came; a clean end, or the time running out, is no failure.
func collectUpdates(sub *snodra.Subscription[Counter, CounterChanged], wanted int,
	timeout time.Duration) (updates []CounterChanged, failure error) {
	updates = []CounterChanged{}
	if wanted == 0 {
		sub.Close()
		return updates, nil
	}
	type item struct {
		update CounterChanged
		err    error
	}
	items := make(chan item)
	stop := make(chan struct{})
	go func() {
		defer close(items)
		for update, err := range sub.Updates() {
			select {
			case items <- item{update, err}:
			case <-stop:
				return
			}
			if err != nil {
				return
			}
		}
	}()
	timer := time.NewTimer(timeout)
	defer timer.Stop()
collect:
	for len(updates) < wanted {
		select {
		case it, open := <-items:
			if !open {
				break collect // ended cleanly before enough updates came
			}
			if it.err != nil {
				failure = it.err
				break collect
			}
			updates = append(updates, it.update)
		case <-timer.C:
			break collect // ran out of time: complete is false
		}
	}
	close(stop)
	sub.Close()
	for range items { // until the reader has stopped
	}
	return updates, failure
}

func (s *server) incrementCounter(r *http.Request) (int, any, error) {
	name := r.PathValue("name")
	if strings.TrimSpace(name) == "" {
		return 0, nil, badRequest("name must not be blank")
	}
	return http.StatusOK, s.shared.increment(name), nil
}

// subscribeOpen is the subscriptions every instance serves now: one SubscriptionCount per instance that answered in
// time.
func (s *server) subscribeOpen(r *http.Request) (int, any, error) {
	gathered, err := snodra.Gather[SubscriptionCount](r.Context(), s.app, OpenSubscriptions{Scope: "all"},
		snodra.Timeout(gatherDeadline))
	if err != nil {
		return 0, nil, err
	}
	counts := []SubscriptionCount{}
	for _, part := range gathered.Parts {
		if part.Err == nil {
			counts = append(counts, part.Value)
		}
	}
	return http.StatusOK, counts, nil
}

// clampUint32 is n as a uint32, at most its largest value.
func clampUint32(n int64) uint32 {
	return uint32(min(max(n, 0), int64(^uint32(0))))
}
