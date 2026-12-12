package main

import (
	"bytes"
	"net"
	"os"
	"runtime"
	"strings"
)

// Static host facts, collected at start and every 6 hours. All best effort:
// anything unreadable is simply left out.

type staticInfo struct {
	Hostname      string `json:"hostname,omitempty"`
	Kernel        string `json:"kernel,omitempty"`
	OS            string `json:"os,omitempty"`
	Arch          string `json:"arch"`
	CPUModel      string `json:"cpu_model,omitempty"`
	Virt          string `json:"virt,omitempty"`
	TCPCC         string `json:"tcp_cc,omitempty"`
	Qdisc         string `json:"qdisc,omitempty"`
	IPv4          bool   `json:"ipv4"`
	IPv6          bool   `json:"ipv6"`
	IfacesDefault string `json:"ifaces_default,omitempty"`
}

func collectStatic() *staticInfo {
	var rd fileReader
	s := &staticInfo{Arch: runtime.GOARCH}
	s.Hostname, _ = os.Hostname()
	s.Kernel, _ = rd.readTrim(procRoot + "/sys/kernel/osrelease")
	s.OS = osPrettyName(&rd)
	s.CPUModel = cpuModel(&rd)
	s.Virt = detectVirt(&rd)
	s.TCPCC, _ = rd.readTrim(procRoot + "/sys/net/ipv4/tcp_congestion_control")
	s.Qdisc, _ = rd.readTrim(procRoot + "/sys/net/core/default_qdisc")
	s.IPv4, s.IPv6 = globalAddrs(&rd)
	s.IfacesDefault = defaultIface(&rd)
	return s
}

func osPrettyName(rd *fileReader) string {
	for _, p := range []string{etcRoot + "/os-release", etcRoot + "/../usr/lib/os-release"} {
		if b, err := rd.readMax(p, 16<<10); err == nil {
			if v := parseOSRelease(b); v != "" {
				return v
			}
		}
	}
	return ""
}

func parseOSRelease(b []byte) string {
	var pretty, name, ver string
	for _, line := range strings.Split(string(b), "\n") {
		k, v, ok := strings.Cut(strings.TrimSpace(line), "=")
		if !ok {
			continue
		}
		v = strings.Trim(v, `"'`)
		switch k {
		case "PRETTY_NAME":
			pretty = v
		case "NAME":
			name = v
		case "VERSION_ID":
			ver = v
		}
	}
	if pretty != "" {
		return pretty
	}
	return strings.TrimSpace(name + " " + ver)
}

func cpuModel(rd *fileReader) string {
	b, err := rd.readMax(procRoot+"/cpuinfo", 256<<10)
	if err != nil {
		return ""
	}
	return parseCPUModel(b)
}

func parseCPUModel(b []byte) string {
	var fallback string
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		i := bytes.IndexByte(line, ':')
		if i < 0 {
			continue
		}
		key := strings.ToLower(strings.TrimSpace(string(line[:i])))
		val := strings.TrimSpace(string(line[i+1:]))
		switch key {
		case "model name":
			return val
		case "hardware", "model", "cpu model", "cpu":
			if fallback == "" {
				fallback = val // ARM / POWER / s390 do not have "model name"
			}
		}
	}
	return fallback
}

// detectVirt maps the DMI vendor / product to a short hypervisor name. It
// returns "" when it cannot tell (bare metal and unknown both land here).
func detectVirt(rd *fileReader) string {
	vendor, _ := rd.readTrim(sysRoot + "/class/dmi/id/sys_vendor")
	product, _ := rd.readTrim(sysRoot + "/class/dmi/id/product_name")
	if v := virtFromDMI(vendor, product); v != "" {
		return v
	}
	if _, err := os.Stat(procRoot + "/user_beancounters"); err == nil {
		return "openvz"
	}
	if b, err := rd.readMax(procRoot+"/cpuinfo", 256<<10); err == nil {
		if bytes.Contains(b, []byte(" hypervisor")) {
			return "vm"
		}
	}
	return ""
}

