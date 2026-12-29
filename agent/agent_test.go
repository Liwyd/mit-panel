package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

// ---- a fake panel -----------------------------------------------------------

type fakePanel struct {
	srv *httptest.Server
	mu  sync.Mutex
	// reqs holds every heartbeat received, decoded generically.
	reqs    []map[string]interface{}
	headers []http.Header
	log     []string
	// respond is called with the 1-based request number.
	respond func(n int, w http.ResponseWriter)
}

func newFakePanel(t *testing.T, respond func(n int, w http.ResponseWriter)) *fakePanel {
	t.Helper()
	p := &fakePanel{respond: respond}
	p.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/agent/heartbeat" || r.Method != http.MethodPost {
			http.NotFound(w, r)
			return
		}
		b, _ := io.ReadAll(r.Body)
		var m map[string]interface{}
		_ = json.Unmarshal(b, &m)
		p.mu.Lock()
		p.reqs = append(p.reqs, m)
		p.headers = append(p.headers, r.Header.Clone())
		n := len(p.reqs)
		if res, ok := m["results"].([]interface{}); ok {
			for _, x := range res {
				p.log = append(p.log, fmt.Sprintf("result:%v:%v", x.(map[string]interface{})["id"], x.(map[string]interface{})["status"]))
			}
		}
		p.mu.Unlock()
		p.respond(n, w)
	}))
	t.Cleanup(p.srv.Close)
	return p
}

func (p *fakePanel) count() int { p.mu.Lock(); defer p.mu.Unlock(); return len(p.reqs) }

func (p *fakePanel) note(s string) { p.mu.Lock(); p.log = append(p.log, s); p.mu.Unlock() }

func (p *fakePanel) events() []string {
	p.mu.Lock()
	defer p.mu.Unlock()
	return append([]string(nil), p.log...)
}

func okJSON(body string) func(int, http.ResponseWriter) {
	return func(_ int, w http.ResponseWriter) { fmt.Fprint(w, body) }
}

// ---- payload size limiter -----------------------------------------------------

func bigTop(n int) *topSection {
	s := &topSection{}
	for i := 0; i < n; i++ {
		s.Processes = append(s.Processes, procEntry{PID: i, Name: "proc-" + itoa(i), RSS: 1 << 20, Container: "container-name-" + itoa(i)})
	}
	return s
}

func bigDocker(n int) *dockerSection {
	var cs []dockerContainer
	for i := 0; i < n; i++ {
		cs = append(cs, dockerContainer{ID: itoa(i), Name: "c" + itoa(i), Image: strings.Repeat("i", 150), State: "running", Status: "Up"})
	}
	return &dockerSection{Available: true, Containers: &cs}
}

func bigCerts(n int) *[]certInfo {
	var cs []certInfo
	for i := 0; i < n; i++ {
		cs = append(cs, certInfo{Domain: "d" + itoa(i), SANs: []string{strings.Repeat("s", 200)}, Path: strings.Repeat("p", 300)})
	}
	return &cs
}

func bigTopology(n int) *topologyInfo {
	t := &topologyInfo{CollectedAt: "2026-12-29T05:00:00Z", Host: topologyHost{Hostname: "h", Addresses: []string{}},
		Services: make([]topologyService, 0), Endpoints: make([]topologyEndpoint, 0, n),
		Diagnostics: topologyDiagnostics{Status: "partial", Reasons: []string{"no_endpoint_config"}}}
	for i := 0; i < n; i++ {
		t.Endpoints = append(t.Endpoints, topologyEndpoint{Key: "endpoint-" + itoa(i), Kind: "xray_dokodemo",
			SourceKey: "config:xray", RemoteAddress: strings.Repeat("a", maxTopologyStringBytes),
			Evidence: "xray_dokodemo"})
	}
	return t
}

