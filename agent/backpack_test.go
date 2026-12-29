package main

import (
	"encoding/json"
	"strconv"
	"strings"
	"testing"
)

func TestParseBackpackReverseTransportsAndFailover(t *testing.T) {
	transports := []string{"tcp", "tcpmux", "ws", "wss", "wsmux", "wssmux", "udp", "kcp", "quic", "stealth", "xdi", "spoof", "pck", "sni", "sudoku", "ledger", "tide", "chameleon"}
	for _, transport := range transports {
		config := "[client]\nremote_addr = \"203.0.113.10:443\"\ntransport = \"" + transport + "\"\n"
		got := parseBackpackEndpoints("client.toml", []byte(config))
		if len(got) != 1 || got[0].Kind != "backpack_client" || got[0].Direction != "dial" || got[0].Protocol != transport || got[0].SourceKey != "config:backpack" {
			t.Errorf("transport %q: got %#v", transport, got)
		}
	}

	got := parseBackpackEndpoints("client.toml", []byte(`[client]
remote_addr = "203.0.113.10:443"
fallback_addrs = ["203.0.113.11:443"]
transport = "tcp"
fallback_transports = ["wss", "chameleon"]
`))
	if len(got) != 6 {
		t.Fatalf("got %d endpoint alternatives, want 6: %#v", len(got), got)
	}
	if got[0].RemoteAddress != "203.0.113.10" || got[3].RemoteAddress != "203.0.113.11" || !strings.Contains(got[1].Evidence, "transport_failover") || !strings.Contains(got[3].Evidence, "address_failover") {
		t.Fatalf("failover evidence was not preserved: %#v", got)
	}
}

func TestParseBackpackListenerL3KernelAndAWG(t *testing.T) {
	reverse := parseBackpackEndpoints("server.toml", []byte(`[server]
bind_addr = "0.0.0.0:8443"
transport = "tcpmux"
fallback_transports = ["sudoku"]
`))
	if len(reverse) != 2 || reverse[0].Kind != "backpack_server" || reverse[0].Direction != "listen" || reverse[0].LocalPort == nil || *reverse[0].LocalPort != 8443 || reverse[1].Protocol != "sudoku" {
		t.Fatalf("server listener not parsed: %#v", reverse)
	}

	l3 := parseBackpackEndpoints("l3.toml", []byte(`[l3]
mode = "dial"
addr = "198.51.100.7:9443"
carrier = "masque"
token = "DO_NOT_RETURN_THIS"
masque_key = "also-secret"
`))
	if len(l3) != 1 || l3[0].Kind != "backpack_l3_dial" || l3[0].Protocol != "masque" || l3[0].RemotePort == nil || *l3[0].RemotePort != 9443 {
		t.Fatalf("MASQUE L3 endpoint not parsed: %#v", l3)
	}

	kernel := parseBackpackEndpoints("kernel.toml", []byte(`[kernel]
method = "fou-gre"
role = "kharej"
remote_addr = "198.51.100.8"
port = 5555
token = "TOP_SECRET"
`))
	if len(kernel) != 1 || kernel[0].Kind != "backpack_kernel_peer" || kernel[0].Direction != "peer" || kernel[0].Protocol != "kernel/fou-gre" || kernel[0].RemotePort == nil || *kernel[0].RemotePort != 5555 {
		t.Fatalf("kernel endpoint not parsed: %#v", kernel)
	}

	awg := parseBackpackEndpoints("awg.toml", []byte(`[awg]
endpoint = "198.51.100.9:51820"
listen_port = 51820
private_key = "PRIVATE_SECRET"
peer_public_key = "PUBLIC_KEY"
preshared_key = "PSK_SECRET"
`))
	if len(awg) != 2 || awg[0].Kind != "backpack_awg_dial" || awg[1].Kind != "backpack_awg_listen" || awg[0].Protocol != "amneziawg/udp" {
		t.Fatalf("AWG endpoints not parsed: %#v", awg)
	}
	encoded, err := json.Marshal(append(append(append(reverse, l3...), kernel...), awg...))
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{"DO_NOT_RETURN_THIS", "TOP_SECRET", "PRIVATE_SECRET", "PUBLIC_KEY", "PSK_SECRET", "also-secret"} {
		if strings.Contains(string(encoded), secret) {
			t.Fatalf("secret %q leaked in endpoint JSON: %s", secret, encoded)
		}
	}
}

