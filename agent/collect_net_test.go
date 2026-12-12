package main

import (
	"strings"
	"testing"
)

const netDevSample = `Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 5000 50 0 0 0 0 0 0 5000 50 0 0 0 0 0 0
  eth0: 1000000 2000 1 2 0 0 0 0 3000000 4000 3 4 0 0 0 0
veth1a2b3c: 10 1 0 0 0 0 0 0 10 1 0 0 0 0 0 0
docker0: 10 1 0 0 0 0 0 0 10 1 0 0 0 0 0 0
br-0123abcd: 10 1 0 0 0 0 0 0 10 1 0 0 0 0 0 0
virbr0: 10 1 0 0 0 0 0 0 10 1 0 0 0 0 0 0
wg0:123456789 100 0 0 0 0 0 0 987 9 0 0 0 0 0 0
tun0: 77 7 0 0 0 0 0 0 88 8 0 0 0 0 0 0
`

func TestParseNetDevFiltersAndCounters(t *testing.T) {
	got := parseNetDev([]byte(netDevSample), nil)
	var names []string
	for _, i := range got {
		names = append(names, i.Name)
	}
	if strings.Join(names, ",") != "eth0,wg0,tun0" {
		t.Fatalf("interfaces = %v (lo, veth*, docker*, br-*, virbr* must be skipped; wg/tun kept)", names)
	}
	e := got[0]
	if e.RxBytes != 1000000 || e.RxPackets != 2000 || e.RxErrs != 1 || e.RxDrop != 2 ||
		e.TxBytes != 3000000 || e.TxPackets != 4000 || e.TxErrs != 3 || e.TxDrop != 4 {
		t.Fatalf("eth0 = %+v", e)
	}
	// "wg0:123456789" (no space after the colon) must still parse
	if got[1].RxBytes != 123456789 || got[1].TxBytes != 987 {
		t.Fatalf("wg0 = %+v", got[1])
	}
}

// The agent reports raw cumulative counters: successive parses must show the
// raw growth (the backend turns it into rates) and a reset must be visible as a
// decrease, not hidden.
func TestParseNetDevCumulativeAndReset(t *testing.T) {
	mk := func(rx, tx int) []byte {
		return []byte("h1\nh2\n  eth0: " + itoa(rx) + " 10 0 0 0 0 0 0 " + itoa(tx) + " 10 0 0 0 0 0 0\n")
	}
	a := parseNetDev(mk(1000, 500), nil)
	b := parseNetDev(mk(4000, 900), nil)
	if b[0].RxBytes-a[0].RxBytes != 3000 || b[0].TxBytes-a[0].TxBytes != 400 {
		t.Fatalf("deltas: %+v -> %+v", a, b)
	}
	c := parseNetDev(mk(10, 5), nil)
	if c[0].RxBytes >= b[0].RxBytes {
		t.Fatalf("reset must show as a lower counter: %+v", c)
	}
}

func TestParseNetDevMalformed(t *testing.T) {
	for _, bad := range []string{"", "\n", "eth0 1 2 3\n", "eth0: x y z\n", "eth0: 1 2 3\n", ":\n", "\x00\xff:\x00\n"} {
		if got := parseNetDev([]byte(bad), nil); len(got) != 0 {
			t.Errorf("%q => %+v", bad, got)
		}
	}
	// at most maxIfaces
	var sb strings.Builder
	sb.WriteString("h\nh\n")
	for i := 0; i < 100; i++ {
		sb.WriteString("  x" + itoa(i) + ": 1 1 0 0 0 0 0 0 1 1 0 0 0 0 0 0\n")
	}
	if got := parseNetDev([]byte(sb.String()), nil); len(got) != maxIfaces {
		t.Errorf("len = %d, want cap %d", len(got), maxIfaces)
	}
}

const snmpSample = `Ip: Forwarding DefaultTTL InReceives
Ip: 1 64 999
Tcp: RtoAlgorithm RtoMin RtoMax MaxConn ActiveOpens PassiveOpens AttemptFails EstabResets CurrEstab InSegs OutSegs RetransSegs InErrs OutRsts InCsumErrors
Tcp: 1 200 120000 -1 10 20 7 8 128 5000 6000 90 0 5 0
Udp: InDatagrams NoPorts
Udp: 1 2
`

