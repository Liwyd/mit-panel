package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	topologyInterval       = 15 * time.Minute
	maxTopologyFileBytes   = 256 << 10
	maxTopologyTotalBytes  = 1 << 20
	maxTopologyAddresses   = 16
	maxTopologyServices    = 64
	maxTopologyEndpoints   = 128
	maxTopologyConfigFiles = 32
	maxTopologyStringBytes = 253
)

type topologyInfo struct {
	CollectedAt string             `json:"collected_at"`
	Host        topologyHost       `json:"host"`
	Services    []topologyService  `json:"services"`
	Endpoints   []topologyEndpoint `json:"endpoints"`
}

type topologyHost struct {
	Hostname  string   `json:"hostname,omitempty"`
	Addresses []string `json:"addresses"`
}

type topologyService struct {
	Key           string `json:"key"`
	Name          string `json:"name"`
	Kind          string `json:"kind"`
	Status        string `json:"status"`
	ListenAddress string `json:"listen_address,omitempty"`
	ListenPort    *int   `json:"listen_port,omitempty"`
	Protocol      string `json:"protocol,omitempty"`
	Evidence      string `json:"evidence"`
}

type topologyEndpoint struct {
	Key           string `json:"key"`
	Kind          string `json:"kind"`
	SourceKey     string `json:"source_key,omitempty"`
	LocalPort     *int   `json:"local_port,omitempty"`
	RemoteAddress string `json:"remote_address,omitempty"`
	RemotePort    *int   `json:"remote_port,omitempty"`
	Protocol      string `json:"protocol,omitempty"`
	Evidence      string `json:"evidence"`
}

type topologyUnit struct {
	name string
	kind string
}

type topologyContainerHint struct {
	name  string
	image string
	state string
}

// Only fixed, common service unit names are inspected. The agent does not
// enumerate arbitrary units or scan process/socket tables.
var topologyUnits = []topologyUnit{
	{name: "backpack.service", kind: "backpack"},
	{name: "marzban.service", kind: "marzban"},
	{name: "x-ui.service", kind: "x-ui"},
	{name: "3x-ui.service", kind: "x-ui"},
	{name: "xray.service", kind: "xray"},
	{name: "sing-box.service", kind: "sing-box"},
}

// These are bounded, conventional config paths. No directory walk is done.
var topologyConfigPaths = []topologyConfigPath{
	{path: "/etc/backpack/config.json", kind: "backpack"},
	{path: "/etc/backpack/config.yaml", kind: "backpack"},
	{path: "/etc/backpack/config.yml", kind: "backpack"},
	{path: "/etc/backpack/config.toml", kind: "backpack"},
	{path: "/opt/backpack/config.json", kind: "backpack"},
	{path: "/usr/local/etc/backpack/config.json", kind: "backpack"},
	{path: "/usr/local/etc/xray/config.json", kind: "xray"},
	{path: "/etc/xray/config.json", kind: "xray"},
	{path: "/usr/local/x-ui/bin/config.json", kind: "xray"},
	{path: "/usr/local/x-ui/bin/xray/config.json", kind: "xray"},
	{path: "/etc/x-ui/xray.json", kind: "xray"},
}

type topologyConfigPath struct {
	path string
	kind string
}

func collectTopology() *topologyInfo {
	return collectTopologyWithContainers(nil)
}

func (a *agent) cacheTopologyContainers(sec *dockerSection) {
	hints := make([]topologyContainerHint, 0)
	if sec != nil && sec.Available && sec.Containers != nil {
		for _, c := range *sec.Containers {
			hints = append(hints, topologyContainerHint{name: c.Name, image: c.Image, state: c.State})
		}
	}
	a.topologyDockerMu.Lock()
	a.topologyDocker = hints
	a.topologyDockerMu.Unlock()
}

func (a *agent) topologyContainerSnapshot() []topologyContainerHint {
	a.topologyDockerMu.RLock()
	defer a.topologyDockerMu.RUnlock()
	return append([]topologyContainerHint(nil), a.topologyDocker...)
}

