package main

import (
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestPassiveRouteSelectsLongestActiveMatch(t *testing.T) {
	routes := "Iface Destination Gateway Flags RefCnt Use Metric Mask\n" +
		"eth0 00000000 00000000 0001 0 0 100 00000000\n" +
		"tun9 000200C0 00000000 0001 0 0 0 00FFFFFF\n" +
		"eth1 000000C0 00000000 0000 0 0 0 00FFFFFF\n"
	if got := passiveRouteInterface([]byte(routes), net.ParseIP("192.0.2.45")); got != "tun9" {
		t.Fatalf("passiveRouteInterface() = %q, want tun9", got)
	}
}

func TestParseProcSocketAddress(t *testing.T) {
	ip, port, ok := parseProcSocketAddress("2A7100CB:01BB")
	if !ok || !ip.Equal(net.ParseIP("203.0.113.42")) || port != 443 {
		t.Fatalf("parsed %v:%d, ok=%t", ip, port, ok)
	}
}

func TestPassiveProtocolRequiresExplicitTCP(t *testing.T) {
	for _, value := range []string{"tcp", "tcpmux", "tcpmux/tls", "ws", "ws/http", "wss", "wsmux", "tcp,udp", "gre/tcp", "xray/xhttp"} {
		if got := passiveProtocol(value); got != "tcp" {
			t.Errorf("passiveProtocol(%q) = %q, want tcp", value, got)
		}
	}
	for _, value := range []string{"udp", "quic", "unknown", "gre", "kernel/ipip"} {
		if got := passiveProtocol(value); got != "" {
			t.Errorf("passiveProtocol(%q) = %q, want no socket protocol", value, got)
		}
	}
}

func TestParsePassiveTCPOnlyKeepsExactConfiguredTarget(t *testing.T) {
	port := 443
	targets := []*passiveTarget{{endpoint: topologyEndpoint{RemoteAddress: "203.0.113.42", RemotePort: &port}, proto: "tcp", socket: true, local: make(map[int]bool)}}
	data := "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n" +
		"   0: 0101010A:9C40 2A7100CB:01BB 01 00000000:00000000 00:00000000 00000000 1000 0 42\n" +
		"   1: 0101010A:9C41 2B7100CB:01BB 01 00000000:00000000 00:00000000 00000000 1000 0 43\n" +
		"   2: 0101010A:9C42 2A7100CB:01BB 02 00000000:00000000 00:00000000 00000000 1000 0 44\n"
	parsePassiveTCP([]byte(data), targets)
	if targets[0].count != 1 || !targets[0].local[40000] {
		t.Fatalf("got count=%d local=%v, want one exact established socket", targets[0].count, targets[0].local)
	}
}

func TestPassiveReadLimitIsExplicit(t *testing.T) {
	path := filepath.Join(t.TempDir(), "bounded")
	if err := os.WriteFile(path, []byte(strings.Repeat("x", 9)), 0600); err != nil {
		t.Fatal(err)
	}
	data, truncated, err := readPassiveFile(path, 4)
	if err != nil || !truncated || string(data) != "xxxx" {
		t.Fatalf("readPassiveFile() = %q, truncated=%t, err=%v", data, truncated, err)
	}
}

func BenchmarkParsePassiveTCP(b *testing.B) {
	port := 443
	var rows strings.Builder
	rows.WriteString("sl local_address rem_address st tx_queue rx_queue tr tm->when retrnsmt uid timeout inode\n")
	for i := 0; i < 100; i++ {
		rows.WriteString("0: 0101010A:9C40 2A7100CB:01BB 01 0:0 00:0 0 1000 0 42\n")
	}
	data := []byte(rows.String())
	target := []*passiveTarget{{endpoint: topologyEndpoint{RemoteAddress: "203.0.113.42", RemotePort: &port}, proto: "tcp", socket: true, local: make(map[int]bool)}}
	b.ReportAllocs()
	for i := 0; i < b.N; i++ {
		target[0].count = 0
		target[0].local = make(map[int]bool)
		parsePassiveTCP(data, target)
	}
}
