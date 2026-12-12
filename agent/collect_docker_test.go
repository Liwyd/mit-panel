package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type fakeDocker struct {
	srv  *httptest.Server
	sock string

	mu         sync.Mutex
	usage      uint64 // cumulative cpu ns reported by stats
	statsCalls int32
	inFlight   int32
	maxFlight  int32
	paths      []string
	nContainer int
	logPath    string
}

func startFakeDocker(t *testing.T, nContainers int) *fakeDocker {
	t.Helper()
	dir, err := os.MkdirTemp("", "mitd")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(dir) })
	f := &fakeDocker{sock: filepath.Join(dir, "d.sock"), nContainer: nContainers}
	f.logPath = filepath.Join(dir, "c-json.log")
	writeFile(t, f.logPath, strings.Repeat("x", 1234))

	ln, err := net.Listen("unix", f.sock)
	if err != nil {
		t.Fatal(err)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/containers/json", func(w http.ResponseWriter, r *http.Request) {
		f.record(r)
		if r.URL.Query().Get("all") != "1" {
			http.Error(w, "all=1 expected", 400)
			return
		}
		var items []map[string]interface{}
		for i := 0; i < f.nContainer; i++ {
			state, status := "running", "Up 3 days"
			if i%5 == 4 { // every fifth container is stopped
				state, status = "exited", "Exited (0) 2 hours ago"
			}
			items = append(items, map[string]interface{}{
				"Id": fmt.Sprintf("%064x", i+1), "Names": []string{fmt.Sprintf("/c%d", i)},
				"Image": "img/c" + itoa(i), "State": state, "Status": status,
				"Labels":  map[string]string{"secret.label": "LABEL-LEAK"},
				"Command": "run --password=CMD-LEAK",
				"Mounts":  []map[string]string{{"Source": "/mount-leak"}},
			})
		}
		json.NewEncoder(w).Encode(items)
	})
	mux.HandleFunc("/containers/", func(w http.ResponseWriter, r *http.Request) {
		f.record(r)
		switch {
		case strings.HasSuffix(r.URL.Path, "/json"):
			json.NewEncoder(w).Encode(map[string]interface{}{
				"RestartCount": 3,
				"LogPath":      f.logPath,
				"Config":       map[string]interface{}{"Env": []string{"DB_PASSWORD=ENV-LEAK"}, "Cmd": []string{"CMD-LEAK"}},
				"State": map[string]interface{}{"OOMKilled": true, "StartedAt": "2026-12-09T10:00:00.5Z",
					"Health": map[string]string{"Status": "unhealthy"}},
			})
		case strings.HasSuffix(r.URL.Path, "/stats"):
			if r.URL.Query().Get("stream") != "false" || r.URL.Query().Get("one-shot") != "true" {
				http.Error(w, "stream=false&one-shot=true expected", 400)
				return
			}
			n := atomic.AddInt32(&f.inFlight, 1)
			for {
				m := atomic.LoadInt32(&f.maxFlight)
				if n <= m || atomic.CompareAndSwapInt32(&f.maxFlight, m, n) {
					break
				}
			}
			atomic.AddInt32(&f.statsCalls, 1)
			time.Sleep(15 * time.Millisecond)
			f.mu.Lock()
			usage := f.usage
			f.mu.Unlock()
			json.NewEncoder(w).Encode(map[string]interface{}{
				"cpu_stats":    map[string]interface{}{"cpu_usage": map[string]interface{}{"total_usage": usage}},
				"memory_stats": map[string]interface{}{"usage": 300 << 20, "stats": map[string]interface{}{"inactive_file": 100 << 20}},
			})
			atomic.AddInt32(&f.inFlight, -1)
		default:
			http.NotFound(w, r)
		}
	})
	mux.HandleFunc("/images/json", func(w http.ResponseWriter, r *http.Request) {
		f.record(r)
		fmt.Fprint(w, `[{"Id":"a"},{"Id":"b"},{"Id":"c"},{"Id":"d"}]`)
	})
	mux.HandleFunc("/volumes", func(w http.ResponseWriter, r *http.Request) {
		f.record(r)
		fmt.Fprint(w, `{"Volumes":[{"Name":"v1"},{"Name":"v2"}],"Warnings":null}`)
	})
	f.srv = httptest.NewUnstartedServer(mux)
	f.srv.Listener = ln
	f.srv.Start()
	t.Cleanup(f.srv.Close)
	return f
}

func (f *fakeDocker) record(r *http.Request) {
	f.mu.Lock()
	f.paths = append(f.paths, r.URL.Path)
	f.mu.Unlock()
}