func collectTopologyWithContainers(containers []topologyContainerHint) *topologyInfo {
	at := nowFn().UTC()
	name, _ := os.Hostname()
	t := &topologyInfo{
		CollectedAt: at.Format(time.RFC3339),
		Host: topologyHost{
			Hostname:  boundedTopologyString(name, 128),
			Addresses: collectHostAddresses(),
		},
		Services:  make([]topologyService, 0),
		Endpoints: make([]topologyEndpoint, 0),
	}
	if t.Host.Addresses == nil {
		t.Host.Addresses = make([]string, 0)
	}

	units := make([]string, 0, len(topologyUnits))
	unitKinds := make(map[string]string, len(topologyUnits))
	for _, unit := range topologyUnits {
		units = append(units, unit.name)
		unitKinds[unit.name] = unit.kind
	}
	for _, svc := range collectServices(context.Background(), units) {
		if svc.Load != "loaded" && svc.Active != "active" && svc.Active != "failed" {
			continue
		}
		kind := unitKinds[svc.Name]
		if kind == "" {
			continue
		}
		status := svc.Active
		if status == "" {
			status = svc.Load
		}
		t.Services = append(t.Services, topologyService{
			Key:      "systemd:" + svc.Name,
			Name:     boundedTopologyString(svc.Name, 128),
			Kind:     kind,
			Status:   boundedTopologyString(status, 64),
			Evidence: "systemd",
		})
		if len(t.Services) >= maxTopologyServices {
			break
		}
	}
	appendTopologyContainerServices(t, containers)

	seenFiles := make(map[string]bool)
	total := 0
	endpointKeys := make(map[string]bool)
	serviceKeys := make(map[string]bool)
	for _, item := range topologyConfigPaths {
		if seenFiles[item.path] || total >= maxTopologyTotalBytes {
			continue
		}
		seenFiles[item.path] = true
		b, err := readTopologyFile(item.path, minInt(maxTopologyFileBytes, maxTopologyTotalBytes-total))
		if err != nil || len(b) == 0 {
			continue
		}
		total += len(b)
		source := filepath.Base(item.path)
		switch item.kind {
		case "backpack":
			endpoint, ok := parseBackpackConfig(b, source)
			if ok && !endpointKeys[endpoint.Key] && len(t.Endpoints) < maxTopologyEndpoints {
				endpointKeys[endpoint.Key] = true
				t.Endpoints = append(t.Endpoints, endpoint)
				key := "config:backpack"
				if !serviceKeys[key] && len(t.Services) < maxTopologyServices {
					serviceKeys[key] = true
					t.Services = append(t.Services, topologyService{Key: key, Name: "BackPack", Kind: "backpack", Status: "configured", Evidence: "config"})
				}
			}
		case "xray":
			endpoints := parseXrayConfig(b, source)
			for _, endpoint := range endpoints {
				if endpointKeys[endpoint.Key] || len(t.Endpoints) >= maxTopologyEndpoints {
					continue
				}
				endpointKeys[endpoint.Key] = true
				t.Endpoints = append(t.Endpoints, endpoint)
				key := "config:xray"
				if !serviceKeys[key] && len(t.Services) < maxTopologyServices {
					serviceKeys[key] = true
					t.Services = append(t.Services, topologyService{Key: key, Name: "Xray", Kind: "xray", Status: "configured", Evidence: "xray_inbound"})
				}
			}
		}
	}
	for _, pattern := range []string{"/etc/backpack/client-*.toml", "/etc/backpack/server-*.toml"} {
		if len(seenFiles) >= maxTopologyConfigFiles || total >= maxTopologyTotalBytes {
			break
		}
		matches, err := filepath.Glob(pattern)
		if err != nil {
			continue
		}
		remainingFiles := maxTopologyConfigFiles - len(seenFiles)
		if len(matches) > remainingFiles {
			matches = matches[:remainingFiles]
		}
		for _, path := range matches {
			if seenFiles[path] || total >= maxTopologyTotalBytes {
				continue
			}
			seenFiles[path] = true
			b, err := readTopologyFile(path, minInt(maxTopologyFileBytes, maxTopologyTotalBytes-total))
			if err != nil || len(b) == 0 {
				continue
			}
			total += len(b)
			endpoint, ok := parseBackpackConfig(b, filepath.Base(path))
			if !ok || endpointKeys[endpoint.Key] || len(t.Endpoints) >= maxTopologyEndpoints {
				continue
			}
			endpointKeys[endpoint.Key] = true
			t.Endpoints = append(t.Endpoints, endpoint)
			key := "config:backpack"
			if !serviceKeys[key] && len(t.Services) < maxTopologyServices {
				serviceKeys[key] = true
				t.Services = append(t.Services, topologyService{Key: key, Name: "BackPack", Kind: "backpack", Status: "configured", Evidence: "config"})
			}
		}
	}
	sort.Slice(t.Services, func(i, j int) bool { return t.Services[i].Key < t.Services[j].Key })
	sort.Slice(t.Endpoints, func(i, j int) bool { return t.Endpoints[i].Key < t.Endpoints[j].Key })
	return t
}

