package main

import (
	"encoding/json"
	"testing"
)

// These benchmarks run against the real /proc of the machine they run on.
// `go test -run xxx -bench . -benchmem -benchtime=30x` performs 30 collections.

func BenchmarkFastCollect(b *testing.B) {
	c := newFastCollector()
	c.prime()
	c.collect() // warm the buffers and the iface attribute cache
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if c.collect() == nil {
			b.Fatal("nil section")
		}
	}
}

// FastCollect + JSON encoding: everything the 10 s path does except the HTTP request.
func BenchmarkFastCollectAndEncode(b *testing.B) {
	a := newAgent("http://127.0.0.1:1", "t")
	a.buildPayload(slowSections{})
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		p := a.buildPayload(slowSections{})
		if _, err := json.Marshal(p); err != nil {
			b.Fatal(err)
		}
	}
}

func BenchmarkProcessScan(b *testing.B) {
	ts := newTopScanner(nil)
	ts.scan(false)
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if ts.scan(true) == nil {
			b.Fatal("nil section")
		}
	}
}

func BenchmarkRedactOutput(b *testing.B) {
	in := ""
	for i := 0; i < 200; i++ {
		in += "[Fri Dec 11 10:00:00 UTC 2026] Verifying: example.com\n"
	}
	b.ReportAllocs()
	for i := 0; i < b.N; i++ {
		_ = redactOutput(in)
	}
}
