package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math/rand"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	maxPayloadBytes   = 200 << 10 // the backend rejects > 256 KiB
	httpTimeout       = 10 * time.Second
	maxBackoff        = 60 * time.Second
	minInterval       = 5 * time.Second
	maxInterval       = 300 * time.Second
	defaultInterval   = 10 * time.Second
	defaultSlow       = 60 * time.Second
	staticInterval    = 6 * time.Hour
	firstTopDelay     = 10 * time.Second
	userAgent         = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
	maxResponseBytes  = 1 << 20
	maxCertPathLength = 4096
)

// ---- wire types -------------------------------------------------------------

type agentInfo struct {
	Version      string   `json:"version"`
	BootID       string   `json:"boot_id,omitempty"`
	UptimeS      int64    `json:"uptime_s"`
	Seq          uint64   `json:"seq"`
	Capabilities []string `json:"capabilities"`
}

type payload struct {
	V         int             `json:"v"`
	Agent     agentInfo       `json:"agent"`
	TS        string          `json:"ts"`
	IntervalS int             `json:"interval_s"`
	Fast      *fastSection    `json:"fast"`
	Top       *topSection     `json:"top,omitempty"`
	Docker    *dockerSection  `json:"docker,omitempty"`
	Services  []serviceStatus `json:"services,omitempty"`
	Checks    []checkResult   `json:"checks,omitempty"`
	Static    *staticInfo     `json:"static,omitempty"`
	Topology  *topologyInfo   `json:"topology,omitempty"`
	Certs     *[]certInfo     `json:"certs,omitempty"`
	Results   []cmdResult     `json:"results,omitempty"`
}

type responseConfig struct {
	Version         int            `json:"version"`
	IntervalS       int            `json:"interval_s"`
	TopIntervalS    int            `json:"top_interval_s"`
	DockerIntervalS int            `json:"docker_interval_s"`
	TopologyV3      *bool          `json:"topology_v3"`
	Services        *[]string      `json:"services"`
	Checks          *[]checkConfig `json:"checks"`
	CertPaths       *[]string      `json:"cert_paths"`
}

type heartbeatResponse struct {
	Reboot   bool            `json:"reboot"`
	Config   *responseConfig `json:"config"`
	Commands []command       `json:"commands"`
}

// ---- applied configuration --------------------------------------------------

type agentConfig struct {
	Version        int
	Interval       time.Duration
	TopInterval    time.Duration
	DockerInterval time.Duration
	Services       []string
	Checks         []checkConfig
	CertPaths      []string
	TopologyV3     bool
}

func defaultConfig() agentConfig {
	return agentConfig{Interval: defaultInterval, TopInterval: defaultSlow, DockerInterval: defaultSlow}
}

func clampSeconds(s, lo, hi int) time.Duration {
	if s < lo {
		s = lo
	}
	if s > hi {
		s = hi
	}
	return time.Duration(s) * time.Second
}

// cleanCertPaths keeps absolute, sane, de-duplicated paths.
func cleanCertPaths(in []string) []string {
	out := make([]string, 0, len(in))
	seen := map[string]bool{}
	for _, p := range in {
		if p == "" || len(p) > maxCertPathLength || !filepath.IsAbs(p) || strings.ContainsRune(p, 0) {
			continue
		}
		p = filepath.Clean(p)
		if seen[p] {
			continue
		}
		seen[p] = true
		out = append(out, p)
		if len(out) >= maxCertPaths {
			break
		}
	}
	return out
}

func equalStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func equalChecks(a, b []checkConfig) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// ---- slow sections ----------------------------------------------------------

// slowSections are the less frequent parts of the payload. A slot holds only
// the LATEST value, produced by a background collector; the heartbeat takes
// what is there and leaves the slot empty ("absent = not refreshed this beat").
type slowSections struct {
	top      *topSection
	docker   *dockerSection
	services []serviceStatus
	checks   []checkResult
	static   *staticInfo
	topology *topologyInfo
	certs    []certInfo
	certsSet bool
}