// Container observations reuse the existing Docker collector cache. Only
// canonical service labels leave this function; container names and image
// references are used for matching and never enter the topology payload.
func appendTopologyContainerServices(t *topologyInfo, containers []topologyContainerHint) {
	type knownService struct {
		kind    string
		name    string
		needles []string
	}
	known := []knownService{
		{kind: "backpack", name: "BackPack", needles: []string{"backpack"}},
		{kind: "xray", name: "Xray", needles: []string{"xray", "x-ui", "3x-ui"}},
		{kind: "mit_panel", name: "MIT Panel", needles: []string{"mit-panel"}},
		{kind: "sing-box", name: "sing-box", needles: []string{"sing-box", "singbox"}},
	}
	seen := make(map[string]bool)
	for _, svc := range t.Services {
		seen[svc.Kind] = true
	}
	for _, c := range containers {
		probe := strings.ToLower(c.name + " " + c.image)
		if candidate, ok := classifyMarzbanContainer(probe); ok && !seen[candidate.kind] {
			status := containerTopologyStatus(c.state)
			t.Services = append(t.Services, topologyService{Key: "container:" + candidate.kind, Name: candidate.name,
				Kind: candidate.kind, Status: status, Evidence: "container"})
			seen[candidate.kind] = true
		}
		for _, candidate := range known {
			if seen[candidate.kind] {
				continue
			}
			matched := false
			for _, needle := range candidate.needles {
				if strings.Contains(probe, needle) {
					matched = true
					break
				}
			}
			if !matched {
				continue
			}
			status := containerTopologyStatus(c.state)
			t.Services = append(t.Services, topologyService{Key: "container:" + candidate.kind, Name: candidate.name,
				Kind: candidate.kind, Status: status, Evidence: "container"})
			seen[candidate.kind] = true
			break
		}
		if len(t.Services) >= maxTopologyServices {
			return
		}
	}
}

func classifyMarzbanContainer(probe string) (topologyContainerService, bool) {
	tokens := topologyTokens(probe)
	marzban := false
	node := false
	database := false
	for i, token := range tokens {
		if token != "marzban" {
			continue
		}
		marzban = true
		if i+1 < len(tokens) && tokens[i+1] == "node" {
			node = true
		}
		if i > 0 && tokens[i-1] == "node" {
			node = true
		}
	}
	if node {
		return topologyContainerService{kind: "marzban_node", name: "Marzban Node"}, true
	}
	for _, token := range tokens {
		switch token {
		case "db", "database", "postgres", "postgresql", "mariadb", "mysql", "mongo", "mongodb", "redis":
			database = true
		}
	}
	if marzban && !database {
		return topologyContainerService{kind: "marzban", name: "Marzban"}, true
	}
	return topologyContainerService{}, false
}

