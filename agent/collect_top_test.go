package main

import (
	"encoding/json"
	"fmt"
	"strings"
	"testing"
	"time"
)

// statLine builds a /proc/<pid>/stat line. Field numbers follow proc(5).
func statLine(pid int, comm string, utime, stime, start, rssPages uint64) string {
	return fmt.Sprintf("%d (%s) S 1 %d %d 0 -1 4194560 100 0 0 0 %d %d 0 0 20 0 3 0 %d 123456789 %d 18446744073709551615 1 1 0 0 0 0 0 0 0 0 0 0 17 0 0 0 0 0 0\n",
		pid, comm, pid, pid, utime, stime, start, rssPages)
}

func writeProc(t *testing.T, dir string, pid int, comm string, utime, stime, start, rssPages uint64) {
	t.Helper()
	p := fmt.Sprintf("%s/proc/%d", dir, pid)
	writeFile(t, p+"/stat", statLine(pid, comm, utime, stime, start, rssPages))
	writeFile(t, p+"/comm", comm+"\n")
	// Things that must NEVER be read or reported:
	writeFile(t, p+"/cmdline", "/usr/bin/"+comm+"\x00--password=hunter2\x00--api-token=SEKRET-TOKEN\x00")
	writeFile(t, p+"/environ", "SECRET_KEY=topsecretvalue\x00DB_PASSWORD=s3cr3t\x00")
}

func TestParseProcStatLine(t *testing.T) {
	ticks, start, rss, ok := parseProcStatLine([]byte(statLine(7, "my app", 150, 50, 5000, 2000)))
	if !ok || ticks != 200 || start != 5000 || rss != 2000 {
		t.Fatalf("%d %d %d %v", ticks, start, rss, ok)
	}
	// comm containing ')' and spaces must not confuse the field offsets
	ticks, start, rss, ok = parseProcStatLine([]byte(statLine(8, "evil) S 9 (x", 10, 5, 77, 3)))
	if !ok || ticks != 15 || start != 77 || rss != 3 {
		t.Fatalf("evil comm: %d %d %d %v", ticks, start, rss, ok)
	}
	for _, bad := range []string{"", "1 (a)", "1 (a) S 1 2 3", "no parens at all", "1 (a) S " + strings.Repeat("x ", 30)} {
		if _, _, _, ok := parseProcStatLine([]byte(bad)); ok {
			t.Errorf("%q should not parse", bad)
		}
	}
}

func TestDockerIDFromCgroup(t *testing.T) {
	id := strings.Repeat("ab12", 16)
	cases := map[string]string{
		"0::/system.slice/docker-" + id + ".scope\n":                 id, // cgroup v2
		"12:cpu,cpuacct:/docker/" + id + "\n11:memory:/docker/" + id: id, // cgroup v1
		"0::/system.slice/nginx.service\n":                           "",
		"0::/user.slice/user-1000.slice/session-3.scope\n":           "",
		"0::/kubepods/pod1/" + id + "\n":                             "", // not docker
		"0::/docker/" + id[:63] + "\n":                               "", // too short
		"0::/docker/" + id + "ff\n":                                  "", // too long
		"":                                                           "",
	}
	for in, want := range cases {
		if got := dockerIDFromCgroup([]byte(in)); got != want {
			t.Errorf("%q => %q, want %q", in, got, want)
		}
	}
}