type slowStore struct {
	mu sync.Mutex
	s  slowSections
}

func (st *slowStore) setTop(v *topSection)          { st.mu.Lock(); st.s.top = v; st.mu.Unlock() }
func (st *slowStore) setDocker(v *dockerSection)    { st.mu.Lock(); st.s.docker = v; st.mu.Unlock() }
func (st *slowStore) setServices(v []serviceStatus) { st.mu.Lock(); st.s.services = v; st.mu.Unlock() }
func (st *slowStore) setChecks(v []checkResult)     { st.mu.Lock(); st.s.checks = v; st.mu.Unlock() }
func (st *slowStore) setStatic(v *staticInfo)       { st.mu.Lock(); st.s.static = v; st.mu.Unlock() }
func (st *slowStore) setTopology(v *topologyInfo)   { st.mu.Lock(); st.s.topology = v; st.mu.Unlock() }
func (st *slowStore) setCerts(v []certInfo) {
	st.mu.Lock()
	st.s.certs, st.s.certsSet = v, true
	st.mu.Unlock()
}

func (st *slowStore) take() slowSections {
	st.mu.Lock()
	defer st.mu.Unlock()
	s := st.s
	st.s = slowSections{}
	return s
}

// restore puts sections back after a failed send, unless a collector has
// already produced a newer value for that slot.
func (st *slowStore) restore(s slowSections) {
	st.mu.Lock()
	defer st.mu.Unlock()
	if st.s.top == nil {
		st.s.top = s.top
	}
	if st.s.docker == nil {
		st.s.docker = s.docker
	}
	if st.s.services == nil {
		st.s.services = s.services
	}
	if st.s.checks == nil {
		st.s.checks = s.checks
	}
	if st.s.static == nil {
		st.s.static = s.static
	}
	if st.s.topology == nil {
		st.s.topology = s.topology
	}
	if !st.s.certsSet {
		st.s.certs, st.s.certsSet = s.certs, s.certsSet
	}
}

// ---- the agent --------------------------------------------------------------

type agent struct {
	endpoint string
	token    string
	client   *http.Client

	seq    uint64
	bootID string

	capsMu sync.RWMutex
	caps   []string

	cfgMu sync.RWMutex
	cfg   agentConfig

	fast  *fastCollector
	top   *topScanner
	dock  *dockerCollector
	certs *certManager

	topologyDockerMu   sync.RWMutex
	topologyDocker     []topologyContainerHint
	topologyDockerAt   time.Time
	topologyDockerSeen bool
	topologyDockerOK   bool

	slow    slowStore
	results resultQueue
	seen    seenSet

	renewMu sync.Mutex
	wg      sync.WaitGroup

	wakeServices, wakeChecks, wakeCerts chan struct{}
	wakeTopology                        chan struct{}

	topPrimed bool

	// Injection points (tests replace them).
	sleepFn   func(ctx context.Context, d time.Duration) bool
	exec      execFunc
	rebootFn  func() error
	randFloat func() float64
	rebooting int32
}

func newAgent(panelURL, token string) *agent {
	a := &agent{
		endpoint: strings.TrimRight(panelURL, "/") + "/agent/heartbeat",
		token:    token,
		client:   &http.Client{Timeout: httpTimeout},
		cfg:      defaultConfig(),
		fast:     newFastCollector(),
		dock:     newDockerCollector(dockerSock),
		certs:    &certManager{},

		wakeServices: make(chan struct{}, 1),
		wakeChecks:   make(chan struct{}, 1),
		wakeCerts:    make(chan struct{}, 1),
		wakeTopology: make(chan struct{}, 1),

		sleepFn:   sleepCtx,
		exec:      runCommand,
		rebootFn:  realReboot,
		randFloat: rand.New(rand.NewSource(time.Now().UnixNano() ^ int64(os.Getpid()))).Float64,
	}
	a.top = newTopScanner(a.dock.containerName)
	a.bootID = a.fast.readBootID()
	a.setCaps(detectCapabilities())
	a.fast.prime()
	return a
}

