package main

import (
	"context"
	"encoding/json"
	"net"
	"strings"
	"testing"
	"time"
)

func TestParseBackpackClientTOML(t *testing.T) {
	input := []byte(`[client]
remote_addr = "203.0.113.42:8080"
password = "must-not-be-emitted"
[server]
remote_addr = "203.0.113.88:9999"
`)
	got, ok := parseBackpackConfig(input, "client-8080.toml")
	if !ok {
		t.Fatal("expected the client remote_addr to be recognized")
	}
	if got.Kind != "backpack_client" || got.Evidence != "backpack_config" || got.SourceKey != "config:backpack" ||
		got.RemoteAddress != "203.0.113.42" || got.RemotePort == nil || *got.RemotePort != 8080 || got.Protocol != "unknown" {
		t.Fatalf("unexpected endpoint: %+v", got)
	}
	encoded, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(encoded), "must-not-be-emitted") || strings.Contains(string(encoded), "203.0.113.88") {
		t.Fatalf("TOML secrets or server-only data leaked: %s", encoded)
	}
}

func TestBackpackClientAndServerKindsAreExplicit(t *testing.T) {
	input := []byte("[client]\nremote_addr = \"203.0.113.42:8080\"\n")
	client, ok := parseBackpackConfig(input, "client-8080.toml")
	if !ok || client.Kind != "backpack_client" {
		t.Fatalf("client config kind = %q, ok=%t", client.Kind, ok)
	}
	server, ok := parseBackpackConfig(input, "server-8080.toml")
	if !ok || server.Kind != "backpack_server" {
		t.Fatalf("server config kind = %q, ok=%t", server.Kind, ok)
	}
}

func TestBackpackGreDialReadsOnlyRemoteAddressPortsAndTransport(t *testing.T) {
	input := []byte(`[metadata]
token = "top-secret"
[l3]
mode = "dial"
carrier = "gre"
addr = "198.51.100.42"
local_ip = "192.0.2.1/30"
peer_ip = "192.0.2.2"
ports = ["731", "5200", "2477", "7701", "4126", "19990", "3396", "8000", "4000", "8787"]
accept_udp = false
port_protocol = "tcp"
`)
	got := parseBackpackL3DialTOML(input, "gre-iran.toml")
	if len(got) != 10 {
		t.Fatalf("got %d GRE routes, want 10: %+v", len(got), got)
	}
	for i, endpoint := range got {
		if endpoint.Kind != "backpack_l3_dial" || endpoint.Evidence != "backpack_config" || endpoint.SourceKey != "config:backpack" ||
			endpoint.RemoteAddress != "198.51.100.42" || endpoint.RemotePort == nil || endpoint.Protocol != "gre/tcp" {
			t.Fatalf("unexpected GRE endpoint %d: %+v", i, endpoint)
		}
	}
	encoded, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	for _, private := range []string{"top-secret", "192.0.2.1", "192.0.2.2", "accept_udp", "local_ip", "peer_ip"} {
		if strings.Contains(string(encoded), private) {
			t.Fatalf("private L3 config %q leaked: %s", private, encoded)
		}
	}
	if !isBackpackUnitName("backpack-gre-iran.service") || len(parseTOMLPorts(`["731", 5200, 0, 70000, "bad", "731"]`, 10)) != 2 {
		t.Fatal("GRE unit or bounded port parsing failed")
	}
	if endpoints := parseBackpackL3DialTOML([]byte(`[l3]
mode="listen"
carrier="gre"
addr="198.51.100.42"
ports=[731]
port_protocol="tcp"
`), "gre-iran.toml"); len(endpoints) != 0 {
		t.Fatalf("non-dial GRE config emitted routes: %+v", endpoints)
	}
}

