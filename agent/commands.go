package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
	"unicode/utf8"
)

// Remote commands. The whitelist is exactly {reboot, cert_renew, cert_remove};
// anything else is answered with a `rejected` result and never executed. Commands are
// delivered at-least-once, so executed ids are remembered (bounded) and an id
// never runs twice in this process.

const (
	maxSeenCommands   = 200
	maxQueuedResults  = 20
	maxCommandsPerRsp = 10
	maxResultOutput   = 8 << 10
)

var (
	renewTimeout  = 300 * time.Second
	removeTimeout = 60 * time.Second
)

type command struct {
	ID   int64           `json:"id"`
	Type string          `json:"type"`
	Args json.RawMessage `json:"args"`
}

type cmdResult struct {
	ID         int64   `json:"id"`
	Status     string  `json:"status"` // ok | failed | rejected
	StartedAt  string  `json:"started_at"`
	FinishedAt string  `json:"finished_at"`
	ExitCode   *int    `json:"exit_code"`
	Output     string  `json:"output"`
	Error      *string `json:"error"`
}

func rfc3339(t time.Time) string { return t.UTC().Format(time.RFC3339) }

func rejectedResult(id int64, reason string) cmdResult {
	now := rfc3339(nowFn())
	return cmdResult{ID: id, Status: "rejected", StartedAt: now, FinishedAt: now, Error: ptr(reason)}
}

// ---- bounded id set ---------------------------------------------------------

type seenSet struct {
	mu    sync.Mutex
	ids   map[int64]struct{}
	order []int64
}

// markNew records id and reports true if it was not known before.
func (s *seenSet) markNew(id int64) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.ids == nil {
		s.ids = make(map[int64]struct{}, maxSeenCommands)
	}
	if _, ok := s.ids[id]; ok {
		return false
	}
	s.ids[id] = struct{}{}
	s.order = append(s.order, id)
	if len(s.order) > maxSeenCommands {
		delete(s.ids, s.order[0])
		s.order = append(s.order[:0], s.order[1:]...)
	}
	return true
}

// ---- bounded result queue ---------------------------------------------------

type resultQueue struct {
	mu    sync.Mutex
	items []cmdResult
}

// add queues a result (replacing one with the same id). When more than
// maxQueuedResults are waiting, the oldest are dropped.
func (q *resultQueue) add(r cmdResult) {
	q.mu.Lock()
	defer q.mu.Unlock()
	for i := range q.items {
		if q.items[i].ID == r.ID {
			q.items[i] = r
			return
		}
	}
	q.items = append(q.items, r)
	if len(q.items) > maxQueuedResults {
		q.items = append(q.items[:0], q.items[len(q.items)-maxQueuedResults:]...)
	}
}

func (q *resultQueue) peek() []cmdResult {
	q.mu.Lock()
	defer q.mu.Unlock()
	if len(q.items) == 0 {
		return nil
	}
	return append([]cmdResult(nil), q.items...)
}

// ack removes results that the panel has received.
func (q *resultQueue) ack(sent []cmdResult) {
	if len(sent) == 0 {
		return
	}
	q.mu.Lock()
	defer q.mu.Unlock()
	gone := make(map[int64]cmdResult, len(sent))
	for _, r := range sent {
		gone[r.ID] = r
	}
	kept := q.items[:0]
	for _, it := range q.items {
		// A result replaced while the heartbeat was in flight is a different
		// one: keep it for the next beat.
		if s, ok := gone[it.ID]; ok && s.Status == it.Status && s.FinishedAt == it.FinishedAt {
			continue
		}
		kept = append(kept, it)
	}
	q.items = kept
}

// ---- dispatch ---------------------------------------------------------------

// handleCommands executes the whitelisted commands of one response.
func (a *agent) handleCommands(ctx context.Context, cmds []command) {
	if len(cmds) > maxCommandsPerRsp {
		cmds = cmds[:maxCommandsPerRsp]
	}
	var reboot *command
	for i := range cmds {
		c := cmds[i]
		if c.ID <= 0 {
			logf("ignoring command without a valid id (type %q)", c.Type)
			continue
		}
		if !a.seen.markNew(c.ID) {
			continue // delivered again: already handled (or in progress)
		}
		switch c.Type {
		case "reboot":
			if reboot == nil {
				reboot = &c
			} else {
				a.results.add(rejectedResult(c.ID, "another reboot is already being handled"))
			}
		case "cert_renew":
			a.wg.Add(1)
			go func(c command) {
				defer a.wg.Done()
				a.runCertRenew(ctx, c)
			}(c)
		case "cert_remove":
			a.wg.Add(1)
			go func(c command) {
				defer a.wg.Done()
				a.runCertRemove(ctx, c)
			}(c)
		default:
			a.results.add(rejectedResult(c.ID, "command type not allowed"))
		}
	}
	if reboot != nil {
		a.startReboot(ctx, reboot.ID)
	}
}

