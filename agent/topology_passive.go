package main

import (
	"bufio"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"io"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const (
	maxPassiveRouteBytes = 256 << 10
	maxPassiveTCPBytes   = 2 << 20
	maxPassiveEndpoints  = 128
)

type passiveTarget struct {
	endpoint topologyEndpoint
	proto    string
	socket   bool
	sampled  bool
	inbound  bool
	iface    string
	local    map[int]bool
	count    int
}

// appendPassiveTopology reads only local route/interface counters and the
// established TCP table. It emits rows only for active, configured targets.
// The network tables are never copied into telemetry.
func appendPassiveTopology(t *topologyInfo, now time.Time) {
	if t == nil || len(t.Endpoints) == 0 || len(t.Endpoints) >= maxTopologyEndpoints {
		return
	}
	active := make(map[string]bool, len(t.Services))
	for _, svc := range t.Services {
		active[svc.Key] = svc.Status == "active"
	}
	targets := make([]*passiveTarget, 0, len(t.Endpoints))
	seen := make(map[string]bool)
	for _, endpoint := range t.Endpoints {
		if !active[endpoint.SourceKey] {
			continue
		}
		proto := passiveProtocol(endpoint.Protocol)
		if net.ParseIP(endpoint.RemoteAddress) != nil {
			key := endpoint.Key + "\x00egress"
			if !seen[key] {
				seen[key] = true
				targets = append(targets, &passiveTarget{endpoint: endpoint, proto: proto,
					socket: proto == "tcp" && endpoint.RemotePort != nil, local: make(map[int]bool)})
			}
		}
		if endpoint.LocalPort != nil && proto == "tcp" && endpoint.Direction == "listen" {
			listener := endpoint
			listener.RemoteAddress = ""
			listener.RemotePort = nil
			key := endpoint.Key + "\x00ingress"
			if !seen[key] {
				seen[key] = true
				targets = append(targets, &passiveTarget{endpoint: listener, proto: proto, inbound: true, local: make(map[int]bool)})
			}
		}
		if len(targets) >= maxPassiveEndpoints {
			addTopologyReason(t, "passive_targets_limited")
			break
		}
	}
	if len(targets) == 0 {
		return
	}

	routes, routeTruncated, routeErr := readPassiveFile("/proc/net/route", maxPassiveRouteBytes)
	if routeErr != nil {
		addTopologyReason(t, "passive_route_unavailable")
	} else if routeTruncated {
		addTopologyReason(t, "passive_read_limited")
	} else {
		for _, target := range targets {
			if target.inbound || net.ParseIP(target.endpoint.RemoteAddress) == nil {
				continue
			}
			ip := net.ParseIP(target.endpoint.RemoteAddress).To4()
			if ip == nil {
				continue
			}
			target.iface = passiveRouteInterface(routes, ip)
		}
	}

	tcp, tcpTruncated, tcpErr := readPassiveFile("/proc/net/tcp", maxPassiveTCPBytes)
	if tcpErr != nil {
		addTopologyReason(t, "passive_socket_unavailable")
	} else {
		if tcpTruncated {
			addTopologyReason(t, "passive_read_limited")
		}
		parsePassiveTCP(tcp, targets)
	}
	tcp6, tcp6Truncated, tcp6Err := readPassiveFile("/proc/net/tcp6", maxPassiveTCPBytes)
	if tcp6Err == nil {
		if tcp6Truncated {
			addTopologyReason(t, "passive_read_limited")
		}
		for _, target := range targets {
			if target.socket || target.inbound {
				target.sampled = true
			}
		}
		parsePassiveTCP(tcp6, targets)
	}

	capacity := maxTopologyEndpoints - len(t.Endpoints)
	if capacity <= 0 {
		addTopologyReason(t, "passive_endpoints_limited")
		return
	}
	for _, target := range targets {
		if capacity == 0 {
			addTopologyReason(t, "passive_endpoints_limited")
			break
		}
		endpoint := target.endpoint
		direction := "egress"
		if target.inbound {
			direction = "ingress"
		}
		endpoint.Key = passiveEndpointKey(endpoint.Key, target.proto, direction)
		endpoint.Kind = "passive_route"
		endpoint.Direction = ""
		endpoint.LocalPort = nil
		endpoint.EstablishedCount = nil
		endpoint.Evidence = "passive_route"
		if target.inbound {
			endpoint.Kind = "passive_listener"
			endpoint.Direction = "ingress"
			endpoint.LocalPort = target.endpoint.LocalPort
			endpoint.RemoteAddress = ""
			endpoint.RemotePort = nil
			endpoint.EstablishedCount = passiveIntPointer(target.count)
			endpoint.Evidence = "passive_proc_tcp"
		} else if target.socket && target.count > 0 {
			endpoint.Kind = "passive_socket"
			endpoint.Direction = "egress"
			endpoint.EstablishedCount = passiveIntPointer(target.count)
			endpoint.Evidence = "passive_proc_tcp"
		}
		endpoint.ObservedAt = now.UTC().Format(time.RFC3339)
		if !target.inbound && target.iface != "" {
			if rx, tx, ok := readPassiveInterfaceStats(target.iface); ok {
				endpoint.InterfaceName = target.iface
				endpoint.InterfaceRXBytes = &rx
				endpoint.InterfaceTXBytes = &tx
			}
		}
		if target.socket && !target.inbound && len(target.local) == 1 {
			for port := range target.local {
				endpoint.LocalPort = passiveIntPointer(port)
			}
		}
		t.Endpoints = append(t.Endpoints, endpoint)
		capacity--
	}
}

func passiveProtocol(value string) string {
	value = strings.ToLower(strings.TrimSpace(value))
	switch value {
	case "tcp", "http", "https", "tcpmux", "ws", "wss", "wsmux", "wssmux", "xray/xhttp", "xray/vision", "gre/tcp":
		return "tcp"
	}
	for _, part := range strings.FieldsFunc(value, func(r rune) bool { return r == ',' || r == '/' }) {
		switch strings.TrimSpace(part) {
		case "tcp", "tcpmux", "ws", "wss", "wsmux", "wssmux":
			// Compound labels are sampled only when they explicitly name a TCP
			// transport; the original label remains unchanged in telemetry.
			return "tcp"
		}
	}
	return ""
}

func passiveEndpointKey(configKey, protocol, direction string) string {
	// Avoid embedding any configured address in a synthetic key.
	sum := sha256.Sum256([]byte(configKey + "\x00" + protocol + "\x00" + direction))
	return "passive:" + hex.EncodeToString(sum[:16])
}

func readPassiveFile(path string, limit int) ([]byte, bool, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, false, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, int64(limit+1)))
	if err != nil {
		return nil, false, err
	}
	truncated := len(b) > limit
	if truncated {
		b = b[:limit]
	}
	return b, truncated, nil
}