type topologyContainerService struct {
	kind string
	name string
}

func topologyTokens(value string) []string {
	return strings.FieldsFunc(strings.ToLower(value), func(r rune) bool {
		return (r < 'a' || r > 'z') && (r < '0' || r > '9')
	})
}

func containerTopologyStatus(state string) string {
	if strings.EqualFold(state, "running") {
		return "running"
	}
	if state != "" {
		return "stopped"
	}
	return "unknown"
}

func readTopologyFile(path string, limit int) ([]byte, error) {
	if limit <= 0 {
		return nil, os.ErrInvalid
	}
	info, err := os.Stat(path)
	if err != nil {
		return nil, err
	}
	if info.Size() > int64(limit) {
		return nil, os.ErrInvalid
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, int64(limit+1)))
	if err != nil {
		return nil, err
	}
	if len(b) > limit {
		return nil, os.ErrInvalid
	}
	return b, nil
}

func collectHostAddresses() []string {
	addrs, err := net.InterfaceAddrs()
	if err != nil {
		return nil
	}
	ips := make([]net.IP, 0, len(addrs))
	for _, addr := range addrs {
		var ip net.IP
		switch a := addr.(type) {
		case *net.IPNet:
			ip = a.IP
		case *net.IPAddr:
			ip = a.IP
		}
		if ip == nil || ip.IsLoopback() || ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast() || !ip.IsGlobalUnicast() {
			continue
		}
		ips = append(ips, ip)
	}
	return cleanTopologyIPs(ips)
}

func cleanTopologyIPs(ips []net.IP) []string {
	seen := make(map[string]bool, len(ips))
	out := make([]string, 0, len(ips))
	for _, ip := range ips {
		if ip == nil || ip.IsLoopback() || ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast() || !ip.IsGlobalUnicast() {
			continue
		}
		value := ip.String()
		if value == "" || len(value) > maxTopologyStringBytes || seen[value] {
			continue
		}
		seen[value] = true
		out = append(out, value)
		if len(out) >= maxTopologyAddresses {
			break
		}
	}
	sort.Strings(out)
	return out
}

func parseBackpackConfig(b []byte, source string) (topologyEndpoint, bool) {
	if strings.EqualFold(filepath.Ext(source), ".toml") {
		addr := parseBackpackClientTOML(b)
		if addr == "" {
			return topologyEndpoint{}, false
		}
		return backpackEndpoint(addr, source)
	}
	var cfg struct {
		RemoteAddr string `json:"remote_addr"`
	}
	addr := ""
	if json.Unmarshal(b, &cfg) == nil {
		addr = strings.TrimSpace(cfg.RemoteAddr)
	} else {
		// YAML support is deliberately limited to a top-level scalar only.
		for _, line := range bytes.Split(b, []byte("\n")) {
			if len(line) == 0 || line[0] == ' ' || line[0] == '\t' {
				continue
			}
			line = bytes.TrimRight(line, "\r")
			if bytes.HasPrefix(line, []byte("remote_addr:")) {
				value := strings.TrimSpace(strings.TrimPrefix(string(line), "remote_addr:"))
				value = strings.Trim(value, "\"' \t\r")
				if comment := strings.IndexByte(value, '#'); comment >= 0 {
					value = strings.TrimSpace(value[:comment])
				}
				addr = value
				break
			}
		}
	}
	if addr == "" {
		return topologyEndpoint{}, false
	}
	return backpackEndpoint(addr, source)
}

