package main

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type certFixture struct {
	dir       string
	acmeHome  string
	live      string
	cronRoot  string
	cronD     string
	timerFile string
}

// useCertFixture redirects every location the cert scanner looks at into a
// temp dir. certbotInPath controls whether lookPath("certbot") succeeds.
func useCertFixture(t *testing.T, certbotInPath bool) *certFixture {
	t.Helper()
	dir := t.TempDir()
	f := &certFixture{
		dir:       dir,
		acmeHome:  filepath.Join(dir, "home", ".acme.sh"),
		live:      filepath.Join(dir, "letsencrypt", "live"),
		cronRoot:  filepath.Join(dir, "cron", "root"),
		cronD:     filepath.Join(dir, "cron.d"),
		timerFile: filepath.Join(dir, "certbot.timer"),
	}
	oa, ol, oc, od, ot, op := acmeHomesFn, letsencryptLive, cronRootFile, cronDDir, certbotTimerPath, lookPath
	acmeHomesFn = func() []string { return []string{f.acmeHome, f.acmeHome} } // duplicate on purpose
	letsencryptLive, cronRootFile, cronDDir = f.live, f.cronRoot, f.cronD
	certbotTimerPath = []string{f.timerFile}
	lookPath = func(name string) (string, error) {
		if name == "certbot" && certbotInPath {
			return "/usr/bin/certbot", nil
		}
		return "", errors.New("not found")
	}
	t.Cleanup(func() {
		acmeHomesFn, letsencryptLive, cronRootFile, cronDDir, certbotTimerPath, lookPath = oa, ol, oc, od, ot, op
	})
	return f
}

func (f *certFixture) writeAcme(t *testing.T, name string, certPEM []byte, fullchain bool) string {
	t.Helper()
	domain := strings.TrimSuffix(name, "_ecc")
	file := domain + ".cer"
	if fullchain {
		file = "fullchain.cer"
	}
	p := filepath.Join(f.acmeHome, name, file)
	writeFile(t, p, string(certPEM))
	// an acme.sh domain dir also holds the private key: it must never be touched
	writeFile(t, filepath.Join(f.acmeHome, name, domain+".key"), "-----BEGIN EC PRIVATE KEY-----\nSECRETKEYMATERIAL\n-----END EC PRIVATE KEY-----\n")
	// ... and the <domain>.conf acme.sh renews from (it can carry hook settings).
	writeFile(t, filepath.Join(f.acmeHome, name, domain+".conf"),
		"Le_Domain='"+domain+"'\nLe_Alt='no'\nLe_PostHook='systemctl reload nginx # SECRETCONFMATERIAL'\n")
	return p
}

// removeAcme does what `acme.sh --remove` does: <domain>.conf is renamed to
// <domain>.conf.removed; the certificate and key files stay.
func (f *certFixture) removeAcme(t *testing.T, name string) {
	t.Helper()
	domain := strings.TrimSuffix(name, "_ecc")
	conf := filepath.Join(f.acmeHome, name, domain+".conf")
	if err := os.Rename(conf, conf+".removed"); err != nil {
		t.Fatal(err)
	}
}

func (f *certFixture) installAcmeScript(t *testing.T) {
	t.Helper()
	writeFile(t, filepath.Join(f.acmeHome, "acme.sh"), "#!/bin/sh\n")
	if err := os.Chmod(filepath.Join(f.acmeHome, "acme.sh"), 0o755); err != nil {
		t.Fatal(err)
	}
}

