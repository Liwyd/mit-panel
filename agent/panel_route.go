package main

import (
	"context"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"sync/atomic"
	"time"
)

// An operator may already forward the panel's TLS port on loopback. Change
// only TCP dialing, never the request authority, certificate checks or SNI.
// Switch after a transport failure on the next beat, never replay a POST.
type panelRoute struct {
	local, direct http.RoundTripper
	preferDirect  uint32
}

func (r *panelRoute) RoundTrip(req *http.Request) (*http.Response, error) {
	active := atomic.LoadUint32(&r.preferDirect)
	via := r.local
	if active == 1 {
		via = r.direct
	}
	resp, err := via.RoundTrip(req)
	if err != nil && req.Context().Err() != context.Canceled {
		atomic.CompareAndSwapUint32(&r.preferDirect, active, 1-active)
	}
	return resp, err
}

func (a *agent) localPanelPort(port string) error {
	if port == "" {
		return nil
	}
	n, err := strconv.ParseUint(port, 10, 16)
	u, parseErr := url.Parse(a.endpoint)
	if err != nil || n == 0 || parseErr != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil {
		return fmt.Errorf("local panel relay requires HTTPS and a valid port")
	}
	destPort := u.Port()
	if destPort == "" {
		destPort = "443"
	}
	dest := net.JoinHostPort(u.Hostname(), destPort)
	local := http.DefaultTransport.(*http.Transport).Clone()
	local.Proxy = nil
	local.DialContext = func(ctx context.Context, network, addr string) (net.Conn, error) {
		if addr != dest {
			return nil, fmt.Errorf("unexpected panel authority")
		}
		return (&net.Dialer{Timeout: 4 * time.Second}).DialContext(ctx, "tcp4", net.JoinHostPort("127.0.0.1", strconv.Itoa(int(n))))
	}
	a.client.Transport = &panelRoute{local: local, direct: http.DefaultTransport}
	a.client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return nil
}