func TestBackpackProtocolOnlyUsesExplicitTransport(t *testing.T) {
	got, ok := parseBackpackConfig([]byte("[client]\nremote_addr = \"203.0.113.42:8080\"\ntransport = \"tcpmux\"\n"), "client-8080.toml")
	if !ok || got.Protocol != "tcpmux" {
		t.Fatalf("explicit BackPack transport was not retained: %+v, ok=%t", got, ok)
	}
	got, ok = parseBackpackConfig([]byte(`{"remote_addr":"203.0.113.42:8080","transport":"udp"}`), "client.json")
	if !ok || got.Protocol != "udp" {
		t.Fatalf("explicit JSON transport was not retained: %+v, ok=%t", got, ok)
	}
	for _, protocol := range []string{"tcp,udp", "wss", "kcp", "quic", "xdi", "pck"} {
		if got := cleanTopologyProtocol(protocol); got != protocol {
			t.Errorf("explicit protocol %q normalized to %q", protocol, got)
		}
	}
}

func TestParseBackpackJSONDoesNotGuessProtocol(t *testing.T) {
	got, ok := parseBackpackConfig([]byte(`{"remote_addr":"203.0.113.42:8080","token":"secret"}`), "config.json")
	if !ok || got.Protocol != "unknown" || got.RemoteAddress != "203.0.113.42" || got.RemotePort == nil || *got.RemotePort != 8080 {
		t.Fatalf("unexpected endpoint: %+v, ok=%t", got, ok)
	}
}

func TestParseXrayOnlyExplicitDokodemoDestinations(t *testing.T) {
	input := []byte(`{
  "inbounds": [
    {"port": 18080, "protocol": "dokodemo-door", "settings": {"address": "203.0.113.42", "port": 8080, "network": "tcp"}},
    {"port": 443, "protocol": "vless", "settings": {"clients": [{"id": "client-secret-uuid", "email": "customer@example.com"}]}},
    {"port": 1234, "protocol": "dokodemo-door", "settings": {"address": "198.51.100.44", "port": 443, "followRedirect": true}}
  ],
  "outbounds": [{"settings": {"servers": [{"address": "198.51.100.99", "password": "outbound-secret"}]}}]
}`)
	got := parseXrayConfig(input, "config.json")
	if len(got) != 1 {
		t.Fatalf("got %d endpoints, want 1: %+v", len(got), got)
	}
	ep := got[0]
	if ep.Kind != "xray_dokodemo" || ep.Evidence != "xray_dokodemo" || ep.SourceKey != "config:xray" ||
		ep.RemoteAddress != "203.0.113.42" || ep.RemotePort == nil || *ep.RemotePort != 8080 ||
		ep.LocalPort == nil || *ep.LocalPort != 18080 || ep.Protocol != "tcp" {
		t.Fatalf("unexpected endpoint: %+v", ep)
	}
	encoded, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{"client-secret-uuid", "customer@example.com", "outbound-secret", "198.51.100.99"} {
		if strings.Contains(string(encoded), secret) {
			t.Fatalf("unexpected config data %q leaked: %s", secret, encoded)
		}
	}
}

func TestCollectHostAddressesFiltersAndBounds(t *testing.T) {
	ips := []net.IP{
		net.ParseIP("10.0.0.1"),
		net.ParseIP("203.0.113.10"),
		net.ParseIP("203.0.113.10"),
		net.ParseIP("127.0.0.1"),
		net.ParseIP("169.254.1.2"),
		net.ParseIP("224.0.0.1"),
		net.ParseIP("::"),
	}
	for i := 0; i < maxTopologyAddresses+3; i++ {
		ips = append(ips, net.ParseIP("2001:db8::"+itoa(i+1)))
	}
	got := cleanTopologyIPs(ips)
	if len(got) != maxTopologyAddresses {
		t.Fatalf("got %d addresses, want cap %d: %v", len(got), maxTopologyAddresses, got)
	}
	for _, value := range got {
		ip := net.ParseIP(value)
		if ip == nil || ip.IsLoopback() || ip.IsLinkLocalUnicast() || ip.IsLinkLocalMulticast() || !ip.IsGlobalUnicast() {
			t.Fatalf("invalid host address included: %q", value)
		}
	}
}

