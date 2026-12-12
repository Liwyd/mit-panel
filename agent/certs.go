package main

import (
	"crypto/ecdsa"
	"crypto/x509"
	"encoding/pem"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"
)

// TLS certificate inventory. Only certificate files are ever opened (PEM
// "CERTIFICATE" blocks are parsed, every other block is ignored); private keys
// are neither read on purpose nor sent.

const (
	maxCerts      = 50
	maxCertPaths  = 20
	maxCertFile   = 256 << 10
	maxCronFile   = 64 << 10
	maxCronDFiles = 64
	maxAcmeConf   = 64 << 10
)

// Locations, as variables so tests can point them at fixtures.
var (
	acmeHomesFn      = defaultAcmeHomes
	letsencryptLive  = "/etc/letsencrypt/live"
	cronRootFile     = "/var/spool/cron/crontabs/root"
	cronDDir         = "/etc/cron.d"
	certbotTimerPath = []string{
		"/lib/systemd/system/certbot.timer",
		"/usr/lib/systemd/system/certbot.timer",
		"/etc/systemd/system/certbot.timer",
		"/etc/systemd/system/timers.target.wants/certbot.timer",
		"/etc/systemd/system/snap.certbot.renew.timer",
		"/etc/systemd/system/timers.target.wants/snap.certbot.renew.timer",
	}
	lookPath = exec.LookPath
)

type certInfo struct {
	Domain    string   `json:"domain"`
	SANs      []string `json:"sans"`
	Source    string   `json:"source"`
	Path      string   `json:"path"`
	ECC       bool     `json:"ecc"`
	NotBefore string   `json:"not_before"`
	NotAfter  string   `json:"not_after"`
	Issuer    string   `json:"issuer"`
	Renewable bool     `json:"renewable"`
	AutoRenew bool     `json:"auto_renew"`
}

// certRecord is certInfo plus what the agent needs to renew it later.
type certRecord struct {
	certInfo
	home     string // acme.sh home (source acme.sh only)
	notAfter time.Time
	// acme.sh only: the script is executable / acme.sh still has an active
	// <domain>.conf for the directory (`acme.sh --remove` renames it away).
	scriptOK bool
	confOK   bool
}

func defaultAcmeHomes() []string {
	var homes []string
	if h, err := os.UserHomeDir(); err == nil && h != "" {
		homes = append(homes, filepath.Join(h, ".acme.sh"))
	}
	homes = append(homes, "/root/.acme.sh")
	return homes
}

// validDomain implements ^[A-Za-z0-9*.-]{1,253}$ and refuses a leading '-' so
// the value can never be mistaken for an option when passed as an argv element.
func validDomain(s string) bool {
	if len(s) == 0 || len(s) > 253 || s[0] == '-' {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		if !(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' ||
			c == '*' || c == '.' || c == '-') {
			return false
		}
	}
	return true
}

// parseCertFile returns the first CERTIFICATE block of a PEM file.
func parseCertFile(path string) (*x509.Certificate, error) {
	var rd fileReader
	b, err := rd.readMax(path, maxCertFile)
	if err != nil {
		return nil, err
	}
	for {
		var blk *pem.Block
		blk, b = pem.Decode(b)
		if blk == nil {
			return nil, os.ErrInvalid
		}
		if blk.Type != "CERTIFICATE" {
			continue // never keep or look at anything else (e.g. a key)
		}
		return x509.ParseCertificate(blk.Bytes)
	}
}

func issuerName(c *x509.Certificate) string {
	if len(c.Issuer.Organization) > 0 && c.Issuer.Organization[0] != "" {
		return c.Issuer.Organization[0]
	}
	return c.Issuer.CommonName
}

func newCertRecord(c *x509.Certificate, domain, source, path string) certRecord {
	sans := append([]string{}, c.DNSNames...)
	_, isECDSA := c.PublicKey.(*ecdsa.PublicKey)
	return certRecord{
		certInfo: certInfo{
			Domain:    domain,
			SANs:      sans,
			Source:    source,
			Path:      path,
			ECC:       isECDSA,
			NotBefore: c.NotBefore.UTC().Format(time.RFC3339),
			NotAfter:  c.NotAfter.UTC().Format(time.RFC3339),
			Issuer:    issuerName(c),
		},
		notAfter: c.NotAfter.UTC(),
	}
}

func fileExists(p string) bool {
	st, err := os.Stat(p)
	return err == nil && st.Mode().IsRegular()
}

