package main

import (
	"context"
	"testing"
)

func TestWithoutAnEndpointThereAreNoMetrics(t *testing.T) {
	instrumentation, shutdown, err := initMetrics(context.Background(), "example-c", "c1", "")
	if err != nil {
		t.Fatal(err)
	}
	if instrumentation != nil {
		t.Error("an instrumentation without an endpoint")
	}
	if err := shutdown(context.Background()); err != nil {
		t.Error(err)
	}
}

func TestAnEndpointGivesTheLibraryItsInstrumentation(t *testing.T) {
	// The exporter connects lazily: nothing listens there, and nothing needs to for the setup.
	instrumentation, shutdown, err := initMetrics(context.Background(), "example-c", "c1", "http://127.0.0.1:1")
	if err != nil {
		t.Fatal(err)
	}
	if instrumentation == nil {
		t.Error("no instrumentation with an endpoint")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel() // do not wait for an export that cannot reach anything
	_ = shutdown(ctx)
}
