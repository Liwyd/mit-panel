package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// writeFile creates path (and parents) with content.
func writeFile(t testing.TB, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
}

// setRoots points procRoot/sysRoot/etcRoot at fixture directories under a fresh
// temp dir and restores them afterwards. Returns the temp dir.
func setRoots(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	oldP, oldS, oldE := procRoot, sysRoot, etcRoot
	procRoot, sysRoot, etcRoot = dir+"/proc", dir+"/sys", dir+"/etc"
	t.Cleanup(func() { procRoot, sysRoot, etcRoot = oldP, oldS, oldE })
	return dir
}

// fakeClock replaces nowFn with a controllable clock.
type fakeClock struct{ now time.Time }

func useFakeClock(t *testing.T) *fakeClock {
	t.Helper()
	c := &fakeClock{now: time.Date(2026, 12, 12, 8, 0, 0, 0, time.UTC)}
	old := nowFn
	nowFn = func() time.Time { return c.now }
	t.Cleanup(func() { nowFn = old })
	return c
}

func (c *fakeClock) advance(d time.Duration) { c.now = c.now.Add(d) }

// makeCertPEM returns a self-signed certificate (PEM) for the given names.
func makeCertPEM(t testing.TB, cn string, sans []string, org string, notBefore, notAfter time.Time) []byte {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	subj := pkix.Name{CommonName: cn}
	if org != "" {
		subj.Organization = []string{org}
	}
	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(time.Now().UnixNano()),
		Subject:      subj,
		NotBefore:    notBefore,
		NotAfter:     notAfter,
		DNSNames:     sans,
		KeyUsage:     x509.KeyUsageDigitalSignature,
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	return pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})
}

func contains(s, sub string) bool { return strings.Contains(s, sub) }

func parseIP4(s string) net.IP { return net.ParseIP(s).To4() }

func marshalForTest(t testing.TB, v interface{}) string {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}
