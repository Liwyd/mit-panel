package main

import (
	"math"
	"testing"
)

func TestParseProcStat(t *testing.T) {
	in := "cpu  100 10 50 800 20 5 15 0 0 0\ncpu0 50 5 25 400 10 2 8 0 0 0\ncpu1 50 5 25 400 10 3 7 0 0 0\n" +
		"intr 1 2 3\nprocs_running 3\nprocs_blocked 1\n"
	s, ok := parseProcStat([]byte(in))
	if !ok || s.cores != 2 || s.running != 3 || s.blocked != 1 || !s.haveProcs {
		t.Fatalf("got %+v ok=%v", s, ok)
	}
	if s.cpu != (cpuTimes{100, 10, 50, 800, 20, 5, 15, 0}) {
		t.Fatalf("cpu = %+v", s.cpu)
	}
}

func TestParseProcStatOldKernelAndMalformed(t *testing.T) {
	// 4 columns only (pre-2.6 kernels): iowait etc. stay zero.
	s, ok := parseProcStat([]byte("cpu  1 2 3 4\n"))
	if !ok || s.cpu.idle != 4 || s.cpu.iowait != 0 {
		t.Fatalf("got %+v ok=%v", s, ok)
	}
	for _, bad := range []string{"", "\n\n", "cpu  1 2\n", "cpu  a b c d e\n", "garbage\x00\xff", "cpu0 1 2 3 4\n"} {
		if _, ok := parseProcStat([]byte(bad)); ok {
			t.Errorf("%q should not parse", bad)
		}
	}
}

func TestCPUDelta(t *testing.T) {
	prev := cpuTimes{user: 100, nice: 0, system: 50, idle: 800, iowait: 20, irq: 0, softirq: 10, steal: 0}
	cur := cpuTimes{user: 160, nice: 0, system: 70, idle: 880, iowait: 30, irq: 0, softirq: 14, steal: 6}
	// deltas: user 60, system 20, idle 80, iowait 10, softirq 4, steal 6 => total 180
	ci, ok := cpuDelta(prev, cur, 2)
	if !ok {
		t.Fatal("expected ok")
	}
	near := func(name string, got, want float64) {
		t.Helper()
		if math.Abs(got-want) > 0.01 {
			t.Errorf("%s = %v, want %v", name, got, want)
		}
	}
	near("user", ci.User, 60.0/180*100)
	near("system", ci.System, 20.0/180*100)
	near("idle", ci.Idle, 80.0/180*100)
	near("iowait", ci.IOWait, 10.0/180*100)
	near("steal", ci.Steal, 6.0/180*100)
	near("softirq", ci.SoftIRQ, 4.0/180*100)
	// v1 parity: pct = 100 - idle - iowait
	near("pct", ci.Pct, 100-ci.Idle-ci.IOWait)
	if ci.Cores != 2 {
		t.Errorf("cores = %d", ci.Cores)
	}
}

func TestCPUDeltaCounterReset(t *testing.T) {
	prev := cpuTimes{user: 1000, idle: 5000}
	cur := cpuTimes{user: 10, idle: 20} // counters went backwards (reboot of the counter / wrap)
	if _, ok := cpuDelta(prev, cur, 1); ok {
		t.Fatal("a counter reset must not produce a value")
	}
	// No time passed at all.
	if _, ok := cpuDelta(prev, prev, 1); ok {
		t.Fatal("zero delta must not produce a value")
	}
}

func TestCollectorCPUResetRebaselines(t *testing.T) {
	dir := setRoots(t)
	writeFile(t, dir+"/proc/stat", "cpu  100 0 50 800 0 0 0 0 0 0\ncpu0 100 0 50 800 0 0 0 0 0 0\nprocs_running 1\nprocs_blocked 0\n")
	c := newFastCollector()
	c.prime()
	// advance
	writeFile(t, dir+"/proc/stat", "cpu  150 0 70 880 0 0 0 0 0 0\ncpu0 150 0 70 880 0 0 0 0 0 0\nprocs_running 1\nprocs_blocked 0\n")
	f := c.collect()
	if f.CPU == nil || math.Abs(f.CPU.Pct-(100-80.0/150*100)) > 0.01 {
		t.Fatalf("cpu = %+v", f.CPU)
	}
	// reset: smaller counters -> no cpu this beat, but the next one works again
	writeFile(t, dir+"/proc/stat", "cpu  10 0 5 80 0 0 0 0 0 0\ncpu0 10 0 5 80 0 0 0 0 0 0\n")
	if f := c.collect(); f.CPU != nil {
		t.Fatalf("reset beat should have no cpu, got %+v", f.CPU)
	}
	writeFile(t, dir+"/proc/stat", "cpu  20 0 10 170 0 0 0 0 0 0\ncpu0 20 0 10 170 0 0 0 0 0 0\n")
	if f := c.collect(); f.CPU == nil || math.Abs(f.CPU.Idle-90.0/105*100) > 0.01 {
		t.Fatalf("after reset cpu = %+v", f.CPU)
	}
}

func TestParseLoadavg(t *testing.T) {
	l, threads, ok2, ok := parseLoadavg([]byte("0.42 0.51 0.60 2/180 12345\n"))
	if !ok || l != [3]float64{0.42, 0.51, 0.6} || !ok2 || threads != 180 {
		t.Fatalf("%v %v %v %v", l, threads, ok2, ok)
	}
	for _, bad := range []string{"", "a b c", "1 2", "0.1 0.2 x 1/2 3"} {
		if _, _, _, ok := parseLoadavg([]byte(bad)); ok {
			t.Errorf("%q should not parse", bad)
		}
	}
}

