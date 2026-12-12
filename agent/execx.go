package main

import (
	"bytes"
	"context"
	"errors"
	"os"
	"os/exec"
	"syscall"
	"time"
)

// limitWriter forwards at most max bytes and silently discards the rest, so a
// chatty child can never grow our memory.
type limitWriter struct {
	w   *bytes.Buffer
	max int
}

func (l *limitWriter) Write(p []byte) (int, error) {
	if room := l.max - l.w.Len(); room > 0 {
		if len(p) > room {
			l.w.Write(p[:room])
		} else {
			l.w.Write(p)
		}
	}
	return len(p), nil
}

// tailWriter keeps only the last max bytes written to it.
type tailWriter struct {
	buf       []byte
	max       int
	truncated bool
}

func (t *tailWriter) Write(p []byte) (int, error) {
	n := len(p)
	if n >= t.max {
		t.buf = append(t.buf[:0], p[n-t.max:]...)
		t.truncated = true
		return n, nil
	}
	if over := len(t.buf) + n - t.max; over > 0 {
		t.buf = append(t.buf[:0], t.buf[over:]...)
		t.truncated = true
	}
	t.buf = append(t.buf, p...)
	return n, nil
}

// execFunc runs argv (never a shell) and returns the combined output tail, the
// exit code (-1 when it did not exit normally) and an error for failures to
// start / timeouts. A non-zero exit code is NOT an error.
type execFunc func(ctx context.Context, name string, args, env []string) (out []byte, exitCode int, truncated bool, err error)

// runCommand is the production execFunc. The child gets its own process group
// so that on timeout the whole tree (acme.sh spawns curl, openssl, hooks...) is
// killed and cannot keep our output pipe open.
func runCommand(ctx context.Context, name string, args, env []string) ([]byte, int, bool, error) {
	cmd := exec.Command(name, args...)
	if env != nil {
		cmd.Env = env
	}
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	tw := &tailWriter{max: 64 << 10}
	cmd.Stdout, cmd.Stderr = tw, tw
	cmd.Stdin = nil
	if err := cmd.Start(); err != nil {
		return nil, -1, false, err
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()

	var waitErr error
	select {
	case waitErr = <-done:
	case <-ctx.Done():
		_ = syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
		_ = cmd.Process.Kill()
		select {
		case <-done:
		case <-time.After(5 * time.Second):
		}
		return tw.buf, -1, tw.truncated, ctx.Err()
	}
	if waitErr == nil {
		return tw.buf, 0, tw.truncated, nil
	}
	var ee *exec.ExitError
	if errors.As(waitErr, &ee) {
		return tw.buf, ee.ExitCode(), tw.truncated, nil
	}
	return tw.buf, -1, tw.truncated, waitErr
}

// environWith returns the current environment plus extra KEY=VALUE pairs.
func environWith(extra ...string) []string {
	return append(os.Environ(), extra...)
}
