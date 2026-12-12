package main

import (
	"strconv"
	"syscall"
	"time"
)

// Network counters: /proc/net/dev, snmp, netstat, TIME_WAIT, conntrack, softnet.

const maxIfaces = 64

type ifaceInfo struct {
	Name      string `json:"name"`
	RxBytes   uint64 `json:"rx_bytes"`
	TxBytes   uint64 `json:"tx_bytes"`
	RxPackets uint64 `json:"rx_packets"`
	TxPackets uint64 `json:"tx_packets"`
	RxErrs    uint64 `json:"rx_errs"`
	TxErrs    uint64 `json:"tx_errs"`
	RxDrop    uint64 `json:"rx_drop"`
	TxDrop    uint64 `json:"tx_drop"`
	Up        *bool  `json:"up,omitempty"`
	SpeedMbps *int   `json:"speed_mbps,omitempty"`
	MTU       *int   `json:"mtu,omitempty"`
}

// skipIface reports interfaces that are container/VM plumbing or loopback.
// tun*/wg*/tailscale* are deliberately kept.
func skipIface(name string) bool {
	switch {
	case name == "lo":
		return true
	case len(name) >= 4 && name[:4] == "veth":
		return true
	case len(name) >= 6 && name[:6] == "docker":
		return true
	case len(name) >= 3 && name[:3] == "br-":
		return true
	case len(name) >= 5 && name[:5] == "virbr":
		return true
	}
	return false
}

// parseNetDev parses /proc/net/dev into raw cumulative counters (the backend
// computes rates and treats a decrease as a reset). dst is reused.
func parseNetDev(b []byte, dst []ifaceInfo) []ifaceInfo {
	dst = dst[:0]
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
		if colon < 0 {
			continue // header lines
		}
		nb := line[:colon]
		for len(nb) > 0 && nb[0] == ' ' {
			nb = nb[1:]
		}
		if len(nb) == 0 || skipIface(string(nb)) {
			continue
		}
		var v [12]uint64
		r := line[colon+1:]
		good := true
		for i := 0; i < 12; i++ {
			var t []byte
			t, r = nextToken(r)
			n, ok := atou(t)
			if !ok {
				good = false
				break
			}
			v[i] = n
		}
		if !good {
			continue
		}
		dst = append(dst, ifaceInfo{
			Name:      string(nb),
			RxBytes:   v[0],
			RxPackets: v[1],
			RxErrs:    v[2],
			RxDrop:    v[3],
			TxBytes:   v[8],
			TxPackets: v[9],
			TxErrs:    v[10],
			TxDrop:    v[11],
		})
		if len(dst) >= maxIfaces {
			break
		}
	}
	return dst
}

type tcpInfo struct {
	RetransSegs     *uint64 `json:"retrans_segs,omitempty"`
	OutSegs         *uint64 `json:"out_segs,omitempty"`
	InSegs          *uint64 `json:"in_segs,omitempty"`
	AttemptFails    *uint64 `json:"attempt_fails,omitempty"`
	EstabResets     *uint64 `json:"estab_resets,omitempty"`
	ListenOverflows *uint64 `json:"listen_overflows,omitempty"`
	ListenDrops     *uint64 `json:"listen_drops,omitempty"`
	Timeouts        *uint64 `json:"timeouts,omitempty"`
	CurrEstab       *uint64 `json:"curr_estab,omitempty"`
	TimeWait        *uint64 `json:"time_wait,omitempty"`
}

// walkPairedTable walks /proc/net/snmp-style files: a header line "Tcp: A B C"
// followed by a value line "Tcp: 1 2 3". fn is called for each column of the
// section with the given prefix (e.g. "Tcp:"). Returns false if the section is
// absent or malformed.
func walkPairedTable(b []byte, prefix string, fn func(name []byte, v uint64)) bool {
	var header []byte
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			return false
		}
		b = rest
		if !hasPrefixB(line, prefix) || len(line) <= len(prefix) || !isSpace(line[len(prefix)]) {
			continue
		}
		if header == nil {
			header = line[len(prefix):]
			continue
		}
		vals := line[len(prefix):]
		h := header
		for {
			var name, val []byte
			name, h = nextToken(h)
			val, vals = nextToken(vals)
			if len(name) == 0 || len(val) == 0 {
				break
			}
			if n, ok := atou(val); ok {
				fn(name, n)
			}
		}
		return true
	}
}

