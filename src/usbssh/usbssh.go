// One SSH connection on an already authorized adb shell -T stream.
// No socket listener, passwords, forwarded agents, services, or saved host keys.
package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"syscall"
	"time"

	"github.com/creack/pty"
	"github.com/gliderlabs/ssh"
	gossh "golang.org/x/crypto/ssh"
)

type endpoint string

func (a endpoint) Network() string { return "adb" }
func (a endpoint) String() string  { return string(a) }

type stream struct{}

func (stream) Read(p []byte) (int, error)         { return os.Stdin.Read(p) }
func (stream) Write(p []byte) (int, error)        { return os.Stdout.Write(p) }
func (stream) Close() error                       { return os.Stdout.Close() }
func (stream) LocalAddr() net.Addr                { return endpoint("android") }
func (stream) RemoteAddr() net.Addr               { return endpoint("usb") }
func (stream) SetDeadline(t time.Time) error      { return nil }
func (stream) SetReadDeadline(t time.Time) error  { return nil }
func (stream) SetWriteDeadline(t time.Time) error { return nil }

var shell = "/system/bin/sh"
var tmp = "/data/local/tmp"
var termOK = regexp.MustCompile("^[A-Za-z0-9_.+-]{1,64}$")
var ownPath = regexp.MustCompile("^/data/local/tmp/aw-ssh-[0-9a-f]{32}$")

func resize(w ssh.Window) *pty.Winsize {
	if w.Width < 1 || w.Width > 65535 {
		w.Width = 80
	}
	if w.Height < 1 || w.Height > 65535 {
		w.Height = 24
	}
	return &pty.Winsize{Rows: uint16(w.Height), Cols: uint16(w.Width)}
}

func handle(s ssh.Session) {
	var args []string
	if command := s.RawCommand(); command != "" {
		args = []string{"-c", command}
	}
	cmd := exec.CommandContext(s.Context(), shell, args...)
	cmd.Dir = tmp
	cmd.Env = append(os.Environ(), "HOME="+tmp, "SHELL="+shell, "TMPDIR="+tmp)
	cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGHUP}
	var err error
	if request, changes, ok := s.Pty(); ok {
		term := request.Term
		if !termOK.MatchString(term) {
			term = "xterm-256color"
		}
		cmd.Env = append(cmd.Env, "TERM="+term)
		f, e := pty.StartWithSize(cmd, resize(request.Window))
		if e != nil {
			fmt.Fprintln(s.Stderr(), "Cannot start Android PTY:", e)
			s.Exit(1)
			return
		}
		defer f.Close()
		done := make(chan struct{})
		defer close(done)
		go func() {
			for {
				select {
				case <-done:
					return
				case w, ok := <-changes:
					if !ok {
						return
					}
					pty.Setsize(f, resize(w))
				}
			}
		}()
		go io.Copy(f, s)
		output := make(chan struct{})
		go func() { io.Copy(s, f); close(output) }()
		err = cmd.Wait()
		select {
		case <-output:
		case <-time.After(time.Second):
		}
	} else {
		// Avoid waiting on stdin after a remote noninteractive command exits.
		in, e := cmd.StdinPipe()
		if e != nil {
			fmt.Fprintln(s.Stderr(), e)
			s.Exit(1)
			return
		}
		cmd.Stdout = s
		cmd.Stderr = s.Stderr()
		cmd.WaitDelay = 2 * time.Second
		if e = cmd.Start(); e != nil {
			fmt.Fprintln(s.Stderr(), e)
			s.Exit(1)
			return
		}
		go func() { io.Copy(in, s); in.Close() }()
		err = cmd.Wait()
	}
	status := 0
	if err != nil {
		status = 1
		if e, ok := err.(*exec.ExitError); ok {
			status = e.ExitCode()
			if status < 0 {
				status = 128 + int(e.Sys().(syscall.WaitStatus).Signal())
			}
		}
	}
	s.Exit(status)
}

func fail(e any) { fmt.Fprintln(os.Stderr, "Android USB SSH:", e); os.Exit(1) }
func main() {
	// Unlink only this session's freshly staged executable. It runs from memory
	// for the lifetime of the authorized USB stream.
	if path, err := os.Executable(); err == nil && ownPath.MatchString(filepath.Clean(path)) {
		if err = os.Remove(path); err != nil {
			fail(err)
		}
	}
	if os.Geteuid() == 0 {
		fail("refusing a root shell")
	}
	if len(os.Args) != 2 {
		fail("expected one client public key")
	}
	buf, err := base64.StdEncoding.DecodeString(os.Args[1])
	if err != nil {
		fail(err)
	}
	client, err := gossh.ParsePublicKey(buf)
	if err != nil || client.Type() != gossh.KeyAlgoED25519 {
		fail("invalid client public key")
	}
	_, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		fail(err)
	}
	key, err := gossh.NewSignerFromKey(priv)
	if err != nil {
		fail(err)
	}
	srv := ssh.Server{
		Version:         "Android-USB",
		HostSigners:     []ssh.Signer{key},
		ChannelHandlers: map[string]ssh.ChannelHandler{"session": ssh.DefaultSessionHandler},
		PublicKeyHandler: func(ctx ssh.Context, peer ssh.PublicKey) bool {
			return ctx.User() == "shell" && ssh.KeysEqual(client, peer)
		},
		Handler: handle,
	}
	// The host proxy reads just this public pin over the same adb transport,
	// before passing the SSH protocol bytes to OpenSSH.
	if _, err = os.Stdout.Write(gossh.MarshalAuthorizedKey(key.PublicKey())); err != nil {
		fail(err)
	}
	srv.HandleConn(stream{})
}
