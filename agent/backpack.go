package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net"
	"path/filepath"
	"strconv"
	"strings"
)

// parseBackpackEndpoints extracts only public peer/listener coordinates and
// transport labels from BackPack configuration. It deliberately never returns
// tokens, keys, paths, interface names, or forwarded service mappings.
func parseBackpackEndpoints(path string, data []byte) []topologyEndpoint {
	if len(data) == 0 || len(data) > maxTopologyFileBytes {
		return nil
	}
	sections, ok := backpackSections(path, data)
	if !ok {
		return nil
	}
	var out []topologyEndpoint
	appendEndpoint := func(kind, direction, address, protocol, evidence string, localPort *int) {
		if len(out) >= maxTopologyEndpoints || strings.TrimSpace(address) == "" {
			return
		}
		host, port, parsedProtocol, valid := parseRemoteAddress(address)
		if !valid {
			return
		}
		if protocol == "" {
			protocol = parsedProtocol
		}
		protocol = backpackProtocol(protocol)
		if protocol == "invalid" {
			return
		}
		if !validTopologyRemoteTarget(host) {
			return
		}
		hash := sha256.Sum256([]byte(path))
		key := fmt.Sprintf("backpack:%s:%x:%s", kind, hash[:5], host)
		if port != nil {
			key += ":" + strconv.Itoa(*port)
		}
		key += ":" + protocol
		out = append(out, topologyEndpoint{Key: boundedTopologyString(key, 128), Kind: kind,
			SourceKey: "config:backpack", LocalPort: localPort, RemoteAddress: host,
			RemotePort: port, Protocol: protocol, Evidence: evidence, Direction: direction})
	}

	// Reverse tunnel: client.remote_addr is the explicit dial target. Address
	// failover and transport failover are represented independently.
	if client := sections["client"]; client != nil {
		primary := backpackString(client["remote_addr"])
		transports := backpackTransports(client)
		addresses := backpackStrings(client["remote_addr"], client["fallback_addrs"])
		if len(transports) == 0 {
			transports = []string{""}
		}
		for ai, address := range addresses {
			for ti, transport := range transports {
				evidence := "backpack_config:client"
				if address != primary || ai > 0 {
					evidence += ":address_failover"
				}
				if ti > 0 {
					evidence += ":transport_failover"
				}
				appendEndpoint("backpack_client", "dial", address, transport, evidence, nil)
			}
		}
		for _, coverPort := range backpackChameleonPorts(client["chameleon"]) {
			if len(out) >= maxTopologyEndpoints {
				break
			}
			host, _, _, valid := parseRemoteAddress(primary)
			if valid {
				appendEndpoint("backpack_client", "dial", net.JoinHostPort(host, strconv.Itoa(coverPort)), "tcpmux/chameleon", "backpack_config:client:chameleon_cover", nil)
			}
		}
	}

	// Reverse server: bind_addr is a listener, never a remote destination.
	if server := sections["server"]; server != nil {
		bind := backpackString(server["bind_addr"])
		if host, port, valid := parseBackpackListenerAddress(bind); valid && port != nil && len(out) < maxTopologyEndpoints {
			transports := backpackTransports(server)
			if len(transports) == 0 {
				transports = []string{""}
			}
			for i, transport := range transports {
				if len(out) >= maxTopologyEndpoints {
					break
				}
				protocol := backpackProtocol(transport)
				evidence := "backpack_config:server"
				if i > 0 {
					evidence += ":transport_failover"
				}
				hash := sha256.Sum256([]byte(path))
				key := fmt.Sprintf("backpack:server:%x:%s:%d:%s", hash[:5], host, *port, protocol)
				p := *port
				out = append(out, topologyEndpoint{Key: boundedTopologyString(key, 128), Kind: "backpack_server",
					SourceKey: "config:backpack", LocalPort: &p, Protocol: protocol, Evidence: evidence, Direction: "listen"})
			}
			for _, coverPort := range backpackChameleonPorts(server["chameleon"]) {
				if len(out) >= maxTopologyEndpoints {
					break
				}
				appendBackpackListener(&out, path, "backpack_server", net.JoinHostPort(host, strconv.Itoa(coverPort)), "tcpmux/chameleon", "backpack_config:server:chameleon_cover")
			}
		}
	}

	// Direct layer-3 tunnel. MASQUE reverses the usual geographic convention,
	// so only mode's literal dial/listen direction is reported here.
	if l3 := sections["l3"]; l3 != nil {
		mode := strings.ToLower(backpackString(l3["mode"]))
		carrier := backpackCarrier(backpackString(l3["carrier"]))
		address := backpackString(l3["addr"])
		if carrier != "" && (mode == "dial" || mode == "listen") && address != "" {
			protocol := carrier
			if carrier == "gre" {
				// Preserve the prior explicit GRE+forwarded-protocol annotation.
				if pp := strings.ToLower(backpackString(l3["port_protocol"])); pp != "" {
					protocol += "/" + pp
				}
			}
			if mode == "dial" {
				ports := backpackStrings(nil, l3["ports"])
				portProtocol := strings.ToLower(backpackString(l3["port_protocol"]))
				if carrier == "gre" && len(ports) > 0 && (portProtocol == "tcp" || portProtocol == "udp" || portProtocol == "both") {
					for _, forwardPort := range ports {
						if len(out) >= maxTopologyEndpoints {
							break
						}
						p, err := strconv.Atoi(forwardPort)
						if err != nil || p < 1 || p > 65535 {
							continue
						}
						remote := address
						if _, existingPort, _, valid := parseRemoteAddress(address); !valid || existingPort != nil {
							remote = address
						} else {
							remote = net.JoinHostPort(strings.Trim(address, "[]"), strconv.Itoa(p))
						}
						appendEndpoint("backpack_l3_dial", "dial", remote, protocol, "backpack_config:l3:gre:forward_port", nil)
					}
				} else {
					appendEndpoint("backpack_l3_dial", "dial", address, protocol, "backpack_config:l3:"+carrier, nil)
				}
			} else if host, port, valid := parseBackpackListenerAddress(address); valid && port != nil {
				p := *port
				if len(out) < maxTopologyEndpoints {
					hash := sha256.Sum256([]byte(path))
					out = append(out, topologyEndpoint{Key: boundedTopologyString(fmt.Sprintf("backpack:l3-listen:%x:%s:%d:%s", hash[:5], host, p, protocol), 128),
						Kind: "backpack_l3_listen", SourceKey: "config:backpack", LocalPort: &p,
						Protocol: backpackProtocol(protocol), Evidence: "backpack_config:l3:" + carrier, Direction: "listen"})
				}
			}
		}
	}

	// Optional managed HTTPS helpers are separate public endpoints layered over
	// the reverse engine. Keep these records distinct from the loopback reverse
	// control address and expose only server/listen coordinates plus mode.
	if client := sections["client.naive"]; client != nil {
		if endpoint := backpackString(client["server"]); endpoint != "" {
			appendEndpoint("backpack_naive_dial", "dial", endpoint, "naive/http2", "backpack_config:client.naive", nil)
		}
	}
	if server := sections["server.naive"]; server != nil {
		if listen := backpackString(server["listen"]); listen != "" {
			appendBackpackListener(&out, path, "backpack_naive_listen", listen, "naive/http2", "backpack_config:server.naive")
		}
	}
	if client := sections["client.xray"]; client != nil {
		if endpoint := backpackString(client["server"]); endpoint != "" {
			mode := backpackXrayMode(backpackString(client["mode"]))
			if mode != "" {
				appendEndpoint("backpack_xray_dial", "dial", endpoint, "xray/"+mode, "backpack_config:client.xray", nil)
			}
		}
	}
	if server := sections["server.xray"]; server != nil {
		if listen := backpackString(server["listen"]); listen != "" {
			mode := backpackXrayMode(backpackString(server["mode"]))
			if mode != "" {
				appendBackpackListener(&out, path, "backpack_xray_listen", listen, "xray/"+mode, "backpack_config:server.xray")
			}
		}
	}

	// Kernel IP tunnels use an explicit remote underlay address. Their role is
	// descriptive only; it does not identify which peer initiates the tunnel.
	if kernel := sections["kernel"]; kernel != nil {
		remote := backpackString(kernel["remote_addr"])
		method := strings.ToLower(backpackString(kernel["method"]))
		if remote != "" && backpackKernelMethod(method) {
			port := backpackInt(kernel["port"])
			if port == nil && (method == "fou-gre" || method == "gue-ipip") {
				defaultPort := 5555
				port = &defaultPort
			}
			address := remote
			if port != nil {
				host, explicitPort, _, valid := parseRemoteAddress(remote)
				if valid && explicitPort == nil {
					address = net.JoinHostPort(host, strconv.Itoa(*port))
				}
			}
			role := strings.ToLower(backpackString(kernel["role"]))
			evidence := "backpack_config:kernel"
			if role == "iran" || role == "kharej" {
				evidence += ":role_" + role
			}
			appendEndpoint("backpack_kernel_peer", "peer", address, "kernel/"+method, evidence, nil)
		}
	}

	// AmneziaWG Endpoint is the dialing peer. ListenPort is local bind metadata
	// and is emitted separately when present; no identity/key material is read.
	if awg := sections["awg"]; awg != nil {
		if endpoint := backpackString(awg["endpoint"]); endpoint != "" {
			appendEndpoint("backpack_awg_dial", "dial", endpoint, "amneziawg/udp", "backpack_config:awg", nil)
		}
		if port := backpackInt(awg["listen_port"]); port != nil && len(out) < maxTopologyEndpoints {
			hash := sha256.Sum256([]byte(path))
			p := *port
			out = append(out, topologyEndpoint{Key: fmt.Sprintf("backpack:awg-listen:%x:%d", hash[:5], p),
				Kind: "backpack_awg_listen", SourceKey: "config:backpack", LocalPort: &p,
				Protocol: "amneziawg/udp", Evidence: "backpack_config:awg", Direction: "listen"})
		}
	}

	return out
}