func TestEncodePayloadDropOrder(t *testing.T) {
	base := func() *payload {
		return &payload{V: 2, Agent: agentInfo{Version: "x", Seq: 1}, TS: "t", IntervalS: 10, Fast: &fastSection{Mem: &memInfo{Total: 1}}}
	}
	// fits: nothing dropped
	p := base()
	p.Top = bigTop(10)
	if b, dropped, err := encodePayload(p, maxPayloadBytes); err != nil || len(dropped) != 0 || len(b) > maxPayloadBytes || p.Top == nil {
		t.Fatalf("small payload: %v %v", dropped, err)
	}
	// processes only
	p = base()
	p.Top = bigTop(3000)
	p.Docker = bigDocker(40)
	b, dropped, err := encodePayload(p, maxPayloadBytes)
	if err != nil || len(b) > maxPayloadBytes || strings.Join(dropped, ",") != "top" || p.Docker == nil {
		t.Fatalf("top only: dropped=%v err=%v len=%d", dropped, err, len(b))
	}
	// then docker
	p = base()
	p.Top = bigTop(3000)
	p.Docker = bigDocker(1500)
	p.Certs = bigCerts(10)
	b, dropped, err = encodePayload(p, maxPayloadBytes)
	if err != nil || strings.Join(dropped, ",") != "top,docker" || len(b) > maxPayloadBytes || p.Certs == nil {
		t.Fatalf("top+docker: dropped=%v err=%v len=%d", dropped, err, len(b))
	}
	// then certs (order is top, docker, certs - never the other way round)
	p = base()
	p.Top = bigTop(10)
	p.Docker = bigDocker(10)
	p.Certs = bigCerts(1)
	b, dropped, err = encodePayload(p, 400)
	if err != nil || len(dropped) < 3 || strings.Join(dropped[:3], ",") != "top,docker,certs" {
		t.Fatalf("drop order: %v err=%v", dropped, err)
	}
	// what always stays: the fast section and agent info
	if !strings.Contains(string(b), `"fast"`) || !strings.Contains(string(b), `"agent"`) {
		t.Errorf("core sections lost: %s", b)
	}
	// impossible: even the core does not fit
	if _, _, err := encodePayload(base(), 10); err == nil {
		t.Error("expected an error when nothing more can be dropped")
	}
	// oversized command output is cut before small sections are dropped
	p = base()
	for i := 0; i < 20; i++ {
		p.Results = append(p.Results, cmdResult{ID: int64(i), Status: "ok", Output: strings.Repeat("o", maxResultOutput)})
	}
	b, dropped, err = encodePayload(p, 100<<10) // 20 x 8 KiB = 160 KiB of output does not fit in 100 KiB
	if err != nil || len(b) > 100<<10 {
		t.Fatalf("results: %v len=%d", err, len(b))
	}
	if len(dropped) == 0 || dropped[len(dropped)-1] != "results" {
		t.Errorf("dropped = %v", dropped)
	}
}

func TestEncodePayloadDropsTopologyFirst(t *testing.T) {
	p := &payload{V: 2, Agent: agentInfo{Version: "x", Seq: 1}, TS: "t", IntervalS: 10,
		Fast: &fastSection{Mem: &memInfo{Total: 1}}, Topology: bigTopology(maxTopologyEndpoints), Top: bigTop(2000)}
	b, dropped, err := encodePayload(p, 100<<10)
	if err != nil || len(b) > 100<<10 {
		t.Fatalf("encode: %v len=%d dropped=%v", err, len(b), dropped)
	}
	if len(dropped) < 1 || dropped[0] != "topology" {
		t.Fatalf("topology should be dropped before existing sections: %v", dropped)
	}
}

// ---- backoff ------------------------------------------------------------------

