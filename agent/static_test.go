package main

import "testing"

func TestParseOSRelease(t *testing.T) {
	if got := parseOSRelease([]byte("NAME=\"Ubuntu\"\nPRETTY_NAME=\"Ubuntu 22.04.3 LTS\"\nVERSION_ID=\"22.04\"\n")); got != "Ubuntu 22.04.3 LTS" {
		t.Errorf("%q", got)
	}
	if got := parseOSRelease([]byte("NAME=Alpine\nVERSION_ID=3.19\n")); got != "Alpine 3.19" {
		t.Errorf("%q", got)
	}
	if got := parseOSRelease([]byte("junk")); got != "" {
		t.Errorf("%q", got)
	}
}

func TestParseCPUModel(t *testing.T) {
	x86 := "processor\t: 0\nvendor_id\t: GenuineIntel\nmodel name\t: Intel(R) Xeon(R) CPU E5-2680 v4 @ 2.40GHz\nflags\t: fpu hypervisor\n"
	if got := parseCPUModel([]byte(x86)); got != "Intel(R) Xeon(R) CPU E5-2680 v4 @ 2.40GHz" {
		t.Errorf("%q", got)
	}
	arm := "processor\t: 0\nBogoMIPS\t: 50.00\nHardware\t: BCM2835\n"
	if got := parseCPUModel([]byte(arm)); got != "BCM2835" {
		t.Errorf("%q", got)
	}
	if parseCPUModel(nil) != "" {
		t.Error("empty")
	}
}

func TestVirtFromDMI(t *testing.T) {
	cases := [][3]string{
		{"QEMU", "Standard PC (i440FX + PIIX, 1996)", "kvm"},
		{"Red Hat", "KVM", "kvm"},
		{"VMware, Inc.", "VMware Virtual Platform", "vmware"},
		{"Microsoft Corporation", "Virtual Machine", "hyperv"},
		{"Xen", "HVM domU", "xen"},
		{"innotek GmbH", "VirtualBox", "virtualbox"},
		{"Google", "Google Compute Engine", "gce"},
		{"Dell Inc.", "PowerEdge R640", ""},
		{"", "", ""},
	}
	for _, c := range cases {
		if got := virtFromDMI(c[0], c[1]); got != c[2] {
			t.Errorf("%q/%q => %q, want %q", c[0], c[1], got, c[2])
		}
	}
}

func TestDefaultRouteAndInet6(t *testing.T) {
	route := "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n" +
		"wlan0\t00000000\t0100A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n" +
		"eth0\t00000000\t010011AC\t0003\t0\t0\t100\t00000000\t0\t0\t0\n" +
		"eth0\t0000A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0\n" +
		"down0\t00000000\t01001111\t0002\t0\t0\t1\t00000000\t0\t0\t0\n"
	if got := parseDefaultRoute([]byte(route)); got != "eth0" {
		t.Errorf("default iface = %q (lowest metric among UP default routes)", got)
	}
	if parseDefaultRoute([]byte("Iface\tDestination\n")) != "" {
		t.Error("no routes")
	}

	global := "20010db8000000000000000000000001 02 40 00 80 eth0\n" +
		"fe800000000000000000000000000001 02 40 20 80 eth0\n" +
		"00000000000000000000000000000001 01 80 10 80 lo\n"
	if !hasGlobalInet6([]byte(global)) {
		t.Error("global address present")
	}
	if hasGlobalInet6([]byte("fd000000000000000000000000000001 02 40 00 80 eth0\nfe800000000000000000000000000001 02 40 20 80 eth0\n" +
		"20010db8000000000000000000000001 02 40 00 c0 eth0\n")) { // ULA, link-local, tentative
		t.Error("only ULA / link-local / tentative: not global")
	}
	if hasGlobalInet6([]byte("")) {
		t.Error("empty")
	}
}

func TestGlobalV4(t *testing.T) {
	for ip, want := range map[string]bool{"8.8.8.8": true, "10.1.2.3": false, "192.168.0.1": false, "172.20.0.1": false,
		"100.64.1.1": false, "169.254.1.1": false, "127.0.0.1": false, "93.184.216.34": true} {
		if got := globalV4(parseIP4(ip)); got != want {
			t.Errorf("%s: %v", ip, got)
		}
	}
}

func TestCollectStaticFromFixture(t *testing.T) {
	dir := setRoots(t)
	writeFile(t, dir+"/proc/sys/kernel/osrelease", "6.1.0-test\n")
	writeFile(t, dir+"/proc/sys/net/ipv4/tcp_congestion_control", "bbr\n")
	writeFile(t, dir+"/proc/sys/net/core/default_qdisc", "fq\n")
	writeFile(t, dir+"/etc/os-release", "PRETTY_NAME=\"Debian GNU/Linux 12\"\n")
	writeFile(t, dir+"/proc/cpuinfo", "model name\t: Test CPU\nflags : hypervisor\n")
	writeFile(t, dir+"/sys/class/dmi/id/sys_vendor", "QEMU\n")
	writeFile(t, dir+"/proc/net/route", "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\nens3\t00000000\t01\t0003\t0\t0\t0\t00000000\n")
	s := collectStatic()
	if s.Kernel != "6.1.0-test" || s.TCPCC != "bbr" || s.Qdisc != "fq" || s.OS != "Debian GNU/Linux 12" ||
		s.CPUModel != "Test CPU" || s.Virt != "kvm" || s.IfacesDefault != "ens3" || s.Arch == "" {
		t.Errorf("%+v", s)
	}
}
