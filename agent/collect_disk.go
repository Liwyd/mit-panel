package main

import (
	"syscall"
)

// Filesystem usage (statfs on real mounts) and whole-disk I/O counters.

const maxMounts = 8

type mountInfo struct {
	Path        string  `json:"path"`
	FS          string  `json:"fs"`
	Total       uint64  `json:"total"`
	Used        uint64  `json:"used"`
	Avail       uint64  `json:"avail"`
	InodesTotal *uint64 `json:"inodes_total,omitempty"`
	InodesUsed  *uint64 `json:"inodes_used,omitempty"`
}

type diskIO struct {
	ReadBytes  uint64 `json:"read_bytes"`
	WriteBytes uint64 `json:"write_bytes"`
	Reads      uint64 `json:"reads"`
	Writes     uint64 `json:"writes"`
	IOMs       uint64 `json:"io_ms"`
}

type diskInfo struct {
	Mounts []mountInfo `json:"mounts,omitempty"`
	IO     *diskIO     `json:"io,omitempty"`
}

var realFS = map[string]bool{
	"ext2": true, "ext3": true, "ext4": true, "xfs": true, "btrfs": true,
	"f2fs": true, "zfs": true, "jfs": true, "reiserfs": true, "ntfs": true,
	"ntfs3": true, "vfat": true, "exfat": true, "bcachefs": true, "ufs": true,
}

type mountEntry struct {
	dev, path, fs string
}

// parseMounts keeps real, block-device-backed filesystems, deduplicated by
// device (bind mounts and btrfs subvolumes show the same device many times; the
// shortest mount path wins), in mount order, capped at maxMounts.
func parseMounts(b []byte) []mountEntry {
	var out []mountEntry
	idx := map[string]int{}
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		dev, r := nextToken(line)
		path, r := nextToken(r)
		fs, _ := nextToken(r)
		if len(dev) == 0 || len(path) == 0 || !realFS[string(fs)] {
			continue
		}
		e := mountEntry{dev: unescapeMount(dev), path: unescapeMount(path), fs: string(fs)}
		if i, seen := idx[e.dev]; seen {
			if len(e.path) < len(out[i].path) {
				out[i] = e
			}
			continue
		}
		idx[e.dev] = len(out)
		out = append(out, e)
	}
	if len(out) > maxMounts {
		out = out[:maxMounts]
	}
	return out
}

// unescapeMount decodes the octal escapes (\040 for space, ...) /proc/mounts uses.
func unescapeMount(b []byte) string {
	if !containsByte(b, '\\') {
		return string(b)
	}
	out := make([]byte, 0, len(b))
	for i := 0; i < len(b); i++ {
		if b[i] == '\\' && isOct(b, i+1) {
			out = append(out, (b[i+1]-'0')<<6|(b[i+2]-'0')<<3|(b[i+3]-'0'))
			i += 3
			continue
		}
		out = append(out, b[i])
	}
	return string(out)
}

func isOct(b []byte, i int) bool {
	if i+2 >= len(b) {
		return false
	}
	return b[i] >= '0' && b[i] <= '3' && b[i+1] >= '0' && b[i+1] <= '7' && b[i+2] >= '0' && b[i+2] <= '7'
}

func containsByte(b []byte, c byte) bool {
	for _, x := range b {
		if x == c {
			return true
		}
	}
	return false
}

// statfsFn is a variable so tests can fake it.
var statfsFn = func(path string, st *syscall.Statfs_t) error { return syscall.Statfs(path, st) }

func statMount(e mountEntry) (mountInfo, bool) {
	var st syscall.Statfs_t
	if err := statfsFn(e.path, &st); err != nil {
		return mountInfo{}, false
	}
	bs := uint64(st.Frsize)
	if bs == 0 {
		bs = uint64(st.Bsize)
	}
	total := st.Blocks * bs
	free := st.Bfree * bs
	if free > total {
		free = total
	}
	m := mountInfo{
		Path:  e.path,
		FS:    e.fs,
		Total: total,
		Used:  total - free,
		Avail: st.Bavail * bs,
	}
	if m.Avail > total {
		m.Avail = total
	}
	if st.Files > 0 { // btrfs and friends report 0: unknown, not zero
		ff := st.Ffree
		if ff > st.Files {
			ff = st.Files
		}
		m.InodesTotal = ptr(st.Files)
		m.InodesUsed = ptr(st.Files - ff)
	}
	return m, true
}

// isWholeDisk decides from the device name whether a /proc/diskstats row is a
// whole physical disk (counted) or a partition / virtual device (skipped, as
// their I/O is already part of the underlying disk).
func isWholeDisk(name string) bool {
	for _, p := range [...]string{"loop", "ram", "dm-", "md", "zram", "sr", "fd", "nbd"} {
		if len(name) >= len(p) && name[:len(p)] == p {
			return false
		}
	}
	// letters-only families: sda, vdb, xvdc, hda ... ; a trailing digit is a partition.
	for _, p := range [...]string{"sd", "vd", "xvd", "hd"} {
		if len(name) > len(p) && name[:len(p)] == p {
			rest := name[len(p):]
			for i := 0; i < len(rest); i++ {
				if rest[i] < 'a' || rest[i] > 'z' {
					return false
				}
			}
			return true
		}
	}
	// nvme0n1 is a disk, nvme0n1p2 a partition.
	if len(name) > 4 && name[:4] == "nvme" {
		return !containsPartSuffix(name[4:])
	}
	// mmcblk0 is a disk, mmcblk0p1 a partition.
	if len(name) > 6 && name[:6] == "mmcblk" {
		return !containsPartSuffix(name[6:])
	}
	return true
}

func containsPartSuffix(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] == 'p' {
			return true
		}
	}
	return false
}

// parseDiskstats sums read/write counters over whole disks.
func parseDiskstats(b []byte) (diskIO, bool) {
	var d diskIO
	found := false
	for {
		line, rest, ok := nextLine(b)
		if !ok {
			break
		}
		b = rest
		var f [14]uint64
		var name []byte
		r := line
		good := true
		for i := 0; i < 14; i++ {
			var t []byte
			t, r = nextToken(r)
			if len(t) == 0 {
				if i < 13 { // old kernels have shorter rows; need up to io_ms (idx 12)
					good = false
				}
				break
			}
			if i == 2 {
				name = t
				continue
			}
			n, ok := atou(t)
			if !ok {
				good = false
				break
			}
			f[i] = n
		}
		if !good || len(name) == 0 || !isWholeDisk(string(name)) {
			continue
		}
		d.Reads += f[3]
		d.ReadBytes += f[5] * 512
		d.Writes += f[7]
		d.WriteBytes += f[9] * 512
		d.IOMs += f[12]
		found = true
	}
	return d, found
}

func (c *fastCollector) collectDisk() *diskInfo {
	d := &diskInfo{}
	gotAny := false
	if b, err := c.rd.read(c.p.mounts); err == nil {
		for _, e := range parseMounts(b) {
			if m, ok := statMount(e); ok {
				d.Mounts = append(d.Mounts, m)
				gotAny = true
			}
		}
	}
	if b, err := c.rd.read(c.p.diskstats); err == nil {
		if io, ok := parseDiskstats(b); ok {
			d.IO = &io
			gotAny = true
		}
	}
	if !gotAny {
		return nil
	}
	return d
}
