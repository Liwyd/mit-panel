package main

import (
	"bytes"
	"math"
	"syscall"
)

// Filesystem roots. They are variables (not constants) so tests can point the
// collectors at fixture directories.
var (
	procRoot = "/proc"
	sysRoot  = "/sys"
	etcRoot  = "/etc"
)

const defaultMaxRead = 1 << 20

// fileReader reads whole small files into one reusable buffer. It uses raw
// syscalls so that a read costs open+read+close and no os.File allocation or
// epoll registration. The returned slice is only valid until the next call.
// A fileReader is not safe for concurrent use.
type fileReader struct {
	buf []byte
}

func openRO(path string) (int, error) {
	for {
		fd, err := syscall.Open(path, syscall.O_RDONLY|syscall.O_CLOEXEC, 0)
		if err == syscall.EINTR {
			continue
		}
		return fd, err
	}
}

func (r *fileReader) read(path string) ([]byte, error) {
	return r.readMax(path, defaultMaxRead)
}

// readMax reads at most max bytes of the file (anything beyond is ignored).
func (r *fileReader) readMax(path string, max int) ([]byte, error) {
	fd, err := openRO(path)
	if err != nil {
		return nil, err
	}
	defer syscall.Close(fd)
	if cap(r.buf) == 0 {
		r.buf = make([]byte, 0, 16<<10)
	}
	buf := r.buf[:0]
	for {
		if len(buf) == cap(buf) {
			if len(buf) >= max {
				break
			}
			nc := 2 * cap(buf)
			if nc > max {
				nc = max
			}
			nb := make([]byte, len(buf), nc)
			copy(nb, buf)
			buf = nb
		}
		n, err := syscall.Read(fd, buf[len(buf):cap(buf)])
		if err != nil {
			if err == syscall.EINTR {
				continue
			}
			if len(buf) > 0 {
				break
			}
			return nil, err
		}
		if n == 0 {
			break
		}
		buf = buf[:len(buf)+n]
	}
	r.buf = buf[:0:cap(buf)]
	return buf, nil
}

// readTrim returns the file contents with surrounding whitespace removed, as a
// fresh string. For tiny single-value files (sysfs, sysctl).
func (r *fileReader) readTrim(path string) (string, bool) {
	b, err := r.readMax(path, 4096)
	if err != nil {
		return "", false
	}
	return string(bytes.TrimSpace(b)), true
}

// ---- tiny allocation-free parsing helpers -----------------------------------

func isSpace(c byte) bool { return c == ' ' || c == '\t' || c == '\n' || c == '\r' }

// nextToken skips leading whitespace (not newlines are treated specially:
// callers split lines first) and returns the next whitespace-delimited token.
func nextToken(b []byte) (tok, rest []byte) {
	i := 0
	for i < len(b) && isSpace(b[i]) {
		i++
	}
	j := i
	for j < len(b) && !isSpace(b[j]) {
		j++
	}
	return b[i:j], b[j:]
}

// nextLine splits off the first line. ok is false when b is empty.
func nextLine(b []byte) (line, rest []byte, ok bool) {
	if len(b) == 0 {
		return nil, nil, false
	}
	i := bytes.IndexByte(b, '\n')
	if i < 0 {
		return b, nil, true
	}
	return b[:i], b[i+1:], true
}

func atou(b []byte) (uint64, bool) {
	if len(b) == 0 || len(b) > 20 {
		return 0, false
	}
	var n uint64
	for _, c := range b {
		if c < '0' || c > '9' {
			return 0, false
		}
		d := uint64(c - '0')
		if n > (math.MaxUint64-d)/10 {
			return 0, false
		}
		n = n*10 + d
	}
	return n, true
}

func atoi(b []byte) (int, bool) {
	neg := false
	if len(b) > 0 && b[0] == '-' {
		neg = true
		b = b[1:]
	}
	u, ok := atou(b)
	if !ok || u > math.MaxInt32 {
		return 0, false
	}
	if neg {
		return -int(u), true
	}
	return int(u), true
}

func atouHex(b []byte) (uint64, bool) {
	if len(b) == 0 || len(b) > 16 {
		return 0, false
	}
	var n uint64
	for _, c := range b {
		var d byte
		switch {
		case c >= '0' && c <= '9':
			d = c - '0'
		case c >= 'a' && c <= 'f':
			d = c - 'a' + 10
		case c >= 'A' && c <= 'F':
			d = c - 'A' + 10
		default:
			return 0, false
		}
		n = n<<4 | uint64(d)
	}
	return n, true
}

// atof parses a plain non-negative decimal such as "12.34".
func atof(b []byte) (float64, bool) {
	if len(b) == 0 {
		return 0, false
	}
	var ip, fp float64
	var scale float64 = 1
	seenDot, seenDigit := false, false
	for _, c := range b {
		switch {
		case c >= '0' && c <= '9':
			seenDigit = true
			if seenDot {
				scale /= 10
				fp += float64(c-'0') * scale
			} else {
				ip = ip*10 + float64(c-'0')
			}
		case c == '.' && !seenDot:
			seenDot = true
		default:
			return 0, false
		}
	}
	if !seenDigit {
		return 0, false
	}
	return ip + fp, true
}

func hasPrefixB(b []byte, p string) bool {
	return len(b) >= len(p) && string(b[:len(p)]) == p
}

func round2(x float64) float64 { return math.Round(x*100) / 100 }

func clampPct(x float64) float64 {
	if x < 0 || math.IsNaN(x) {
		return 0
	}
	if x > 100 {
		return 100
	}
	return x
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func ptr[T any](v T) *T { return &v }