func TestDockerCollect(t *testing.T) {
	clk := useFakeClock(t)
	f := startFakeDocker(t, 6)
	d := newDockerCollector(f.sock)
	ctx := context.Background()

	f.usage = 1_000_000_000
	sec := d.collect(ctx)
	if sec == nil || !sec.Available || sec.Containers == nil || len(*sec.Containers) != 6 {
		t.Fatalf("section: %+v", sec)
	}
	if sec.Images == nil || *sec.Images != 4 || sec.Volumes == nil || *sec.Volumes != 2 {
		t.Errorf("images/volumes: %v %v", sec.Images, sec.Volumes)
	}
	cs := *sec.Containers
	// running containers are listed first
	for i, c := range cs {
		if (i < 5) != (c.State == "running") {
			t.Errorf("container %d (%s) is %s: running ones must come first", i, c.Name, c.State)
		}
	}
	c0 := cs[0]
	if c0.ID != fmt.Sprintf("%064x", 1)[:12] || c0.Name != "c0" || c0.Image != "img/c0" || c0.Status != "Up 3 days" {
		t.Errorf("c0 = %+v", c0)
	}
	if c0.RestartCount == nil || *c0.RestartCount != 3 || c0.OOMKilled == nil || !*c0.OOMKilled ||
		c0.Health != "unhealthy" || c0.StartedAt != "2026-12-09T10:00:00.5Z" {
		t.Errorf("inspect fields: %+v", c0)
	}
	if c0.LogBytes == nil || *c0.LogBytes != 1234 {
		t.Errorf("log_bytes = %v", c0.LogBytes)
	}
	if c0.Mem == nil || *c0.Mem != 200<<20 { // usage 300 MiB minus inactive_file 100 MiB
		t.Errorf("mem = %v", c0.Mem)
	}
	if c0.CPUPct != nil {
		t.Errorf("first cycle has no previous sample, cpu_pct must be omitted: %v", *c0.CPUPct)
	}
	// stopped containers get no stats
	if cs[5].State != "exited" || cs[5].Mem != nil || cs[5].CPUPct != nil {
		t.Errorf("exited = %+v", cs[5])
	}

	// second cycle, 10 s later, 2 s of CPU consumed => 20 %
	clk.advance(10 * time.Second)
	f.mu.Lock()
	f.usage += 2_000_000_000
	f.mu.Unlock()
	sec = d.collect(ctx)
	if c := (*sec.Containers)[0]; c.CPUPct == nil || *c.CPUPct != 20 {
		t.Errorf("cpu_pct = %v", (*sec.Containers)[0].CPUPct)
	}

	// what is sent must not carry env, labels, mounts or commands
	b, _ := json.Marshal(sec)
	for _, leak := range []string{"LEAK", "mount-leak", "secret.label", "Env", "password"} {
		if strings.Contains(string(b), leak) {
			t.Errorf("payload leaks %q: %s", leak, b)
		}
	}
	// the name map used by the process list is filled
	if got := d.containerName(fmt.Sprintf("%064x", 1)); got != "c0" {
		t.Errorf("containerName = %q", got)
	}
}

func TestDockerCaps(t *testing.T) {
	f := startFakeDocker(t, 60)
	d := newDockerCollector(f.sock)
	sec := d.collect(context.Background())
	if sec == nil || len(*sec.Containers) != maxContainers {
		t.Fatalf("containers: %v", sec)
	}
	// 60 containers, every 5th stopped -> 48 running, but stats are capped at 20 per cycle
	if n := atomic.LoadInt32(&f.statsCalls); n != maxStatsCalls {
		t.Errorf("stats calls = %d, want %d", n, maxStatsCalls)
	}
	if m := atomic.LoadInt32(&f.maxFlight); m > dockerConcurrency || m < 2 {
		t.Errorf("max concurrent stats calls = %d, want 2..%d", m, dockerConcurrency)
	}
	withMem := 0
	for _, c := range *sec.Containers {
		if c.Mem != nil {
			withMem++
		}
	}
	if withMem != maxStatsCalls {
		t.Errorf("%d containers with stats", withMem)
	}
}

func TestDockerUnavailableAndAbsent(t *testing.T) {
	// no socket at all: the section is omitted
	if sec := newDockerCollector("/nonexistent/docker.sock").collect(context.Background()); sec != nil {
		t.Errorf("absent socket: %+v", sec)
	}
	// a socket nobody answers on: {"available": false}
	dir, _ := os.MkdirTemp("", "mitd")
	defer os.RemoveAll(dir)
	stale := filepath.Join(dir, "d.sock")
	ln, err := net.Listen("unix", stale)
	if err != nil {
		t.Fatal(err)
	}
	ln.(*net.UnixListener).SetUnlinkOnClose(false) // leave the socket file behind
	ln.Close()
	sec := newDockerCollector(stale).collect(context.Background())
	if sec == nil || sec.Available {
		t.Fatalf("dead daemon: %+v", sec)
	}
	b, _ := json.Marshal(sec)
	if string(b) != `{"available":false}` {
		t.Errorf("json = %s", b)
	}
	// a regular file is not a socket
	p := filepath.Join(t.TempDir(), "docker.sock")
	writeFile(t, p, "")
	if sec := newDockerCollector(p).collect(context.Background()); sec != nil {
		t.Errorf("regular file: %+v", sec)
	}
}

func TestDockerTimeout(t *testing.T) {
	dir, _ := os.MkdirTemp("", "mitd")
	defer os.RemoveAll(dir)
	sock := filepath.Join(dir, "d.sock")
	ln, err := net.Listen("unix", sock)
	if err != nil {
		t.Fatal(err)
	}
	stop := make(chan struct{})
	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { <-stop }))
	srv.Listener = ln
	srv.Start()
	defer func() { close(stop); srv.Close() }()

	start := time.Now()
	ctx, cancel := context.WithTimeout(context.Background(), 300*time.Millisecond)
	defer cancel()
	sec := newDockerCollector(sock).collect(ctx)
	if sec == nil || sec.Available || time.Since(start) > 3*time.Second {
		t.Fatalf("hung daemon must give available=false quickly: %+v after %v", sec, time.Since(start))
	}
}
