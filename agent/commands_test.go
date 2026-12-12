package main

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
	"unicode/utf8"
)

func newTestAgent(t *testing.T, url string) *agent {
	t.Helper()
	a := newAgent(url, "tok")
	a.sleepFn = func(ctx context.Context, d time.Duration) bool { return ctx.Err() == nil }
	a.rebootFn = func() error { return nil }
	return a
}

func cmd(id int64, typ string, args string) command {
	return command{ID: id, Type: typ, Args: json.RawMessage(args)}
}

func resultByID(rs []cmdResult, id int64) *cmdResult {
	for i := range rs {
		if rs[i].ID == id {
			return &rs[i]
		}
	}
	return nil
}

func TestCommandWhitelistRejectsEverythingElse(t *testing.T) {
	a := newTestAgent(t, "http://127.0.0.1:1")
	execCalls := int32(0)
	a.exec = func(ctx context.Context, name string, args, env []string) ([]byte, int, bool, error) {
		atomic.AddInt32(&execCalls, 1)
		return nil, 0, false, nil
	}
	types := []string{"shell", "exec", "update", "restart_service", "REBOOT", "Cert_Renew", "cert_renew ", "", "rm -rf /", "docker_restart"}
	var cmds []command
	for i, ty := range types {
		cmds = append(cmds, cmd(int64(i+1), ty, `{"cmd":"id; rm -rf /","domain":"example.com"}`))
	}
	a.handleCommands(context.Background(), cmds)
	a.wg.Wait()
	rs := a.results.peek()
	if len(rs) != len(types) {
		t.Fatalf("%d results for %d commands: %+v", len(rs), len(types), rs)
	}
	for _, r := range rs {
		if r.Status != "rejected" || r.Error == nil || r.ExitCode != nil || r.StartedAt == "" || r.FinishedAt == "" {
			t.Errorf("not rejected properly: %+v", r)
		}
	}
	if atomic.LoadInt32(&execCalls) != 0 {
		t.Fatal("a rejected command must never execute anything")
	}
}

func TestCommandDedupeAndBounds(t *testing.T) {
	a := newTestAgent(t, "http://127.0.0.1:1")
	a.handleCommands(context.Background(), []command{cmd(5, "nope", `{}`)})
	a.handleCommands(context.Background(), []command{cmd(5, "nope", `{}`), cmd(5, "nope", `{}`)})
	if rs := a.results.peek(); len(rs) != 1 {
		t.Fatalf("the same id must be handled once: %+v", rs)
	}
	// ids <= 0 are not acted on and produce no result
	a.handleCommands(context.Background(), []command{cmd(0, "nope", `{}`), cmd(-3, "nope", `{}`)})
	if rs := a.results.peek(); len(rs) != 1 {
		t.Fatalf("invalid ids: %+v", rs)
	}
	// at most maxCommandsPerRsp per response
	var many []command
	for i := 100; i < 150; i++ {
		many = append(many, cmd(int64(i), "nope", `{}`))
	}
	a2 := newTestAgent(t, "http://127.0.0.1:1")
	a2.handleCommands(context.Background(), many)
	if rs := a2.results.peek(); len(rs) != maxCommandsPerRsp {
		t.Fatalf("%d results", len(rs))
	}
}

func TestSeenSetIsBounded(t *testing.T) {
	var s seenSet
	for i := int64(1); i <= 500; i++ {
		if !s.markNew(i) {
			t.Fatalf("id %d reported as seen", i)
		}
	}
	if len(s.ids) != maxSeenCommands || len(s.order) != maxSeenCommands {
		t.Fatalf("size %d/%d", len(s.ids), len(s.order))
	}
	if s.markNew(500) || s.markNew(301) { // recent ones are still remembered
		t.Error("recent ids must be remembered")
	}
	if !s.markNew(1) { // very old ones were evicted
		t.Error("oldest ids are evicted")
	}
}

