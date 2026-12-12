package main

import (
	"time"
)

// The "fast" section is collected on every heartbeat, from /proc and /sys only
// (no subprocesses, no regexps). All buffers are reused between beats.

type procsInfo struct {
	Running uint64 `json:"running"`
	Blocked uint64 `json:"blocked"`
	Total   uint64 `json:"total"`
}

type fastSection struct {
	CPU   *cpuInfo    `json:"cpu,omitempty"`
	Load  *[3]float64 `json:"load,omitempty"`
	PSI   *psiInfo    `json:"psi,omitempty"`
	Procs *procsInfo  `json:"procs,omitempty"`
	Mem   *memInfo    `json:"mem,omitempty"`
	VM    *vmInfo     `json:"vm,omitempty"`
	Net   *netInfo    `json:"net,omitempty"`
	Disk  *diskInfo   `json:"disk,omitempty"`
}

// fastPaths are resolved once from the (overridable) roots.
type fastPaths struct {
	stat, loadavg, meminfo, vmstat             string
	psiCPU, psiMem, psiIO                      string
	netDev, snmp, netstat, tcp, tcp6, sockstat string
	softnet, ctCount, ctMax, sysNet            string
	mounts, diskstats, uptime, bootID          string
}

func newFastPaths() fastPaths {
	return fastPaths{
		stat:      procRoot + "/stat",
		loadavg:   procRoot + "/loadavg",
		meminfo:   procRoot + "/meminfo",
		vmstat:    procRoot + "/vmstat",
		psiCPU:    procRoot + "/pressure/cpu",
		psiMem:    procRoot + "/pressure/memory",
		psiIO:     procRoot + "/pressure/io",
		netDev:    procRoot + "/net/dev",
		snmp:      procRoot + "/net/snmp",
		netstat:   procRoot + "/net/netstat",
		tcp:       procRoot + "/net/tcp",
		tcp6:      procRoot + "/net/tcp6",
		sockstat:  procRoot + "/net/sockstat",
		softnet:   procRoot + "/net/softnet_stat",
		ctCount:   procRoot + "/sys/net/netfilter/nf_conntrack_count",
		ctMax:     procRoot + "/sys/net/netfilter/nf_conntrack_max",
		mounts:    procRoot + "/mounts",
		diskstats: procRoot + "/diskstats",
		uptime:    procRoot + "/uptime",
		bootID:    procRoot + "/sys/kernel/random/boot_id",
		sysNet:    sysRoot + "/class/net",
	}
}

type fastCollector struct {
	p  fastPaths
	rd fileReader

	prevCPU  cpuTimes
	havePrev bool

	ifaces []ifaceInfo
	attrs  map[string]*ifaceAttrs
	twBuf  []byte
}

func newFastCollector() *fastCollector {
	return &fastCollector{p: newFastPaths()}
}

// prime takes the CPU baseline so the first real beat has a delta.
func (c *fastCollector) prime() {
	if b, err := c.rd.read(c.p.stat); err == nil {
		if s, ok := parseProcStat(b); ok {
			c.prevCPU, c.havePrev = s.cpu, true
		}
	}
}

// collect gathers one fast section. A source that cannot be read is simply
// omitted: missing is never reported as zero.
func (c *fastCollector) collect() *fastSection {
	f := &fastSection{}
	var threads uint64
	haveThreads := false

	if b, err := c.rd.read(c.p.stat); err == nil {
		if s, ok := parseProcStat(b); ok {
			if c.havePrev {
				if ci, ok := cpuDelta(c.prevCPU, s.cpu, s.cores); ok {
					f.CPU = &ci
				}
			}
			// A counter reset or an unchanged tick count both just re-baseline.
			c.prevCPU, c.havePrev = s.cpu, true
			if s.haveProcs {
				f.Procs = &procsInfo{Running: s.running, Blocked: s.blocked}
			}
		}
	}

	if b, err := c.rd.read(c.p.loadavg); err == nil {
		if l, t, ht, ok := parseLoadavg(b); ok {
			f.Load = &l
			threads, haveThreads = t, ht
		}
	}
	if haveThreads && f.Procs != nil {
		f.Procs.Total = threads
	}

	var psi psiInfo
	gotPSI := false
	if b, err := c.rd.read(c.p.psiCPU); err == nil {
		if l, ok := parsePSI(b, false); ok {
			psi.CPU, gotPSI = &l, true
		}
	}
	if b, err := c.rd.read(c.p.psiMem); err == nil {
		if l, ok := parsePSI(b, true); ok {
			psi.Mem, gotPSI = &l, true
		}
	}
	if b, err := c.rd.read(c.p.psiIO); err == nil {
		if l, ok := parsePSI(b, true); ok {
			psi.IO, gotPSI = &l, true
		}
	}
	if gotPSI {
		f.PSI = &psi
	}

	if b, err := c.rd.read(c.p.meminfo); err == nil {
		if m, ok := parseMeminfo(b); ok {
			f.Mem = &m
		}
	}
	if b, err := c.rd.read(c.p.vmstat); err == nil {
		if v, ok := parseVmstat(b); ok {
			f.VM = &v
		}
	}

	f.Net = c.collectNet()
	f.Disk = c.collectDisk()
	return f
}

// readUptime returns the system uptime in seconds from /proc/uptime.
func (c *fastCollector) readUptime() (float64, bool) {
	b, err := c.rd.readMax(c.p.uptime, 256)
	if err != nil {
		return 0, false
	}
	return atof(trimTok(b))
}

func (c *fastCollector) readBootID() string {
	s, _ := c.rd.readTrim(c.p.bootID)
	return s
}

var nowFn = time.Now