func TestCertScanLayouts(t *testing.T) {
	f := useCertFixture(t, true)
	now := time.Now()
	f.installAcmeScript(t)
	// acme.sh: an ECC dir with fullchain.cer, an RSA-style dir with only <domain>.cer
	chain := append(makeCertPEM(t, "panel.example.com", []string{"panel.example.com", "www.panel.example.com"}, "Let's Encrypt",
		now.Add(-24*time.Hour), now.Add(60*24*time.Hour)), makeCertPEM(t, "R3", nil, "Let's Encrypt", now, now.Add(1000*time.Hour))...)
	p1 := f.writeAcme(t, "panel.example.com_ecc", chain, true)
	f.writeAcme(t, "old.example.org", makeCertPEM(t, "old.example.org", []string{"old.example.org"}, "", now.Add(-48*time.Hour), now.Add(2*24*time.Hour)), false)
	f.writeAcme(t, "*.wild.example.net_ecc", makeCertPEM(t, "*.wild.example.net", []string{"*.wild.example.net"}, "X", now, now.Add(24*time.Hour)), true)
	// things that must be ignored
	writeFile(t, filepath.Join(f.acmeHome, "ca", "dummy"), "x")
	writeFile(t, filepath.Join(f.acmeHome, "bad name;rm", "fullchain.cer"), "x")
	writeFile(t, filepath.Join(f.acmeHome, "nocert.example.com", "readme"), "x")
	writeFile(t, filepath.Join(f.acmeHome, "broken.example.com", "fullchain.cer"), "not a pem")

	// letsencrypt layout + cron / timer for auto_renew
	writeFile(t, filepath.Join(f.live, "le.example.com", "fullchain.pem"),
		string(makeCertPEM(t, "le.example.com", []string{"le.example.com"}, "Let's Encrypt", now, now.Add(30*24*time.Hour))))
	writeFile(t, filepath.Join(f.live, "le.example.com", "privkey.pem"), "-----BEGIN PRIVATE KEY-----\nSECRETKEYMATERIAL\n-----END PRIVATE KEY-----\n")
	writeFile(t, filepath.Join(f.live, "README"), "x")
	writeFile(t, f.timerFile, "[Timer]\n")
	writeFile(t, f.cronRoot, "# comment mentioning acme.sh --cron\n17 3 * * * \"/root/.acme.sh\"/acme.sh --cron --home \"/root/.acme.sh\" > /dev/null\n")

	// a custom file
	custom := filepath.Join(f.dir, "ssl", "custom.pem")
	writeFile(t, custom, string(makeCertPEM(t, "custom.example.com", []string{"custom.example.com", "alt.example.com"}, "Corp CA", now, now.Add(10*24*time.Hour))))
	keyFile := filepath.Join(f.dir, "ssl", "server.key")
	writeFile(t, keyFile, "-----BEGIN PRIVATE KEY-----\nSECRETKEYMATERIAL\n-----END PRIVATE KEY-----\n")

	m := &certManager{}
	infos := m.scan([]string{custom, keyFile, "relative/path.pem", filepath.Join(f.dir, "missing.pem")})
	by := map[string]certInfo{}
	for _, c := range infos {
		by[c.Domain] = c
	}
	if len(infos) != 5 {
		t.Fatalf("got %d certs: %+v", len(infos), infos)
	}

	p := by["panel.example.com"]
	if p.Source != "acme.sh" || !p.ECC || p.Path != p1 || p.Issuer != "Let's Encrypt" ||
		len(p.SANs) != 2 || p.SANs[0] != "panel.example.com" || !p.Renewable || !p.AutoRenew {
		t.Errorf("panel = %+v", p)
	}
	if nb, err := time.Parse(time.RFC3339, p.NotBefore); err != nil || nb.After(now) {
		t.Errorf("not_before = %q", p.NotBefore)
	}
	if na, err := time.Parse(time.RFC3339, p.NotAfter); err != nil || na.Before(now.Add(59*24*time.Hour)) {
		t.Errorf("not_after = %q", p.NotAfter)
	}
	o := by["old.example.org"]
	if o.Source != "acme.sh" || o.ECC != false || o.Issuer != "old.example.org" /* no org: falls back to CN of the (self-signed) issuer */ {
		t.Errorf("old = %+v", o)
	}
	if w := by["*.wild.example.net"]; !w.ECC || w.Source != "acme.sh" {
		t.Errorf("wildcard = %+v", w)
	}
	le := by["le.example.com"]
	if le.Source != "certbot" || !le.Renewable || !le.AutoRenew || filepath.Base(le.Path) != "fullchain.pem" {
		t.Errorf("certbot = %+v", le)
	}
	cu := by["custom.example.com"]
	if cu.Source != "file" || cu.Renewable || cu.AutoRenew || cu.Issuer != "Corp CA" || cu.Path != custom {
		t.Errorf("custom = %+v", cu)
	}

	// no private key material anywhere in what would be sent
	b := marshalForTest(t, infos)
	if strings.Contains(b, "SECRETKEYMATERIAL") || strings.Contains(b, "PRIVATE") {
		t.Error("scan output contains key material")
	}

	// the manager remembers what it found for cert_renew
	if r, ok := m.find("panel.example.com"); !ok || r.home != f.acmeHome || !r.Renewable {
		t.Errorf("find = %+v ok=%v", r, ok)
	}
	if _, ok := m.find("nope.example.com"); ok {
		t.Error("unknown domain")
	}
}

