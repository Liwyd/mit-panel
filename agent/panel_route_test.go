package main

import (
	"errors"
	"net/http"
	"testing"
)

type panelRoundTripFunc func(*http.Request) (*http.Response, error)

func (f panelRoundTripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }
func TestPanelRouteDoesNotReplay(t *testing.T) {
	a := &agent{client: &http.Client{}, endpoint: "http://example.test/agent/heartbeat"}
	if a.localPanelPort("4000") == nil {
		t.Fatal("plaintext relay")
	}
	a.endpoint = "https://example.test:4000/agent/heartbeat"
	if a.localPanelPort("65536") == nil || a.localPanelPort("4000") != nil {
		t.Fatal("validation")
	}
	r := a.client.Transport.(*panelRoute)
	attempts := 0
	r.local = panelRoundTripFunc(func(*http.Request) (*http.Response, error) { attempts++; return nil, errors.New("offline") })
	r.direct = panelRoundTripFunc(func(req *http.Request) (*http.Response, error) {
		attempts++
		if req.URL.Host != "example.test:4000" {
			t.Fatal("authority changed")
		}
		return &http.Response{StatusCode: 200}, nil
	})
	req, _ := http.NewRequest("POST", a.endpoint, nil)
	if _, err := r.RoundTrip(req); err == nil || attempts != 1 {
		t.Fatal("replayed")
	}
	if _, err := r.RoundTrip(req); err != nil || attempts != 2 {
		t.Fatal("fallback")
	}
}
