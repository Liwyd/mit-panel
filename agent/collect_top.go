package main

import (
	"os"
	"sort"
	"time"
)

// Top processes. Only /proc/<pid>/stat (all pids) and, for the few finalists,
// /proc/<pid>/comm and /proc/<pid>/cgroup are read. cmdline and environ are
// never opened: they routinely contain credentials.

const (
	topPerRank = 15
	// clockTicks is USER_HZ. It is 100 on every Linux ABI the agent targets
	// (getting it from sysconf would need cgo).
	clockTicks = 100
)

type procEntry struct {
	PID       int      `json:"pid"`
	Name      string   `json:"name"`
	CPUPct    *float64 `json:"cpu_pct,omitempty"`
	RSS       uint64   `json:"rss"`
	UptimeS   int64    `json:"uptime_s"`
	Container string   `json:"container,omitempty"`
}

type topSection struct {
	Processes []procEntry `json:"processes"`
}

type procTicks struct {
	ticks, start uint64
}

type procCand struct {
	pid          int
	ticks, start uint64
	rss          uint64
	cpu          float64
	haveCPU      bool
}

type topScanner struct {
	rd       fileReader
	pageSize uint64

	prev, cur  map[int]procTicks
	prevAt     time.Time
	prevUptime float64
	havePrev   bool

	cands []procCand
	// containerName resolves a full docker container id to its name ("" if
	// unknown). May be nil.
	containerName func(id string) string
}

func newTopScanner(containerName func(string) string) *topScanner {
	return &topScanner{
		pageSize:      uint64(os.Getpagesize()),
		prev:          map[int]procTicks{},
		cur:           map[int]procTicks{},
		containerName: containerName,
	}
}

// parseProcStatLine extracts utime+stime, starttime and rss (pages) from a
// /proc/<pid>/stat line. The command name is in parentheses and may itself
// contain spaces and parentheses, so everything is located relative to the
// LAST ')'.
func parseProcStatLine(b []byte) (ticks, start, rssPages uint64, ok bool) {
	i := len(b) - 1
	for i >= 0 && b[i] != ')' {
		i--
	}
	if i < 0 {
		return 0, 0, 0, false
	}
	r := b[i+1:]
	var utime, stime uint64
	// tokens after ')' : 0=state ... 11=utime 12=stime ... 19=starttime ... 21=rss
	for idx := 0; idx <= 21; idx++ {
		var t []byte
		t, r = nextToken(r)
		if len(t) == 0 {
			return 0, 0, 0, false
		}
		switch idx {
		case 11:
			if utime, ok = atou(t); !ok {
				return 0, 0, 0, false
			}
		case 12:
			if stime, ok = atou(t); !ok {
				return 0, 0, 0, false
			}
		case 19:
			if start, ok = atou(t); !ok {
				return 0, 0, 0, false
			}
		case 21:
			// rss may be -1 on some odd kernels for zombies; treat as 0.
			if n, good := atou(t); good {
				rssPages = n
			}
		}
	}
	return utime + stime, start, rssPages, true
}

// dockerIDFromCgroup returns the 64-hex container id of a cgroup file that
// belongs to docker (".../docker/<id>" cgroup v1, ".../docker-<id>.scope" v2).
func dockerIDFromCgroup(b []byte) string {
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			return ""
		}
		b = rest
		if !containsSub(line, "docker") {
			continue
		}
		run := 0
		for i := 0; i <= len(line); i++ {
			if i < len(line) && isHex(line[i]) {
				run++
				continue
			}
			if run == 64 {
				return string(line[i-64 : i])
			}
			run = 0
		}
	}
}

func isHex(c byte) bool {
	return c >= '0' && c <= '9' || c >= 'a' && c <= 'f'
}

func containsSub(b []byte, sub string) bool {
	n := len(sub)
	for i := 0; i+n <= len(b); i++ {
		if string(b[i:i+n]) == sub {
			return true
		}
	}
	return false
}