func backpackProtocol(value string) string {
	value = strings.ToLower(strings.TrimSpace(value))
	switch value {
	case "", "unknown":
		return ""
	case "tcp", "tcpmux", "ws", "wss", "wsmux", "wssmux", "udp", "kcp", "quic", "stealth", "xdi", "spoof", "pck", "sni",
		"sudoku", "ledger", "tide", "chameleon", "gre", "ip6gre", "masque", "kernel/fou-gre", "kernel/xgre", "kernel/gue-ipip", "kernel/ipip", "kernel/sit", "amneziawg/udp", "gre/tcp", "gre/udp", "gre/both", "naive/http2", "xray/xhttp", "xray/vision":
		return value
	case "tcp/stealth", "tcp/stealth+", "tcp/scrap", "tcpmux/stealth", "tcpmux/stealth+", "tcpmux/scrap", "tcpmux/sudoku", "tcpmux/ledger", "tcpmux/tide", "tcpmux/chameleon",
		"ws/stealth", "ws/stealth+", "wss/stealth", "wss/stealth+", "wsmux/stealth", "wsmux/stealth+", "wssmux/stealth", "wssmux/stealth+":
		return value
	default:
		return "invalid"
	}
}

func backpackTransports(section map[string]any) []string {
	transports := backpackStrings(section["transport"], section["fallback_transports"])
	if len(transports) == 0 {
		return nil
	}
	encryption := strings.ToLower(backpackString(section["encryption"]))
	if encryption == "" || encryption == "none" {
		return transports
	}
	for i, transport := range transports {
		transport = strings.ToLower(transport)
		allowed := false
		switch transport {
		case "tcp":
			allowed = encryption == "stealth" || encryption == "stealth+" || encryption == "scrap"
		case "tcpmux":
			allowed = encryption == "stealth" || encryption == "stealth+" || encryption == "scrap" || encryption == "sudoku" || encryption == "ledger" || encryption == "tide" || encryption == "chameleon"
		case "ws", "wss", "wsmux", "wssmux":
			allowed = encryption == "stealth" || encryption == "stealth+"
		}
		if allowed {
			transports[i] = transport + "/" + encryption
		} else {
			transports[i] = "invalid"
		}
	}
	return transports
}