func TestNextDelay(t *testing.T) {
	mid := func() float64 { return 0.5 } // jitter factor exactly 1.0
	want := []time.Duration{10, 10, 20, 40, 60, 60, 60}
	for fails, w := range want {
		if got := nextDelay(10*time.Second, fails, mid); got != w*time.Second {
			t.Errorf("fails=%d: %v want %v", fails, got, w*time.Second)
		}
	}
	// jitter stays within +-20% and never exceeds the 60 s cap
	for _, fails := range []int{1, 2, 3, 5, 12, 100} {
		lo := nextDelay(10*time.Second, fails, func() float64 { return 0 })
		hi := nextDelay(10*time.Second, fails, func() float64 { return 0.9999 })
		if lo > hi || hi > maxBackoff {
			t.Errorf("fails=%d lo=%v hi=%v", fails, lo, hi)
		}
	}
	// a long configured interval is never undercut
	if got := nextDelay(300*time.Second, 5, mid); got != 300*time.Second {
		t.Errorf("long interval: %v", got)
	}
	if got := nextDelay(5*time.Second, 1, mid); got != 5*time.Second {
		t.Errorf("min interval: %v", got)
	}
}

func TestHeartbeatRetryAndBackoff(t *testing.T) {
	panel := newFakePanel(t, func(n int, w http.ResponseWriter) {
		if n <= 3 {
			http.Error(w, "down", http.StatusBadGateway)
			return
		}
		fmt.Fprint(w, `{"reboot":false}`)
	})
	a := newTestAgent(t, panel.srv.URL)
	a.randFloat = func() float64 { return 0.5 } // no jitter, exact doubling
	a.slow.setStatic(&staticInfo{Hostname: "h", Arch: "amd64"})
	a.results.add(cmdResult{ID: 9, Status: "ok", StartedAt: "s", FinishedAt: "f"})

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	var delays []time.Duration
	a.sleepFn = func(ctx context.Context, d time.Duration) bool {
		delays = append(delays, d)
		if len(delays) == 5 {
			cancel()
			return false
		}
		return true
	}
	a.heartbeatLoop(ctx)

	if len(delays) != 5 || panel.count() != 5 {
		t.Fatalf("delays=%v requests=%d", delays, panel.count())
	}
	// three failures: 10 s, 20 s, 40 s (capped at 60 s); success: back to ~the interval
	if delays[0] != 10*time.Second || delays[1] != 20*time.Second || delays[2] != 40*time.Second {
		t.Errorf("backoff delays: %v", delays[:3])
	}
	for _, d := range delays[3:] {
		if d > 10*time.Second || d < 9*time.Second {
			t.Errorf("after recovery the cadence returns to the interval: %v", d)
		}
	}
	// seq is strictly increasing, one per attempt
	var last float64
	for i, r := range panel.reqs {
		seq := r["agent"].(map[string]interface{})["seq"].(float64)
		if i > 0 && seq != last+1 {
			t.Errorf("seq %v after %v", seq, last)
		}
		last = seq
	}
	// headers
	h := panel.headers[0]
	if h.Get("X-Agent-Token") != "tok" || !strings.HasPrefix(h.Get("User-Agent"), "Mozilla/5.0") ||
		h.Get("Content-Type") != "application/json" {
		t.Errorf("headers: %v", h)
	}
	// failed sends do not lose the latest slow section nor the queued result ...
	for i := 0; i < 4; i++ {
		if _, ok := panel.reqs[i]["static"]; !ok {
			t.Errorf("request %d lost the static section", i+1)
		}
		if res, _ := panel.reqs[i]["results"].([]interface{}); len(res) != 1 {
			t.Errorf("request %d lost the result", i+1)
		}
	}
	// ... but once delivered they are not sent again
	if _, ok := panel.reqs[4]["static"]; ok {
		t.Error("static must not repeat after it was delivered")
	}
	if _, ok := panel.reqs[4]["results"]; ok {
		t.Error("result must not repeat after it was acknowledged")
	}
	// fast data is always present, and is current values rather than a backlog
	for i, r := range panel.reqs {
		if _, ok := r["fast"]; !ok {
			t.Errorf("request %d has no fast section", i+1)
		}
	}
}