func TestResultQueueBoundedAndAck(t *testing.T) {
	var q resultQueue
	for i := int64(1); i <= 30; i++ {
		q.add(cmdResult{ID: i, Status: "ok", FinishedAt: "t"})
	}
	got := q.peek()
	if len(got) != maxQueuedResults || got[0].ID != 11 || got[len(got)-1].ID != 30 {
		t.Fatalf("queue = %d items, first %d", len(got), got[0].ID)
	}
	q.add(cmdResult{ID: 30, Status: "failed", FinishedAt: "t2"}) // same id replaces
	if len(q.peek()) != maxQueuedResults {
		t.Error("replace must not grow the queue")
	}
	q.ack(got[:5])
	if rest := q.peek(); len(rest) != maxQueuedResults-5 || rest[0].ID != 16 {
		t.Errorf("after ack: %d, first %d", len(rest), rest[0].ID)
	}
	// a result replaced while a beat was in flight is NOT acked by that beat
	q.ack(got[len(got)-1:]) // the old "ok" for id 30
	if r := resultByID(q.peek(), 30); r == nil || r.Status != "failed" {
		t.Errorf("replaced result must survive: %+v", r)
	}
}

// ---- cert_renew ---------------------------------------------------------------

type renewEnv struct {
	a        *agent
	f        *certFixture
	certPath string
	calls    [][]string
	mu       sync.Mutex
	inFlight int32
	maxFlite int32
	// behaviour of the fake renewer
	out    string
	code   int
	err    error
	bump   bool // write a newer certificate, as a real renew would
	serial int
}

func setupRenew(t *testing.T) *renewEnv {
	t.Helper()
	f := useCertFixture(t, true)
	f.installAcmeScript(t)
	now := time.Now()
	e := &renewEnv{f: f, bump: true, out: "Renew success\n"}
	e.certPath = f.writeAcme(t, "example.com_ecc",
		makeCertPEM(t, "example.com", []string{"example.com"}, "Let's Encrypt", now.Add(-80*24*time.Hour), now.Add(10*24*time.Hour)), true)
	e.a = newTestAgent(t, "http://127.0.0.1:1")
	e.a.certs.scan(nil)
	e.a.exec = func(ctx context.Context, name string, args, env []string) ([]byte, int, bool, error) {
		n := atomic.AddInt32(&e.inFlight, 1)
		for {
			m := atomic.LoadInt32(&e.maxFlite)
			if n <= m || atomic.CompareAndSwapInt32(&e.maxFlite, m, n) {
				break
			}
		}
		defer atomic.AddInt32(&e.inFlight, -1)
		e.mu.Lock()
		e.calls = append(e.calls, append([]string{name}, args...))
		e.serial++
		serial := e.serial
		e.mu.Unlock()
		time.Sleep(20 * time.Millisecond)
		if e.err != nil {
			if errors.Is(e.err, context.DeadlineExceeded) {
				<-ctx.Done()
				return []byte("partial output"), -1, false, ctx.Err()
			}
			return nil, -1, false, e.err
		}
		if e.bump {
			writeFile(t, e.certPath, string(makeCertPEM(t, "example.com", []string{"example.com"}, "Let's Encrypt",
				now, now.Add(time.Duration(80+serial)*24*time.Hour))))
		}
		return []byte(e.out), e.code, false, nil
	}
	return e
}

func (e *renewEnv) run(t *testing.T, id int64, args string) *cmdResult {
	t.Helper()
	e.a.handleCommands(context.Background(), []command{cmd(id, "cert_renew", args)})
	e.a.wg.Wait()
	r := resultByID(e.a.results.peek(), id)
	if r == nil {
		t.Fatalf("no result for %d", id)
	}
	return r
}

