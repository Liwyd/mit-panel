package main

// CPU, load, pressure (PSI), process counters, memory and vmstat.

// cpuTimes holds the aggregate "cpu" line of /proc/stat in USER_HZ ticks.
type cpuTimes struct {
	user, nice, system, idle, iowait, irq, softirq, steal uint64
}

func (c cpuTimes) total() uint64 {
	// guest/guest_nice are already included in user/nice, so they are left out.
	return c.user + c.nice + c.system + c.idle + c.iowait + c.irq + c.softirq + c.steal
}

type statInfo struct {
	cpu       cpuTimes
	haveCPU   bool
	cores     int
	running   uint64
	blocked   uint64
	haveProcs bool
}

// parseProcStat reads the aggregate cpu line, the per-cpu line count and the
// procs_running / procs_blocked counters.
func parseProcStat(b []byte) (statInfo, bool) {
	var s statInfo
	var gotRun, gotBlk bool
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		switch {
		case hasPrefixB(line, "cpu "):
			tok, r := nextToken(line) // "cpu"
			_ = tok
			var v [8]uint64
			good := true
			for i := 0; i < 8; i++ {
				var t []byte
				t, r = nextToken(r)
				if len(t) == 0 {
					// Old kernels have fewer columns; missing ones stay zero,
					// but the first four are mandatory.
					if i < 4 {
						good = false
					}
					break
				}
				n, ok := atou(t)
				if !ok {
					good = false
					break
				}
				v[i] = n
			}
			if good {
				s.cpu = cpuTimes{v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7]}
				s.haveCPU = true
			}
		case hasPrefixB(line, "cpu") && len(line) > 3 && line[3] >= '0' && line[3] <= '9':
			s.cores++
		case hasPrefixB(line, "procs_running "):
			if n, ok := atou(trimTok(line[len("procs_running "):])); ok {
				s.running, gotRun = n, true
			}
		case hasPrefixB(line, "procs_blocked "):
			if n, ok := atou(trimTok(line[len("procs_blocked "):])); ok {
				s.blocked, gotBlk = n, true
			}
		}
	}
	s.haveProcs = gotRun && gotBlk
	return s, s.haveCPU
}

func trimTok(b []byte) []byte {
	t, _ := nextToken(b)
	return t
}

type cpuInfo struct {
	Pct     float64 `json:"pct"`
	User    float64 `json:"user"`
	System  float64 `json:"system"`
	IOWait  float64 `json:"iowait"`
	Steal   float64 `json:"steal"`
	SoftIRQ float64 `json:"softirq"`
	Idle    float64 `json:"idle"`
	Cores   int     `json:"cores"`
}

// cpuDelta turns two cumulative samples into percentages of the interval.
// It returns false when the counters went backwards (reset / wrap) or no time
// passed, in which case the caller just takes cur as the new baseline.
// pct = 100 - idle - iowait (v1 parity); user includes nice, system includes irq.
func cpuDelta(prev, cur cpuTimes, cores int) (cpuInfo, bool) {
	if cur.user < prev.user || cur.nice < prev.nice || cur.system < prev.system ||
		cur.idle < prev.idle || cur.iowait < prev.iowait || cur.irq < prev.irq ||
		cur.softirq < prev.softirq || cur.steal < prev.steal {
		return cpuInfo{}, false
	}
	dt := cur.total() - prev.total()
	if dt == 0 {
		return cpuInfo{}, false
	}
	t := float64(dt)
	pc := func(d uint64) float64 { return float64(d) / t * 100 }
	idle := pc(cur.idle - prev.idle)
	iow := pc(cur.iowait - prev.iowait)
	return cpuInfo{
		Pct:     round2(clampPct(100 - idle - iow)),
		User:    round2(clampPct(pc((cur.user - prev.user) + (cur.nice - prev.nice)))),
		System:  round2(clampPct(pc((cur.system - prev.system) + (cur.irq - prev.irq)))),
		IOWait:  round2(clampPct(iow)),
		Steal:   round2(clampPct(pc(cur.steal - prev.steal))),
		SoftIRQ: round2(clampPct(pc(cur.softirq - prev.softirq))),
		Idle:    round2(clampPct(idle)),
		Cores:   cores,
	}, true
}

// parseLoadavg parses "0.42 0.51 0.60 2/180 12345".
func parseLoadavg(b []byte) (load [3]float64, threads uint64, haveThreads, ok bool) {
	r := b
	for i := 0; i < 3; i++ {
		var t []byte
		t, r = nextToken(r)
		v, good := atof(t)
		if !good {
			return load, 0, false, false
		}
		load[i] = round2(v)
	}
	t, _ := nextToken(r)
	for i := 0; i < len(t); i++ {
		if t[i] == '/' {
			if n, good := atou(t[i+1:]); good {
				threads, haveThreads = n, true
			}
			break
		}
	}
	return load, threads, haveThreads, true
}