func TestTopologySlowSectionRestoreAndPayload(t *testing.T) {
	if topologyInterval != 15*time.Minute {
		t.Fatalf("topology interval = %s, want 15m", topologyInterval)
	}
	st := slowStore{}
	original := &topologyInfo{
		CollectedAt: "2026-12-29T05:00:00Z",
		Host:        topologyHost{Hostname: "iran-edge", Addresses: []string{"203.0.113.42"}},
		Diagnostics: topologyDiagnostics{Status: "complete", Reasons: []string{}},
		Endpoints: []topologyEndpoint{{Key: "backpack:203.0.113.42:8080", Kind: "backpack", SourceKey: "config:backpack",
			RemoteAddress: "203.0.113.42", RemotePort: ptr(8080), Protocol: "unknown", Evidence: "backpack_config"}},
	}
	st.setTopology(original)
	first := st.take()
	if first.topology == nil || first.topology.CollectedAt != original.CollectedAt {
		t.Fatalf("topology not taken: %+v", first.topology)
	}
	st.restore(first)
	retried := st.take()
	if retried.topology == nil || retried.topology.CollectedAt != original.CollectedAt {
		t.Fatalf("failed heartbeat did not restore topology: %+v", retried.topology)
	}
	p := &payload{V: 2, Topology: retried.topology}
	encoded, _, err := encodePayload(p, maxPayloadBytes)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(encoded), `"topology":{"collected_at":"2026-12-29T05:00:00Z"`) {
		t.Fatalf("topology wire shape missing: %s", encoded)
	}
}

func TestTopologyContainerEvidenceIsCanonicalAndCached(t *testing.T) {
	a := &agent{}
	sec := &dockerSection{Available: true}
	containers := []dockerContainer{
		{Name: "/mit-panel-secret-instance", Image: "private-registry.invalid/mit-panel:abc123", State: "running", ID: "sensitive-id"},
		{Name: "/customer-proxy", Image: "private-registry.invalid/other:latest", State: "running"},
		{Name: "/tunnel", Image: "private-registry.invalid/generic:latest", State: "running"},
	}
	sec.Containers = &containers
	a.cacheTopologyContainers(sec)
	hints, available, stale := a.topologyContainerSnapshot(time.Minute, nowFn())
	if len(hints) != 3 || !available || stale {
		t.Fatalf("cached %d container hints available=%t stale=%t, want 3/fresh", len(hints), available, stale)
	}
	topology := &topologyInfo{Services: []topologyService{}}
	appendTopologyContainerServices(topology, hints)
	if len(topology.Services) != 2 {
		t.Fatalf("unexpected canonical services: %+v", topology.Services)
	}
	byKind := make(map[string]topologyService)
	for _, svc := range topology.Services {
		byKind[svc.Kind] = svc
	}
	if byKind["mit_panel"].Key != "container:mit_panel" || byKind["mit_panel"].Name != "MIT Panel" ||
		byKind["mit_panel"].Status != "active" || byKind["mit_panel"].Evidence != "container" ||
		byKind["xray"].Name != "Xray" || byKind["xray"].Status != "active" {
		t.Fatalf("unexpected canonical services: %+v", topology.Services)
	}
	encoded, err := json.Marshal(topology)
	if err != nil {
		t.Fatal(err)
	}
	for _, private := range []string{"secret-instance", "private-registry", "abc123", "sensitive-id", "customer-proxy"} {
		if strings.Contains(string(encoded), private) {
			t.Fatalf("private container metadata %q leaked: %s", private, encoded)
		}
	}
}