func executableFile(p string) bool {
	st, err := os.Stat(p)
	return err == nil && st.Mode().IsRegular() && st.Mode()&0o111 != 0
}

// acmeConfActive reports whether acme.sh still manages the domain directory:
// <dir>/<domain>.conf exists and names a Le_Domain. `acme.sh --remove` renames
// that file to <domain>.conf.removed and leaves the certificate and key files,
// so a directory without it is still scanned but is no longer renewed. The file
// can hold hook settings, so only the presence of the Le_Domain line is used;
// nothing from it is kept.
func acmeConfActive(dir, domain string) bool {
	var rd fileReader
	b, err := rd.readMax(filepath.Join(dir, domain+".conf"), maxAcmeConf)
	if err != nil {
		return false
	}
	for _, line := range strings.Split(string(b), "\n") {
		line = strings.TrimSpace(line)
		if !strings.HasPrefix(line, "Le_Domain=") {
			continue
		}
		v := strings.Trim(strings.TrimSpace(strings.TrimPrefix(line, "Le_Domain=")), `'"`)
		return strings.TrimSpace(v) != ""
	}
	return false
}

func scanAcmeHome(home string) []certRecord {
	entries, err := os.ReadDir(home)
	if err != nil {
		return nil
	}
	script := filepath.Join(home, "acme.sh")
	scriptOK := executableFile(script)
	var out []certRecord
	for _, e := range entries {
		name := e.Name()
		if !e.IsDir() || strings.HasPrefix(name, ".") {
			continue
		}
		domain, ecc := name, false
		if strings.HasSuffix(name, "_ecc") {
			domain, ecc = strings.TrimSuffix(name, "_ecc"), true
		}
		if !validDomain(domain) {
			continue
		}
		dir := filepath.Join(home, name)
		path := filepath.Join(dir, "fullchain.cer")
		if !fileExists(path) {
			path = filepath.Join(dir, domain+".cer")
			if !fileExists(path) {
				continue
			}
		}
		c, err := parseCertFile(path)
		if err != nil {
			continue
		}
		r := newCertRecord(c, domain, "acme.sh", path)
		r.ECC = ecc // for acme.sh the directory layout is authoritative (--ecc)
		r.home = home
		r.scriptOK = scriptOK
		r.confOK = acmeConfActive(dir, domain)
		r.Renewable = scriptOK && r.confOK
		out = append(out, r)
	}
	return out
}

func scanCertbot(live string, renewable bool) []certRecord {
	entries, err := os.ReadDir(live)
	if err != nil {
		return nil
	}
	var out []certRecord
	for _, e := range entries {
		// live/<name> is a directory (or a symlink to one on some layouts).
		name := e.Name()
		if strings.HasPrefix(name, ".") || name == "README" {
			continue
		}
		path := filepath.Join(live, name, "fullchain.pem")
		if !fileExists(path) {
			continue
		}
		c, err := parseCertFile(path)
		if err != nil {
			continue
		}
		r := newCertRecord(c, name, "certbot", path)
		r.Renewable = renewable && validDomain(name)
		out = append(out, r)
	}
	return out
}

// scanFile handles a configured cert_paths entry: a certificate file, or a
// directory that contains fullchain.pem / fullchain.cer / cert.pem.
func scanFile(p string) (certRecord, bool) {
	if !filepath.IsAbs(p) {
		return certRecord{}, false
	}
	base := strings.ToLower(filepath.Base(p))
	if strings.HasSuffix(base, ".key") || strings.HasPrefix(base, "privkey") {
		return certRecord{}, false // looks like a private key: never open it
	}
	if st, err := os.Stat(p); err == nil && st.IsDir() {
		found := false
		for _, n := range []string{"fullchain.pem", "fullchain.cer", "cert.pem"} {
			if fileExists(filepath.Join(p, n)) {
				p, found = filepath.Join(p, n), true
				break
			}
		}
		if !found {
			return certRecord{}, false
		}
	}
	c, err := parseCertFile(p)
	if err != nil {
		return certRecord{}, false
	}
	domain := ""
	if len(c.DNSNames) > 0 {
		domain = c.DNSNames[0]
	} else if c.Subject.CommonName != "" {
		domain = c.Subject.CommonName
	} else {
		domain = filepath.Base(filepath.Dir(p))
	}
	return newCertRecord(c, domain, "file", p), true
}

// ---- auto-renew detection (best effort) --------------------------------------