func backpackChameleonPorts(value any) []int {
	values, ok := value.([]string)
	if !ok {
		if raw, isArray := value.([]any); isArray {
			values = make([]string, 0, len(raw))
			for _, item := range raw {
				values = append(values, backpackString(item))
			}
		}
	}
	seen := make(map[int]bool)
	ports := make([]int, 0, minInt(len(values), maxTopologyAddresses))
	for _, value := range values {
		name, rawPort, hasPort := strings.Cut(strings.ToLower(strings.TrimSpace(value)), ":")
		if !hasPort || (name != "ledger" && name != "sudoku" && name != "entropy" && name != "stealth+") {
			continue
		}
		port, err := strconv.Atoi(strings.TrimSpace(rawPort))
		if err != nil || port < 1 || port > 65535 || seen[port] {
			continue
		}
		seen[port] = true
		ports = append(ports, port)
		if len(ports) >= maxTopologyAddresses {
			break
		}
	}
	return ports
}

func backpackCarrier(value string) string {
	value = strings.ToLower(strings.TrimSpace(value))
	switch value {
	case "xdi", "pck", "sni", "spoof", "gre", "ip6gre", "masque":
		return value
	default:
		return ""
	}
}

func backpackKernelMethod(value string) bool {
	switch value {
	case "fou-gre", "xgre", "gue-ipip", "ipip", "sit":
		return true
	default:
		return false
	}
}

