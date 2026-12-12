package main

import (
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestHostAllowed(t *testing.T) {
	ok := []string{"127.0.0.1", "127.1.2.3", "::1", "localhost", "LOCALHOST", "10.0.0.5", "172.16.3.1", "192.168.1.1", "fd00::1"}
	bad := []string{"8.8.8.8", "1.1.1.1", "93.184.216.34", "2001:4860:4860::8888", "example.com", "", "0.0.0.0", "169.254.1.1",
		"127.0.0.1.evil.com", "fe80::1%eth0", "100.64.0.1"}
	for _, h := range ok {
		if !hostAllowed(h) {
			t.Errorf("%q should be allowed", h)
		}
	}
	for _, h := range bad {
		if hostAllowed(h) {
			t.Errorf("%q must be refused", h)
		}
	}
}

func TestCheckTCP(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			c.Close()
		}
	}()
	r := runCheck(context.Background(), checkConfig{ID: "x", Type: "tcp", Target: ln.Addr().String(), TimeoutMS: 1000})
	if !r.OK || r.Error != nil || r.MS < 0 || r.ID != "x" {
		t.Fatalf("%+v", r)
	}
	// closed port
	addr := ln.Addr().String()
	ln.Close()
	r = runCheck(context.Background(), checkConfig{ID: "x", Type: "tcp", Target: addr, TimeoutMS: 1000})
	if r.OK || r.Error == nil {
		t.Fatalf("closed port: %+v", r)
	}
	// public targets are rejected with an error, without any connection attempt
	start := time.Now()
	for _, target := range []string{"8.8.8.8:53", "example.com:443", "[2001:4860:4860::8888]:53"} {
		r = runCheck(context.Background(), checkConfig{ID: "p", Type: "tcp", Target: target, TimeoutMS: 5000})
		if r.OK || r.Error == nil || !strings.Contains(*r.Error, "loopback or private") {
			t.Errorf("%s: %+v", target, r)
		}
	}
	if time.Since(start) > time.Second {
		t.Error("rejection must be immediate")
	}
	for _, target := range []string{"nohostport", ":80", "127.0.0.1:"} {
		if r := runCheck(context.Background(), checkConfig{ID: "p", Type: "tcp", Target: target, TimeoutMS: 500}); r.OK {
			t.Errorf("%q should fail", target)
		}
	}
}

func TestCheckHTTP(t *testing.T) {
	var bodyServed int
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/ok":
			w.Write([]byte(strings.Repeat("a", 100000)))
			bodyServed++
		case "/redir":
			http.Redirect(w, r, "http://8.8.8.8/", http.StatusFound)
		case "/404":
			http.NotFound(w, r)
		case "/slow":
			time.Sleep(2 * time.Second)
		default:
			http.Error(w, "boom", http.StatusServiceUnavailable)
		}
	}))
	defer srv.Close()
	chk := func(path string, ms int) checkResult {
		return runCheck(context.Background(), checkConfig{ID: "h", Type: "http", Target: srv.URL + path, TimeoutMS: ms})
	}
	if r := chk("/ok", 2000); !r.OK || r.Error != nil {
		t.Errorf("200: %+v", r)
	}
	if r := chk("/404", 2000); !r.OK { // < 500 counts as up
		t.Errorf("404: %+v", r)
	}
	if r := chk("/redir", 2000); !r.OK { // redirects are not followed (and the target is public)
		t.Errorf("302: %+v", r)
	}
	if r := chk("/err", 2000); r.OK || r.Error == nil || !strings.Contains(*r.Error, "503") {
		t.Errorf("503: %+v", r)
	}
	start := time.Now()
	if r := chk("/slow", 200); r.OK || r.Error == nil || time.Since(start) > time.Second {
		t.Errorf("timeout: %+v after %v", r, time.Since(start))
	}
	for _, target := range []string{"http://8.8.8.8/", "https://example.com/", "ftp://127.0.0.1/", "http://", "::bad::"} {
		r := runCheck(context.Background(), checkConfig{ID: "h", Type: "http", Target: target, TimeoutMS: 500})
		if r.OK || r.Error == nil {
			t.Errorf("%q: %+v", target, r)
		}
	}
}

func TestCleanChecks(t *testing.T) {
	var many []checkConfig
	for i := 0; i < 30; i++ {
		many = append(many, checkConfig{ID: "c" + itoa(i), Type: "tcp", Target: "127.0.0.1:80"})
	}
	if got := cleanChecks(many); len(got) != maxChecks {
		t.Errorf("cap: %d", len(got))
	}
	got := cleanChecks([]checkConfig{
		{ID: "a", Type: "tcp", Target: "127.0.0.1:1", TimeoutMS: 0},
		{ID: "b", Type: "http", Target: "http://127.0.0.1/", TimeoutMS: 99999},
		{ID: "c", Type: "http", Target: "http://127.0.0.1/", TimeoutMS: 5},
		{ID: "a", Type: "tcp", Target: "127.0.0.1:2"}, // duplicate id
		{ID: "bad id", Type: "tcp", Target: "x:1"},
		{ID: "d", Type: "exec", Target: "rm -rf /"},
		{ID: "e", Type: "tcp", Target: ""},
	})
	if len(got) != 3 || got[0].TimeoutMS != defaultCheckTimeMS || got[1].TimeoutMS != maxCheckTimeMS || got[2].TimeoutMS != minCheckTimeMS {
		t.Errorf("%+v", got)
	}
}

func TestRunChecksConcurrentAndOrdered(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { time.Sleep(300 * time.Millisecond) }))
	defer srv.Close()
	var cfgs []checkConfig
	for i := 0; i < 8; i++ {
		cfgs = append(cfgs, checkConfig{ID: "c" + itoa(i), Type: "http", Target: srv.URL, TimeoutMS: 2000})
	}
	start := time.Now()
	res := runChecks(context.Background(), cfgs)
	if time.Since(start) > 1500*time.Millisecond {
		t.Errorf("checks ran sequentially: %v", time.Since(start))
	}
	for i, r := range res {
		if r.ID != "c"+itoa(i) || !r.OK {
			t.Errorf("%d: %+v", i, r)
		}
	}
}
