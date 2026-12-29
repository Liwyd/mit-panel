package main

import (
	"bytes"
	"context"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"time"
)

// systemd service watchlist: ONE `systemctl show` call per cycle, no shell.

const (
	maxServices    = 30
	systemctlLimit = 5 * time.Second
)

type serviceStatus struct {
	Name      string `json:"name"`
	Load      string `json:"load"`
	Active    string `json:"active"`
	Sub       string `json:"sub"`
	Restarts  *int   `json:"restarts,omitempty"`
	Since     string `json:"since,omitempty"`
	execStart string `json:"-"`
}

// validUnitName implements ^[A-Za-z0-9@._:-]{1,128}$ and additionally refuses a
// leading '-' so a name can never be taken for a systemctl option.
func validUnitName(s string) bool {
	if len(s) == 0 || len(s) > 128 || s[0] == '-' {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9':
		case c == '@', c == '.', c == '_', c == ':', c == '-':
		default:
			return false
		}
	}
	return true
}

// cleanUnitList validates, de-duplicates and caps a watchlist.
func cleanUnitList(in []string) []string {
	out := make([]string, 0, len(in))
	seen := map[string]bool{}
	for _, s := range in {
		if !validUnitName(s) || seen[s] {
			continue
		}
		seen[s] = true
		out = append(out, s)
		if len(out) >= maxServices {
			break
		}
	}
	return out
}

// runSystemctl is a variable so tests can fake it. TZ=UTC makes
// ActiveEnterTimestamp come out as "Thu 2026-12-10 10:00:00 UTC".
var runSystemctl = func(ctx context.Context, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, systemctlLimit)
	defer cancel()
	cmd := exec.CommandContext(ctx, "systemctl", args...)
	cmd.Env = append(os.Environ(), "TZ=UTC", "LC_ALL=C", "SYSTEMD_COLORS=0")
	var out bytes.Buffer
	cmd.Stdout = &limitWriter{w: &out, max: 256 << 10}
	err := cmd.Run()
	return out.Bytes(), err
}

const showProps = "--property=Id,LoadState,ActiveState,SubState,NRestarts,ActiveEnterTimestamp"

func collectServices(ctx context.Context, units []string) []serviceStatus {
	if len(units) == 0 {
		return nil
	}
	args := append([]string{"show", showProps}, units...)
	out, err := runSystemctl(ctx, args...)
	if err != nil && len(out) == 0 {
		return nil
	}
	res := parseSystemctlShow(out)
	if len(res) == 0 {
		return nil
	}
	return res
}

// parseSystemctlShow parses `systemctl show` output: one KEY=VALUE block per
// unit, blocks separated by a blank line.
func parseSystemctlShow(out []byte) []serviceStatus {
	var res []serviceStatus
	var cur serviceStatus
	have := false
	flush := func() {
		if have && cur.Name != "" {
			res = append(res, cur)
		}
		cur, have = serviceStatus{}, false
	}
	for _, line := range strings.Split(string(out), "\n") {
		line = strings.TrimRight(line, "\r")
		if line == "" {
			flush()
			continue
		}
		k, v, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		have = true
		switch k {
		case "Id":
			cur.Name = v
		case "LoadState":
			cur.Load = v
		case "ActiveState":
			cur.Active = v
		case "SubState":
			cur.Sub = v
		case "NRestarts":
			if n, err := strconv.Atoi(v); err == nil && n >= 0 {
				cur.Restarts = ptr(n)
			}
		case "ActiveEnterTimestamp":
			cur.Since = parseSystemdTime(v)
		case "ExecStart":
			cur.execStart = v
		}
	}
	flush()
	return res
}

// parseSystemdTime converts "Thu 2026-12-10 10:00:00 UTC" to RFC 3339 UTC. An
// empty or unparsable value (a unit that never started) yields "".
func parseSystemdTime(v string) string {
	v = strings.TrimSpace(v)
	if v == "" || v == "n/a" {
		return ""
	}
	for _, layout := range []string{"Mon 2006-01-02 15:04:05 MST", "2006-01-02 15:04:05 MST", "Mon 2006-01-02 15:04:05"} {
		if t, err := time.Parse(layout, v); err == nil {
			return t.UTC().Format(time.RFC3339)
		}
	}
	return ""
}
