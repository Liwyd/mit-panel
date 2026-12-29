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
	topologyInterval              = 15 * time.Minute
	topologySystemdProps          = "--property=Id,LoadState,ActiveState,SubState,ExecStart"
	maxTopologyBackpackUnits      = 16
	maxTopologyBackpackPorts      = 128
	maxTopologyFileBytes          = 256 << 10
	maxTopologyTotalBytes         = 1 << 20
	maxTopologyAddresses          = 16
	maxTopologyServices           = 64
	maxTopologyEndpoints          = 128
	maxTopologyConfigFiles        = 32
	maxTopologyDiagnosticsReasons = 16
	maxTopologyStringBytes        = 253
)

type topologyInfo struct {
	CollectedAt string              `json:"collected_at"`
	Host        topologyHost        `json:"host"`
	Services    []topologyService   `json:"services"`
	Endpoints   []topologyEndpoint  `json:"endpoints"`
	Diagnostics topologyDiagnostics `json:"diagnostics"`
}

type topologyDiagnostics struct {
	Status  string   `json:"status"`
	Reasons []string `json:"reasons"`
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
	Key              string  `json:"key"`
	Kind             string  `json:"kind"`
	SourceKey        string  `json:"source_key,omitempty"`
	LocalPort        *int    `json:"local_port,omitempty"`
	RemoteAddress    string  `json:"remote_address,omitempty"`
	RemotePort       *int    `json:"remote_port,omitempty"`
	Protocol         string  `json:"protocol,omitempty"`
	Evidence         string  `json:"evidence"`
	Direction        string  `json:"direction,omitempty"`
	ObservedAt       string  `json:"observed_at,omitempty"`
	EstablishedCount *int    `json:"established_count,omitempty"`
	ConntrackFlows   *int    `json:"conntrack_flows,omitempty"`
	TxBytes          *uint64 `json:"tx_bytes,omitempty"`
	RxBytes          *uint64 `json:"rx_bytes,omitempty"`
	InterfaceName    string  `json:"interface_name,omitempty"`
	InterfaceRXBytes *uint64 `json:"interface_rx_bytes,omitempty"`
	InterfaceTXBytes *uint64 `json:"interface_tx_bytes,omitempty"`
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
	{name: "x-ui.service", kind: "xray"},
	{name: "3x-ui.service", kind: "xray"},
	{name: "xray.service", kind: "xray"},
	{name: "tunnel.service", kind: "xray"},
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

func topologyBackpackUnits() []string {
	patterns := []string{
		"/etc/systemd/system/backpack-client-*.service",
		"/etc/systemd/system/backpack-server-*.service",
		"/etc/systemd/system/backpack-gre-*.service",
		"/etc/systemd/system/backpack-awg-*.service",
		"/etc/systemd/system/backpack-kernel-*.service",
		"/etc/systemd/system/backpack-l3-*.service",
		"/etc/systemd/system/multi-user.target.wants/backpack-client-*.service",
		"/etc/systemd/system/multi-user.target.wants/backpack-server-*.service",
		"/etc/systemd/system/multi-user.target.wants/backpack-gre-*.service",
		"/etc/systemd/system/multi-user.target.wants/backpack-awg-*.service",
		"/etc/systemd/system/multi-user.target.wants/backpack-kernel-*.service",
		"/etc/systemd/system/multi-user.target.wants/backpack-l3-*.service",
		"/usr/lib/systemd/system/backpack-client-*.service",
		"/usr/lib/systemd/system/backpack-server-*.service",
		"/usr/lib/systemd/system/backpack-gre-*.service",
		"/usr/lib/systemd/system/backpack-awg-*.service",
		"/usr/lib/systemd/system/backpack-kernel-*.service",
		"/usr/lib/systemd/system/backpack-l3-*.service",
		"/lib/systemd/system/backpack-client-*.service",
		"/lib/systemd/system/backpack-server-*.service",
		"/lib/systemd/system/backpack-gre-*.service",
		"/lib/systemd/system/backpack-awg-*.service",
		"/lib/systemd/system/backpack-kernel-*.service",
		"/lib/systemd/system/backpack-l3-*.service",
	}
	seen := make(map[string]bool)
	units := make([]string, 0, maxTopologyBackpackUnits)
	for _, pattern := range patterns {
		matches, err := filepath.Glob(pattern)
		if err != nil {
			continue
		}
		sort.Strings(matches)
		for _, path := range matches {
			unit := filepath.Base(path)
			if !isBackpackUnitName(unit) {
				continue
			}
			if !strings.HasSuffix(unit, ".service") || !validUnitName(unit) || seen[unit] {
				continue
			}
			seen[unit] = true
			units = append(units, unit)
			if len(units) >= maxTopologyBackpackUnits {
				return units
			}
		}
	}
	return units
}

func isBackpackUnitName(unit string) bool {
	return (strings.HasPrefix(unit, "backpack-client-") || strings.HasPrefix(unit, "backpack-server-") ||
		strings.HasPrefix(unit, "backpack-gre-") || strings.HasPrefix(unit, "backpack-awg-") ||
		strings.HasPrefix(unit, "backpack-kernel-") || strings.HasPrefix(unit, "backpack-l3-")) &&
		strings.HasSuffix(unit, ".service") && validUnitName(unit)
}

func backpackConfigPaths() []string {
	paths := make([]string, 0, maxTopologyConfigFiles)
	for _, pattern := range []string{"/etc/backpack/client-*.toml", "/etc/backpack/server-*.toml", "/etc/backpack/gre-*.toml", "/etc/backpack/awg-*.toml", "/etc/backpack/kernel-*.toml", "/etc/backpack/l3-*.toml"} {
		matches, err := filepath.Glob(pattern)
		if err != nil {
			continue
		}
		sort.Strings(matches)
		for _, path := range matches {
			paths = append(paths, path)
			if len(paths) >= maxTopologyConfigFiles {
				return paths
			}
		}
	}
	return paths
}

func configPathMatchesService(unit, execStart, path string) bool {
	if strings.Contains(execStart, path) {
		return true
	}
	for defaultPath := range defaultActiveConfigPaths(unit) {
		if defaultPath == path {
			return true
		}
	}
	return false
}

func defaultActiveConfigPaths(unit string) map[string]bool {
	switch unit {
	case "backpack.service":
		return map[string]bool{"/etc/backpack/config.json": true, "/etc/backpack/config.yaml": true,
			"/etc/backpack/config.yml": true, "/etc/backpack/config.toml": true}
	case "x-ui.service", "3x-ui.service":
		return map[string]bool{"/usr/local/x-ui/bin/config.json": true}
	case "xray.service", "tunnel.service":
		return map[string]bool{"/usr/local/etc/xray/config.json": true}
	default:
		return nil
	}
}

func topologyServiceStatus(active string) string {
	if active == "active" {
		return "active"
	}
	if active == "inactive" || active == "failed" || active == "deactivating" || active == "activating" {
		return "inactive"
	}
	return "unknown"
}

func collectTopologySystemd(ctx context.Context, units []string) []serviceStatus {
	if len(units) == 0 {
		return nil
	}
	args := append([]string{"show", topologySystemdProps}, units...)
	out, err := runSystemctl(ctx, args...)
	if err != nil && len(out) == 0 {
		return nil
	}
	return parseSystemctlShow(out)
}

func activeServiceSourceKey(services []topologyService, unit string) string {
	key := "systemd:" + unit
	for _, service := range services {
		if service.Key == key && service.Status == "active" {
			return key
		}
	}
	return ""
}

func bindEndpointToService(t *topologyInfo, endpoint topologyEndpoint, activeUnit string) topologyEndpoint {
	if activeUnit != "" {
		if key := activeServiceSourceKey(t.Services, activeUnit); key != "" {
			endpoint.SourceKey = key
			return endpoint
		}
	}
	configKey := "config:" + endpointServiceKind(endpoint.Kind)
	endpoint.SourceKey = configKey
	for _, service := range t.Services {
		if service.Key == configKey {
			return endpoint
		}
	}
	if len(t.Services) < maxTopologyServices {
		name := "Xray"
		if strings.Contains(endpoint.Kind, "backpack") {
			name = "BackPack"
		}
		t.Services = append(t.Services, topologyService{Key: configKey, Name: name, Kind: endpointServiceKind(endpoint.Kind),
			Status: "configured", Evidence: "config"})
	}
	return endpoint
}

func endpointServiceKind(kind string) string {
	if strings.Contains(kind, "backpack") {
		return "backpack"
	}
	return "xray"
}

func addTopologyReason(t *topologyInfo, reason string) {
	for _, existing := range t.Diagnostics.Reasons {
		if existing == reason {
			return
		}
	}
	if len(t.Diagnostics.Reasons) < maxTopologyDiagnosticsReasons {
		t.Diagnostics.Reasons = append(t.Diagnostics.Reasons, reason)
	}
}

func finishTopologyDiagnostics(t *topologyInfo) {
	if t.Diagnostics.Reasons == nil {
		t.Diagnostics.Reasons = make([]string, 0)
	}
	if len(t.Services) == 0 && len(t.Endpoints) == 0 {
		t.Diagnostics.Status = "empty"
		return
	}
	if len(t.Diagnostics.Reasons) > 0 {
		t.Diagnostics.Status = "partial"
		return
	}
	t.Diagnostics.Status = "complete"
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
	a.topologyDockerAt = nowFn()
	a.topologyDockerSeen = true
	a.topologyDockerOK = sec != nil && sec.Available
	a.topologyDockerMu.Unlock()
}

func (a *agent) topologyContainerSnapshot(maxAge time.Duration, now time.Time) ([]topologyContainerHint, bool, bool) {
	a.topologyDockerMu.RLock()
	defer a.topologyDockerMu.RUnlock()
	if !a.topologyDockerSeen || !a.topologyDockerOK {
		return nil, false, false
	}
	if now.Sub(a.topologyDockerAt) > maxAge {
		return nil, false, true
	}
	return append([]topologyContainerHint(nil), a.topologyDocker...), true, false
}

func collectTopologyWithContainers(containers []topologyContainerHint) *topologyInfo {
	return collectTopologyScan(containers, true, false)
}

func collectTopologyScan(containers []topologyContainerHint, dockerAvailable, dockerStale bool) *topologyInfo {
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
		Diagnostics: topologyDiagnostics{
			Reasons: make([]string, 0),
		},
	}
	if t.Host.Addresses == nil {
		t.Host.Addresses = make([]string, 0)
	}

	units := make([]string, 0, len(topologyUnits)+maxTopologyBackpackUnits)
	unitKinds := make(map[string]string, len(topologyUnits))
	for _, unit := range topologyUnits {
		units = append(units, unit.name)
		unitKinds[unit.name] = unit.kind
	}
	units = append(units, topologyBackpackUnits()...)
	for _, unit := range units[len(topologyUnits):] {
		unitKinds[unit] = "backpack"
	}
	systemd := collectTopologySystemd(context.Background(), units)
	activeConfigPaths := make(map[string]string)
	for _, svc := range systemd {
		if svc.Load == "not-found" {
			continue
		}
		kind := unitKinds[svc.Name]
		if kind == "" {
			continue
		}
		status := topologyServiceStatus(svc.Active)
		t.Services = append(t.Services, topologyService{
			Key:      "systemd:" + svc.Name,
			Name:     boundedTopologyString(svc.Name, 128),
			Kind:     kind,
			Status:   boundedTopologyString(status, 64),
			Evidence: "systemd",
		})
		if status == "active" {
			for _, item := range topologyConfigPaths {
				if configPathMatchesService(svc.Name, svc.execStart, item.path) {
					activeConfigPaths[item.path] = svc.Name
				}
			}
			for _, path := range backpackConfigPaths() {
				if strings.Contains(svc.execStart, path) {
					activeConfigPaths[path] = svc.Name
				}
			}
			for path := range defaultActiveConfigPaths(svc.Name) {
				activeConfigPaths[path] = svc.Name
			}
		}
		if len(t.Services) >= maxTopologyServices {
			break
		}
	}
	appendTopologyContainerServices(t, containers)
	if len(systemd) == 0 {
		addTopologyReason(t, "service_state_unavailable")
	}
	if !dockerAvailable {
		if dockerStale {
			addTopologyReason(t, "docker_cache_stale")
		} else {
			addTopologyReason(t, "docker_unavailable")
		}
	}
	if len(t.Host.Addresses) == 0 {
		addTopologyReason(t, "no_host_addresses")
	}

	seenFiles := make(map[string]bool)
	total := 0
	endpointKeys := make(map[string]bool)
	configReadLimited := false
	for _, item := range topologyConfigPaths {
		if seenFiles[item.path] {
			continue
		}
		if total >= maxTopologyTotalBytes {
			configReadLimited = true
			break
		}
		seenFiles[item.path] = true
		b, err := readTopologyFile(item.path, minInt(maxTopologyFileBytes, maxTopologyTotalBytes-total))
		if err != nil {
			if !os.IsNotExist(err) {
				configReadLimited = true
			}
			continue
		}
		if len(b) == 0 {
			continue
		}
		total += len(b)
		source := filepath.Base(item.path)
		switch item.kind {
		case "backpack":
			for _, endpoint := range parseBackpackEndpoints(item.path, b) {
				endpoint = bindEndpointToService(t, endpoint, activeConfigPaths[item.path])
				if endpointKeys[endpoint.Key] || len(t.Endpoints) >= maxTopologyEndpoints {
					continue
				}
				endpointKeys[endpoint.Key] = true
				t.Endpoints = append(t.Endpoints, endpoint)
			}
		case "xray":
			endpoints := parseXrayConfig(b, source)
			for _, endpoint := range endpoints {
				endpoint = bindEndpointToService(t, endpoint, activeConfigPaths[item.path])
				if len(t.Endpoints) >= maxTopologyEndpoints {
					configReadLimited = true
					break
				}
				if endpointKeys[endpoint.Key] {
					continue
				}
				endpointKeys[endpoint.Key] = true
				t.Endpoints = append(t.Endpoints, endpoint)
			}
		}
	}
	for _, path := range backpackConfigPaths() {
		if len(seenFiles) >= maxTopologyConfigFiles || total >= maxTopologyTotalBytes {
			configReadLimited = true
			break
		}
		if seenFiles[path] || total >= maxTopologyTotalBytes {
			continue
		}
		seenFiles[path] = true
		b, err := readTopologyFile(path, minInt(maxTopologyFileBytes, maxTopologyTotalBytes-total))
		if err != nil {
			if !os.IsNotExist(err) {
				configReadLimited = true
			}
			continue
		}
		if len(b) == 0 {
			continue
		}
		total += len(b)
		endpoints := parseBackpackEndpoints(path, b)
		for _, endpoint := range endpoints {
			endpoint = bindEndpointToService(t, endpoint, activeConfigPaths[path])
			if endpointKeys[endpoint.Key] {
				continue
			}
			if len(t.Endpoints) >= maxTopologyEndpoints {
				configReadLimited = true
				break
			}
			endpointKeys[endpoint.Key] = true
			t.Endpoints = append(t.Endpoints, endpoint)
		}
	}
	if configReadLimited {
		addTopologyReason(t, "config_read_limited")
	}
	if len(t.Endpoints) == 0 {
		addTopologyReason(t, "no_endpoint_config")
	}
	finishTopologyDiagnostics(t)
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
		{kind: "mit_panel", name: "MIT Panel", needles: []string{"mit-panel"}},
		{kind: "sing-box", name: "sing-box", needles: []string{"sing-box", "singbox"}},
	}
	seen := make(map[string]bool)
	for _, svc := range t.Services {
		seen[svc.Kind] = true
	}
	for _, c := range containers {
		probe := strings.ToLower(c.name + " " + c.image)
		if candidate, ok := classifyXrayContainer(probe); ok && !seen[candidate.kind] {
			t.Services = append(t.Services, topologyService{Key: "container:" + candidate.kind, Name: candidate.name,
				Kind: candidate.kind, Status: containerTopologyStatus(c.state), Evidence: "container"})
			seen[candidate.kind] = true
		}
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
		return "active"
	}
	if state != "" {
		return "inactive"
	}
	return "unknown"
}