func TestParseBackpackGREPortsAndManagedHTTPS(t *testing.T) {
	gre := parseBackpackEndpoints("gre.toml", []byte(`[l3]
mode = "dial"
addr = "198.51.100.15"
carrier = "gre"
ports = [4126, 731]
port_protocol = "tcp"
token = "not-returned"
`))
	if len(gre) != 2 || gre[0].Kind != "backpack_l3_dial" || gre[0].Protocol != "gre/tcp" || gre[0].RemotePort == nil || *gre[0].RemotePort != 4126 || gre[1].RemotePort == nil || *gre[1].RemotePort != 731 {
		t.Fatalf("GRE forwarded ports were not preserved: %#v", gre)
	}

	managed := parseBackpackEndpoints("managed.toml", []byte(`[client.naive]
server = "naive.example.net:8443"
username = "hidden"
password = "hidden-too"

[server.naive]
listen = "0.0.0.0:8443"
password = "never-return"

[client.xray]
server = "xray.example.net:443"
mode = "reality"
uuid = "hidden-uuid"
public_key = "hidden-key"

[server.xray]
listen = "[::]:443"
mode = "xhttp"
private_key = "hidden-private"
`))
	if len(managed) != 4 {
		t.Fatalf("got %d managed endpoints, want client/server Naive + Xray: %#v", len(managed), managed)
	}
	want := map[string]string{
		"backpack_naive_dial":   "naive/http2",
		"backpack_naive_listen": "naive/http2",
		"backpack_xray_dial":    "xray/vision",
		"backpack_xray_listen":  "xray/xhttp",
	}
	for _, endpoint := range managed {
		if want[endpoint.Kind] != endpoint.Protocol {
			t.Errorf("unexpected managed endpoint: %#v", endpoint)
		}
	}
	encoded, _ := json.Marshal(managed)
	for _, secret := range []string{"hidden", "never-return", "hidden-uuid", "hidden-key", "hidden-private"} {
		if strings.Contains(string(encoded), secret) {
			t.Fatalf("managed helper secret %q leaked: %s", secret, encoded)
		}
	}
}

func TestParseBackpackOfficialExperimentalEncryptionShape(t *testing.T) {
	got := parseBackpackEndpoints("experimental.toml", []byte(`[client]
remote_addr = "203.0.113.20:443"
transport = "tcpmux"
encryption = "sudoku"

[server]
bind_addr = "0.0.0.0:443"
transport = "tcpmux"
encryption = "chameleon"
chameleon = ["sudoku:8081", "ledger", "entropy:8082"]
`))
	if len(got) != 4 {
		t.Fatalf("got %d endpoints, want client + listener + two explicit Chameleon ports: %#v", len(got), got)
	}
	if got[0].Protocol != "tcpmux/sudoku" || got[1].Protocol != "tcpmux/chameleon" || got[1].LocalPort == nil || *got[1].LocalPort != 443 {
		t.Fatalf("experimental encryption mode was not represented: %#v", got)
	}
	if got[2].LocalPort == nil || *got[2].LocalPort != 8081 || got[3].LocalPort == nil || *got[3].LocalPort != 8082 {
		t.Fatalf("Chameleon explicit cover ports were not preserved: %#v", got)
	}

	kernel := parseBackpackEndpoints("kernel.toml", []byte(`[kernel]
method = "gue-ipip"
role = "iran"
remote_addr = "198.51.100.22"
`))
	if len(kernel) != 1 || kernel[0].RemotePort == nil || *kernel[0].RemotePort != 5555 || !strings.HasSuffix(kernel[0].Evidence, "role_iran") {
		t.Fatalf("kernel effective UDP port/role not retained: %#v", kernel)
	}
}

func TestParseBackpackEndpointsBoundsAndRejectsBadAddress(t *testing.T) {
	if got := parseBackpackEndpoints("client.toml", []byte("[client]\nremote_addr=\"127.0.0.1:8080\"\ntransport=\"tcp\"\n")); len(got) != 0 {
		t.Fatalf("loopback dial target should be rejected: %#v", got)
	}
	if got := parseBackpackEndpoints("client.toml", make([]byte, maxTopologyFileBytes+1)); len(got) != 0 {
		t.Fatalf("oversized config should be rejected, got %d endpoints", len(got))
	}
	addrs := make([]string, maxTopologyAddresses+2)
	for i := range addrs {
		addrs[i] = `"203.0.113.` + strconv.Itoa(i+1) + `:443"`
	}
	config := "[client]\nremote_addr = " + addrs[0] + "\nfallback_addrs = [" + strings.Join(addrs[1:], ",") + "]\ntransport=\"tcp\"\n"
	got := parseBackpackEndpoints("client.toml", []byte(config))
	if len(got) != maxTopologyAddresses {
		t.Fatalf("got %d endpoints, want address cap %d", len(got), maxTopologyAddresses)
	}
}

func TestParseBackpackJSONSections(t *testing.T) {
	got := parseBackpackEndpoints("awg.json", []byte(`{"awg":{"endpoint":"203.0.113.40:51820","listen_port":51820,"private_key":"SECRET"}}`))
	if len(got) != 2 || got[0].Kind != "backpack_awg_dial" || got[0].RemoteAddress != "203.0.113.40" {
		t.Fatalf("JSON AWG config not parsed: %#v", got)
	}
	direct := parseBackpackEndpoints("standalone-awg.json", []byte(`{"endpoint":"203.0.113.41:51820","listen_port":51820,"private_key":"SECRET"}`))
	if len(direct) != 2 || direct[0].Kind != "backpack_awg_dial" || direct[0].RemoteAddress != "203.0.113.41" {
		t.Fatalf("standalone JSON AWG config not parsed: %#v", direct)
	}
}