func TestTopologyContainerCacheAgeAndAvailability(t *testing.T) {
	oldNow := nowFn
	base := time.Date(2026, 12, 29, 12, 0, 0, 0, time.UTC)
	nowFn = func() time.Time { return base }
	t.Cleanup(func() { nowFn = oldNow })
	a := &agent{}
	containers := []dockerContainer{{Name: "xray", State: "running"}}
	a.cacheTopologyContainers(&dockerSection{Available: true, Containers: &containers})
	got, available, stale := a.topologyContainerSnapshot(time.Minute, base.Add(30*time.Second))
	if len(got) != 1 || !available || stale {
		t.Fatalf("fresh snapshot = %d, available=%t stale=%t", len(got), available, stale)
	}
	got, available, stale = a.topologyContainerSnapshot(time.Minute, base.Add(2*time.Minute))
	if len(got) != 0 || available || !stale {
		t.Fatalf("stale snapshot = %d, available=%t stale=%t", len(got), available, stale)
	}
	a.cacheTopologyContainers(&dockerSection{Available: false})
	got, available, stale = a.topologyContainerSnapshot(time.Minute, base.Add(2*time.Minute))
	if len(got) != 0 || available || stale {
		t.Fatalf("unavailable snapshot = %d, available=%t stale=%t", len(got), available, stale)
	}
}

func TestCollectTopologySystemdIncludesExecStartOnlyForTopology(t *testing.T) {
	old := runSystemctl
	defer func() { runSystemctl = old }()
	var gotArgs []string
	runSystemctl = func(_ context.Context, args ...string) ([]byte, error) {
		gotArgs = args
		return []byte(showSample), nil
	}
	got := collectTopologySystemd(context.Background(), []string{"backpack-client-8080.service"})
	if len(got) != 3 || !strings.Contains(got[0].execStart, "/etc/backpack/client-8080.toml") {
		t.Fatalf("topology systemd result missing ExecStart: %+v", got)
	}
	if len(gotArgs) < 2 || gotArgs[1] != topologySystemdProps {
		t.Fatalf("topology systemd args = %v", gotArgs)
	}
}

func TestClassifyMarzbanContainersSeparatesNodeAndDatabase(t *testing.T) {
	cases := []struct {
		name string
		want string
	}{
		{name: "/marzban-node", want: "marzban_node"},
		{name: "gozargah/marzban-node:latest", want: "marzban_node"},
		{name: "/marzban", want: "marzban"},
		{name: "marzban-db", want: ""},
		{name: "marzban-postgres", want: ""},
		{name: "postgres:16", want: ""},
	}
	for _, tc := range cases {
		got, ok := classifyMarzbanContainer(tc.name)
		if tc.want == "" {
			if ok {
				t.Errorf("%q classified as %+v, want ignored", tc.name, got)
			}
			continue
		}
		if !ok || got.kind != tc.want {
			t.Errorf("%q classified as %+v, ok=%t; want kind %q", tc.name, got, ok, tc.want)
		}
	}

	topology := &topologyInfo{Services: []topologyService{}}
	appendTopologyContainerServices(topology, []topologyContainerHint{
		{name: "marzban-node", state: "running"},
		{name: "marzban-db", image: "postgres:16", state: "running"},
	})
	if len(topology.Services) != 1 || topology.Services[0].Kind != "marzban_node" {
		t.Fatalf("node/database service classification = %+v, want only marzban_node", topology.Services)
	}
}

func TestClassifyTunnelContainerAsXray(t *testing.T) {
	for _, probe := range []string{"/tunnel", "acme/tunnel:latest", "xray-core:1.8"} {
		got, ok := classifyXrayContainer(probe)
		if !ok || got.kind != "xray" || got.name != "Xray" {
			t.Errorf("%q classified as %+v, ok=%t", probe, got, ok)
		}
	}
	if _, ok := classifyXrayContainer("/tunnel-db"); ok {
		t.Fatal("database tunnel container must not be classified as Xray")
	}
}