func sleepCtx(ctx context.Context, d time.Duration) bool {
	if d <= 0 {
		return ctx.Err() == nil
	}
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-t.C:
		return true
	case <-ctx.Done():
		return false
	}
}

func (a *agent) setCaps(c []string) {
	a.capsMu.Lock()
	a.caps = c
	a.capsMu.Unlock()
}

func (a *agent) getCaps() []string {
	a.capsMu.RLock()
	defer a.capsMu.RUnlock()
	return a.caps
}

func (a *agent) config() agentConfig {
	a.cfgMu.RLock()
	defer a.cfgMu.RUnlock()
	return a.cfg
}

func (a *agent) setInterval(d time.Duration) {
	a.cfgMu.Lock()
	a.cfg.Interval = d
	a.cfgMu.Unlock()
}

func wake(ch chan struct{}) {
	select {
	case ch <- struct{}{}:
	default:
	}
}

// applyConfig validates and applies the config of a heartbeat response.
// Invalid entries are dropped; a key that is absent leaves the setting alone.
func (a *agent) applyConfig(rc *responseConfig) {
	if rc == nil {
		return
	}
	a.cfgMu.Lock()
	old := a.cfg
	c := old
	if rc.IntervalS > 0 {
		c.Interval = clampSeconds(rc.IntervalS, int(minInterval/time.Second), int(maxInterval/time.Second))
	}
	if rc.TopIntervalS > 0 {
		c.TopInterval = clampSeconds(rc.TopIntervalS, 10, 3600)
	}
	if rc.DockerIntervalS > 0 {
		c.DockerInterval = clampSeconds(rc.DockerIntervalS, 10, 3600)
	}
	if rc.TopologyV3 != nil {
		c.TopologyV3 = *rc.TopologyV3
	}
	if rc.Services != nil {
		c.Services = cleanUnitList(*rc.Services)
	}
	if rc.Checks != nil {
		c.Checks = cleanChecks(*rc.Checks)
	}
	if rc.CertPaths != nil {
		c.CertPaths = cleanCertPaths(*rc.CertPaths)
	}
	if rc.Version > 0 {
		c.Version = rc.Version
	}
	a.cfg = c
	a.cfgMu.Unlock()

	if c.Version != old.Version {
		logf("config version %d applied", c.Version)
	}
	if !equalStrings(old.Services, c.Services) {
		wake(a.wakeServices)
	}
	if !equalChecks(old.Checks, c.Checks) {
		wake(a.wakeChecks)
	}
	if !equalStrings(old.CertPaths, c.CertPaths) {
		wake(a.wakeCerts)
	}
	if !old.TopologyV3 && c.TopologyV3 {
		wake(a.wakeTopology)
	}
}

func detectCapabilities() []string {
	var caps []string
	if _, err := os.Stat(procRoot + "/pressure/cpu"); err == nil {
		caps = append(caps, "psi")
	}
	if _, err := os.Stat(dockerSock); err == nil {
		caps = append(caps, "docker")
	}
	if _, err := lookPath("systemctl"); err == nil {
		caps = append(caps, "systemd")
	}
	return append(caps, "certs", "cert_renew", "cert_remove", "reboot")
}

// ---- payload ----------------------------------------------------------------