const netstatSample = `TcpExt: SyncookiesSent ListenOverflows ListenDrops TCPTimeouts TCPLossProbes
TcpExt: 0 11 12 13 14
IpExt: InNoRoutes InTruncatedPkts
IpExt: 1 2
`

func TestParseSnmpAndNetstat(t *testing.T) {
	var ti tcpInfo
	if !parseSnmpTCP([]byte(snmpSample), &ti) {
		t.Fatal("snmp not parsed")
	}
	if *ti.RetransSegs != 90 || *ti.OutSegs != 6000 || *ti.InSegs != 5000 || *ti.AttemptFails != 7 ||
		*ti.EstabResets != 8 || *ti.CurrEstab != 128 {
		t.Fatalf("%+v", ti)
	}
	if ti.ListenOverflows != nil {
		t.Fatal("netstat counters must stay nil until netstat is parsed")
	}
	if !parseNetstatTCPExt([]byte(netstatSample), &ti) {
		t.Fatal("netstat not parsed")
	}
	if *ti.ListenOverflows != 11 || *ti.ListenDrops != 12 || *ti.Timeouts != 13 {
		t.Fatalf("%+v", ti)
	}
}

func TestParseSnmpMalformed(t *testing.T) {
	var ti tcpInfo
	for _, bad := range []string{"", "Tcp:\n", "Tcp: A B\n", "Tcp: A B\nTcp: 1\n", "Udp: A\nUdp: 1\n", "garbage\n\x00"} {
		ti = tcpInfo{}
		parseSnmpTCP([]byte(bad), &ti) // must not panic
		if ti.RetransSegs != nil || ti.OutSegs != nil {
			t.Errorf("%q produced values: %+v", bad, ti)
		}
	}
	// header/value column mismatch: only the columns that line up are used
	ti = tcpInfo{}
	if !parseSnmpTCP([]byte("Tcp: InSegs OutSegs RetransSegs\nTcp: 1 2\n"), &ti) || *ti.InSegs != 1 || *ti.OutSegs != 2 || ti.RetransSegs != nil {
		t.Errorf("short value line: %+v", ti)
	}
}

func TestParseSoftnet(t *testing.T) {
	in := "0000f3a1 00000002 00000010 00000000\n00001000 0000000a 00000020 00000000\n"
	s, ok := parseSoftnet([]byte(in))
	if !ok || s.Dropped != 0xc || s.TimeSqueeze != 0x30 {
		t.Fatalf("%+v ok=%v", s, ok)
	}
	for _, bad := range []string{"", "zz zz zz\n", "1\n"} {
		if _, ok := parseSoftnet([]byte(bad)); ok {
			t.Errorf("%q should not parse", bad)
		}
	}
}

const tcpHeader = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"

func tcpRow(i int, st string) string {
	return "   " + itoa(i) + ": 0100007F:1F90 0100007F:D431 " + st + " 00000000:00000000 00:00000000 00000000     0        0 12345 1 0000000000000000 100 0 0 10 0\n"
}

func TestCountTimeWait(t *testing.T) {
	dir := t.TempDir()
	var sb strings.Builder
	sb.WriteString(tcpHeader)
	want := 0
	for i := 0; i < 500; i++ {
		st := "01"
		if i%3 == 0 {
			st = "06"
			want++
		}
		sb.WriteString(tcpRow(i, st))
	}
	writeFile(t, dir+"/tcp", sb.String())
	buf := make([]byte, 700) // tiny buffer: rows straddle many read boundaries
	n, trunc, err := countTimeWait(dir+"/tcp", buf, 1<<20)
	if err != nil || trunc || int(n) != want {
		t.Fatalf("n=%d want %d trunc=%v err=%v", n, want, trunc, err)
	}
	// bounded: a small limit stops the scan and says so
	n2, trunc, err := countTimeWait(dir+"/tcp", buf, 4096)
	if err != nil || !trunc || n2 >= n {
		t.Fatalf("bounded scan: n=%d trunc=%v err=%v", n2, trunc, err)
	}
	// no trailing newline on the last row
	writeFile(t, dir+"/tcp2", tcpHeader+strings.TrimSuffix(tcpRow(1, "06"), "\n"))
	if n, _, _ := countTimeWait(dir+"/tcp2", buf, 1<<20); n != 1 {
		t.Errorf("last line without newline: %d", n)
	}
	if _, _, err := countTimeWait(dir+"/nope", buf, 1<<20); err == nil {
		t.Error("missing file should error")
	}
}

