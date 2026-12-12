package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"sort"
	"strings"
	"sync"
	"time"
)

// Docker, read-only, over the unix socket with the standard library only.
// Everything is decoded into minimal structs, so environment variables,
// labels, mounts and commands are never even held in memory, let alone sent.

var dockerSock = "/var/run/docker.sock"

const (
	dockerTimeout     = 5 * time.Second
	dockerCycleBudget = 40 * time.Second
	maxContainers     = 40
	maxStatsCalls     = 20
	dockerConcurrency = 4
	dockerMaxBody     = 8 << 20
)

type dockerContainer struct {
	ID           string   `json:"id"`
	Name         string   `json:"name"`
	Image        string   `json:"image"`
	State        string   `json:"state"`
	Status       string   `json:"status"`
	RestartCount *int     `json:"restart_count,omitempty"`
	OOMKilled    *bool    `json:"oom_killed,omitempty"`
	Health       string   `json:"health,omitempty"`
	StartedAt    string   `json:"started_at,omitempty"`
	CPUPct       *float64 `json:"cpu_pct,omitempty"`
	Mem          *uint64  `json:"mem,omitempty"`
	LogBytes     *int64   `json:"log_bytes,omitempty"`
}

type dockerSection struct {
	Available  bool               `json:"available"`
	Containers *[]dockerContainer `json:"containers,omitempty"`
	Images     *int               `json:"images,omitempty"`
	Volumes    *int               `json:"volumes,omitempty"`
}

// ---- wire types (only the fields we use) ------------------------------------

type apiListItem struct {
	ID     string   `json:"Id"`
	Names  []string `json:"Names"`
	Image  string   `json:"Image"`
	State  string   `json:"State"`
	Status string   `json:"Status"`
}

type apiInspect struct {
	RestartCount int    `json:"RestartCount"`
	LogPath      string `json:"LogPath"`
	State        struct {
		OOMKilled bool   `json:"OOMKilled"`
		StartedAt string `json:"StartedAt"`
		Health    *struct {
			Status string `json:"Status"`
		} `json:"Health"`
	} `json:"State"`
}

type apiStats struct {
	CPUStats struct {
		CPUUsage struct {
			TotalUsage uint64 `json:"total_usage"`
		} `json:"cpu_usage"`
	} `json:"cpu_stats"`
	MemoryStats struct {
		Usage uint64 `json:"usage"`
		Stats struct {
			InactiveFile      uint64 `json:"inactive_file"`       // cgroup v2
			TotalInactiveFile uint64 `json:"total_inactive_file"` // cgroup v1
			Cache             uint64 `json:"cache"`               // cgroup v1 fallback
		} `json:"stats"`
	} `json:"memory_stats"`
}

// ---- client -----------------------------------------------------------------

type dockerClient struct {
	hc *http.Client
}

func newDockerClient(sock string) *dockerClient {
	tr := &http.Transport{
		DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			var d net.Dialer
			return d.DialContext(ctx, "unix", sock)
		},
		DisableKeepAlives: true,
	}
	return &dockerClient{hc: &http.Client{Transport: tr, Timeout: dockerTimeout}}
}

func (c *dockerClient) getJSON(ctx context.Context, path string, out interface{}) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://docker"+path, nil)
	if err != nil {
		return err
	}
	resp, err := c.hc.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
		return fmt.Errorf("docker %s: HTTP %d", path, resp.StatusCode)
	}
	return json.NewDecoder(io.LimitReader(resp.Body, dockerMaxBody)).Decode(out)
}

// ---- collector --------------------------------------------------------------

type cpuPrev struct {
	usage uint64
	at    time.Time
}

type dockerCollector struct {
	sock string

	mu    sync.Mutex
	names map[string]string // full container id -> name, for the process list

	prev map[string]cpuPrev
}

func newDockerCollector(sock string) *dockerCollector {
	return &dockerCollector{sock: sock, names: map[string]string{}, prev: map[string]cpuPrev{}}
}

// containerName is handed to the process scanner.
func (d *dockerCollector) containerName(id string) string {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.names[id]
}

func containerDisplayName(names []string) string {
	best := ""
	for _, n := range names {
		n = strings.TrimPrefix(n, "/")
		// Legacy links appear as "/other/alias"; prefer the plain name.
		if best == "" || (strings.Contains(best, "/") && !strings.Contains(n, "/")) {
			best = n
		}
	}
	if len(best) > 128 {
		best = best[:128]
	}
	return best
}

func shortID(id string) string {
	if len(id) > 12 {
		return id[:12]
	}
	return id
}