func (a *agent) buildPayload(slow slowSections) *payload {
	cfg := a.config()
	up := int64(0)
	if u, ok := a.fast.readUptime(); ok {
		up = int64(u)
	}
	p := &payload{
		V: 2,
		Agent: agentInfo{
			Version:      version,
			BootID:       a.bootID,
			UptimeS:      up,
			Seq:          atomic.AddUint64(&a.seq, 1),
			Capabilities: a.getCaps(),
		},
		TS:        rfc3339(nowFn()),
		IntervalS: int(cfg.Interval / time.Second),
		Fast:      a.fast.collect(),
		Top:       slow.top,
		Docker:    slow.docker,
		Services:  slow.services,
		Checks:    slow.checks,
		Static:    slow.static,
		Topology:  slow.topology,
		Results:   a.results.peek(),
	}
	if slow.certsSet {
		certs := slow.certs
		if certs == nil {
			certs = []certInfo{} // "scanned, none found" must serialize as []
		}
		p.Certs = &certs
	}
	return p
}

// encodePayload marshals p, shrinking it until it fits limit: processes first,
// then docker, then certs; as a last resort result outputs are cut and the
// small sections removed. It returns the names of what was dropped.
func encodePayload(p *payload, limit int) ([]byte, []string, error) {
	b, err := json.Marshal(p)
	if err != nil {
		return nil, nil, err
	}
	var dropped []string
	steps := []struct {
		name string
		do   func()
	}{
		{"topology", func() { p.Topology = nil }},
		{"top", func() { p.Top = nil }},
		{"docker", func() { p.Docker = nil }},
		{"certs", func() { p.Certs = nil }},
		{"results", func() {
			for i := range p.Results {
				if len(p.Results[i].Output) > 1024 {
					p.Results[i].Output = p.Results[i].Output[len(p.Results[i].Output)-1024:]
				}
			}
		}},
		{"services", func() { p.Services = nil }},
		{"checks", func() { p.Checks = nil }},
		{"static", func() { p.Static = nil }},
	}
	if p.Topology == nil {
		steps = steps[1:]
	}
	for _, s := range steps {
		if len(b) <= limit {
			break
		}
		s.do()
		dropped = append(dropped, s.name)
		if b, err = json.Marshal(p); err != nil {
			return nil, dropped, err
		}
	}
	if len(b) > limit {
		return nil, dropped, fmt.Errorf("payload is %d bytes after shrinking, limit %d", len(b), limit)
	}
	return b, dropped, nil
}

func (a *agent) post(ctx context.Context, body []byte) (*heartbeatResponse, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, a.endpoint, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Agent-Token", a.token)
	// Go's default "Go-http-client/1.1" UA gets silently dropped by some
	// CDN/WAF bot-mitigation (ArvanCloud included) before a response ever
	// comes back, which reads as a hung connection rather than a clean
	// error - this alone has fixed that class of timeout before.
	req.Header.Set("User-Agent", userAgent)

	resp, err := a.client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
		return nil, fmt.Errorf("panel answered HTTP %d", resp.StatusCode)
	}
	var hr heartbeatResponse
	if err := json.NewDecoder(io.LimitReader(resp.Body, maxResponseBytes)).Decode(&hr); err != nil {
		// Accepted, but the answer is unreadable (or empty): nothing to act on.
		return &heartbeatResponse{}, nil
	}
	return &hr, nil
}

// heartbeat collects the current values and sends them. Current values only:
// nothing is buffered across failed sends except the latest slow sections and
// the (bounded) queue of command results.
func (a *agent) heartbeat(ctx context.Context) (*heartbeatResponse, error) {
	slow := a.slow.take()
	p := a.buildPayload(slow)
	body, dropped, err := encodePayload(p, maxPayloadBytes)
	topologyDropped := false
	for _, section := range dropped {
		if section == "topology" {
			topologyDropped = true
			break
		}
	}
	if len(dropped) > 0 {
		logf("payload over %d bytes, dropped: %s", maxPayloadBytes, strings.Join(dropped, ", "))
	}
	if err != nil {
		a.restoreFrom(p)
		if topologyDropped && slow.topology != nil {
			a.slow.restore(slowSections{topology: slow.topology})
		}
		return nil, err
	}
	hr, err := a.post(ctx, body)
	if err != nil {
		a.restoreFrom(p)
		if topologyDropped && slow.topology != nil {
			a.slow.restore(slowSections{topology: slow.topology})
		}
		return nil, err
	}
	a.results.ack(p.Results)
	if topologyDropped && slow.topology != nil {
		a.slow.restore(slowSections{topology: slow.topology})
	}
	return hr, nil
}