// ---- reboot -----------------------------------------------------------------

func realReboot() error {
	if err := exec.Command("systemctl", "reboot").Run(); err == nil {
		return nil
	}
	return exec.Command("reboot").Run()
}

// startReboot reports the result first (in an immediate extra heartbeat) and
// only then reboots. If the panel cannot be reached to report it, the reboot
// is NOT performed: the agent restarts with an empty id set, so a command the
// panel never saw acknowledged would be redelivered and reboot the box again.
func (a *agent) startReboot(ctx context.Context, id int64) {
	if !a.beginReboot() {
		a.results.add(rejectedResult(id, "a reboot is already in progress"))
		return
	}
	now := rfc3339(nowFn())
	a.results.add(cmdResult{ID: id, Status: "ok", StartedAt: now, FinishedAt: now,
		ExitCode: ptr(0), Output: "reboot accepted; rebooting now"})

	var err error
	for try := 1; try <= 3; try++ {
		if _, err = a.heartbeat(ctx); err == nil {
			break
		}
		if !a.sleepFn(ctx, time.Duration(try)*time.Second) {
			a.endReboot()
			return
		}
	}
	if err != nil {
		logf("reboot %d: could not report the result (%v); not rebooting", id, err)
		fin := rfc3339(nowFn())
		a.results.add(cmdResult{ID: id, Status: "failed", StartedAt: now, FinishedAt: fin,
			Error: ptr("could not report the result to the panel before rebooting; reboot aborted")})
		a.endReboot()
		return
	}
	logf("reboot %d requested by panel, rebooting now", id)
	if err := a.rebootFn(); err != nil {
		logf("reboot failed: %v", err)
		a.endReboot()
	}
}

// legacyReboot honours the v1 `"reboot": true` response field.
func (a *agent) legacyReboot() {
	if !a.beginReboot() {
		return
	}
	logf("reboot requested by panel (legacy flag), rebooting now")
	if err := a.rebootFn(); err != nil {
		logf("reboot failed: %v", err)
		a.endReboot()
	}
}

// ---- cert_renew -------------------------------------------------------------

type renewArgs struct {
	Domain string `json:"domain"`
	Force  bool   `json:"force"`
}

// renewCommand builds the argv for a renew. Never a shell; the domain is a
// single argv element.
func renewCommand(rec certRecord, force bool) (name string, args, env []string, err error) {
	switch rec.Source {
	case "acme.sh":
		if rec.home == "" {
			return "", nil, nil, errors.New("acme.sh home unknown")
		}
		name = filepath.Join(rec.home, "acme.sh")
		args = []string{"--renew", "-d", rec.Domain}
		if rec.ECC {
			args = append(args, "--ecc")
		}
		args = append(args, "--home", rec.home)
		if force {
			args = append(args, "--force")
		}
		extra := []string{"LE_WORKING_DIR=" + rec.home}
		if filepath.Base(rec.home) == ".acme.sh" {
			extra = append(extra, "HOME="+filepath.Dir(rec.home))
		}
		return name, args, environWith(extra...), nil
	case "certbot":
		p, lerr := lookPath("certbot")
		if lerr != nil {
			return "", nil, nil, errors.New("certbot not found in PATH")
		}
		args = []string{"renew", "--cert-name", rec.Domain, "--non-interactive"}
		if force {
			args = append(args, "--force-renewal")
		}
		return p, args, nil, nil
	}
	return "", nil, nil, fmt.Errorf("source %q is not renewable", rec.Source)
}

// acmeEnv is the environment acme.sh runs with, for renew and remove alike.
func acmeEnv(home string) []string {
	extra := []string{"LE_WORKING_DIR=" + home}
	if filepath.Base(home) == ".acme.sh" {
		extra = append(extra, "HOME="+filepath.Dir(home))
	}
	return environWith(extra...)
}

var notDueMarkers = []string{"skipped", "skipping", "skip,", "not due", "not yet due", "next renewal time"}

func looksNotDue(out string) bool {
	l := strings.ToLower(out)
	for _, m := range notDueMarkers {
		if strings.Contains(l, m) {
			return true
		}
	}
	return false
}

