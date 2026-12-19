package main

// The toy example-c owns (contracts/messages.md, examples.RollDice and examples.CountRolls): the command rolls for a
// player, counts the roll and publishes examples.DiceRolled keyed by the player; the query says how many rolls for a
// player this instance handled. The counts are in memory and per instance.

import (
	"context"
	"sync"
	"unicode/utf8"

	snodra "github.com/snodra/snodra-messaging-go"
)

// Dice keeps this instance's roll counts.
type Dice struct {
	app    *snodra.App
	mu     sync.Mutex
	counts map[string]int64
}

func newDice(app *snodra.App) *Dice {
	return &Dice{app: app, counts: map[string]int64{}}
}

// registerDice registers the toy's two handlers on app.
func registerDice(app *snodra.App, dice *Dice) error {
	if err := snodra.CommandHandler(app, dice.roll); err != nil {
		return err
	}
	return snodra.QueryHandler(app, dice.count)
}

// rollValue is len(player) % 6 + 1, the length in Unicode code points.
func rollValue(player string) int64 {
	return int64(utf8.RuneCountInString(player)%6 + 1)
}

// roll handles RollDice: publishes DiceRolled (in the outbox, for the relay), then counts the roll and replies.
func (d *Dice) roll(ctx context.Context, cmd RollDice) (Roll, error) {
	value := rollValue(cmd.Player)
	event := DiceRolled{Player: cmd.Player, Value: value, At: now()}
	if err := snodra.Publish(ctx, d.app.Events(), event, snodra.Key(cmd.Player)); err != nil {
		return Roll{}, err
	}
	d.mu.Lock()
	d.counts[cmd.Player]++
	d.mu.Unlock()
	return Roll{Player: cmd.Player, Value: value}, nil
}

// count handles CountRolls: 0 for a player this instance never saw.
func (d *Dice) count(_ context.Context, q CountRolls) (RollCount, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	return RollCount{Player: q.Player, Count: d.counts[q.Player]}, nil
}