func TestSlowRestoreDoesNotOverwriteNewer(t *testing.T) {
	var st slowStore
	st.setStatic(&staticInfo{Hostname: "old"})
	taken := st.take()
	if st.take().static != nil {
		t.Fatal("take must empty the slots")
	}
	st.setStatic(&staticInfo{Hostname: "new"}) // collector refreshed meanwhile
	st.restore(taken)
	if got := st.take().static; got == nil || got.Hostname != "new" {
		t.Errorf("restore overwrote a newer value: %+v", got)
	}
	st.setCerts(nil) // scanned, none found -> must stay "set"
	if s := st.take(); !s.certsSet {
		t.Error("an empty scan is still a scan")
	}
}

func TestEmptyCertScanSerialisesAsEmptyArray(t *testing.T) {
	a := newTestAgent(t, "http://127.0.0.1:1")
	var s slowSections
	s.certsSet = true
	p := a.buildPayload(s)
	b, _ := json.Marshal(p)
	if !strings.Contains(string(b), `"certs":[]`) {
		t.Errorf("want certs:[] in %s", b)
	}
	if strings.Contains(string(b), `"top":`) || strings.Contains(string(b), `"docker":`) || strings.Contains(string(b), `"static":`) {
		t.Errorf("sections that were not refreshed must be absent: %s", b)
	}
	if strings.Contains(string(a.buildPayloadJSON(t, slowSections{})), `"certs":`) {
		t.Error("certs must be absent when not scanned this beat")
	}
}

func (a *agent) buildPayloadJSON(t *testing.T, s slowSections) []byte {
	b, err := json.Marshal(a.buildPayload(s))
	if err != nil {
		t.Fatal(err)
	}
	return b
}

// ---- config ---------------------------------------------------------------------

func TestApplyConfigValidation(t *testing.T) {
	a := newTestAgent(t, "http://127.0.0.1:1")
	c := a.config()
	if c.Interval != 10*time.Second || c.TopInterval != 60*time.Second || c.DockerInterval != 60*time.Second {
		t.Fatalf("defaults: %+v", c)
	}
	var rc responseConfig
	js := `{"version":4,"interval_s":1,"top_interval_s":99999,"docker_interval_s":3,"topology_v3":true,
	  "services":["nginx.service","--now","bad name","docker.service","nginx.service"],
	  "checks":[{"id":"xray-443","type":"tcp","target":"127.0.0.1:443","timeout_ms":2000},
	            {"id":"x","type":"exec","target":"id"},
	            {"id":"panel","type":"http","target":"http://127.0.0.1:8000/","timeout_ms":999999}],
	  "cert_paths":["/etc/ssl/custom/fullchain.pem","relative.pem","/a/../b/c.pem","/etc/ssl/custom/fullchain.pem",""]}`
	if err := json.Unmarshal([]byte(js), &rc); err != nil {
		t.Fatal(err)
	}
	a.applyConfig(&rc)
	c = a.config()
	if c.Version != 4 || c.Interval != 5*time.Second || c.TopInterval != 3600*time.Second || c.DockerInterval != 10*time.Second {
		t.Errorf("intervals must be clamped: %+v", c)
	}
	if strings.Join(c.Services, ",") != "nginx.service,docker.service" {
		t.Errorf("services: %v", c.Services)
	}
	if len(c.Checks) != 2 || c.Checks[1].TimeoutMS != maxCheckTimeMS {
		t.Errorf("checks: %+v", c.Checks)
	}
	if strings.Join(c.CertPaths, ",") != "/etc/ssl/custom/fullchain.pem,/b/c.pem" {
		t.Errorf("cert_paths: %v", c.CertPaths)
	}
	if !c.TopologyV3 {
		t.Error("topology_v3 should be enabled")
	}
	// each changed list wakes its collector
	for name, ch := range map[string]chan struct{}{"services": a.wakeServices, "checks": a.wakeChecks, "certs": a.wakeCerts, "topology": a.wakeTopology} {
		select {
		case <-ch:
		default:
			t.Errorf("%s collector was not woken", name)
		}
	}
	// identical config again: nothing woken
	a.applyConfig(&rc)
	for name, ch := range map[string]chan struct{}{"services": a.wakeServices, "checks": a.wakeChecks, "certs": a.wakeCerts, "topology": a.wakeTopology} {
		select {
		case <-ch:
			t.Errorf("%s woken without a change", name)
		default:
		}
	}
	// absent keys leave settings alone; an explicit empty list clears
	var rc2 responseConfig
	_ = json.Unmarshal([]byte(`{"version":5,"interval_s":30}`), &rc2)
	a.applyConfig(&rc2)
	if c := a.config(); c.Interval != 30*time.Second || len(c.Services) != 2 {
		t.Errorf("partial config: %+v", c)
	}
	var rc3 responseConfig
	_ = json.Unmarshal([]byte(`{"services":[]}`), &rc3)
	a.applyConfig(&rc3)
	if c := a.config(); len(c.Services) != 0 || c.Interval != 30*time.Second {
		t.Errorf("clear: %+v", c)
	}
	a.applyConfig(nil) // must not panic
	// interval upper clamp
	var rc4 responseConfig
	_ = json.Unmarshal([]byte(`{"interval_s":100000}`), &rc4)
	a.applyConfig(&rc4)
	if a.config().Interval != 300*time.Second {
		t.Errorf("interval cap: %v", a.config().Interval)
	}
}