func virtFromDMI(vendor, product string) string {
	s := strings.ToLower(vendor + " " + product)
	switch {
	case s == " ":
		return ""
	case strings.Contains(s, "kvm"), strings.Contains(s, "qemu"):
		return "kvm"
	case strings.Contains(s, "vmware"):
		return "vmware"
	case strings.Contains(s, "virtualbox"), strings.Contains(s, "innotek"):
		return "virtualbox"
	case strings.Contains(s, "xen"):
		return "xen"
	case strings.Contains(s, "microsoft") && strings.Contains(s, "virtual"):
		return "hyperv"
	case strings.Contains(s, "google"):
		return "gce"
	case strings.Contains(s, "amazon"):
		return "aws"
	case strings.Contains(s, "bochs"), strings.Contains(s, "openstack"):
		return "kvm"
	case strings.Contains(s, "digitalocean"):
		return "digitalocean"
	case strings.Contains(s, "hetzner"):
		return "hetzner"
	case strings.Contains(s, "vultr"):
		return "vultr"
	}
	return ""
}

// globalAddrs reports whether the host has a global IPv4 / IPv6 address.
// "Global" means globally routable unicast: not loopback, link-local, private
// (RFC 1918), CGNAT (100.64/10) or IPv6 ULA (fc00::/7). A VPS whose public
// address is 1:1 NATed (AWS, GCE) therefore reports ipv4=false.
func globalAddrs(rd *fileReader) (v4, v6 bool) {
	if ifs, err := net.Interfaces(); err == nil {
		for _, ifc := range ifs {
			if ifc.Flags&net.FlagLoopback != 0 {
				continue
			}
			addrs, err := ifc.Addrs()
			if err != nil {
				continue
			}
			for _, a := range addrs {
				ipn, ok := a.(*net.IPNet)
				if !ok {
					continue
				}
				if ip4 := ipn.IP.To4(); ip4 != nil {
					if globalV4(ip4) {
						v4 = true
					}
				} else if globalV6(ipn.IP) {
					v6 = true
				}
			}
		}
	}
	if b, err := rd.readMax(procRoot+"/net/if_inet6", 64<<10); err == nil {
		if hasGlobalInet6(b) {
			v6 = true
		}
	}
	return v4, v6
}

func globalV4(ip net.IP) bool {
	if !ip.IsGlobalUnicast() || ip.IsPrivate() {
		return false
	}
	if ip[0] == 100 && ip[1]&0xc0 == 64 { // 100.64.0.0/10
		return false
	}
	return true
}

func globalV6(ip net.IP) bool {
	return ip.IsGlobalUnicast() && !ip.IsPrivate() && !ip.IsLoopback()
}

// hasGlobalInet6 scans /proc/net/if_inet6: "<32 hex> ifidx prefixlen scope flags name",
// where scope 00 is global. ULA (fc/fd) addresses and tentative/deprecated ones
// are ignored.
func hasGlobalInet6(b []byte) bool {
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			return false
		}
		b = rest
		addr, r := nextToken(line)
		_, r = nextToken(r) // ifindex
		_, r = nextToken(r) // prefix length
		scope, r := nextToken(r)
		flags, r := nextToken(r)
		name, _ := nextToken(r)
		if len(addr) != 32 || string(scope) != "00" || string(name) == "lo" {
			continue
		}
		if addr[0] == 'f' && (addr[1] == 'c' || addr[1] == 'd') {
			continue // ULA
		}
		if fl, ok := atouHex(flags); ok && fl&(0x40|0x20) != 0 { // tentative / deprecated
			continue
		}
		return true
	}
}

// defaultIface returns the interface of the default IPv4 route with the lowest
// metric, from /proc/net/route.
func defaultIface(rd *fileReader) string {
	b, err := rd.readMax(procRoot+"/net/route", 64<<10)
	if err != nil {
		return ""
	}
	return parseDefaultRoute(b)
}

func parseDefaultRoute(b []byte) string {
	best, bestMetric := "", uint64(1<<62)
	first := true
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		if first { // header
			first = false
			continue
		}
		iface, r := nextToken(line)
		dest, r := nextToken(r)
		_, r = nextToken(r) // gateway
		flags, r := nextToken(r)
		_, r = nextToken(r) // refcnt
		_, r = nextToken(r) // use
		metric, r := nextToken(r)
		mask, _ := nextToken(r)
		if string(dest) != "00000000" || string(mask) != "00000000" {
			continue
		}
		if fl, ok := atouHex(flags); !ok || fl&1 == 0 { // RTF_UP
			continue
		}
		m, _ := atou(metric)
		if m < bestMetric {
			best, bestMetric = string(iface), m
		}
	}
	return best
}