// collect returns nil when there is no docker socket at all (the section is
// then omitted), {"available": false} when the socket exists but the daemon
// does not answer, and the full picture otherwise.
func (d *dockerCollector) collect(ctx context.Context) *dockerSection {
	if st, err := os.Stat(d.sock); err != nil || st.Mode()&os.ModeSocket == 0 {
		return nil
	}
	ctx, cancel := context.WithTimeout(ctx, dockerCycleBudget)
	defer cancel()
	cl := newDockerClient(d.sock)

	var list []apiListItem
	if err := cl.getJSON(ctx, "/containers/json?all=1", &list); err != nil {
		return &dockerSection{Available: false}
	}

	// Running containers first, so the cap never hides the interesting ones.
	sort.SliceStable(list, func(i, j int) bool {
		return list[i].State == "running" && list[j].State != "running"
	})
	if len(list) > maxContainers {
		list = list[:maxContainers]
	}

	names := make(map[string]string, len(list))
	cs := make([]dockerContainer, len(list))
	for i, it := range list {
		name := containerDisplayName(it.Names)
		names[it.ID] = name
		img := it.Image
		if len(img) > 200 {
			img = img[:200]
		}
		cs[i] = dockerContainer{ID: shortID(it.ID), Name: name, Image: img, State: it.State, Status: it.Status}
	}
	d.mu.Lock()
	d.names = names
	d.mu.Unlock()

	// Inspect (restart count, OOM, health, start time, log size), 4 at a time.
	runLimited(len(list), dockerConcurrency, func(i int) {
		var in apiInspect
		if err := cl.getJSON(ctx, "/containers/"+url.PathEscape(list[i].ID)+"/json", &in); err != nil {
			return
		}
		c := &cs[i]
		c.RestartCount = ptr(in.RestartCount)
		c.OOMKilled = ptr(in.State.OOMKilled)
		c.Health = "none"
		if in.State.Health != nil && in.State.Health.Status != "" {
			c.Health = in.State.Health.Status
		}
		if s := in.State.StartedAt; s != "" && !strings.HasPrefix(s, "0001-") {
			c.StartedAt = s
		}
		if in.LogPath != "" && strings.HasPrefix(in.LogPath, "/") {
			if st, err := os.Stat(in.LogPath); err == nil {
				c.LogBytes = ptr(st.Size())
			}
		}
	})

	// Stats only for running containers, at most maxStatsCalls per cycle.
	var running []int
	for i := range list {
		if list[i].State == "running" && len(running) < maxStatsCalls {
			running = append(running, i)
		}
	}
	newPrev := make(map[string]cpuPrev, len(running))
	var pmu sync.Mutex
	runLimited(len(running), dockerConcurrency, func(k int) {
		i := running[k]
		var st apiStats
		if err := cl.getJSON(ctx, "/containers/"+url.PathEscape(list[i].ID)+"/stats?stream=false&one-shot=true", &st); err != nil {
			return
		}
		at := nowFn()
		c := &cs[i]
		mem := st.MemoryStats.Usage
		cache := st.MemoryStats.Stats.InactiveFile
		if cache == 0 {
			cache = st.MemoryStats.Stats.TotalInactiveFile
		}
		if cache == 0 {
			cache = st.MemoryStats.Stats.Cache
		}
		if cache <= mem {
			mem -= cache
		}
		c.Mem = ptr(mem)

		// one-shot stats carry no previous sample, so CPU% comes from the delta
		// of cumulative CPU time between two cycles over the wall time.
		usage := st.CPUStats.CPUUsage.TotalUsage
		pmu.Lock()
		newPrev[list[i].ID] = cpuPrev{usage: usage, at: at}
		pmu.Unlock()
		if p, ok := d.prev[list[i].ID]; ok && usage >= p.usage {
			if dt := at.Sub(p.at).Seconds(); dt > 0 {
				c.CPUPct = ptr(round2(float64(usage-p.usage) / 1e9 / dt * 100))
			}
		}
	})
	d.prev = newPrev

	sec := &dockerSection{Available: true, Containers: &cs}

	var images []struct{}
	if err := cl.getJSON(ctx, "/images/json", &images); err == nil {
		sec.Images = ptr(len(images))
	}
	var vols struct {
		Volumes []struct{} `json:"Volumes"`
	}
	if err := cl.getJSON(ctx, "/volumes", &vols); err == nil {
		sec.Volumes = ptr(len(vols.Volumes))
	}
	return sec
}

// runLimited calls fn(0..n-1) with at most limit running concurrently and
// waits for all of them.
func runLimited(n, limit int, fn func(i int)) {
	if n == 0 {
		return
	}
	sem := make(chan struct{}, limit)
	var wg sync.WaitGroup
	for i := 0; i < n; i++ {
		wg.Add(1)
		sem <- struct{}{}
		go func(i int) { // i is passed explicitly: go.mod is go 1.18 (shared loop var)
			defer wg.Done()
			defer func() { <-sem }()
			fn(i)
		}(i)
	}
	wg.Wait()
}