// restoreFrom hands the slow sections of a payload that was not delivered back
// to the store. A section dropped for size is retained separately by heartbeat
// so topology gets another chance on the next beat.
func (a *agent) restoreFrom(p *payload) {
	s := slowSections{top: p.Top, docker: p.Docker, services: p.Services, checks: p.Checks, static: p.Static, topology: p.Topology}
	if p.Certs != nil {
		s.certs, s.certsSet = *p.Certs, true
	}
	a.slow.restore(s)
}

// ---- main heartbeat loop ----------------------------------------------------

// nextDelay is the wait before the next beat: the plain interval while all is
// well, otherwise exponential backoff (interval, 2x, 4x ...) capped at 60 s
// (or the interval itself if that is longer), with +-20% jitter.
func nextDelay(interval time.Duration, fails int, rnd func() float64) time.Duration {
	if fails <= 0 {
		return interval
	}
	limit := maxBackoff
	if interval > limit {
		limit = interval
	}
	d := interval
	for i := 1; i < fails && d < limit; i++ {
		d *= 2
	}
	d = time.Duration(float64(d) * (0.8 + 0.4*rnd()))
	if d > limit {
		d = limit
	}
	return d
}

func (a *agent) heartbeatLoop(ctx context.Context) {
	fails := 0
	for ctx.Err() == nil {
		began := time.Now()
		hr, err := a.heartbeat(ctx)
		if err != nil {
			if ctx.Err() != nil {
				return
			}
			fails++
			if fails == 1 || fails%10 == 0 {
				logf("heartbeat failed (%d in a row): %v", fails, err)
			}
		} else {
			if fails > 0 {
				logf("heartbeat recovered after %d failure(s)", fails)
			}
			fails = 0
			a.handleResponse(ctx, hr)
		}
		d := nextDelay(a.config().Interval, fails, a.randFloat)
		if fails == 0 {
			// Keep the cadence steady regardless of how long the beat took.
			if d -= time.Since(began); d < 0 {
				d = 0
			}
		}
		if !a.sleepFn(ctx, d) {
			return
		}
	}
}

func (a *agent) handleResponse(ctx context.Context, hr *heartbeatResponse) {
	if hr == nil || a.isRebooting() {
		return
	}
	a.applyConfig(hr.Config)
	hasRebootCmd := false
	for _, c := range hr.Commands {
		if c.Type == "reboot" {
			hasRebootCmd = true
		}
	}
	a.handleCommands(ctx, hr.Commands)
	if hr.Reboot && !hasRebootCmd {
		a.legacyReboot()
	}
}

func (a *agent) isRebooting() bool { return atomic.LoadInt32(&a.rebooting) == 1 }
func (a *agent) beginReboot() bool { return atomic.CompareAndSwapInt32(&a.rebooting, 0, 1) }
func (a *agent) endReboot()        { atomic.StoreInt32(&a.rebooting, 0) }

// ---- background collectors --------------------------------------------------

// loop runs fn, then waits for the interval (or an early wake-up), forever.
// first is the delay before the first run; fn may return a one-off delay for
// the next wait (0 = use interval()).
func (a *agent) loop(ctx context.Context, wakeCh <-chan struct{}, first time.Duration,
	interval func() time.Duration, fn func(context.Context) time.Duration) {
	defer a.wg.Done()
	delay := first
	for {
		if delay > 0 {
			t := time.NewTimer(delay)
			select {
			case <-ctx.Done():
				t.Stop()
				return
			case <-wakeCh:
				t.Stop()
			case <-t.C:
			}
		} else if ctx.Err() != nil {
			return
		}
		override := fn(ctx)
		if override > 0 {
			delay = override
		} else {
			delay = interval()
		}
	}
}