func passiveRouteInterface(data []byte, target net.IP) string {
	if target == nil || target.To4() == nil {
		return ""
	}
	targetValue := binary.LittleEndian.Uint32(target.To4())
	bestBits := -1
	best := ""
	scanner := bufio.NewScanner(strings.NewReader(string(data)))
	scanner.Buffer(make([]byte, 1024), 16<<10)
	for scanner.Scan() {
		fields := strings.Fields(scanner.Text())
		if len(fields) < 8 || fields[0] == "Iface" {
			continue
		}
		iface := fields[0]
		if !validPassiveInterface(iface) {
			continue
		}
		dst, err1 := strconv.ParseUint(fields[1], 16, 32)
		flags, err2 := strconv.ParseUint(fields[3], 16, 32)
		mask, err3 := strconv.ParseUint(fields[7], 16, 32)
		if err1 != nil || err2 != nil || err3 != nil || flags&1 == 0 {
			continue
		}
		if targetValue&uint32(mask) != uint32(dst)&uint32(mask) {
			continue
		}
		bits := bitsSet(uint32(mask))
		if bits > bestBits {
			bestBits, best = bits, iface
		}
	}
	return best
}

func bitsSet(value uint32) int {
	n := 0
	for value != 0 {
		n += int(value & 1)
		value >>= 1
	}
	return n
}