func TestCertScanAfterAcmeRemove(t *testing.T) {
	f := useCertFixture(t, true)
	now := time.Now()
	f.installAcmeScript(t)
	writeFile(t, f.cronRoot, "17 3 * * * /root/.acme.sh/acme.sh --cron --home /root/.acme.sh\n")
	for _, d := range []string{"keep.example.com", "gone.example.com", "noconf.example.com", "blank.example.com", "nodomain.example.com"} {
		f.writeAcme(t, d+"_ecc", makeCertPEM(t, d, []string{d}, "LE", now, now.Add(30*24*time.Hour)), true)
	}
	m := &certManager{}
	by := func() map[string]certInfo {
		out := map[string]certInfo{}
		for _, c := range m.scan(nil) {
			out[c.Domain] = c
		}
		return out
	}
	for d, c := range by() {
		if !c.Renewable || !c.AutoRenew {
			t.Fatalf("%s before removal: %+v", d, c)
		}
	}

	// what acme.sh --remove does: rename the conf away, keep every other file
	f.removeAcme(t, "gone.example.com_ecc")
	// robustness: a conf that was deleted outright, an empty one, one without Le_Domain
	if err := os.Remove(filepath.Join(f.acmeHome, "noconf.example.com_ecc", "noconf.example.com.conf")); err != nil {
		t.Fatal(err)
	}
	writeFile(t, filepath.Join(f.acmeHome, "blank.example.com_ecc", "blank.example.com.conf"), "")
	writeFile(t, filepath.Join(f.acmeHome, "nodomain.example.com_ecc", "nodomain.example.com.conf"),
		"Le_Alt='no'\nLe_Domain=''\n# Le_Domain='nodomain.example.com'\n")

	got := by()
	if len(got) != 5 {
		t.Fatalf("the certificate files stay, so every domain is still listed: %d", len(got))
	}
	if k := got["keep.example.com"]; !k.Renewable || !k.AutoRenew {
		t.Errorf("an untouched domain stays renewable: %+v", k)
	}
	for _, d := range []string{"gone.example.com", "noconf.example.com", "blank.example.com", "nodomain.example.com"} {
		c := got[d]
		if c.Renewable || c.AutoRenew || c.Source != "acme.sh" || !c.ECC {
			t.Errorf("%s: renewable=%v auto=%v source=%s ecc=%v", d, c.Renewable, c.AutoRenew, c.Source, c.ECC)
		}
		if _, err := os.Stat(c.Path); err != nil {
			t.Errorf("%s: the certificate file must be untouched: %v", d, err)
		}
	}
	if b := marshalForTest(t, got); strings.Contains(b, "SECRETCONFMATERIAL") || strings.Contains(b, "systemctl") {
		t.Error("nothing from the acme.sh conf may leave the host")
	}
	// the script is still there: the removed domain simply isn't renewable any more
	if r, ok := m.find("gone.example.com"); !ok || r.Renewable || !r.scriptOK || r.confOK {
		t.Errorf("record = %+v", r)
	}
}