func readSmall(path string, max int) string {
	var rd fileReader
	b, err := rd.readMax(path, max)
	if err != nil {
		return ""
	}
	return string(b)
}

func cronMentions(content string, words ...string) bool {
	for _, line := range strings.Split(content, "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		ok := true
		for _, w := range words {
			if !strings.Contains(line, w) {
				ok = false
				break
			}
		}
		if ok {
			return true
		}
	}
	return false
}

func hasCron(words ...string) bool {
	if cronMentions(readSmall(cronRootFile, maxCronFile), words...) {
		return true
	}
	entries, err := os.ReadDir(cronDDir)
	if err != nil {
		return false
	}
	for i, e := range entries {
		if i >= maxCronDFiles {
			break
		}
		if e.IsDir() {
			continue
		}
		if cronMentions(readSmall(filepath.Join(cronDDir, e.Name()), maxCronFile), words...) {
			return true
		}
	}
	return false
}

func certbotAutoRenew() bool {
	for _, p := range certbotTimerPath {
		if _, err := os.Lstat(p); err == nil {
			return true
		}
	}
	return hasCron("certbot", "renew")
}

// ---- manager ----------------------------------------------------------------

type certManager struct {
	mu      sync.Mutex
	records []certRecord
}

// scan inventories every certificate source and remembers the result (so a
// later cert_renew command can only target something found here).
func (m *certManager) scan(extraPaths []string) []certInfo {
	var recs []certRecord

	seenHome := map[string]bool{}
	acmeAuto := hasCron("acme.sh", "--cron")
	for _, h := range acmeHomesFn() {
		real := h
		if r, err := filepath.EvalSymlinks(h); err == nil {
			real = r
		}
		if seenHome[real] {
			continue
		}
		seenHome[real] = true
		for _, r := range scanAcmeHome(h) {
			// A domain acme.sh no longer has a config for is not renewed by
			// its cron job either.
			r.AutoRenew = acmeAuto && r.confOK
			recs = append(recs, r)
		}
	}

	_, lerr := lookPath("certbot")
	certbotOK := lerr == nil
	certbotAuto := certbotAutoRenew()
	for _, r := range scanCertbot(letsencryptLive, certbotOK) {
		r.AutoRenew = certbotAuto
		recs = append(recs, r)
	}

	seenPath := map[string]bool{}
	for _, r := range recs {
		seenPath[r.Path] = true
	}
	for i, p := range extraPaths {
		if i >= maxCertPaths {
			break
		}
		if r, ok := scanFile(p); ok && !seenPath[r.Path] {
			seenPath[r.Path] = true
			recs = append(recs, r)
		}
	}

	if len(recs) > maxCerts {
		recs = recs[:maxCerts]
	}
	m.mu.Lock()
	m.records = recs
	m.mu.Unlock()

	out := make([]certInfo, len(recs))
	for i, r := range recs {
		out[i] = r.certInfo
	}
	return out
}

// find returns the record cert_renew should act on for a domain: among the
// renewable ones the most recently issued, otherwise whatever exists.
func (m *certManager) find(domain string) (certRecord, bool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var cands []certRecord
	for _, r := range m.records {
		if r.Domain == domain {
			cands = append(cands, r)
		}
	}
	if len(cands) == 0 {
		return certRecord{}, false
	}
	sort.SliceStable(cands, func(i, j int) bool {
		if cands[i].Renewable != cands[j].Renewable {
			return cands[i].Renewable
		}
		return cands[i].notAfter.After(cands[j].notAfter)
	})
	return cands[0], true
}

// findSource returns the record cert_remove should act on: among the records
// of a domain that come from one source, the one acme.sh still manages, then the
// most recently issued.
func (m *certManager) findSource(domain, source string) (certRecord, bool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var cands []certRecord
	for _, r := range m.records {
		if r.Domain == domain && r.Source == source {
			cands = append(cands, r)
		}
	}
	if len(cands) == 0 {
		return certRecord{}, false
	}
	sort.SliceStable(cands, func(i, j int) bool {
		if cands[i].confOK != cands[j].confOK {
			return cands[i].confOK
		}
		return cands[i].notAfter.After(cands[j].notAfter)
	})
	return cands[0], true
}

// findByPath returns the record of the certificate file at path.
func (m *certManager) findByPath(path string) (certRecord, bool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, r := range m.records {
		if r.Path == path {
			return r, true
		}
	}
	return certRecord{}, false
}