func TestTimeWaitFallbackToSockstat(t *testing.T) {
	dir := setRoots(t)
	writeFile(t, dir+"/proc/net/tcp", tcpHeader+tcpRow(0, "06")+tcpRow(1, "06"))
	writeFile(t, dir+"/proc/net/tcp6", tcpHeader+tcpRow(0, "06"))
	c := newFastCollector()
	if n, ok := c.timeWait(); !ok || n != 3 {
		t.Fatalf("tcp+tcp6 = %d ok=%v", n, ok)
	}
	// both tables missing: use sockstat's tw
	dir = setRoots(t)
	writeFile(t, dir+"/proc/net/sockstat", "sockets: used 100\nTCP: inuse 5 orphan 0 tw 42 alloc 7 mem 1\n")
	if n, ok := newFastCollector().timeWait(); !ok || n != 42 {
		t.Fatalf("sockstat = %d ok=%v", n, ok)
	}
	// nothing at all: omitted, not zero
	setRoots(t)
	if _, ok := newFastCollector().timeWait(); ok {
		t.Fatal("no data must be reported as missing")
	}
}

func TestCollectNetFromFixture(t *testing.T) {
	dir := setRoots(t)
	writeFile(t, dir+"/proc/net/dev", netDevSample)
	writeFile(t, dir+"/proc/net/snmp", snmpSample)
	writeFile(t, dir+"/proc/net/netstat", netstatSample)
	writeFile(t, dir+"/proc/net/tcp", tcpHeader+tcpRow(0, "06"))
	writeFile(t, dir+"/proc/sys/net/netfilter/nf_conntrack_count", "343\n")
	writeFile(t, dir+"/proc/sys/net/netfilter/nf_conntrack_max", "262144\n")
	writeFile(t, dir+"/proc/net/softnet_stat", "00000001 00000003 00000004\n")
	writeFile(t, dir+"/sys/class/net/eth0/operstate", "up\n")
	writeFile(t, dir+"/sys/class/net/eth0/mtu", "1500\n")
	writeFile(t, dir+"/sys/class/net/eth0/speed", "1000\n")
	writeFile(t, dir+"/sys/class/net/wg0/operstate", "unknown\n")
	writeFile(t, dir+"/sys/class/net/wg0/mtu", "1420\n")
	writeFile(t, dir+"/sys/class/net/wg0/speed", "-1\n")
	writeFile(t, dir+"/sys/class/net/tun0/operstate", "down\n")
	// tun0 has no mtu/speed files at all

	n := newFastCollector().collectNet()
	if n == nil || len(n.Ifaces) != 3 {
		t.Fatalf("%+v", n)
	}
	eth, wg, tun := n.Ifaces[0], n.Ifaces[1], n.Ifaces[2]
	if eth.Up == nil || !*eth.Up || *eth.MTU != 1500 || *eth.SpeedMbps != 1000 {
		t.Errorf("eth0 attrs: %+v", eth)
	}
	if wg.Up == nil || !*wg.Up || *wg.MTU != 1420 || wg.SpeedMbps != nil {
		t.Errorf("wg0 (operstate unknown counts as up, speed -1 is unknown): %+v", wg)
	}
	if tun.Up == nil || *tun.Up || tun.MTU != nil || tun.SpeedMbps != nil {
		t.Errorf("tun0: %+v", tun)
	}
	if *n.TCP.RetransSegs != 90 || *n.TCP.ListenDrops != 12 || *n.TCP.TimeWait != 1 {
		t.Errorf("tcp: %+v", n.TCP)
	}
	if n.Conntrack == nil || n.Conntrack.Count != 343 || n.Conntrack.Max != 262144 {
		t.Errorf("conntrack: %+v", n.Conntrack)
	}
	if n.Softnet == nil || n.Softnet.Dropped != 3 || n.Softnet.TimeSqueeze != 4 {
		t.Errorf("softnet: %+v", n.Softnet)
	}

	// a host without conntrack / softnet / netstat simply lacks those fields
	dir = setRoots(t)
	writeFile(t, dir+"/proc/net/dev", netDevSample)
	writeFile(t, dir+"/proc/net/snmp", snmpSample)
	n = newFastCollector().collectNet()
	if n.Conntrack != nil || n.Softnet != nil || n.TCP.ListenOverflows != nil || n.TCP.TimeWait != nil {
		t.Errorf("missing sources must be omitted: %+v", n)
	}
}