func TestCertRenewAcmeSuccess(t *testing.T) {
	e := setupRenew(t)
	r := e.run(t, 17, `{"domain":"example.com","force":false}`)
	if r.Status != "ok" || r.Error != nil || r.ExitCode == nil || *r.ExitCode != 0 || !strings.Contains(r.Output, "Renew success") {
		t.Fatalf("%+v", r)
	}
	home := e.f.acmeHome
	want := []string{filepath.Join(home, "acme.sh"), "--renew", "-d", "example.com", "--ecc", "--home", home}
	if len(e.calls) != 1 || strings.Join(e.calls[0], " ") != strings.Join(want, " ") {
		t.Fatalf("argv = %v, want %v", e.calls, want)
	}
	// the re-scan is queued for the next beat with the new expiry
	s := e.a.slow.take()
	if !s.certsSet || len(s.certs) != 1 {
		t.Fatalf("certs after renew: %+v", s)
	}
	na, _ := time.Parse(time.RFC3339, s.certs[0].NotAfter)
	if na.Before(time.Now().Add(80 * 24 * time.Hour)) {
		t.Errorf("not_after was not refreshed: %v", s.certs[0].NotAfter)
	}
}

func TestCertRenewForceAndCertbotArgv(t *testing.T) {
	e := setupRenew(t)
	e.run(t, 1, `{"domain":"example.com","force":true}`)
	if got := e.calls[0]; got[len(got)-1] != "--force" {
		t.Errorf("force: %v", got)
	}

	// certbot
	f := e.f
	now := time.Now()
	writeFile(t, filepath.Join(f.live, "le.example.com", "fullchain.pem"),
		string(makeCertPEM(t, "le.example.com", []string{"le.example.com"}, "LE", now, now.Add(5*24*time.Hour))))
	e.a.certs.scan(nil)
	e.certPath = filepath.Join(f.live, "le.example.com", "fullchain.pem")
	e.run(t, 2, `{"domain":"le.example.com","force":false}`)
	e.run(t, 3, `{"domain":"le.example.com","force":true}`)
	want2 := "/usr/bin/certbot renew --cert-name le.example.com --non-interactive"
	if strings.Join(e.calls[1], " ") != want2 || strings.Join(e.calls[2], " ") != want2+" --force-renewal" {
		t.Errorf("certbot argv: %v / %v", e.calls[1], e.calls[2])
	}
}

func TestCertRenewStatusRules(t *testing.T) {
	// Skipped, not due, without force: ok with "not due yet" (acme.sh exits 2 for this)
	e := setupRenew(t)
	e.bump, e.code, e.out = false, 2, "[Fri Dec 11 10:00:00 UTC 2026] Skipping. Next renewal time is: Mon Feb  8 10:00:00 UTC 2027\n[..] Add '--force' to force to renew.\n"
	r := e.run(t, 1, `{"domain":"example.com","force":false}`)
	if r.Status != "ok" || r.Error == nil || *r.Error != "not due yet" || r.ExitCode == nil || *r.ExitCode != 2 {
		t.Errorf("not due: %+v", r)
	}
	// the same output WITH force is not a success
	r = e.run(t, 2, `{"domain":"example.com","force":true}`)
	if r.Status != "failed" {
		t.Errorf("forced + skipped: %+v", r)
	}
	// exit 0 but the expiry did not move
	e.code, e.out = 0, "done\n"
	r = e.run(t, 3, `{"domain":"example.com","force":false}`)
	if r.Status != "failed" || !strings.Contains(*r.Error, "did not change") {
		t.Errorf("unchanged: %+v", r)
	}
	// non-zero exit
	e.code, e.out = 1, "boom\n"
	r = e.run(t, 4, `{"domain":"example.com","force":false}`)
	if r.Status != "failed" || *r.Error != "renew exited with code 1" || *r.ExitCode != 1 {
		t.Errorf("exit 1: %+v", r)
	}
	// could not even start
	e.err = errors.New("fork/exec: permission denied")
	r = e.run(t, 5, `{"domain":"example.com","force":false}`)
	if r.Status != "failed" || r.ExitCode != nil || !strings.Contains(*r.Error, "permission denied") {
		t.Errorf("start failure: %+v", r)
	}
}

