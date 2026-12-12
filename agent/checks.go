package main

import (
	"context"
	"crypto/tls"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"syscall"
	"time"
)

// Local TCP/HTTP checks. They exist to ask "is my xray / panel / nginx
// answering on this box", so targets are limited to loopback and private
// addresses; the agent must not become a scanner of the public internet.

const (
	maxChecks          = 10
	defaultCheckTimeMS = 2000
	minCheckTimeMS     = 100
	maxCheckTimeMS     = 10000
	checkBodyLimit     = 4096
)

type checkConfig struct {
	ID        string `json:"id"`
	Type      string `json:"type"`
	Target    string `json:"target"`
	TimeoutMS int    `json:"timeout_ms"`
}

type checkResult struct {
	ID    string  `json:"id"`
	OK    bool    `json:"ok"`
	MS    int64   `json:"ms"`
	Error *string `json:"error"`
}

func validCheckID(s string) bool {
	if len(s) == 0 || len(s) > 64 {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		if !(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' ||
			c == '.' || c == '_' || c == ':' || c == '-') {
			return false
		}
	}
	return true
}

// cleanChecks validates a checks list from the panel config: unknown types,
// bad ids and over-long targets are dropped, timeouts clamped, list capped.
func cleanChecks(in []checkConfig) []checkConfig {
	out := make([]checkConfig, 0, len(in))
	seen := map[string]bool{}
	for _, c := range in {
		if !validCheckID(c.ID) || seen[c.ID] || (c.Type != "tcp" && c.Type != "http") ||
			c.Target == "" || len(c.Target) > 512 {
			continue
		}
		if c.TimeoutMS <= 0 {
			c.TimeoutMS = defaultCheckTimeMS
		}
		if c.TimeoutMS < minCheckTimeMS {
			c.TimeoutMS = minCheckTimeMS
		}
		if c.TimeoutMS > maxCheckTimeMS {
			c.TimeoutMS = maxCheckTimeMS
		}
		seen[c.ID] = true
		out = append(out, c)
		if len(out) >= maxChecks {
			break
		}
	}
	return out
}

var errNotLocal = errors.New("target must be a loopback or private address")

func ipAllowed(ip net.IP) bool {
	return ip != nil && (ip.IsLoopback() || ip.IsPrivate())
}

// hostAllowed accepts "localhost" and IP literals that are loopback or
// private. Other hostnames are refused without resolving them.
func hostAllowed(host string) bool {
	if strings.EqualFold(host, "localhost") {
		return true
	}
	return ipAllowed(net.ParseIP(host))
}

// localDialer re-checks the address actually being connected to (covers
// "localhost" resolving somewhere unexpected), right before the connect.
func localDialer(timeout time.Duration) *net.Dialer {
	return &net.Dialer{
		Timeout: timeout,
		Control: func(network, address string, _ syscall.RawConn) error {
			host, _, err := net.SplitHostPort(address)
			if err != nil || !ipAllowed(net.ParseIP(host)) {
				return errNotLocal
			}
			return nil
		},
	}
}

func checkTCP(ctx context.Context, target string, timeout time.Duration) error {
	host, port, err := net.SplitHostPort(target)
	if err != nil || host == "" || port == "" {
		return fmt.Errorf("invalid target %q (want host:port)", target)
	}
	if !hostAllowed(host) {
		return errNotLocal
	}
	conn, err := localDialer(timeout).DialContext(ctx, "tcp", net.JoinHostPort(host, port))
	if err != nil {
		return err
	}
	return conn.Close()
}

func checkHTTP(ctx context.Context, target string, timeout time.Duration) error {
	u, err := url.Parse(target)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" {
		return fmt.Errorf("invalid target %q (want http(s)://host[:port]/path)", target)
	}
	if !hostAllowed(u.Hostname()) {
		return errNotLocal
	}
	tr := &http.Transport{
		Proxy:             nil, // never through a proxy: this is a local probe
		DialContext:       localDialer(timeout).DialContext,
		DisableKeepAlives: true,
		// The target is loopback/private only and nothing secret is sent, so a
		// self-signed or IP-less certificate must not turn "up" into "down".
		TLSClientConfig:     &tls.Config{InsecureSkipVerify: true}, //nolint:gosec
		TLSHandshakeTimeout: timeout,
	}
	defer tr.CloseIdleConnections()
	cl := &http.Client{
		Transport: tr,
		Timeout:   timeout,
		// Redirects could point at a public host: do not follow them. A 3xx is
		// a perfectly good "service is answering".
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u.String(), nil)
	if err != nil {
		return err
	}
	req.Header.Set("User-Agent", "mit-agent/"+version)
	resp, err := cl.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, checkBodyLimit))
	if resp.StatusCode >= 500 {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	return nil
}

func runCheck(ctx context.Context, c checkConfig) checkResult {
	timeout := time.Duration(c.TimeoutMS) * time.Millisecond
	start := time.Now()
	var err error
	switch c.Type {
	case "tcp":
		err = checkTCP(ctx, c.Target, timeout)
	case "http":
		err = checkHTTP(ctx, c.Target, timeout)
	default:
		err = fmt.Errorf("unknown check type %q", c.Type)
	}
	r := checkResult{ID: c.ID, OK: err == nil, MS: time.Since(start).Milliseconds()}
	if err != nil {
		r.Error = ptr(shortError(err))
	}
	return r
}

func shortError(err error) string {
	s := err.Error()
	if len(s) > 200 {
		s = s[:200]
	}
	return s
}

// runChecks runs all checks concurrently (so ten slow ones cost one timeout,
// not ten) and returns results in config order.
func runChecks(ctx context.Context, cfgs []checkConfig) []checkResult {
	if len(cfgs) == 0 {
		return nil
	}
	res := make([]checkResult, len(cfgs))
	var wg sync.WaitGroup
	for i := range cfgs {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			res[i] = runCheck(ctx, cfgs[i])
		}(i)
	}
	wg.Wait()
	return res
}