// runCertRenew runs one renew at a time (renewMu) and always queues a result.
func (a *agent) runCertRenew(ctx context.Context, c command) {
	var args renewArgs
	if len(c.Args) > 0 {
		if err := json.Unmarshal(c.Args, &args); err != nil {
			a.results.add(rejectedResult(c.ID, "invalid arguments"))
			return
		}
	}
	if !validDomain(args.Domain) {
		a.results.add(rejectedResult(c.ID, "invalid domain"))
		return
	}

	a.renewMu.Lock()
	defer a.renewMu.Unlock()

	// Judged against the latest scan: only a domain the agent has itself seen,
	// with a renewer present, can be renewed.
	rec, ok := a.certs.find(args.Domain)
	if !ok {
		a.results.add(rejectedResult(c.ID, "domain is not in the agent's latest certificate scan"))
		return
	}
	if !rec.Renewable {
		a.results.add(rejectedResult(c.ID, fmt.Sprintf("certificate is not renewable by the agent (source %s)", rec.Source)))
		return
	}
	name, argv, env, err := renewCommand(rec, args.Force)
	if err != nil {
		a.results.add(rejectedResult(c.ID, err.Error()))
		return
	}

	started := nowFn()
	rctx, cancel := context.WithTimeout(ctx, renewTimeout)
	out, code, truncated, runErr := a.exec(rctx, name, argv, env)
	cancel()
	finished := nowFn()

	// Re-scan so the panel sees the new dates on the next beat.
	infos := a.certs.scan(a.config().CertPaths)
	a.slow.setCerts(infos)
	var newAfter time.Time
	if nr, ok := a.certs.findByPath(rec.Path); ok {
		newAfter = nr.notAfter
	}

	raw := string(out)
	res := cmdResult{ID: c.ID, StartedAt: rfc3339(started), FinishedAt: rfc3339(finished),
		Output: finalizeOutput(raw, truncated)}
	if code >= 0 {
		res.ExitCode = ptr(code)
	}
	switch {
	case runErr != nil && errors.Is(runErr, context.DeadlineExceeded):
		res.Status, res.Error = "failed", ptr(fmt.Sprintf("timed out after %d s", int(renewTimeout/time.Second)))
	case runErr != nil:
		res.Status, res.Error = "failed", ptr("could not run the renew command: "+shortError(runErr))
	case !args.Force && looksNotDue(raw):
		res.Status, res.Error = "ok", ptr("not due yet")
	case code == 0 && newAfter.After(rec.notAfter):
		res.Status = "ok"
	case code == 0:
		res.Status, res.Error = "failed", ptr("renew exited 0 but the certificate expiry did not change")
	default:
		res.Status, res.Error = "failed", ptr(fmt.Sprintf("renew exited with code %d", code))
	}
	a.results.add(res)
}

// ---- cert_remove ------------------------------------------------------------

type removeArgs struct {
	Domain string `json:"domain"`
}

// removeCommand builds the argv that takes an acme.sh certificate out of
// automatic renewal. `acme.sh --remove` only renames <domain>.conf to
// <domain>.conf.removed: no certificate or key file is deleted, by acme.sh or
// by the agent. Never a shell; the domain is a single argv element.
func removeCommand(rec certRecord) (name string, args, env []string, err error) {
	if rec.Source != "acme.sh" {
		return "", nil, nil, fmt.Errorf("source %q is not managed by acme.sh", rec.Source)
	}
	if rec.home == "" {
		return "", nil, nil, errors.New("acme.sh home unknown")
	}
	args = []string{"--remove", "-d", rec.Domain}
	if rec.ECC {
		args = append(args, "--ecc")
	}
	args = append(args, "--home", rec.home)
	return filepath.Join(rec.home, "acme.sh"), args, acmeEnv(rec.home), nil
}