func TestXrayTunnelSkipsLoopbackWithoutPortAndKeepsLaterRemote(t *testing.T) {
	input := []byte(`{
  "inbounds": [
    {"port": 18080, "protocol": "tunnel", "settings": {"address": "localhost"}},
    {"port": 18081, "protocol": "tunnel", "settings": {"address": "127.0.0.1"}},
    {"port": 18082, "protocol": "tunnel", "settings": {"address": "203.0.113.42", "port": 8080, "network": "tcp,udp"}}
  ]
}`)
	got := parseXrayConfig(input, "config.json")
	if len(got) != 1 {
		t.Fatalf("got %d tunnel routes, want only valid remote route: %+v", len(got), got)
	}
	if got[0].Kind != "xray_tunnel" || got[0].Evidence != "xray_tunnel" || got[0].RemoteAddress != "203.0.113.42" ||
		got[0].RemotePort == nil || *got[0].RemotePort != 8080 || got[0].Protocol != "tcp,udp" {
		t.Fatalf("unexpected tunnel endpoint: %+v", got[0])
	}
}

func TestTopologyActiveConfigLinksToActiveSystemdService(t *testing.T) {
	topology := &topologyInfo{Services: []topologyService{{Key: "systemd:backpack-client-8080.service", Kind: "backpack", Status: "active", Evidence: "systemd"}}}
	endpoint := topologyEndpoint{Kind: "backpack_client", SourceKey: "config:backpack"}
	got := bindEndpointToService(topology, endpoint, "backpack-client-8080.service")
	if got.SourceKey != "systemd:backpack-client-8080.service" || len(topology.Services) != 1 {
		t.Fatalf("active config was not linked to active service: endpoint=%+v services=%+v", got, topology.Services)
	}

	topology = &topologyInfo{Services: []topologyService{{Key: "systemd:x-ui.service", Kind: "xray", Status: "inactive", Evidence: "systemd"}}}
	got = bindEndpointToService(topology, topologyEndpoint{Kind: "xray_dokodemo"}, "x-ui.service")
	if got.SourceKey != "config:xray" || len(topology.Services) != 2 || topology.Services[1].Status != "configured" {
		t.Fatalf("inactive config must remain unverified: endpoint=%+v services=%+v", got, topology.Services)
	}
	if !configPathMatchesService("x-ui.service", "", "/usr/local/x-ui/bin/config.json") {
		t.Fatal("known active x-ui default config was not recognized")
	}
}

func TestTopologyDiagnosticsBoundedAndMeaningful(t *testing.T) {
	empty := &topologyInfo{Services: []topologyService{}, Endpoints: []topologyEndpoint{}, Diagnostics: topologyDiagnostics{Reasons: []string{}}}
	addTopologyReason(empty, "no_endpoint_config")
	addTopologyReason(empty, "no_endpoint_config")
	finishTopologyDiagnostics(empty)
	if empty.Diagnostics.Status != "empty" || len(empty.Diagnostics.Reasons) != 1 || empty.Diagnostics.Reasons[0] != "no_endpoint_config" {
		t.Fatalf("unexpected empty diagnostics: %+v", empty.Diagnostics)
	}
	partial := &topologyInfo{Services: []topologyService{{Kind: "xray"}}, Endpoints: []topologyEndpoint{}, Diagnostics: topologyDiagnostics{Reasons: []string{"docker_unavailable"}}}
	finishTopologyDiagnostics(partial)
	if partial.Diagnostics.Status != "partial" {
		t.Fatalf("partial diagnostics status = %q", partial.Diagnostics.Status)
	}
	complete := &topologyInfo{Services: []topologyService{{Kind: "xray"}}, Endpoints: []topologyEndpoint{}, Diagnostics: topologyDiagnostics{}}
	finishTopologyDiagnostics(complete)
	if complete.Diagnostics.Status != "complete" || complete.Diagnostics.Reasons == nil {
		t.Fatalf("complete diagnostics = %+v", complete.Diagnostics)
	}
}