func TestCertRenewTimeout(t *testing.T) {
	e := setupRenew(t)
	old := renewTimeout
	renewTimeout = 80 * time.Millisecond
	defer func() { renewTimeout = old }()
	e.err = context.DeadlineExceeded
	r := e.run(t, 1, `{"domain":"example.com"}`)
	if r.Status != "failed" || r.Error == nil || !strings.Contains(*r.Error, "timed out") {
		t.Errorf("%+v", r)
	}
	if !strings.Contains(r.Output, "partial output") {
		t.Errorf("output of a timed-out run should still be reported: %q", r.Output)
	}
}

func TestCertRenewRejections(t *testing.T) {
	e := setupRenew(t)
	now := time.Now()
	custom := filepath.Join(e.f.dir, "custom.pem")
	writeFile(t, custom, string(makeCertPEM(t, "file.example.com", []string{"file.example.com"}, "", now, now.Add(time.Hour))))
	e.a.certs.scan([]string{custom})

	cases := map[string]string{
		`{"domain":"unknown.example.com"}`: "not in the agent's latest certificate scan",
		`{"domain":"file.example.com"}`:    "not renewable",
		`{"domain":"example.com; reboot"}`: "invalid domain",
		`{"domain":"$(id)"}`:               "invalid domain",
		`{"domain":"-d"}`:                  "invalid domain",
		`{"domain":""}`:                    "invalid domain",
		`{}`:                               "invalid domain",
		`not json`:                         "invalid arguments",
		`{"domain":"` + strings.Repeat("a", 300) + `"}`: "invalid domain",
	}
	id := int64(100)
	for args, wantErr := range cases {
		id++
		r := e.run(t, id, args)
		if r.Status != "rejected" || r.Error == nil || !strings.Contains(*r.Error, wantErr) {
			t.Errorf("%s => %+v, want rejected/%q", args, r, wantErr)
		}
	}
	if len(e.calls) != 0 {
		t.Fatalf("nothing may run for rejected commands: %v", e.calls)
	}
}

func TestCertRenewIsSerialised(t *testing.T) {
	e := setupRenew(t)
	e.a.handleCommands(context.Background(), []command{
		cmd(1, "cert_renew", `{"domain":"example.com"}`),
		cmd(2, "cert_renew", `{"domain":"example.com"}`),
		cmd(3, "cert_renew", `{"domain":"example.com"}`),
	})
	e.a.wg.Wait()
	if m := atomic.LoadInt32(&e.maxFlite); m != 1 {
		t.Errorf("renews overlapped: max in flight %d", m)
	}
	if len(e.a.results.peek()) != 3 || len(e.calls) != 3 {
		t.Errorf("results %d calls %d", len(e.a.results.peek()), len(e.calls))
	}
	// redelivery of an already executed id never runs again
	e.a.handleCommands(context.Background(), []command{cmd(2, "cert_renew", `{"domain":"example.com"}`)})
	e.a.wg.Wait()
	if len(e.calls) != 3 {
		t.Errorf("id 2 ran twice")
	}
}

func TestCertRenewOutputIsRedactedAndBounded(t *testing.T) {
	e := setupRenew(t)
	var sb strings.Builder
	sb.WriteString(strings.Repeat("filler line of harmless output\n", 600)) // > 8 KiB
	sb.WriteString("CF_Key=0123456789abcdef0123456789abcdef\n")
	sb.WriteString("token: abc\n")
	sb.WriteString("blob QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVowMTIzNDU2Nzg5YWJjZGVm end\n")
	sb.WriteString("Renew success\n")
	e.out = sb.String()
	r := e.run(t, 1, `{"domain":"example.com"}`)
	if len(r.Output) > maxResultOutput {
		t.Errorf("output %d bytes", len(r.Output))
	}
	for _, leak := range []string{"0123456789abcdef", "token: abc", "QUJDREVG"} {
		if strings.Contains(r.Output, leak) {
			t.Errorf("leaked %q", leak)
		}
	}
	if !strings.HasSuffix(strings.TrimSpace(r.Output), "Renew success") {
		t.Errorf("the tail of the output must be kept: ...%q", r.Output[len(r.Output)-60:])
	}
}