func (a *agent) startBackground(ctx context.Context) {
	fixed := func(d time.Duration) func() time.Duration { return func() time.Duration { return d } }
	start := func(wakeCh <-chan struct{}, first time.Duration, iv func() time.Duration, fn func(context.Context) time.Duration) {
		a.wg.Add(1)
		go a.loop(ctx, wakeCh, first, iv, fn)
	}
	start(nil, 0, func() time.Duration { return a.config().TopInterval }, a.runTop)
	start(nil, 0, func() time.Duration { return a.config().DockerInterval }, a.runDocker)
	start(a.wakeServices, 0, fixed(defaultSlow), a.runServices)
	start(a.wakeChecks, 0, fixed(defaultSlow), a.runChecks)
	start(nil, 0, fixed(staticInterval), a.runStatic)
	start(a.wakeTopology, 0, fixed(topologyInterval), a.runTopology)
	start(a.wakeCerts, 0, fixed(staticInterval), a.runCerts)
}

// runTop: the first pass only takes the CPU baseline, so the first report
// already has real CPU% figures.
func (a *agent) runTop(ctx context.Context) time.Duration {
	if !a.topPrimed {
		a.top.scan(false)
		a.topPrimed = true
		d := a.config().TopInterval
		if d > firstTopDelay {
			d = firstTopDelay
		}
		return d
	}
	if sec := a.top.scan(true); sec != nil {
		a.slow.setTop(sec)
	}
	return 0
}

func (a *agent) runDocker(ctx context.Context) time.Duration {
	sec := a.dock.collect(ctx)
	a.cacheTopologyContainers(sec)
	if sec != nil {
		a.slow.setDocker(sec)
	}
	return 0
}

func (a *agent) runServices(ctx context.Context) time.Duration {
	units := a.config().Services
	if len(units) == 0 {
		return 0
	}
	if res := collectServices(ctx, units); res != nil {
		a.slow.setServices(res)
	}
	return 0
}

func (a *agent) runChecks(ctx context.Context) time.Duration {
	cfgs := a.config().Checks
	if len(cfgs) == 0 {
		return 0
	}
	if res := runChecks(ctx, cfgs); len(res) > 0 {
		a.slow.setChecks(res)
	}
	return 0
}

func (a *agent) runStatic(ctx context.Context) time.Duration {
	a.slow.setStatic(collectStatic())
	a.setCaps(detectCapabilities())
	return 0
}

func (a *agent) runTopology(ctx context.Context) time.Duration {
	maxAge := 2 * a.config().DockerInterval
	if maxAge < 20*time.Second {
		maxAge = 20 * time.Second
	}
	if maxAge > 2*time.Hour {
		maxAge = 2 * time.Hour
	}
	containers, available, stale := a.topologyContainerSnapshot(maxAge, nowFn())
	topology := collectTopologyScan(containers, available, stale)
	if a.config().TopologyV3 {
		appendPassiveTopology(topology, nowFn().UTC())
	}
	a.slow.setTopology(topology)
	return 0
}

func (a *agent) runCerts(ctx context.Context) time.Duration {
	a.slow.setCerts(a.certs.scan(a.config().CertPaths))
	return 0
}

// run is the agent's whole life: background collectors plus the heartbeat loop,
// until ctx is cancelled.
func (a *agent) run(ctx context.Context) {
	a.startBackground(ctx)
	// Let the CPU baseline age one second so the first beat carries a real delta.
	a.sleepFn(ctx, time.Second)
	a.heartbeatLoop(ctx)
	// Give in-flight work (a renew, a docker call) a moment to stop.
	done := make(chan struct{})
	go func() { a.wg.Wait(); close(done) }()
	select {
	case <-done:
	case <-time.After(3 * time.Second):
	}
}