// parseSnmpTCP fills the Tcp: counters of /proc/net/snmp.
func parseSnmpTCP(b []byte, t *tcpInfo) bool {
	return walkPairedTable(b, "Tcp:", func(name []byte, v uint64) {
		switch string(name) {
		case "RetransSegs":
			t.RetransSegs = ptr(v)
		case "OutSegs":
			t.OutSegs = ptr(v)
		case "InSegs":
			t.InSegs = ptr(v)
		case "AttemptFails":
			t.AttemptFails = ptr(v)
		case "EstabResets":
			t.EstabResets = ptr(v)
		case "CurrEstab":
			t.CurrEstab = ptr(v)
		}
	})
}

// parseNetstatTCPExt fills the TcpExt: counters of /proc/net/netstat.
func parseNetstatTCPExt(b []byte, t *tcpInfo) bool {
	return walkPairedTable(b, "TcpExt:", func(name []byte, v uint64) {
		switch string(name) {
		case "ListenOverflows":
			t.ListenOverflows = ptr(v)
		case "ListenDrops":
			t.ListenDrops = ptr(v)
		case "TCPTimeouts":
			t.Timeouts = ptr(v)
		}
	})
}

type conntrackInfo struct {
	Count uint64 `json:"count"`
	Max   uint64 `json:"max"`
}

type softnetInfo struct {
	Dropped     uint64 `json:"dropped"`
	TimeSqueeze uint64 `json:"time_squeeze"`
}

// parseSoftnet sums the hex "dropped" (column 2) and "time_squeeze" (column 3)
// over all CPUs of /proc/net/softnet_stat.
func parseSoftnet(b []byte) (softnetInfo, bool) {
	var s softnetInfo
	gotAny := false
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		_, r := nextToken(line) // processed
		d, r := nextToken(r)
		sq, _ := nextToken(r)
		dv, ok1 := atouHex(d)
		sv, ok2 := atouHex(sq)
		if !ok1 || !ok2 {
			continue
		}
		s.Dropped += dv
		s.TimeSqueeze += sv
		gotAny = true
	}
	return s, gotAny
}

// countTimeWait streams a /proc/net/tcp{,6} table and counts rows in state 06
// (TIME_WAIT). At most limit bytes are read; truncated reports that the file
// was longer, in which case the count is only a lower bound.
func countTimeWait(path string, buf []byte, limit int) (n uint64, truncated bool, err error) {
	fd, err := openRO(path)
	if err != nil {
		return 0, false, err
	}
	defer syscall.Close(fd)
	total := 0
	carry := 0 // bytes of a partial line kept at buf[:carry]
	first := true
	for {
		if carry == len(buf) { // pathological line longer than the buffer
			carry = 0
		}
		m, rerr := syscall.Read(fd, buf[carry:])
		if rerr != nil {
			if rerr == syscall.EINTR {
				continue
			}
			return n, false, rerr
		}
		if m == 0 {
			if carry > 0 {
				n += timeWaitLine(buf[:carry], &first)
			}
			return n, false, nil
		}
		total += m
		data := buf[:carry+m]
		start := 0
		for {
			i := -1
			for j := start; j < len(data); j++ {
				if data[j] == '\n' {
					i = j
					break
				}
			}
			if i < 0 {
				break
			}
			n += timeWaitLine(data[start:i], &first)
			start = i + 1
		}
		carry = copy(buf, data[start:])
		if total >= limit {
			return n, true, nil
		}
	}
}

// timeWaitLine returns 1 when a table row is in state 06. The first line of
// the file (the column header) is skipped.
func timeWaitLine(line []byte, first *bool) uint64 {
	if *first {
		*first = false
		return 0
	}
	r := line
	var t []byte
	for i := 0; i < 4; i++ { // sl local rem st
		t, r = nextToken(r)
	}
	if len(t) == 2 && t[0] == '0' && t[1] == '6' {
		return 1
	}
	return 0
}

// parseSockstatTW reads the cheap O(1) TIME_WAIT figure ("TCP: ... tw N ...").
func parseSockstatTW(b []byte) (uint64, bool) {
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			return 0, false
		}
		b = rest
		if !hasPrefixB(line, "TCP:") {
			continue
		}
		r := line[4:]
		for {
			var k, v []byte
			k, r = nextToken(r)
			if len(k) == 0 {
				return 0, false
			}
			v, r = nextToken(r)
			if string(k) == "tw" {
				return atou(v)
			}
		}
	}
}

type netInfo struct {
	Ifaces    []ifaceInfo    `json:"ifaces,omitempty"`
	TCP       *tcpInfo       `json:"tcp,omitempty"`
	Conntrack *conntrackInfo `json:"conntrack,omitempty"`
	Softnet   *softnetInfo   `json:"softnet,omitempty"`
}