func validPassiveInterface(value string) bool {
	if value == "" || len(value) > 15 || filepath.Base(value) != value {
		return false
	}
	for _, r := range value {
		if (r < 'a' || r > 'z') && (r < 'A' || r > 'Z') && (r < '0' || r > '9') && r != '_' && r != '.' && r != ':' && r != '-' {
			return false
		}
	}
	return true
}

func readPassiveInterfaceStats(name string) (rx, tx uint64, ok bool) {
	if !validPassiveInterface(name) {
		return 0, 0, false
	}
	base := filepath.Join("/sys/class/net", name, "statistics")
	rxRaw, err := os.ReadFile(filepath.Join(base, "rx_bytes"))
	if err != nil || len(rxRaw) > 32 {
		return 0, 0, false
	}
	txRaw, err := os.ReadFile(filepath.Join(base, "tx_bytes"))
	if err != nil || len(txRaw) > 32 {
		return 0, 0, false
	}
	rxValue, err1 := strconv.ParseUint(strings.TrimSpace(string(rxRaw)), 10, 64)
	txValue, err2 := strconv.ParseUint(strings.TrimSpace(string(txRaw)), 10, 64)
	return rxValue, txValue, err1 == nil && err2 == nil
}

func parsePassiveTCP(data []byte, targets []*passiveTarget) {
	remoteTargets := make(map[string]*passiveTarget, len(targets))
	listeners := make(map[int][]*passiveTarget)
	for _, target := range targets {
		if target.inbound && target.endpoint.LocalPort != nil {
			listeners[*target.endpoint.LocalPort] = append(listeners[*target.endpoint.LocalPort], target)
		}
		if !target.inbound && target.socket && target.proto == "tcp" && target.endpoint.RemotePort != nil {
			ip := net.ParseIP(target.endpoint.RemoteAddress)
			if ip != nil {
				remoteTargets[passiveSocketKey(ip, *target.endpoint.RemotePort)] = target
			}
		}
	}
	scanner := bufio.NewScanner(strings.NewReader(string(data)))
	scanner.Buffer(make([]byte, 1024), 4096)
	for scanner.Scan() {
		fields := strings.Fields(scanner.Text())
		// sl local_address rem_address st ...
		if len(fields) < 4 || fields[0] == "sl" || fields[3] != "01" {
			continue
		}
		localIP, localPort, ok1 := parseProcSocketAddress(fields[1])
		remoteIP, remotePort, ok2 := parseProcSocketAddress(fields[2])
		if !ok1 || !ok2 {
			continue
		}
		if target := remoteTargets[passiveSocketKey(remoteIP, remotePort)]; target != nil {
			target.count++
			target.local[localPort] = true
		}
		for _, target := range listeners[localPort] {
			target.count++
		}
		_ = localIP // intentionally never serialized
	}
}

func passiveSocketKey(ip net.IP, port int) string {
	if ip == nil {
		return ""
	}
	return ip.String() + ":" + strconv.Itoa(port)
}

func parseProcSocketAddress(value string) (net.IP, int, bool) {
	parts := strings.SplitN(value, ":", 2)
	if len(parts) != 2 || len(parts[0]) == 0 || len(parts[0]) > 32 || len(parts[1]) != 4 {
		return nil, 0, false
	}
	port, err := strconv.ParseUint(parts[1], 16, 16)
	if err != nil {
		return nil, 0, false
	}
	if len(parts[0]) == 8 {
		value, err := strconv.ParseUint(parts[0], 16, 32)
		if err != nil {
			return nil, 0, false
		}
		var b [4]byte
		binary.BigEndian.PutUint32(b[:], uint32(value))
		return net.IPv4(b[3], b[2], b[1], b[0]), int(port), true
	}
	if len(parts[0]) == 32 {
		var b [16]byte
		for i := 0; i < 4; i++ {
			word, err := strconv.ParseUint(parts[0][i*8:(i+1)*8], 16, 32)
			if err != nil {
				return nil, 0, false
			}
			binary.LittleEndian.PutUint32(b[i*4:i*4+4], uint32(word))
		}
		return net.IP(b[:]), int(port), true
	}
	return nil, 0, false
}

func sameIP(a, b net.IP) bool { return a != nil && b != nil && a.Equal(b) }

func passiveIntPointer(value int) *int { return &value }