func TestConfigFromResponseIsApplied(t *testing.T) {
	panel := newFakePanel(t, okJSON(`{"reboot":false,"config":{"version":2,"interval_s":7,"services":["nginx.service"]}}`))
	a := newTestAgent(t, panel.srv.URL)
	ctx, cancel := context.WithCancel(context.Background())
	n := 0
	a.sleepFn = func(ctx context.Context, d time.Duration) bool {
		n++
		if n == 2 {
			cancel()
			return false
		}
		return true
	}
	a.heartbeatLoop(ctx)
	if a.config().Interval != 7*time.Second || len(a.config().Services) != 1 {
		t.Errorf("%+v", a.config())
	}
	// the interval the agent reports follows its config
	if v := panel.reqs[1]["interval_s"].(float64); v != 7 {
		t.Errorf("interval_s in payload = %v", v)
	}
}

// ---- reboot -----------------------------------------------------------------------

func runBeats(t *testing.T, a *agent, beats int) {
	t.Helper()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	n := 0
	a.sleepFn = func(ctx context.Context, d time.Duration) bool {
		n++
		if n >= beats {
			cancel()
			return false
		}
		return true
	}
	a.heartbeatLoop(ctx)
}

func TestLegacyRebootFlag(t *testing.T) {
	panel := newFakePanel(t, okJSON(`{"reboot":true}`))
	a := newTestAgent(t, panel.srv.URL)
	reboots := 0
	a.rebootFn = func() error { reboots++; return nil }
	runBeats(t, a, 3)
	if reboots != 1 {
		t.Fatalf("legacy reboot ran %d times", reboots)
	}
	// reboot:false never reboots
	panel2 := newFakePanel(t, okJSON(`{"reboot":false}`))
	a2 := newTestAgent(t, panel2.srv.URL)
	a2.rebootFn = func() error { t.Error("unexpected reboot"); return nil }
	runBeats(t, a2, 3)
	// a failing reboot clears the guard so a later request can try again
	panel3 := newFakePanel(t, okJSON(`{"reboot":true}`))
	a3 := newTestAgent(t, panel3.srv.URL)
	attempts := 0
	a3.rebootFn = func() error { attempts++; return fmt.Errorf("no systemctl") }
	runBeats(t, a3, 3)
	if attempts != 3 {
		t.Errorf("attempts = %d", attempts)
	}
}

