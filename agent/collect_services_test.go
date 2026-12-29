package main

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"
)

const showSample = `Id=nginx.service
LoadState=loaded
ActiveState=active
SubState=running
NRestarts=2
ActiveEnterTimestamp=Thu 2026-12-10 10:00:00 UTC
ExecStart={ path=/usr/local/bin/backpack ; argv[]=/usr/local/bin/backpack client --config /etc/backpack/client-8080.toml ; ignore_errors=no ; start_time=[Wed 2026-12-29 12:00:00 UTC] ; stop_time=[n/a] ; pid=111 ; code=(null) ; status=0/0 }

Id=ghost.service
LoadState=not-found
ActiveState=inactive
SubState=dead
NRestarts=0
ActiveEnterTimestamp=

Id=docker.service
LoadState=loaded
ActiveState=failed
SubState=failed
ActiveEnterTimestamp=n/a
`

func TestParseSystemctlShow(t *testing.T) {
	got := parseSystemctlShow([]byte(showSample))
	if len(got) != 3 {
		t.Fatalf("%+v", got)
	}
	n := got[0]
	if n.Name != "nginx.service" || n.Load != "loaded" || n.Active != "active" || n.Sub != "running" ||
		n.Restarts == nil || *n.Restarts != 2 || n.Since != "2026-12-10T10:00:00Z" {
		t.Errorf("nginx = %+v", n)
	}
	if !strings.Contains(n.execStart, "/etc/backpack/client-8080.toml") {
		t.Errorf("ExecStart config path missing from private parse field: %q", n.execStart)
	}
	encoded, err := json.Marshal(n)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(encoded), "client-8080.toml") || strings.Contains(string(encoded), "ExecStart") {
		t.Errorf("ExecStart must not enter service payload: %s", encoded)
	}
	g := got[1]
	if g.Load != "not-found" || g.Since != "" || g.Restarts == nil || *g.Restarts != 0 {
		t.Errorf("ghost = %+v", g)
	}
	// old systemd without NRestarts: unknown, not 0
	if d := got[2]; d.Active != "failed" || d.Restarts != nil || d.Since != "" {
		t.Errorf("docker = %+v", d)
	}
	for _, in := range []string{"", "\n\n", "garbage\nnothing=\n\n", "no equals sign\n"} {
		if got := parseSystemctlShow([]byte(in)); len(got) != 0 {
			t.Errorf("%q => %+v", in, got)
		}
	}
}

func TestValidUnitName(t *testing.T) {
	good := []string{"nginx.service", "docker.service", "getty@tty1.service", "a", "x-y_z.timer", "sys-devices-foo:bar.device",
		strings.Repeat("a", 128)}
	bad := []string{"", "-flag", "--user", "a b", "a;b", "a$(x)", "a/b", "a\nb", "ünïcode.service", strings.Repeat("a", 129), "a|b", "`x`"}
	for _, s := range good {
		if !validUnitName(s) {
			t.Errorf("%q should be valid", s)
		}
	}
	for _, s := range bad {
		if validUnitName(s) {
			t.Errorf("%q should be invalid", s)
		}
	}
	got := cleanUnitList([]string{"nginx.service", "--now", "nginx.service", "a b", "docker.service"})
	if strings.Join(got, ",") != "nginx.service,docker.service" {
		t.Errorf("clean = %v", got)
	}
	var many []string
	for i := 0; i < 100; i++ {
		many = append(many, "u"+itoa(i)+".service")
	}
	if got := cleanUnitList(many); len(got) != maxServices {
		t.Errorf("cap: %d", len(got))
	}
}

func TestCollectServicesUsesOneInvocation(t *testing.T) {
	old := runSystemctl
	defer func() { runSystemctl = old }()
	calls := 0
	var gotArgs []string
	runSystemctl = func(ctx context.Context, args ...string) ([]byte, error) {
		calls++
		gotArgs = args
		return []byte(showSample), nil
	}
	res := collectServices(context.Background(), []string{"nginx.service", "ghost.service", "docker.service"})
	if calls != 1 || len(res) != 3 {
		t.Fatalf("calls=%d res=%+v", calls, res)
	}
	want := []string{"show", "--property=Id,LoadState,ActiveState,SubState,NRestarts,ActiveEnterTimestamp",
		"nginx.service", "ghost.service", "docker.service"}
	if strings.Join(gotArgs, "|") != strings.Join(want, "|") {
		t.Errorf("args = %v", gotArgs)
	}
	// no watchlist: no call, section omitted
	calls = 0
	if res := collectServices(context.Background(), nil); res != nil || calls != 0 {
		t.Errorf("empty watchlist: %v calls=%d", res, calls)
	}
	// systemctl missing / failing with no output: omitted
	runSystemctl = func(ctx context.Context, args ...string) ([]byte, error) { return nil, errors.New("not found") }
	if res := collectServices(context.Background(), []string{"x.service"}); res != nil {
		t.Errorf("failure: %v", res)
	}
}