// scan walks /proc once. When a previous scan exists, CPU% is the
// utime+stime delta over the wall time between the scans, in percent of ONE
// core (100 = one core fully busy, like top). emit=false only refreshes the
// baseline.
func (t *topScanner) scan(emit bool) *topSection {
	uptimeNow := 0.0
	if b, err := t.rd.readMax(procRoot+"/uptime", 256); err == nil {
		uptimeNow, _ = atof(trimTok(b))
	}
	now := nowFn()
	elapsed := now.Sub(t.prevAt).Seconds()

	f, err := os.Open(procRoot)
	if err != nil {
		return nil
	}
	names, _ := f.Readdirnames(-1)
	f.Close()

	t.cur, t.prev = t.prev, t.cur
	for k := range t.cur { // t.cur is now the stale map; reuse it
		delete(t.cur, k)
	}
	// After the swap: t.prev holds the previous scan's data, t.cur is empty.
	prevMap := t.prev
	t.cands = t.cands[:0]

	for _, n := range names {
		pid, ok := atoi([]byte(n))
		if !ok || pid <= 0 {
			continue
		}
		b, err := t.rd.readMax(procRoot+"/"+n+"/stat", 4096)
		if err != nil {
			continue // exited meanwhile
		}
		ticks, start, rssPages, ok := parseProcStatLine(b)
		if !ok {
			continue
		}
		t.cur[pid] = procTicks{ticks: ticks, start: start}
		c := procCand{pid: pid, ticks: ticks, start: start, rss: rssPages * t.pageSize}
		if t.havePrev && elapsed > 0 {
			if p, seen := prevMap[pid]; seen && p.start == start {
				if ticks >= p.ticks {
					c.cpu = float64(ticks-p.ticks) / clockTicks / elapsed * 100
					c.haveCPU = true
				}
			} else if !seen && float64(start)/clockTicks >= t.prevUptime-0.5 {
				// Born since the last scan: everything it used is in this window.
				c.cpu = float64(ticks) / clockTicks / elapsed * 100
				c.haveCPU = true
			}
		}
		t.cands = append(t.cands, c)
	}
	t.prevAt, t.prevUptime, t.havePrev = now, uptimeNow, true
	if !emit {
		return nil
	}
	return t.build(uptimeNow)
}

func (t *topScanner) build(uptimeNow float64) *topSection {
	cands := t.cands
	selected := make(map[int]bool, 2*topPerRank)

	sort.Slice(cands, func(i, j int) bool { return cands[i].cpu > cands[j].cpu })
	taken := 0
	for _, c := range cands {
		if taken >= topPerRank || !c.haveCPU || c.cpu <= 0 {
			break
		}
		selected[c.pid] = true
		taken++
	}
	sort.Slice(cands, func(i, j int) bool { return cands[i].rss > cands[j].rss })
	taken = 0
	for _, c := range cands {
		if taken >= topPerRank || c.rss == 0 {
			break
		}
		selected[c.pid] = true
		taken++
	}

	out := &topSection{Processes: make([]procEntry, 0, len(selected))}
	for _, c := range cands {
		if !selected[c.pid] {
			continue
		}
		name, ok := t.readComm(c.pid)
		if !ok {
			continue // gone
		}
		e := procEntry{PID: c.pid, Name: name, RSS: c.rss}
		if c.haveCPU {
			e.CPUPct = ptr(round2(c.cpu))
		}
		if up := uptimeNow - float64(c.start)/clockTicks; up > 0 {
			e.UptimeS = int64(up)
		}
		if t.containerName != nil {
			if b, err := t.rd.readMax(procRoot+"/"+itoa(c.pid)+"/cgroup", 4096); err == nil {
				if id := dockerIDFromCgroup(b); id != "" {
					e.Container = t.containerName(id)
				}
			}
		}
		out.Processes = append(out.Processes, e)
	}
	sort.Slice(out.Processes, func(i, j int) bool {
		a, b := out.Processes[i], out.Processes[j]
		ac, bc := 0.0, 0.0
		if a.CPUPct != nil {
			ac = *a.CPUPct
		}
		if b.CPUPct != nil {
			bc = *b.CPUPct
		}
		if ac != bc {
			return ac > bc
		}
		if a.RSS != b.RSS {
			return a.RSS > b.RSS
		}
		return a.PID < b.PID
	})
	return out
}

// readComm reads ONLY /proc/<pid>/comm (the kernel's 15-char task name).
func (t *topScanner) readComm(pid int) (string, bool) {
	b, err := t.rd.readMax(procRoot+"/"+itoa(pid)+"/comm", 64)
	if err != nil {
		return "", false
	}
	for len(b) > 0 && (b[len(b)-1] == '\n' || b[len(b)-1] == 0) {
		b = b[:len(b)-1]
	}
	if len(b) == 0 {
		return "", false
	}
	return string(b), true
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	var buf [20]byte
	i := len(buf)
	neg := n < 0
	if neg {
		n = -n
	}
	for n > 0 {
		i--
		buf[i] = byte('0' + n%10)
		n /= 10
	}
	if neg {
		i--
		buf[i] = '-'
	}
	return string(buf[i:])
}
