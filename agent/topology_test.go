package main

import (
	"encoding/json"
	"net"
	"strings"
	"testing"
	"time"
)

func TestParseBackpackClientTOML(t *testing.T) {
	input := []byte(`[client]
remote_addr = "89.44.242.30:8080"
password = "must-not-be-emitted"
[server]
remote_addr = "203.0.113.88:9999"
`)
	got, ok := parseBackpackConfig(input, "client-8080.toml")
	if !ok {
		t.Fatal("expected the client remote_addr to be recognized")
	}
	if got.Kind != "backpack_client" || got.Evidence != "backpack_config" || got.SourceKey != "config:backpack" ||
		got.RemoteAddress != "89.44.242.30" || got.RemotePort == nil || *got.RemotePort != 8080 || got.Protocol != "unknown" {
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
	input := []byte("[client]\nremote_addr = \"89.44.242.30:8080\"\n")
	client, ok := parseBackpackConfig(input, "client-8080.toml")
	if !ok || client.Kind != "backpack_client" {
		t.Fatalf("client config kind = %q, ok=%t", client.Kind, ok)
	}
	server, ok := parseBackpackConfig(input, "server-8080.toml")
	if !ok || server.Kind != "backpack_server" {
		t.Fatalf("server config kind = %q, ok=%t", server.Kind, ok)
	}
}

func TestParseBackpackJSONDoesNotGuessProtocol(t *testing.T) {
	got, ok := parseBackpackConfig([]byte(`{"remote_addr":"89.44.242.30:8080","token":"secret"}`), "config.json")
	if !ok || got.Protocol != "unknown" || got.RemoteAddress != "89.44.242.30" || got.RemotePort == nil || *got.RemotePort != 8080 {
		t.Fatalf("unexpected endpoint: %+v, ok=%t", got, ok)
	}
}

func TestParseXrayOnlyExplicitDokodemoDestinations(t *testing.T) {
	input := []byte(`{
  "inbounds": [
    {"port": 18080, "protocol": "dokodemo-door", "settings": {"address": "89.44.242.30", "port": 8080, "network": "tcp"}},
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
		ep.RemoteAddress != "89.44.242.30" || ep.RemotePort == nil || *ep.RemotePort != 8080 ||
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
		Host:        topologyHost{Hostname: "iran-edge", Addresses: []string{"89.44.242.30"}},
		Endpoints: []topologyEndpoint{{Key: "backpack:89.44.242.30:8080", Kind: "backpack", SourceKey: "config:backpack",
			RemoteAddress: "89.44.242.30", RemotePort: ptr(8080), Protocol: "unknown", Evidence: "backpack_config"}},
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
	}
	sec.Containers = &containers
	a.cacheTopologyContainers(sec)
	hints := a.topologyContainerSnapshot()
	if len(hints) != 2 {
		t.Fatalf("cached %d container hints, want 2", len(hints))
	}
	topology := &topologyInfo{Services: []topologyService{}}
	appendTopologyContainerServices(topology, hints)
	if len(topology.Services) != 1 || topology.Services[0].Key != "container:mit_panel" || topology.Services[0].Name != "MIT Panel" ||
		topology.Services[0].Status != "running" || topology.Services[0].Evidence != "container" {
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