func TestRebootCommandReportsBeforeRebooting(t *testing.T) {
	var panel *fakePanel
	panel = newFakePanel(t, func(n int, w http.ResponseWriter) {
		if n == 1 {
			fmt.Fprint(w, `{"reboot":false,"commands":[{"id":17,"type":"reboot","args":{}}]}`)
			return
		}
		fmt.Fprint(w, `{"reboot":false,"commands":[{"id":17,"type":"reboot","args":{}}]}`) // redelivered
	})
	a := newTestAgent(t, panel.srv.URL)
	a.rebootFn = func() error { panel.note("REBOOT"); return nil }
	runBeats(t, a, 3)

	ev := panel.events()
	idx := func(s string) int {
		for i, e := range ev {
			if e == s {
				return i
			}
		}
		return -1
	}
	if idx("result:17:ok") < 0 || idx("REBOOT") < 0 || idx("result:17:ok") > idx("REBOOT") {
		t.Fatalf("the result must reach the panel before the reboot: %v", ev)
	}
	reboots := 0
	for _, e := range ev {
		if e == "REBOOT" {
			reboots++
		}
	}
	if reboots != 1 {
		t.Errorf("rebooted %d times: %v", reboots, ev)
	}
	// the extra heartbeat is a complete v2 beat, sent immediately (request 2, not after the interval)
	if panel.count() < 2 || panel.reqs[1]["fast"] == nil || panel.reqs[1]["v"].(float64) != 2 {
		t.Errorf("extra heartbeat: %v", panel.reqs)
	}
}

