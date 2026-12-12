package main

import (
	"syscall"
	"testing"
)

func TestIsWholeDisk(t *testing.T) {
	whole := []string{"sda", "sdb", "sdaa", "vda", "vdb", "xvda", "hda", "nvme0n1", "nvme1n2", "mmcblk0", "pmem0"}
	skip := []string{"loop0", "loop12", "ram0", "dm-0", "dm-3", "md0", "md127", "zram0", "sr0", "fd0", "nbd0",
		"sda1", "sdb12", "vda1", "vda15", "xvda2", "hda3", "nvme0n1p1", "nvme0n1p12", "mmcblk0p1"}
	for _, n := range whole {
		if !isWholeDisk(n) {
			t.Errorf("%s should be counted", n)
		}
	}
	for _, n := range skip {
		if isWholeDisk(n) {
			t.Errorf("%s should be skipped", n)
		}
	}
}

const diskstatsSample = `   8       0 sda 1000 10 20000 500 2000 20 40000 900 0 1500 1400 0 0 0 0
   8       1 sda1 900 10 18000 400 1900 20 38000 800 0 1400 1200 0 0 0 0
 259       0 nvme0n1 100 0 800 10 200 0 1600 20 0 30 30 0 0 0 0 0 0
 259       1 nvme0n1p1 90 0 700 10 190 0 1500 20 0 25 25 0 0 0 0 0 0
   7       0 loop0 5 0 40 1 0 0 0 0 0 1 1 0 0 0 0
 253       0 dm-0 1 0 8 1 1 0 8 1 0 1 1 0 0 0 0
   1       0 ram0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
`

func TestParseDiskstats(t *testing.T) {
	d, ok := parseDiskstats([]byte(diskstatsSample))
	if !ok {
		t.Fatal("not ok")
	}
	// sda + nvme0n1 only
	if d.Reads != 1100 || d.Writes != 2200 ||
		d.ReadBytes != (20000+800)*512 || d.WriteBytes != (40000+1600)*512 ||
		d.IOMs != 1500+30 {
		t.Fatalf("%+v", d)
	}
}

func TestParseDiskstatsMalformed(t *testing.T) {
	for _, bad := range []string{"", "\n", "8 0 sda\n", "8 0 sda a b c d e f g h i j k\n", "garbage\x00\n",
		"7 0 loop0 1 0 1 1 0 0 0 0 0 1 1\n"} {
		if _, ok := parseDiskstats([]byte(bad)); ok {
			t.Errorf("%q should yield nothing", bad)
		}
	}
}

const mountsSample = `sysfs /sys sysfs rw,nosuid 0 0
proc /proc proc rw 0 0
/dev/vda1 / ext4 rw,relatime 0 0
tmpfs /run tmpfs rw 0 0
/dev/vda1 /etc/hosts ext4 rw 0 0
/dev/vda1 /var/lib/docker/containers/abc/hostname ext4 rw 0 0
/dev/vdb /data\040disk xfs rw 0 0
/dev/vdc /mnt/b btrfs rw,subvol=/a 0 0
/dev/vdc /mnt/b/sub btrfs rw,subvol=/b 0 0
overlay /var/lib/docker/overlay2/x/merged overlay rw 0 0
server:/export /mnt/nfs nfs4 rw 0 0
/dev/loop3 /snap/core/1 squashfs ro 0 0
/dev/sdd1 /boot/efi vfat rw 0 0
`

func TestParseMounts(t *testing.T) {
	got := parseMounts([]byte(mountsSample))
	var paths []string
	for _, m := range got {
		paths = append(paths, m.path+"("+m.fs+")")
	}
	want := []string{"/(ext4)", "/data disk(xfs)", "/mnt/b(btrfs)", "/boot/efi(vfat)"}
	if len(paths) != len(want) {
		t.Fatalf("got %v want %v", paths, want)
	}
	for i := range want {
		if paths[i] != want[i] {
			t.Fatalf("got %v want %v", paths, want)
		}
	}
}

func TestParseMountsCapAndMalformed(t *testing.T) {
	in := ""
	for i := 0; i < 20; i++ {
		in += "/dev/sd" + string(rune('a'+i)) + "1 /m" + itoa(i) + " ext4 rw 0 0\n"
	}
	if got := parseMounts([]byte(in)); len(got) != maxMounts {
		t.Errorf("len = %d, want %d", len(got), maxMounts)
	}
	for _, bad := range []string{"", "\n", "/dev/a\n", "/dev/a /x\n"} {
		if got := parseMounts([]byte(bad)); len(got) != 0 {
			t.Errorf("%q => %v", bad, got)
		}
	}
	if s := unescapeMount([]byte(`/a\040b\134c\9zz`)); s != `/a b\c\9zz` {
		t.Errorf("unescape = %q", s)
	}
}

func TestStatMountAndCollectDisk(t *testing.T) {
	old := statfsFn
	defer func() { statfsFn = old }()
	statfsFn = func(path string, st *syscall.Statfs_t) error {
		if path == "/gone" {
			return syscall.ENOENT
		}
		st.Bsize, st.Frsize = 4096, 4096
		st.Blocks, st.Bfree, st.Bavail = 1000, 400, 300
		st.Files, st.Ffree = 5000, 4000
		if path == "/btrfs" { // filesystems without a fixed inode table report 0
			st.Files, st.Ffree = 0, 0
		}
		return nil
	}
	m, ok := statMount(mountEntry{dev: "/dev/x", path: "/", fs: "ext4"})
	if !ok || m.Total != 4096000 || m.Used != 600*4096 || m.Avail != 300*4096 ||
		m.InodesTotal == nil || *m.InodesTotal != 5000 || *m.InodesUsed != 1000 {
		t.Fatalf("%+v", m)
	}
	m, _ = statMount(mountEntry{path: "/btrfs", fs: "btrfs"})
	if m.InodesTotal != nil || m.InodesUsed != nil {
		t.Errorf("unknown inodes must be omitted: %+v", m)
	}
	if _, ok := statMount(mountEntry{path: "/gone"}); ok {
		t.Error("statfs error must drop the mount")
	}

	dir := setRoots(t)
	writeFile(t, dir+"/proc/mounts", "/dev/vda1 / ext4 rw 0 0\n/dev/vdb /gone xfs rw 0 0\n")
	writeFile(t, dir+"/proc/diskstats", diskstatsSample)
	d := newFastCollector().collectDisk()
	if d == nil || len(d.Mounts) != 1 || d.IO == nil {
		t.Fatalf("%+v", d)
	}
}