func backpackEndpoint(addr, source string) (topologyEndpoint, bool) {
	host, port, protocol, ok := parseRemoteAddress(addr)
	if !ok {
		return topologyEndpoint{}, false
	}
	key := "backpack:" + host
	if port != nil {
		key += ":" + strconv.Itoa(*port)
	}
	kind := "backpack"
	base := strings.ToLower(filepath.Base(source))
	if strings.HasPrefix(base, "client-") && strings.EqualFold(filepath.Ext(base), ".toml") {
		kind = "backpack_client"
	} else if strings.HasPrefix(base, "server-") && strings.EqualFold(filepath.Ext(base), ".toml") {
		kind = "backpack_server"
	}
	return topologyEndpoint{Key: boundedTopologyString(key, 128), Kind: kind, SourceKey: "config:backpack", RemoteAddress: host, RemotePort: port, Protocol: protocol, Evidence: "backpack_config"}, true
}

// parseBackpackClientTOML reads only [client].remote_addr. Other keys and
// sections (which may contain secrets or user configuration) are ignored.
func parseBackpackClientTOML(b []byte) string {
	inClient := false
	for _, raw := range bytes.Split(b, []byte("\n")) {
		line := strings.TrimSpace(strings.TrimSuffix(string(raw), "\r"))
		if strings.HasPrefix(line, "[") && strings.HasSuffix(line, "]") {
			inClient = strings.EqualFold(strings.TrimSpace(line[1:len(line)-1]), "client")
			continue
		}
		if !inClient || strings.HasPrefix(line, "#") || line == "" {
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		if !ok || strings.TrimSpace(key) != "remote_addr" {
			continue
		}
		value = strings.TrimSpace(value)
		if strings.HasPrefix(value, "\"") {
			if unquoted, err := strconv.Unquote(value); err == nil {
				return strings.TrimSpace(unquoted)
			}
			return ""
		}
		if strings.HasPrefix(value, "'") {
			if len(value) < 2 || value[len(value)-1] != '\'' {
				return ""
			}
			return strings.TrimSpace(value[1 : len(value)-1])
		}
		if i := strings.IndexByte(value, '#'); i >= 0 {
			value = value[:i]
		}
		return strings.TrimSpace(value)
	}
	return ""
}

func parseRemoteAddress(raw string) (string, *int, string, bool) {
	raw = strings.TrimSpace(raw)
	if raw == "" || strings.ContainsAny(raw, " \t\r\n/@?#") {
		if strings.Contains(raw, "://") {
			// URLs may be used for a remote endpoint. Never retain URL credentials.
			u, err := url.Parse(raw)
			if err != nil || u.User != nil || u.Hostname() == "" || u.Path != "" || u.RawQuery != "" || u.Fragment != "" {
				return "", nil, "", false
			}
			protocol := cleanTopologyProtocol(u.Scheme)
			var port *int
			if p := u.Port(); p != "" {
				if n, err := strconv.Atoi(p); err == nil && n > 0 && n <= 65535 {
					port = &n
				} else {
					return "", nil, "", false
				}
			}
			host := u.Hostname()
			if !validTopologyHost(host) {
				return "", nil, "", false
			}
			return host, port, protocol, true
		}
		return "", nil, "", false
	}
	protocol := "unknown"
	host := raw
	var port *int
	if strings.Contains(raw, "://") {
		u, err := url.Parse(raw)
		if err != nil || u.User != nil || u.Hostname() == "" || u.Path != "" || u.RawQuery != "" || u.Fragment != "" {
			return "", nil, "", false
		}
		protocol = cleanTopologyProtocol(u.Scheme)
		host = u.Hostname()
		if p := u.Port(); p != "" {
			n, err := strconv.Atoi(p)
			if err != nil || n < 1 || n > 65535 {
				return "", nil, "", false
			}
			port = &n
		}
	} else if h, p, err := net.SplitHostPort(raw); err == nil {
		n, err := strconv.Atoi(p)
		if err != nil || n < 1 || n > 65535 {
			return "", nil, "", false
		}
		host, port = h, &n
		protocol = "unknown"
	} else if ip := net.ParseIP(strings.Trim(raw, "[]")); ip != nil {
		host = ip.String()
	} else {
		if strings.Contains(raw, ":") || strings.Contains(raw, "@") {
			return "", nil, "", false
		}
	}
	if !validTopologyHost(host) {
		return "", nil, "", false
	}
	return host, port, protocol, true
}

func cleanTopologyProtocol(value string) string {
	switch strings.ToLower(strings.TrimSpace(value)) {
	case "tcp", "udp", "http", "https":
		return strings.ToLower(strings.TrimSpace(value))
	default:
		return "unknown"
	}
}

func validTopologyHost(host string) bool {
	if host == "" || len(host) > maxTopologyStringBytes || strings.ContainsAny(host, " \t\r\n/@?#") {
		return false
	}
	if ip := net.ParseIP(host); ip != nil {
		return !ip.IsUnspecified() && !ip.IsMulticast()
	}
	return validHostname(host)
}

func validHostname(host string) bool {
	if host == "localhost" {
		return true
	}
	if len(host) > 253 || strings.HasSuffix(host, ".") {
		return false
	}
	for _, label := range strings.Split(host, ".") {
		if len(label) == 0 || len(label) > 63 || label[0] == '-' || label[len(label)-1] == '-' {
			return false
		}
		for _, c := range label {
			if (c < 'a' || c > 'z') && (c < 'A' || c > 'Z') && (c < '0' || c > '9') && c != '-' {
				return false
			}
		}
	}
	return true
}

func parseXrayConfig(b []byte, source string) []topologyEndpoint {
	var cfg struct {
		Inbounds []struct {
			Port     topologyPort `json:"port"`
			Protocol string       `json:"protocol"`
			Settings struct {
				Address        string       `json:"address"`
				Port           topologyPort `json:"port"`
				Network        string       `json:"network"`
				FollowRedirect bool         `json:"followRedirect"`
			} `json:"settings"`
		} `json:"inbounds"`
	}
	if json.Unmarshal(b, &cfg) != nil {
		return nil
	}
	var out []topologyEndpoint
	for i, inbound := range cfg.Inbounds {
		if !strings.EqualFold(inbound.Protocol, "dokodemo-door") || inbound.Settings.FollowRedirect {
			continue
		}
		remote := strings.TrimSpace(inbound.Settings.Address)
		if !validTopologyHost(remote) {
			continue
		}
		localPort := inbound.Port.intPtr()
		remotePort := inbound.Settings.Port.intPtr()
		protocol := cleanTopologyProtocol(inbound.Settings.Network)
		key := "xray:" + remote
		if localPort != nil {
			key += ":" + strconv.Itoa(*localPort)
		}
		if remotePort != nil {
			key += ":" + strconv.Itoa(*remotePort)
		}
		if i >= 0 {
			key += ":inbound-" + strconv.Itoa(i)
		}
		out = append(out, topologyEndpoint{Key: boundedTopologyString(key+":"+source, 128), Kind: "xray_dokodemo", SourceKey: "config:xray", LocalPort: localPort, RemoteAddress: remote, RemotePort: remotePort, Protocol: protocol, Evidence: "xray_dokodemo"})
		if len(out) >= maxTopologyEndpoints {
			break
		}
	}
	return out
}

type topologyPort struct {
	raw json.RawMessage
}

func (p *topologyPort) UnmarshalJSON(b []byte) error {
	p.raw = append(p.raw[:0], b...)
	return nil
}

func (p topologyPort) intPtr() *int {
	b := p.raw
	if len(b) == 0 || bytes.Equal(b, []byte("null")) {
		return nil
	}
	var n int
	if json.Unmarshal(b, &n) == nil && n > 0 && n <= 65535 {
		return &n
	}
	var s string
	if json.Unmarshal(b, &s) == nil {
		if n, err := strconv.Atoi(strings.TrimSpace(s)); err == nil && n > 0 && n <= 65535 {
			return &n
		}
	}
	return nil
}

func boundedTopologyString(value string, max int) string {
	value = strings.TrimSpace(value)
	if len(value) > max {
		value = value[:max]
		for !utf8.ValidString(value) && len(value) > 0 {
			value = value[:len(value)-1]
		}
	}
	return value
}