func TestRebootAbortedWhenResultCannotBeReported(t *testing.T) {
	panel := newFakePanel(t, func(n int, w http.ResponseWriter) {
		if n == 1 {
			fmt.Fprint(w, `{"commands":[{"id":4,"type":"reboot"}]}`)
			return
		}
		http.Error(w, "down", http.StatusServiceUnavailable) // the extra heartbeats fail
	})
	a := newTestAgent(t, panel.srv.URL)
	a.rebootFn = func() error { t.Error("must not reboot when the result could not be reported"); return nil }
	a.handleCommands(context.Background(), nil)
	hr, err := a.heartbeat(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	a.handleResponse(context.Background(), hr)
	r := resultByID(a.results.peek(), 4)
	if r == nil || r.Status != "failed" || r.Error == nil || !strings.Contains(*r.Error, "reboot aborted") {
		t.Fatalf("result = %+v", r)
	}
	if a.isRebooting() {
		t.Error("the reboot guard must be released")
	}
}

// ---- payload contract -----------------------------------------------------------------

func hasPath(m map[string]interface{}, path string) bool {
	var cur interface{} = m
	for _, k := range strings.Split(path, ".") {
		mm, ok := cur.(map[string]interface{})
		if !ok {
			return false
		}
		if cur, ok = mm[k]; !ok {
			return false
		}
	}
	return true
}

func TestPayloadMatchesContract(t *testing.T) {
	dir := setRoots(t)
	writeFile(t, dir+"/proc/stat", "cpu  100 0 50 800 20 5 15 3 0 0\ncpu0 100 0 50 800 20 5 15 3 0 0\nprocs_running 2\nprocs_blocked 0\n")
	writeFile(t, dir+"/proc/loadavg", "0.42 0.51 0.60 2/180 999\n")
	writeFile(t, dir+"/proc/pressure/cpu", "some avg10=3.10 avg60=2.00 avg300=1.50 total=1\n")
	writeFile(t, dir+"/proc/pressure/memory", "some avg10=0.00 avg60=0.00 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=1\n")
	writeFile(t, dir+"/proc/pressure/io", "some avg10=0.00 avg60=0.00 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=1\n")
	writeFile(t, dir+"/proc/meminfo", meminfoSample)
	writeFile(t, dir+"/proc/vmstat", "pswpin 1\npswpout 2\noom_kill 3\n")
	writeFile(t, dir+"/proc/net/dev", netDevSample)
	writeFile(t, dir+"/proc/net/snmp", snmpSample)
	writeFile(t, dir+"/proc/net/netstat", netstatSample)
	writeFile(t, dir+"/proc/net/tcp", tcpHeader+tcpRow(0, "06"))
	writeFile(t, dir+"/proc/sys/net/netfilter/nf_conntrack_count", "1\n")
	writeFile(t, dir+"/proc/sys/net/netfilter/nf_conntrack_max", "2\n")
	writeFile(t, dir+"/proc/net/softnet_stat", "00000001 00000003 00000004\n")
	writeFile(t, dir+"/proc/mounts", "/dev/vda1 / ext4 rw 0 0\n")
	writeFile(t, dir+"/proc/diskstats", diskstatsSample)
	writeFile(t, dir+"/proc/uptime", "12345.67 1.00\n")
	writeFile(t, dir+"/proc/sys/kernel/random/boot_id", "abcd-1234\n")
	writeFile(t, dir+"/sys/class/net/eth0/operstate", "up\n")
	writeFile(t, dir+"/sys/class/net/eth0/mtu", "1500\n")
	writeFile(t, dir+"/sys/class/net/eth0/speed", "1000\n")

	a := newTestAgent(t, "http://127.0.0.1:1")
	writeFile(t, dir+"/proc/stat", "cpu  200 0 80 880 25 6 20 4 0 0\ncpu0 200 0 80 880 25 6 20 4 0 0\nprocs_running 2\nprocs_blocked 0\n")
	idle := 20
	_ = idle
	rc := 17
	_ = rc
	svc := []serviceStatus{{Name: "nginx.service", Load: "loaded", Active: "active", Sub: "running", Restarts: ptr(0), Since: "2026-12-10T10:00:00Z"}}
	chk := []checkResult{{ID: "xray-443", OK: true, MS: 3}}
	s := slowSections{
		top:      &topSection{Processes: []procEntry{{PID: 1, Name: "xray", CPUPct: ptr(12.0), RSS: 1, UptimeS: 2, Container: "marzban-node"}}},
		docker:   bigDocker(1),
		services: svc, checks: chk, static: &staticInfo{Hostname: "h", Arch: "amd64", IPv4: true},
		topology: &topologyInfo{CollectedAt: "2026-12-29T05:00:00Z", Host: topologyHost{Hostname: "h", Addresses: []string{}},
			Services: []topologyService{}, Endpoints: []topologyEndpoint{}, Diagnostics: topologyDiagnostics{Status: "complete", Reasons: []string{}}},
		certs: []certInfo{{Domain: "d", SANs: []string{"d"}, Source: "acme.sh", Path: "/p", NotBefore: "a", NotAfter: "b"}}, certsSet: true,
	}
	a.results.add(cmdResult{ID: 17, Status: "ok", StartedAt: "s", FinishedAt: "f", ExitCode: ptr(0), Output: "x"})
	b, dropped, err := encodePayload(a.buildPayload(s), maxPayloadBytes)
	if err != nil || len(dropped) != 0 {
		t.Fatal(err, dropped)
	}
	var m map[string]interface{}
	if err := json.Unmarshal(b, &m); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{
		"v", "ts", "interval_s",
		"agent.version", "agent.boot_id", "agent.uptime_s", "agent.seq", "agent.capabilities",
		"fast.cpu.pct", "fast.cpu.user", "fast.cpu.system", "fast.cpu.iowait", "fast.cpu.steal", "fast.cpu.softirq", "fast.cpu.idle", "fast.cpu.cores",
		"fast.load", "fast.psi.cpu.some10", "fast.psi.cpu.some60", "fast.psi.cpu.some300",
		"fast.psi.mem.full10", "fast.psi.io.full300", "fast.procs.running", "fast.procs.blocked", "fast.procs.total",
		"fast.mem.total", "fast.mem.available", "fast.mem.used", "fast.mem.buffers", "fast.mem.cached", "fast.mem.swap_total", "fast.mem.swap_used",
		"fast.vm.pswpin", "fast.vm.pswpout", "fast.vm.oom_kill",
		"fast.net.ifaces", "fast.net.tcp.retrans_segs", "fast.net.tcp.out_segs", "fast.net.tcp.in_segs", "fast.net.tcp.attempt_fails",
		"fast.net.tcp.estab_resets", "fast.net.tcp.listen_overflows", "fast.net.tcp.listen_drops", "fast.net.tcp.timeouts",
		"fast.net.tcp.curr_estab", "fast.net.tcp.time_wait", "fast.net.conntrack.count", "fast.net.conntrack.max",
		"fast.net.softnet.dropped", "fast.net.softnet.time_squeeze",
		"fast.disk.mounts", "fast.disk.io.read_bytes", "fast.disk.io.write_bytes", "fast.disk.io.reads", "fast.disk.io.writes", "fast.disk.io.io_ms",
		"top.processes", "docker.available", "docker.containers", "services", "checks", "static.hostname", "static.arch",
		"topology.collected_at", "topology.host.hostname", "topology.host.addresses", "topology.services", "topology.endpoints",
		"topology.diagnostics.status", "topology.diagnostics.reasons", "certs", "results",
	} {
		if !hasPath(m, path) {
			t.Errorf("contract field %q missing from payload", path)
		}
	}
	topology := m["topology"].(map[string]interface{})
	for _, key := range []string{"services", "endpoints"} {
		if _, ok := topology[key].([]interface{}); !ok {
			t.Errorf("topology.%s must be an array, got %T", key, topology[key])
		}
	}
	diagnostics := topology["diagnostics"].(map[string]interface{})
	if _, ok := diagnostics["reasons"].([]interface{}); !ok {
		t.Errorf("topology.diagnostics.reasons must be an array, got %T", diagnostics["reasons"])
	}
	host := topology["host"].(map[string]interface{})
	if _, ok := host["addresses"].([]interface{}); !ok {
		t.Errorf("topology.host.addresses must be an array, got %T", host["addresses"])
	}
	// field types spot checks
	ag := m["agent"].(map[string]interface{})
	if ag["version"] != "2.3.0" || ag["boot_id"] != "abcd-1234" || ag["uptime_s"].(float64) != 12345 {
		t.Errorf("agent = %v", ag)
	}
	if m["v"].(float64) != 2 {
		t.Error("v != 2")
	}
	if _, err := time.Parse(time.RFC3339, m["ts"].(string)); err != nil {
		t.Errorf("ts: %v", err)
	}
	res := m["results"].([]interface{})[0].(map[string]interface{})
	for _, k := range []string{"id", "status", "started_at", "finished_at", "exit_code", "output", "error"} {
		if _, ok := res[k]; !ok {
			t.Errorf("result lacks %q", k)
		}
	}
	if res["error"] != nil {
		t.Errorf("error should be an explicit null: %v", res["error"])
	}
	ck := m["checks"].([]interface{})[0].(map[string]interface{})
	if v, ok := ck["error"]; !ok || v != nil {
		t.Errorf("check error should be an explicit null: %v", ck)
	}
	// nothing that looks like the secrets of other files
	if strings.Contains(string(b), "cmdline") || strings.Contains(string(b), "environ") {
		t.Error("payload mentions cmdline/environ")
	}
}

func TestHeartbeatRetriesTopologyDroppedForSizeOnNextBeat(t *testing.T) {
	panel := newFakePanel(t, func(_ int, w http.ResponseWriter) { fmt.Fprint(w, `{}`) })
	a := newTestAgent(t, panel.srv.URL)
	topology := bigTopology(maxTopologyEndpoints)
	a.slow.setTopology(topology)
	a.slow.setTop(bigTop(2000))
	if _, err := a.heartbeat(context.Background()); err != nil {
		t.Fatal(err)
	}
	if panel.count() != 1 || panel.reqs[0]["topology"] != nil {
		t.Fatalf("oversized topology was not dropped from accepted heartbeat: %+v", panel.reqs)
	}
	retained := a.slow.take().topology
	if retained == nil || retained.CollectedAt != topology.CollectedAt {
		t.Fatalf("dropped topology was not retained for next heartbeat: %+v", retained)
	}
}