func classifyXrayContainer(probe string) (topologyContainerService, bool) {
	tokens := topologyTokens(probe)
	for _, token := range tokens {
		if token == "xray" {
			return topologyContainerService{kind: "xray", name: "Xray"}, true
		}
	}
	if strings.Contains(probe, "x-ui") || strings.Contains(probe, "3x-ui") {
		return topologyContainerService{kind: "xray", name: "Xray"}, true
	}
	if topologyHasToken(tokens, "tunnel") && !topologyHasDatabaseToken(tokens) {
		return topologyContainerService{kind: "xray", name: "Xray"}, true
	}
	return topologyContainerService{}, false
}

func topologyHasToken(tokens []string, want string) bool {
	for _, token := range tokens {
		if token == want {
			return true
		}
	}
	return false
}

func topologyHasDatabaseToken(tokens []string) bool {
	for _, token := range tokens {
		switch token {
		case "db", "database", "postgres", "postgresql", "mariadb", "mysql", "mongo", "mongodb", "redis":
			return true
		}
	}
	return false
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
		addr, transport := parseBackpackClientTOML(b)
		if addr == "" {
			return topologyEndpoint{}, false
		}
		return backpackEndpointWithProtocol(addr, source, transport)
	}
	var cfg struct {
		RemoteAddr string `json:"remote_addr"`
		Protocol   string `json:"protocol"`
		Transport  string `json:"transport"`
		Network    string `json:"network"`
	}
	addr := ""
	transport := ""
	if json.Unmarshal(b, &cfg) == nil {
		addr = strings.TrimSpace(cfg.RemoteAddr)
		transport = firstNonEmpty(cfg.Protocol, cfg.Transport, cfg.Network)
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
				continue
			}
			for _, key := range []string{"protocol", "transport", "network"} {
				prefix := []byte(key + ":")
				if bytes.HasPrefix(line, prefix) {
					value := strings.TrimSpace(strings.TrimPrefix(string(line), string(prefix)))
					transport = strings.Trim(value, "\"' \t\r")
					break
				}
			}
		}
	}
	if addr == "" {
		return topologyEndpoint{}, false
	}
	return backpackEndpointWithProtocol(addr, source, transport)
}