func TestTopScanCPUAndSelection(t *testing.T) {
	dir := setRoots(t)
	clk := useFakeClock(t)
	page := uint64(4096)
	cid := strings.Repeat("c0ffee11", 8)

	// pid 1: idle but big RSS; pid 2: busy; pid 3: container; pid 4: kernel-thread-like (no rss, no cpu)
	writeFile(t, dir+"/proc/uptime", "1000.00 900.00\n")
	writeProc(t, dir, 1, "systemd", 100, 100, 10, 1000)
	writeProc(t, dir, 2, "xray", 1000, 500, 20, 500)
	writeProc(t, dir, 3, "nginx", 10, 10, 30, 100)
	writeFile(t, dir+"/proc/3/cgroup", "0::/system.slice/docker-"+cid+".scope\n")
	writeProc(t, dir, 4, "kworker/0:1", 0, 0, 40, 0)
	writeFile(t, dir+"/proc/self/stat", "garbage") // non-numeric dirs are ignored
	writeFile(t, dir+"/proc/net/dev", "x")

	ts := newTopScanner(func(id string) string {
		if id == cid {
			return "marzban-node"
		}
		return ""
	})
	if sec := ts.scan(false); sec != nil {
		t.Fatal("priming scan must not emit")
	}

	clk.advance(10 * time.Second)
	writeFile(t, dir+"/proc/uptime", "1010.00 900.00\n")
	writeProc(t, dir, 1, "systemd", 100, 100, 10, 1000)      // no CPU
	writeProc(t, dir, 2, "xray", 1000+300, 500+200, 20, 500) // +500 ticks = 5 s CPU in 10 s = 50%
	writeProc(t, dir, 3, "nginx", 10+50, 10, 30, 100)        // +50 ticks = 5%
	writeProc(t, dir, 5, "newproc", 200, 0, 100500, 10)      // born in the window (start 1005 s): 2 s CPU in 10 s = 20%
	writeFile(t, dir+"/proc/3/cgroup", "0::/system.slice/docker-"+cid+".scope\n")

	sec := ts.scan(true)
	if sec == nil {
		t.Fatal("no section")
	}
	byName := map[string]procEntry{}
	for _, p := range sec.Processes {
		byName[p.Name] = p
	}
	x := byName["xray"]
	if x.CPUPct == nil || *x.CPUPct != 50 || x.RSS != 500*page || x.PID != 2 {
		t.Errorf("xray = %+v", x)
	}
	if n := byName["nginx"]; n.CPUPct == nil || *n.CPUPct != 5 || n.Container != "marzban-node" {
		t.Errorf("nginx = %+v", n)
	}
	if n := byName["newproc"]; n.CPUPct == nil || *n.CPUPct != 20 {
		t.Errorf("newproc = %+v", n)
	}
	if s := byName["systemd"]; s.RSS != 1000*page || s.CPUPct == nil || *s.CPUPct != 0 {
		t.Errorf("systemd (selected by RSS) = %+v", s)
	}
	if _, ok := byName["kworker/0:1"]; ok {
		t.Error("a process with no CPU and no RSS must not be listed")
	}
	if x.UptimeS != 1009 { // uptime 1010 s, started 20 ticks (0.2 s) after boot
		t.Errorf("uptime_s = %d, want 1009", x.UptimeS)
	}
	// ordered by CPU desc
	if sec.Processes[0].Name != "xray" {
		t.Errorf("first = %s", sec.Processes[0].Name)
	}

	// no secret from cmdline/environ may appear anywhere in the JSON
	b, _ := json.Marshal(sec)
	for _, bad := range []string{"hunter2", "SEKRET", "topsecret", "s3cr3t", "--password", "/usr/bin"} {
		if strings.Contains(string(b), bad) {
			t.Fatalf("output leaks %q: %s", bad, b)
		}
	}
}

func TestTopSelectionCapsAndUnion(t *testing.T) {
	dir := setRoots(t)
	clk := useFakeClock(t)
	writeFile(t, dir+"/proc/uptime", "5000.00 1.00\n")
	// 40 processes: pid i uses i*10 ticks CPU in the window; RSS inversely ordered.
	for i := 1; i <= 40; i++ {
		writeProc(t, dir, i, fmt.Sprintf("p%d", i), 0, 0, 1, uint64(1000+(41-i)*10))
	}
	ts := newTopScanner(nil)
	ts.scan(false)
	clk.advance(10 * time.Second)
	for i := 1; i <= 40; i++ {
		writeProc(t, dir, i, fmt.Sprintf("p%d", i), uint64(i*10), 0, 1, uint64(1000+(41-i)*10))
	}
	sec := ts.scan(true)
	// top 15 by CPU = pids 26..40, top 15 by RSS = pids 1..15: disjoint -> 30 entries
	if len(sec.Processes) != 30 {
		t.Fatalf("got %d processes, want 30", len(sec.Processes))
	}
	seen := map[int]bool{}
	for _, p := range sec.Processes {
		seen[p.PID] = true
	}
	for i := 26; i <= 40; i++ {
		if !seen[i] {
			t.Errorf("cpu leader %d missing", i)
		}
	}
	for i := 1; i <= 15; i++ {
		if !seen[i] {
			t.Errorf("rss leader %d missing", i)
		}
	}
}

func TestTopPidReuseAndCounterBackwards(t *testing.T) {
	dir := setRoots(t)
	clk := useFakeClock(t)
	writeFile(t, dir+"/proc/uptime", "100.00 1.00\n")
	writeProc(t, dir, 9, "old", 500, 0, 10, 10)
	writeProc(t, dir, 10, "same", 500, 0, 10, 10)
	ts := newTopScanner(nil)
	ts.scan(false)
	clk.advance(10 * time.Second)
	writeFile(t, dir+"/proc/uptime", "110.00 1.00\n")
	writeProc(t, dir, 9, "reused", 3, 0, 9000, 10) // different start time: a new process on a reused pid
	writeProc(t, dir, 10, "same", 400, 0, 10, 10)  // utime went backwards: unknown, not negative
	sec := ts.scan(true)
	for _, p := range sec.Processes {
		if p.CPUPct != nil && *p.CPUPct < 0 {
			t.Errorf("negative cpu: %+v", p)
		}
		if p.Name == "same" && p.CPUPct != nil {
			t.Errorf("backwards counter must have unknown cpu: %+v", p)
		}
	}
}

func TestTopScanMissingProc(t *testing.T) {
	setRoots(t)
	if sec := newTopScanner(nil).scan(true); sec != nil {
		t.Fatalf("no /proc: %+v", sec)
	}
}