func TestParsePSI(t *testing.T) {
	in := "some avg10=3.10 avg60=2.00 avg300=1.50 total=12345\nfull avg10=0.50 avg60=0.25 avg300=0.10 total=99\n"
	l, ok := parsePSI([]byte(in), true)
	if !ok || l.Some10 != 3.1 || l.Some60 != 2 || l.Some300 != 1.5 {
		t.Fatalf("some: %+v", l)
	}
	if l.Full10 == nil || *l.Full10 != 0.5 || *l.Full60 != 0.25 || *l.Full300 != 0.1 {
		t.Fatalf("full: %+v", l)
	}
	// cpu has no "full" in the contract
	l, _ = parsePSI([]byte(in), false)
	if l.Full10 != nil {
		t.Error("full must be omitted when not wanted")
	}
	// some only (old kernels' cpu file)
	l, ok = parsePSI([]byte("some avg10=0.00 avg60=0.00 avg300=0.00 total=0\n"), true)
	if !ok || l.Full10 != nil {
		t.Errorf("some-only: %+v ok=%v", l, ok)
	}
	for _, bad := range []string{"", "some avg10=x avg60=1 avg300=1\n", "full avg10=1 avg60=1 avg300=1\n", "some avg10=1\n"} {
		if _, ok := parsePSI([]byte(bad), true); ok {
			t.Errorf("%q should not parse", bad)
		}
	}
}

func TestPSIMissingFilesAreOmitted(t *testing.T) {
	dir := setRoots(t)
	// only memory pressure exists
	writeFile(t, dir+"/proc/pressure/memory",
		"some avg10=1.00 avg60=2.00 avg300=3.00 total=1\nfull avg10=0.10 avg60=0.20 avg300=0.30 total=1\n")
	f := newFastCollector().collect()
	if f.PSI == nil || f.PSI.CPU != nil || f.PSI.IO != nil || f.PSI.Mem == nil || f.PSI.Mem.Some60 != 2 {
		t.Fatalf("psi = %+v", f.PSI)
	}
	// nothing at all (kernel without CONFIG_PSI)
	dir2 := setRoots(t)
	_ = dir2
	if f := newFastCollector().collect(); f.PSI != nil {
		t.Fatalf("psi should be nil, got %+v", f.PSI)
	}
}

const meminfoSample = `MemTotal:       16384000 kB
MemFree:         1000000 kB
MemAvailable:    9000000 kB
Buffers:          200000 kB
Cached:          3000000 kB
SwapTotal:       2048000 kB
SwapFree:        1048000 kB
HugePages_Total:       0
`

func TestParseMeminfo(t *testing.T) {
	m, ok := parseMeminfo([]byte(meminfoSample))
	if !ok {
		t.Fatal("not ok")
	}
	if m.Total != 16384000*1024 || m.Available != 9000000*1024 || m.Used != (16384000-9000000)*1024 ||
		m.Buffers != 200000*1024 || m.Cached != 3000000*1024 ||
		m.SwapTotal != 2048000*1024 || m.SwapUsed != 1000000*1024 {
		t.Fatalf("%+v", m)
	}
}

func TestParseMeminfoNoAvailableAndOddValues(t *testing.T) {
	// no MemAvailable: estimate free+buffers+cached
	m, ok := parseMeminfo([]byte("MemTotal: 1000 kB\nMemFree: 100 kB\nBuffers: 50 kB\nCached: 150 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n"))
	if !ok || m.Available != 300*1024 || m.Used != 700*1024 || m.SwapTotal != 0 {
		t.Fatalf("%+v ok=%v", m, ok)
	}
	// available > total and swapfree > swaptotal are clamped, never underflow
	m, _ = parseMeminfo([]byte("MemTotal: 100 kB\nMemAvailable: 500 kB\nSwapTotal: 10 kB\nSwapFree: 20 kB\n"))
	if m.Available != 100*1024 || m.Used != 0 || m.SwapUsed != 0 {
		t.Fatalf("%+v", m)
	}
	for _, bad := range []string{"", "MemFree: 5 kB\n", "MemTotal: lots kB\n", "\x00\x01\x02"} {
		if _, ok := parseMeminfo([]byte(bad)); ok {
			t.Errorf("%q should not parse", bad)
		}
	}
}

func TestParseVmstat(t *testing.T) {
	in := "nr_free_pages 123\npswpin 7\npswpout 9\npgfault 55\noom_kill 3\n"
	v, ok := parseVmstat([]byte(in))
	if !ok || v.Pswpin == nil || *v.Pswpin != 7 || *v.Pswpout != 9 || v.OOMKill == nil || *v.OOMKill != 3 {
		t.Fatalf("%+v", v)
	}
	// kernels < 4.13 have no oom_kill: nil, not zero
	v, ok = parseVmstat([]byte("pswpin 1\npswpout 2\n"))
	if !ok || v.OOMKill != nil {
		t.Fatalf("%+v", v)
	}
	for _, bad := range []string{"", "pswpin x\n", "\n\n\n"} {
		if _, ok := parseVmstat([]byte(bad)); ok {
			t.Errorf("%q should not parse", bad)
		}
	}
}

func TestFastCollectorOmitsMissingFiles(t *testing.T) {
	setRoots(t) // empty fixture: nothing exists
	f := newFastCollector().collect()
	if f.CPU != nil || f.Load != nil || f.PSI != nil || f.Procs != nil || f.Mem != nil ||
		f.VM != nil || f.Net != nil || f.Disk != nil {
		t.Fatalf("everything should be omitted: %+v", f)
	}
}