func TestCertRenewableAndAutoRenewDetection(t *testing.T) {
	f := useCertFixture(t, false) // certbot binary absent
	now := time.Now()
	// acme.sh present as a directory entry but the script is missing -> not renewable, no cron -> no auto renew
	f.writeAcme(t, "a.example.com", makeCertPEM(t, "a.example.com", []string{"a.example.com"}, "", now, now.Add(time.Hour)), true)
	writeFile(t, filepath.Join(f.live, "b.example.com", "fullchain.pem"),
		string(makeCertPEM(t, "b.example.com", []string{"b.example.com"}, "", now, now.Add(time.Hour))))
	m := &certManager{}
	for _, c := range m.scan(nil) {
		if c.Renewable || c.AutoRenew {
			t.Errorf("%s: renewable=%v auto=%v", c.Domain, c.Renewable, c.AutoRenew)
		}
	}
	// script present but not executable -> still not renewable
	writeFile(t, filepath.Join(f.acmeHome, "acme.sh"), "x")
	for _, c := range m.scan(nil) {
		if c.Source == "acme.sh" && c.Renewable {
			t.Error("non-executable acme.sh must not count")
		}
	}
	// cron.d entry for acme.sh and for certbot
	f.installAcmeScript(t)
	writeFile(t, filepath.Join(f.cronD, "acme"), "0 0 * * * root /root/.acme.sh/acme.sh --cron --home /root/.acme.sh\n")
	writeFile(t, filepath.Join(f.cronD, "certbot"), "0 */12 * * * root certbot -q renew\n")
	for _, c := range m.scan(nil) {
		switch c.Source {
		case "acme.sh":
			if !c.Renewable || !c.AutoRenew {
				t.Errorf("acme: %+v", c)
			}
		case "certbot":
			if c.Renewable { // binary not in PATH
				t.Errorf("certbot without binary: %+v", c)
			}
			if !c.AutoRenew {
				t.Errorf("certbot cron.d: %+v", c)
			}
		}
	}
}

func TestCertScanCapAndEmpty(t *testing.T) {
	f := useCertFixture(t, false)
	m := &certManager{}
	if got := m.scan(nil); len(got) != 0 {
		t.Errorf("empty: %v", got)
	}
	now := time.Now()
	for i := 0; i < 60; i++ {
		d := "d" + itoa(i) + ".example.com"
		writeFile(t, filepath.Join(f.live, d, "fullchain.pem"), string(makeCertPEM(t, d, []string{d}, "", now, now.Add(time.Hour))))
	}
	if got := m.scan(nil); len(got) != maxCerts {
		t.Errorf("cap: %d", len(got))
	}
}

func TestCertPEMWithKeyBlockFirst(t *testing.T) {
	// A PEM file that starts with a private key block: the key is skipped, the cert parsed.
	dir := t.TempDir()
	now := time.Now()
	body := "-----BEGIN PRIVATE KEY-----\nQUJD\n-----END PRIVATE KEY-----\n" +
		string(makeCertPEM(t, "k.example.com", []string{"k.example.com"}, "", now, now.Add(time.Hour)))
	writeFile(t, dir+"/both.pem", body)
	c, err := parseCertFile(dir + "/both.pem")
	if err != nil || c.Subject.CommonName != "k.example.com" {
		t.Fatalf("%v %v", c, err)
	}
	writeFile(t, dir+"/onlykey.pem", "-----BEGIN PRIVATE KEY-----\nQUJD\n-----END PRIVATE KEY-----\n")
	if _, err := parseCertFile(dir + "/onlykey.pem"); err == nil {
		t.Error("a key-only file has no certificate")
	}
}

func TestValidDomain(t *testing.T) {
	for _, s := range []string{"example.com", "*.example.com", "a-b.c", "xn--e1afmkfd.xn--p1ai", strings.Repeat("a", 253)} {
		if !validDomain(s) {
			t.Errorf("%q should be valid", s)
		}
	}
	for _, s := range []string{"", "-x.com", "a b", "a;b", "a$(id)", "a/b", "a_b.com", "ex\nample.com", strings.Repeat("a", 254), "a|b"} {
		if validDomain(s) {
			t.Errorf("%q should be invalid", s)
		}
	}
}
