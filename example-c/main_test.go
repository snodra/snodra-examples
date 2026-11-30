package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestTheHealthCheckAsksInfo(t *testing.T) {
	var asked string
	healthy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		asked = r.URL.Path
		w.WriteHeader(http.StatusOK)
	}))
	defer healthy.Close()
	if err := healthCheck(healthy.URL); err != nil {
		t.Errorf("healthy: %v", err)
	}
	if asked != "/info" {
		t.Errorf("asked %s", asked)
	}

	failing := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer failing.Close()
	if err := healthCheck(failing.URL); err == nil {
		t.Error("a 500 is healthy")
	}
	failing.Close()
	if err := healthCheck(failing.URL); err == nil {
		t.Error("nothing listening is healthy")
	}
}