func backpackEndpoint(addr, source string) (topologyEndpoint, bool) {
	return backpackEndpointWithProtocol(addr, source, "")
}

func backpackEndpointWithProtocol(addr, source, transport string) (topologyEndpoint, bool) {
	host, port, protocol, ok := parseRemoteAddress(addr)
	if !ok {
		return topologyEndpoint{}, false
	}
	if protocol == "unknown" && strings.TrimSpace(transport) != "" {
		protocol = cleanTopologyProtocol(transport)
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

func firstNonEmpty(values ...string) string {
	for _, value := range values {
		if strings.TrimSpace(value) != "" {
			return strings.TrimSpace(value)
		}
	}
	return ""
}

// parseBackpackClientTOML reads only [client].remote_addr. Other keys and
// sections (which may contain secrets or user configuration) are ignored.
func parseBackpackClientTOML(b []byte) (string, string) {
	inClient := false
	address, transport := "", ""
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
		if !ok {
			continue
		}
		key = strings.TrimSpace(key)
		value = strings.TrimSpace(value)
		if key != "remote_addr" && key != "protocol" && key != "transport" && key != "network" {
			continue
		}
		var parsed string
		if strings.HasPrefix(value, "\"") {
			if unquoted, err := strconv.Unquote(value); err == nil {
				parsed = strings.TrimSpace(unquoted)
			} else {
				continue
			}
		} else if strings.HasPrefix(value, "'") {
			if len(value) < 2 || value[len(value)-1] != '\'' {
				continue
			}
			parsed = strings.TrimSpace(value[1 : len(value)-1])
		} else {
			if i := strings.IndexByte(value, '#'); i >= 0 {
				value = value[:i]
			}
			parsed = strings.TrimSpace(value)
		}
		if key == "remote_addr" {
			address = parsed
		} else if transport == "" {
			transport = parsed
		}
	}
	return address, transport
}

func parseBackpackL3DialTOML(b []byte, source string) []topologyEndpoint {
	inL3 := false
	mode, carrier, address, portProtocol := "", "", "", ""
	var ports []int
	for _, raw := range bytes.Split(b, []byte("\n")) {
		line := strings.TrimSpace(strings.TrimSuffix(string(raw), "\r"))
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		if strings.HasPrefix(line, "[") && strings.HasSuffix(line, "]") {
			inL3 = strings.EqualFold(strings.TrimSpace(line[1:len(line)-1]), "l3")
			continue
		}
		if !inL3 {
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		key = strings.TrimSpace(key)
		switch key {
		case "mode", "carrier", "addr", "port_protocol":
			parsed, ok := parseTOMLString(value)
			if !ok {
				continue
			}
			switch key {
			case "mode":
				mode = parsed
			case "carrier":
				carrier = parsed
			case "addr":
				address = parsed
			case "port_protocol":
				portProtocol = parsed
			}
		case "ports":
			ports = parseTOMLPorts(value, maxTopologyBackpackPorts)
		}
	}
	if !strings.EqualFold(mode, "dial") || !strings.EqualFold(carrier, "gre") || !validTopologyRemoteTarget(address) {
		return nil
	}
	protocol := cleanTopologyProtocol("gre/" + portProtocol)
	if protocol == "unknown" || len(ports) == 0 {
		return nil
	}
	out := make([]topologyEndpoint, 0, minInt(len(ports), maxTopologyEndpoints))
	for _, port := range ports {
		p := port
		key := "backpack-l3:" + address + ":" + strconv.Itoa(port)
		out = append(out, topologyEndpoint{Key: boundedTopologyString(key+":"+filepath.Base(source), 128),
			Kind: "backpack_l3_dial", SourceKey: "config:backpack", RemoteAddress: address,
			RemotePort: &p, Protocol: protocol, Evidence: "backpack_config"})
		if len(out) >= maxTopologyEndpoints {
			break
		}
	}
	return out
}

func parseTOMLString(raw string) (string, bool) {
	value := strings.TrimSpace(raw)
	if comment := strings.IndexByte(value, '#'); comment >= 0 {
		value = strings.TrimSpace(value[:comment])
	}
	if strings.HasPrefix(value, "\"") {
		parsed, err := strconv.Unquote(value)
		return strings.TrimSpace(parsed), err == nil
	}
	if strings.HasPrefix(value, "'") {
		if len(value) < 2 || value[len(value)-1] != '\'' {
			return "", false
		}
		return strings.TrimSpace(value[1 : len(value)-1]), true
	}
	return strings.TrimSpace(value), value != ""
}

func parseTOMLPorts(raw string, max int) []int {
	value := strings.TrimSpace(raw)
	if len(value) < 2 || value[0] != '[' || value[len(value)-1] != ']' {
		return nil
	}
	seen := make(map[int]bool)
	ports := make([]int, 0)
	for _, item := range strings.Split(value[1:len(value)-1], ",") {
		item = strings.TrimSpace(item)
		if item == "" {
			continue
		}
		if strings.HasPrefix(item, "\"") || strings.HasPrefix(item, "'") {
			parsed, ok := parseTOMLString(item)
			if !ok {
				continue
			}
			item = parsed
		}
		port, err := strconv.Atoi(item)
		if err != nil || port < 1 || port > 65535 || seen[port] {
			continue
		}
		seen[port] = true
		ports = append(ports, port)
		if len(ports) >= max {
			break
		}
	}
	return ports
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
	protocol := strings.ToLower(strings.TrimSpace(value))
	switch protocol {
	case "tcp", "udp", "http", "https", "tcp,udp", "tcpmux", "stealth", "ws", "wss", "wsmux", "wssmux", "kcp", "quic", "xdi", "pck", "sni", "spoof", "gre/tcp":
		return protocol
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
		protocolName := strings.ToLower(strings.TrimSpace(inbound.Protocol))
		if (protocolName != "dokodemo-door" && protocolName != "tunnel") || inbound.Settings.FollowRedirect {
			continue
		}
		remote := strings.TrimSpace(inbound.Settings.Address)
		if !validTopologyRemoteTarget(remote) {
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
		kind, evidence := "xray_dokodemo", "xray_dokodemo"
		if protocolName == "tunnel" {
			kind, evidence = "xray_tunnel", "xray_tunnel"
		}
		out = append(out, topologyEndpoint{Key: boundedTopologyString(key+":"+source, 128), Kind: kind, SourceKey: "config:xray", LocalPort: localPort, RemoteAddress: remote, RemotePort: remotePort, Protocol: protocol, Evidence: evidence})
		if len(out) >= maxTopologyEndpoints {
			break
		}
	}
	return out
}

func validTopologyRemoteTarget(host string) bool {
	if !validTopologyHost(host) || strings.EqualFold(host, "localhost") {
		return false
	}
	if ip := net.ParseIP(host); ip != nil {
		return !ip.IsLoopback() && !ip.IsUnspecified() && !ip.IsMulticast()
	}
	return true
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
