package main

// The shared queries (contracts/messages.md, "Shared queries"), which all five services serve, and their caller side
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

// registerShared registers the five shared queries' handlers on app, all five shared.
func registerShared(app *snodra.App, shared *Shared) error {
	if err := snodra.QueryHandler(app, shared.inventory, snodra.Shared()); err != nil {
		return err
	}
	err := snodra.StreamingQueryHandler(app, func(ctx context.Context, q Rows, w *snodra.StreamWriter[Row]) error {
		return streamRows(ctx, shared.service, shared.instance, q, w.Send)
	}, snodra.Shared())
	if err != nil {
		return err
	}
	updates, err := snodra.SubscriptionQueryHandler[WatchCounter, Counter, CounterChanged](app, shared.counterInitial,
		snodra.Shared())
	if err != nil {
		return err
	}
	shared.updates = updates
	shared.served = app.SubscriptionsServed
	return snodra.QueryHandler(app, shared.openSubscriptions, snodra.Shared())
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
	level, err := snodra.Send[InventoryLevel](r.Context(), s.app.Queries(), Inventory{Item: item})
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

// GatherPart is one part of a scatter-gather as the service shows it (GET /scatter/inventory,
// GET /scatter/order-facts): what the hub says about the target, then its result or its error.
type GatherPart[R any] struct {
	Service  string     `json:"service"`
	Instance string     `json:"instance"`
	Result   *R         `json:"result"`
	Error    *PartError `json:"error"`
}

// InventoryPart is one part of GET /scatter/inventory.
type InventoryPart = GatherPart[InventoryLevel]

// partView is part as a gather's answer shows it. A part that failed at its target has the target's code; one whose
// answer could not be read has none.
func partView[R any](part snodra.Part[R]) GatherPart[R] {
	view := GatherPart[R]{Service: part.Service, Instance: part.Instance}
	if part.Err == nil {
		result := part.Value
		view.Result = &result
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

// GatherView is the answer of a scatter-gather: its parts in arrival order, and how many targets failed or timed
// out.
type GatherView[R any] struct {
	Parts    []GatherPart[R] `json:"parts"`
	Failed   int             `json:"failed"`
	TimedOut int             `json:"timedOut"`
}

// InventoryGather is GET /scatter/inventory's answer.
type InventoryGather = GatherView[InventoryLevel]

// gather sends the shared query q as a scatter-gather to every live instance of every service that serves it; a
// gather with no target at all is NO_HANDLER.
func gather[R any](ctx context.Context, app *snodra.App, q snodra.Message,
	options ...snodra.SendOption) (GatherView[R], error) {
	gathered, err := snodra.ScatterGather[R](ctx, app.Queries(), q, options...)
	if err != nil {
		return GatherView[R]{}, err
	}
	if gathered.Targets == 0 {
		return GatherView[R]{}, &snodra.Error{Code: snodra.CodeNoHandler,
			Message: "no instance serves " + q.MessageType()}
	}
	view := GatherView[R]{Parts: []GatherPart[R]{}, Failed: gathered.Failed, TimedOut: gathered.TimedOut}
	for _, part := range gathered.Parts {
		view.Parts = append(view.Parts, partView(part))
	}
	return view, nil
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
	return gather[InventoryLevel](ctx, s.app, Inventory{Item: item}, options...)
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
	for row, err := range snodra.Stream[Row](ctx, s.app.Queries(), Rows{Count: q.Count, FailAt: q.FailAt}, options...) {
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

// Watch is the answer of a subscription the service collected (GET /subscribe/counter, the story's watches): the
// initial result, the updates in arrival order, and whether as many updates came as were wanted.
type Watch[I, U any] struct {
	Initial  I    `json:"initial"`
	Updates  []U  `json:"updates"`
	Complete bool `json:"complete"`
}

// CounterWatch is GET /subscribe/counter's answer.
type CounterWatch = Watch[Counter, CounterChanged]

// watchParams are a watch's parameters (updates, timeoutMs), as GET /subscribe/counter and the story's watches take
// them.
func watchParams(p params) (wanted int64, timeout time.Duration, err error) {
	if wanted, err = p.integer("updates", 1, 0); err != nil {
		return 0, 0, err
	}
	timeoutMs, err := p.integer("timeoutMs", 10_000, 1)
	if err != nil {
		return 0, 0, err
	}
	return wanted, time.Duration(min(timeoutMs, int64(24*time.Hour/time.Millisecond))) * time.Millisecond, nil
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
	wanted, timeout, err := watchParams(p)
	if err != nil {
		return 0, nil, err
	}
	return answer(s.watchCounter(r.Context(), name, wanted, timeout, func() {}))
}

// watchCounter subscribes to the counter name, calls opened once the initial result is in (the subscription is open),
// collects up to wanted updates within timeout, and closes the subscription in every case: GET /subscribe/counter,
// and the built-in schedule.
func (s *server) watchCounter(ctx context.Context, name string, wanted int64, timeout time.Duration,
	opened func()) (CounterWatch, error) {
	return watch[Counter, CounterChanged](ctx, s.app, WatchCounter{Name: name}, wanted, timeout, opened)
}

// watch subscribes with q, calls opened once the initial result is in, collects up to wanted updates within timeout,
// and closes the subscription in every case. timeout bounds the initial result and, separately, the wait for the
// updates.
func watch[I, U any](ctx context.Context, app *snodra.App, q snodra.Message, wanted int64, timeout time.Duration,
	opened func()) (Watch[I, U], error) {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	sub, err := snodra.Subscribe[I, U](ctx, app.Queries(), q, snodra.Timeout(timeout))
	if err != nil {
		return Watch[I, U]{}, err
	}
	opened()
	updates, failure := collectUpdates(sub, int(min(wanted, 1<<20)), timeout)
	if failure != nil {
		return Watch[I, U]{}, failure
	}
	return Watch[I, U]{Initial: sub.Initial, Updates: updates, Complete: int64(len(updates)) == wanted}, nil
}

// collectUpdates reads up to wanted updates of sub within timeout and closes sub. failure is the error the
// subscription ended with before enough updates came; a clean end, or the time running out, is no failure.
func collectUpdates[I, U any](sub *snodra.Subscription[I, U], wanted int,
	timeout time.Duration) (updates []U, failure error) {
	updates = []U{}
	if wanted == 0 {
		sub.Close()
		return updates, nil
	}
	type item struct {
		update U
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
	gathered, err := snodra.ScatterGather[SubscriptionCount](r.Context(), s.app.Queries(), OpenSubscriptions{Scope: "all"},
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