// runCertRemove stops acme.sh from renewing one domain. It shares renewMu with
// cert_renew (one acme.sh run at a time) and always queues a result.
func (a *agent) runCertRemove(ctx context.Context, c command) {
	var args removeArgs
	if len(c.Args) > 0 {
		if err := json.Unmarshal(c.Args, &args); err != nil {
			a.results.add(rejectedResult(c.ID, "invalid arguments"))
			return
		}
	}
	if !validDomain(args.Domain) {
		a.results.add(rejectedResult(c.ID, "invalid domain"))
		return
	}

	a.renewMu.Lock()
	defer a.renewMu.Unlock()

	rec, ok := a.certs.findSource(args.Domain, "acme.sh")
	if !ok {
		other, seen := a.certs.find(args.Domain)
		switch {
		case !seen:
			a.results.add(rejectedResult(c.ID, "domain is not in the agent's latest certificate scan"))
		case other.Source == "certbot":
			a.results.add(rejectedResult(c.ID, "certbot certificates are not removed by the agent (certbot delete would delete files nginx may use)"))
		default:
			a.results.add(rejectedResult(c.ID, fmt.Sprintf("certificates from source %s have no acme.sh renewal to remove", other.Source)))
		}
		return
	}
	if !rec.scriptOK {
		a.results.add(rejectedResult(c.ID, "the acme.sh script is not present (or not executable) on this server"))
		return
	}
	if !rec.confOK {
		a.results.add(rejectedResult(c.ID, "acme.sh has no active configuration for this domain; it was already removed from automatic renewal"))
		return
	}
	name, argv, env, err := removeCommand(rec)
	if err != nil {
		a.results.add(rejectedResult(c.ID, err.Error()))
		return
	}

	started := nowFn()
	rctx, cancel := context.WithTimeout(ctx, removeTimeout)
	out, code, truncated, runErr := a.exec(rctx, name, argv, env)
	cancel()
	finished := nowFn()

	// Re-scan so the panel sees renewable=false on the next beat.
	a.slow.setCerts(a.certs.scan(a.config().CertPaths))

	res := cmdResult{ID: c.ID, StartedAt: rfc3339(started), FinishedAt: rfc3339(finished),
		Output: finalizeOutput(string(out), truncated)}
	if code >= 0 {
		res.ExitCode = ptr(code)
	}
	switch {
	case runErr != nil && errors.Is(runErr, context.DeadlineExceeded):
		res.Status, res.Error = "failed", ptr(fmt.Sprintf("timed out after %d s", int(removeTimeout/time.Second)))
	case runErr != nil:
		res.Status, res.Error = "failed", ptr("could not run the remove command: "+shortError(runErr))
	case code == 0:
		res.Status = "ok"
	default:
		res.Status, res.Error = "failed", ptr(fmt.Sprintf("remove exited with code %d", code))
	}
	a.results.add(res)
}

// ---- output redaction ---------------------------------------------------------

var (
	sensitiveLineRe = regexp.MustCompile(`(?i)(key|token|secret|passw(or)?d|credential|authorization|bearer)`)
	base64RunRe     = regexp.MustCompile(`[A-Za-z0-9+/_-]{41,}={0,2}`)
)

const redacted = "[redacted]"

// redactOutput removes anything that looks like a secret: whole lines that
// mention key/token/secret/password, whole PEM blocks, and any base64-looking
// run longer than 40 characters.
func redactOutput(s string) string {
	lines := strings.Split(s, "\n")
	inPEM := false
	for i, ln := range lines {
		switch {
		case strings.Contains(ln, "-----BEGIN "):
			inPEM = !strings.Contains(ln, "-----END ")
			lines[i] = redacted
		case inPEM:
			if strings.Contains(ln, "-----END ") {
				inPEM = false
			}
			lines[i] = redacted
		case sensitiveLineRe.MatchString(ln):
			lines[i] = redacted
		default:
			lines[i] = base64RunRe.ReplaceAllStringFunc(ln, func(m string) string {
				for j := 0; j < len(m); j++ {
					if m[j] >= '0' && m[j] <= '9' || m[j] >= 'a' && m[j] <= 'z' || m[j] >= 'A' && m[j] <= 'Z' {
						return redacted
					}
				}
				return m // e.g. a ruler made of dashes
			})
		}
	}
	return strings.Join(lines, "\n")
}

// finalizeOutput redacts first and cuts afterwards, so that cutting can never
// split a secret into pieces the patterns no longer recognise. It keeps the
// last 8 KiB, starting on a character boundary.
func finalizeOutput(raw string, truncated bool) string {
	if truncated {
		// The head was dropped by the capture buffer: discard the partial first line.
		if i := strings.IndexByte(raw, '\n'); i >= 0 {
			raw = raw[i+1:]
		}
	}
	s := redactOutput(raw)
	if len(s) > maxResultOutput {
		s = s[len(s)-maxResultOutput:]
		for len(s) > 0 && !utf8.RuneStart(s[0]) {
			s = s[1:]
		}
	}
	return strings.ToValidUTF8(s, "?")
}