type psiLine struct {
	Some10  float64  `json:"some10"`
	Some60  float64  `json:"some60"`
	Some300 float64  `json:"some300"`
	Full10  *float64 `json:"full10,omitempty"`
	Full60  *float64 `json:"full60,omitempty"`
	Full300 *float64 `json:"full300,omitempty"`
}

type psiInfo struct {
	CPU *psiLine `json:"cpu,omitempty"`
	Mem *psiLine `json:"mem,omitempty"`
	IO  *psiLine `json:"io,omitempty"`
}

// parsePSI parses a /proc/pressure/* file. The "some" line is required; the
// "full" line is only reported when wantFull is set and present.
func parsePSI(b []byte, wantFull bool) (psiLine, bool) {
	var out psiLine
	haveSome := false
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		kind, r := nextToken(line)
		isSome := string(kind) == "some"
		isFull := string(kind) == "full"
		if !isSome && !isFull {
			continue
		}
		var a10, a60, a300 float64
		var g10, g60, g300 bool
		for {
			var t []byte
			t, r = nextToken(r)
			if len(t) == 0 {
				break
			}
			switch {
			case hasPrefixB(t, "avg10="):
				a10, g10 = atof(t[6:])
			case hasPrefixB(t, "avg60="):
				a60, g60 = atof(t[6:])
			case hasPrefixB(t, "avg300="):
				a300, g300 = atof(t[7:])
			}
		}
		if !(g10 && g60 && g300) {
			continue
		}
		if isSome {
			out.Some10, out.Some60, out.Some300 = round2(a10), round2(a60), round2(a300)
			haveSome = true
		} else if wantFull {
			out.Full10, out.Full60, out.Full300 = ptr(round2(a10)), ptr(round2(a60)), ptr(round2(a300))
		}
	}
	return out, haveSome
}

type memInfo struct {
	Total     uint64 `json:"total"`
	Available uint64 `json:"available"`
	Used      uint64 `json:"used"`
	Buffers   uint64 `json:"buffers"`
	Cached    uint64 `json:"cached"`
	SwapTotal uint64 `json:"swap_total"`
	SwapUsed  uint64 `json:"swap_used"`
}

// parseMeminfo returns byte values. used = total - available (v1 parity); when
// MemAvailable is missing (kernels < 3.14) it is estimated as free+buffers+cached.
func parseMeminfo(b []byte) (memInfo, bool) {
	var total, avail, free, buffers, cached, swapTotal, swapFree uint64
	var haveTotal, haveAvail bool
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		colon := -1
		for i := 0; i < len(line); i++ {
			if line[i] == ':' {
				colon = i
				break
			}
		}
		if colon <= 0 {
			continue
		}
		v, ok := atou(trimTok(line[colon+1:]))
		if !ok {
			continue
		}
		v *= 1024 // meminfo is in kB
		switch string(line[:colon]) {
		case "MemTotal":
			total, haveTotal = v, true
		case "MemAvailable":
			avail, haveAvail = v, true
		case "MemFree":
			free = v
		case "Buffers":
			buffers = v
		case "Cached":
			cached = v
		case "SwapTotal":
			swapTotal = v
		case "SwapFree":
			swapFree = v
		}
	}
	if !haveTotal {
		return memInfo{}, false
	}
	if !haveAvail {
		avail = free + buffers + cached
	}
	if avail > total {
		avail = total
	}
	if swapFree > swapTotal {
		swapFree = swapTotal
	}
	return memInfo{
		Total:     total,
		Available: avail,
		Used:      total - avail,
		Buffers:   buffers,
		Cached:    cached,
		SwapTotal: swapTotal,
		SwapUsed:  swapTotal - swapFree,
	}, true
}

type vmInfo struct {
	Pswpin  *uint64 `json:"pswpin,omitempty"`
	Pswpout *uint64 `json:"pswpout,omitempty"`
	OOMKill *uint64 `json:"oom_kill,omitempty"`
}

// parseVmstat extracts the raw cumulative counters. A counter the kernel does
// not expose (oom_kill needs 4.13+) is left nil rather than reported as zero.
func parseVmstat(b []byte) (vmInfo, bool) {
	var v vmInfo
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		if len(line) < 6 || line[0] != 'p' && line[0] != 'o' {
			continue
		}
		name, r := nextToken(line)
		switch string(name) {
		case "pswpin", "pswpout", "oom_kill":
		default:
			continue
		}
		n, ok := atou(trimTok(r))
		if !ok {
			continue
		}
		switch string(name) {
		case "pswpin":
			v.Pswpin = ptr(n)
		case "pswpout":
			v.Pswpout = ptr(n)
		case "oom_kill":
			v.OOMKill = ptr(n)
		}
	}
	return v, v.Pswpin != nil || v.Pswpout != nil || v.OOMKill != nil
}
