// MIT Panel monitoring agent, v2.
//
// Deliberately dependency-free: only the Go standard library, so the built
// binary is small and idles at a few MB of RAM with effectively no CPU use
// between heartbeats. It only ever makes outbound HTTPS requests to the panel
// (plus read-only access to the local docker socket) - no listening port, so
// it works behind NAT/firewalls untouched and can't be reached from outside.
//
// The wire contract is docs/monitoring.md (section 1). The agent sends raw
// cumulative counters; the panel computes rates.
//
// Configured through environment variables (see the systemd unit written by
// install.sh):
//
//	PANEL_URL         Base panel URL, e.g. https://panel.example.com/dashboard
//	AGENT_TOKEN       Per-server token issued when the server was added in MIT Panel
//	INTERVAL_SECONDS  Initial heartbeat interval (default 10; the panel's config
//	                  in each response takes over from then on)
//
// Flags: -version prints the version; -once prints one payload to stdout
// without sending anything (for testing and benchmarking).
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"
)

// version is overridable at build time: -ldflags "-X main.version=2.2.0".
var version = "2.2.0"

func logf(format string, args ...interface{}) { log.Printf(format, args...) }

func main() {
	showVersion := flag.Bool("version", false, "print the agent version and exit")
	once := flag.Bool("once", false, "collect once, print the JSON payload to stdout, send nothing")
	flag.Parse()
	log.SetFlags(0) // journald adds its own timestamps

	if *showVersion {
		fmt.Println(version)
		return
	}
	if *once {
		if err := runOnce(os.Stdout); err != nil {
			log.Fatal(err)
		}
		return
	}

	panelURL := os.Getenv("PANEL_URL")
	token := os.Getenv("AGENT_TOKEN")
	if panelURL == "" || token == "" {
		log.Fatal("PANEL_URL and AGENT_TOKEN must be set")
	}

	a := newAgent(panelURL, token)
	if err := a.localPanelPort(os.Getenv("MIT_AGENT_LOCAL_PANEL_PORT")); err != nil {
		log.Fatal(err)
	}
	if raw := os.Getenv("INTERVAL_SECONDS"); raw != "" {
		if secs, err := strconv.Atoi(raw); err == nil && secs > 0 {
			a.setInterval(clampSeconds(secs, int(minInterval/time.Second), int(maxInterval/time.Second)))
		}
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()
	logf("mit-agent %s started, reporting to %s", version, a.endpoint)
	a.run(ctx)
	logf("mit-agent stopped")
}

// runOnce collects every section once, synchronously, and writes the payload
// as compact JSON. Nothing is sent over the network (the docker socket and
// local files are still read).
func runOnce(w *os.File) error {
	a := newAgent("http://localhost", "unused")
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()

	a.top.scan(false) // CPU baselines for both CPU% figures
	time.Sleep(time.Second)

	var s slowSections
	s.top = a.top.scan(true)
	s.docker = a.dock.collect(ctx)
	a.cacheTopologyContainers(s.docker)
	containers, dockerAvailable, dockerStale := a.topologyContainerSnapshot(2*time.Minute, nowFn())
	s.topology = collectTopologyScan(containers, dockerAvailable, dockerStale)
	s.static = collectStatic()
	s.certs, s.certsSet = a.certs.scan(nil), true
	p := a.buildPayload(s)
	b, dropped, err := encodePayload(p, maxPayloadBytes)
	if err != nil {
		return err
	}
	if len(dropped) > 0 {
		logf("payload over %d bytes, dropped: %v", maxPayloadBytes, dropped)
	}
	_, err = w.Write(append(b, '\n'))
	return err
}