func backpackXrayMode(value string) string {
	value = strings.ToLower(strings.TrimSpace(value))
	if value == "reality" {
		return "vision"
	}
	if value == "vision" || value == "xhttp" {
		return value
	}
	return ""
}

func appendBackpackListener(out *[]topologyEndpoint, path, kind, address, protocol, evidence string) {
	if len(*out) >= maxTopologyEndpoints {
		return
	}
	host, port, valid := parseBackpackListenerAddress(address)
	if !valid || port == nil || backpackProtocol(protocol) == "invalid" {
		return
	}
	hash := sha256.Sum256([]byte(path))
	p := *port
	key := fmt.Sprintf("backpack:%s:%x:%s:%d:%s", kind, hash[:5], host, p, protocol)
	*out = append(*out, topologyEndpoint{Key: boundedTopologyString(key, 128), Kind: kind,
		SourceKey: "config:backpack", LocalPort: &p, Protocol: protocol, Evidence: evidence, Direction: "listen"})
}

func backpackSections(path string, data []byte) (map[string]map[string]any, bool) {
	sections := make(map[string]map[string]any)
	if strings.EqualFold(filepath.Ext(path), ".json") {
		var raw map[string]json.RawMessage
		if json.Unmarshal(data, &raw) != nil {
			return nil, false
		}
		for _, name := range []string{"client", "server", "l3", "kernel", "awg", "client.naive", "server.naive", "client.xray", "server.xray"} {
			var values map[string]any
			if value, exists := raw[name]; exists && json.Unmarshal(value, &values) == nil && values != nil {
				sections[name] = values
			}
		}
		if _, exists := sections["awg"]; !exists {
			var direct map[string]any
			if json.Unmarshal(data, &direct) == nil && (direct["endpoint"] != nil || direct["listen_port"] != nil) {
				sections["awg"] = direct
			}
		}
		return sections, true
	}

	section := ""
	for _, rawLine := range strings.Split(string(data), "\n") {
		line := strings.TrimSpace(strings.TrimSuffix(rawLine, "\r"))
		if line == "" || strings.HasPrefix(line, "#") || strings.HasPrefix(line, ";") {
			continue
		}
		if strings.HasPrefix(line, "[") && strings.HasSuffix(line, "]") {
			section = strings.ToLower(strings.TrimSpace(line[1 : len(line)-1]))
			if section == "client" || section == "server" || section == "l3" || section == "kernel" || section == "awg" || section == "client.naive" || section == "server.naive" || section == "client.xray" || section == "server.xray" {
				sections[section] = make(map[string]any)
			} else {
				section = ""
			}
			continue
		}
		if section == "" {
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		key = strings.ToLower(strings.TrimSpace(key))
		// Whitelist the fields that can affect endpoint topology. All other
		// values, including secrets, are discarded without parsing or retaining.
		switch key {
		case "remote_addr", "fallback_addrs", "transport", "fallback_transports", "bind_addr", "mode", "addr", "carrier", "port_protocol", "ports", "method", "role", "port", "endpoint", "listen_port", "server", "listen", "encryption", "chameleon":
		default:
			continue
		}
		if strings.HasPrefix(strings.TrimSpace(value), "[") {
			sections[section][key] = parseBackpackArray(value)
		} else if parsed, valid := parseTOMLString(value); valid {
			sections[section][key] = parsed
		}
	}
	return sections, true
}

func parseBackpackArray(raw string) []string {
	value := strings.TrimSpace(raw)
	if comment := strings.IndexByte(value, '#'); comment >= 0 {
		value = strings.TrimSpace(value[:comment])
	}
	if len(value) < 2 || value[0] != '[' || value[len(value)-1] != ']' {
		return nil
	}
	parts := strings.Split(value[1:len(value)-1], ",")
	out := make([]string, 0, minInt(len(parts), maxTopologyAddresses))
	for _, part := range parts {
		parsed, ok := parseTOMLString(part)
		if ok && parsed != "" && len(parsed) <= maxTopologyStringBytes {
			out = append(out, parsed)
		}
		if len(out) >= maxTopologyAddresses {
			break
		}
	}
	return out
}

func backpackString(value any) string {
	switch v := value.(type) {
	case string:
		return strings.TrimSpace(v)
	case json.Number:
		return string(v)
	default:
		return ""
	}
}

func backpackStrings(primary any, fallbacks any) []string {
	out := make([]string, 0, maxTopologyAddresses)
	seen := make(map[string]bool)
	add := func(value string) {
		value = strings.TrimSpace(value)
		if value != "" && len(value) <= maxTopologyStringBytes && !seen[value] && len(out) < maxTopologyAddresses {
			seen[value] = true
			out = append(out, value)
		}
	}
	add(backpackString(primary))
	if list, ok := fallbacks.([]string); ok {
		for _, value := range list {
			add(value)
		}
	} else if list, ok := fallbacks.([]any); ok {
		for _, item := range list {
			add(backpackString(item))
		}
	} else {
		add(backpackString(fallbacks))
	}
	return out
}

func backpackInt(value any) *int {
	var parsed int
	switch v := value.(type) {
	case int:
		parsed = v
	case float64:
		parsed = int(v)
	case string:
		n, err := strconv.Atoi(strings.TrimSpace(v))
		if err != nil {
			return nil
		}
		parsed = n
	default:
		return nil
	}
	if parsed < 1 || parsed > 65535 {
		return nil
	}
	return &parsed
}

func parseBackpackListenerAddress(raw string) (string, *int, bool) {
	host, service, err := net.SplitHostPort(strings.TrimSpace(raw))
	if err != nil || host == "" {
		return "", nil, false
	}
	port, err := strconv.Atoi(service)
	if err != nil || port < 1 || port > 65535 {
		return "", nil, false
	}
	if ip := net.ParseIP(strings.Trim(host, "[]")); ip == nil && !validHostname(host) {
		return "", nil, false
	}
	return strings.Trim(host, "[]"), &port, true
}