// ifaceAttrs caches the slow-changing sysfs attributes of an interface.
type ifaceAttrs struct {
	mtu     *int
	speed   *int
	readAt  time.Time
	checked bool
}

const (
	maxTimeWaitScan = 2 << 20 // per table
	ifaceAttrTTL    = 60 * time.Second
)

func (c *fastCollector) collectNet() *netInfo {
	n := &netInfo{}
	gotAny := false

	if b, err := c.rd.read(c.p.netDev); err == nil {
		c.ifaces = parseNetDev(b, c.ifaces)
		c.fillIfaceAttrs(c.ifaces)
		// The slice is reused between beats; hand out a copy so the caller can
		// hold on to the section safely.
		n.Ifaces = append([]ifaceInfo(nil), c.ifaces...)
		gotAny = true
	}

	var t tcpInfo
	gotTCP := false
	if b, err := c.rd.read(c.p.snmp); err == nil && parseSnmpTCP(b, &t) {
		gotTCP = true
	}
	if b, err := c.rd.read(c.p.netstat); err == nil && parseNetstatTCPExt(b, &t) {
		gotTCP = true
	}
	if tw, ok := c.timeWait(); ok {
		t.TimeWait = ptr(tw)
		gotTCP = true
	}
	if gotTCP {
		n.TCP = &t
		gotAny = true
	}

	if cnt, ok := c.readUint(c.p.ctCount); ok {
		if mx, ok := c.readUint(c.p.ctMax); ok {
			n.Conntrack = &conntrackInfo{Count: cnt, Max: mx}
			gotAny = true
		}
	}
	if b, err := c.rd.read(c.p.softnet); err == nil {
		if s, ok := parseSoftnet(b); ok {
			n.Softnet = &s
			gotAny = true
		}
	}
	if !gotAny {
		return nil
	}
	return n
}

func (c *fastCollector) readUint(path string) (uint64, bool) {
	b, err := c.rd.readMax(path, 64)
	if err != nil {
		return 0, false
	}
	return atou(trimTok(b))
}

// timeWait counts TIME_WAIT sockets from /proc/net/tcp and tcp6 with a bounded
// read. If either table is larger than the bound the count would be a lower
// bound only, so the O(1) /proc/net/sockstat figure is used instead.
func (c *fastCollector) timeWait() (uint64, bool) {
	if c.twBuf == nil {
		c.twBuf = make([]byte, 32<<10)
	}
	var total uint64
	got, truncated := false, false
	for _, p := range [2]string{c.p.tcp, c.p.tcp6} {
		n, tr, err := countTimeWait(p, c.twBuf, maxTimeWaitScan)
		if err != nil {
			continue
		}
		got = true
		total += n
		if tr {
			truncated = true
		}
	}
	if truncated || !got {
		if b, err := c.rd.read(c.p.sockstat); err == nil {
			if tw, ok := parseSockstatTW(b); ok {
				return tw, true
			}
		}
		if truncated {
			return 0, false
		}
	}
	return total, got
}

func (c *fastCollector) fillIfaceAttrs(list []ifaceInfo) {
	now := time.Now()
	if c.attrs == nil {
		c.attrs = make(map[string]*ifaceAttrs)
	}
	for i := range list {
		it := &list[i]
		base := c.p.sysNet + "/" + it.Name + "/"
		if st, ok := c.rd.readTrim(base + "operstate"); ok {
			switch st {
			case "up", "unknown":
				// tun/wg/tailscale devices report "unknown" while working.
				it.Up = ptr(true)
			default:
				it.Up = ptr(false)
			}
		}
		a := c.attrs[it.Name]
		if a == nil {
			a = &ifaceAttrs{}
			c.attrs[it.Name] = a
		}
		if !a.checked || now.Sub(a.readAt) >= ifaceAttrTTL {
			a.checked, a.readAt = true, now
			a.mtu, a.speed = nil, nil
			if s, ok := c.rd.readTrim(base + "mtu"); ok {
				if v, err := strconv.Atoi(s); err == nil && v > 0 {
					a.mtu = ptr(v)
				}
			}
			if s, ok := c.rd.readTrim(base + "speed"); ok {
				// Virtual NICs report -1 (or EINVAL): that is "unknown".
				if v, err := strconv.Atoi(s); err == nil && v > 0 {
					a.speed = ptr(v)
				}
			}
		}
		it.MTU, it.SpeedMbps = a.mtu, a.speed
	}
	if len(c.attrs) > 4*maxIfaces { // interfaces come and go; drop stale entries
		for k := range c.attrs {
			delete(c.attrs, k)
		}
	}
}