// ---- redaction ------------------------------------------------------------------

func TestRedactOutput(t *testing.T) {
	cases := []struct{ in, want string }{
		{"[Fri] Renew success", "[Fri] Renew success"},
		{"api_key=abc123", redacted},
		{"export CF_Token='xyz'", redacted},
		{"Authorization: Bearer abcdef", redacted},
		{"DB_PASSWORD=hunter2 and more", redacted},
		{"client_secret: s3cr3t", redacted},
		{"Passwd=1", redacted},
		{"see " + strings.Repeat("A", 41) + " there", "see [redacted] there"},
		{"see " + strings.Repeat("A", 40) + " there", "see " + strings.Repeat("A", 40) + " there"},
		{"eyJhbGciOiJIUzI1NiJ9" + strings.Repeat("x1", 30) + "==", redacted},
		{strings.Repeat("-", 60), strings.Repeat("-", 60)},
		{"a=1\nb=2", "a=1\nb=2"},
		{"-----BEGIN CERTIFICATE-----\nMIIB\nzzzz\n-----END CERTIFICATE-----\nafter", redacted + "\n" + redacted + "\n" + redacted + "\n" + redacted + "\nafter"},
	}
	for _, c := range cases {
		if got := redactOutput(c.in); got != c.want {
			t.Errorf("redact(%q) = %q, want %q", c.in, got, c.want)
		}
	}
}

func TestFinalizeOutput(t *testing.T) {
	// last 8 KiB kept, on a character boundary, valid UTF-8
	in := strings.Repeat("é", 6000) // 12000 bytes of 2-byte runes
	out := finalizeOutput(in, false)
	if len(out) > maxResultOutput || !utf8.ValidString(out) || len(out) < maxResultOutput-3 {
		t.Errorf("len=%d valid=%v", len(out), utf8.ValidString(out))
	}
	// a secret split by the cut can never survive: redaction happens first
	secret := strings.Repeat("Z", 100)
	in = strings.Repeat("a\n", 4000) + secret + "\nend\n"
	if out := finalizeOutput(in, false); strings.Contains(out, "ZZZZ") {
		t.Error("secret survived")
	}
	// when the capture buffer dropped the head, the partial first line goes too
	if out := finalizeOutput("tial line\nfull line\n", true); out != "full line\n" {
		t.Errorf("%q", out)
	}
	// invalid bytes become valid text
	if out := finalizeOutput("ok\xff\xfe\n", false); !utf8.ValidString(out) {
		t.Error("invalid utf-8")
	}
}

func TestRunCommandRealProcess(t *testing.T) {
	ctx := context.Background()
	out, code, _, err := runCommand(ctx, "sh", []string{"-c", "echo hello; echo oops >&2; exit 3"}, nil)
	if err != nil || code != 3 || !strings.Contains(string(out), "hello") || !strings.Contains(string(out), "oops") {
		t.Fatalf("out=%q code=%d err=%v", out, code, err)
	}
	if _, code, _, err := runCommand(ctx, "/nonexistent/binary", nil, nil); err == nil || code != -1 {
		t.Errorf("missing binary: %d %v", code, err)
	}
	// a hung command that spawned a child holding the pipe: killed with its group, returns promptly
	tctx, cancel := context.WithTimeout(ctx, 200*time.Millisecond)
	defer cancel()
	start := time.Now()
	_, _, _, err = runCommand(tctx, "sh", []string{"-c", "sleep 30 & sleep 30"}, nil)
	if !errors.Is(err, context.DeadlineExceeded) || time.Since(start) > 3*time.Second {
		t.Errorf("timeout handling: %v after %v", err, time.Since(start))
	}
	// huge output is bounded
	out, _, truncated, err := runCommand(ctx, "sh", []string{"-c", "head -c 500000 /dev/zero | tr '\\0' 'a'"}, nil)
	if err != nil || len(out) > 64<<10 || !truncated {
		t.Errorf("bounded: %d truncated=%v err=%v", len(out), truncated, err)
	}
}
