package main

import (
	"bufio"
	"io"
	"net"
	"strings"
	"testing"
	"time"
)

func listen(t *testing.T) net.Listener {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { ln.Close() })
	return ln
}

// echoServer answers each connection with the bytes it received, prefixed.
func echoServer(t *testing.T) string {
	ln := listen(t)
	go func() {
		for {
			conn, err := ln.Accept()
			if err != nil {
				return
			}
			go func(c net.Conn) {
				defer c.Close()
				data, _ := io.ReadAll(c)
				c.Write(append([]byte("upstream:"), data...))
			}(conn)
		}
	}()
	return ln.Addr().String()
}

func TestRelayPassesBytesUntouchedBothWays(t *testing.T) {
	upstream := echoServer(t)
	front := listen(t)
	go serve(front, upstream, 4)

	conn, err := net.Dial("tcp", front.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	request := "GET /healthz HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nOrigin: http://127.0.0.1:8765\r\n\r\n"
	conn.Write([]byte(request))
	conn.(*net.TCPConn).CloseWrite()
	conn.SetReadDeadline(time.Now().Add(5 * time.Second))
	got, err := io.ReadAll(bufio.NewReader(conn))
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != "upstream:"+request {
		t.Fatalf("relay altered the stream: %q", got)
	}
}

func TestUnreachableUpstreamClosesClient(t *testing.T) {
	dead := listen(t)
	addr := dead.Addr().String()
	dead.Close()
	front := listen(t)
	go serve(front, addr, 4)

	conn, err := net.Dial("tcp", front.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	conn.SetReadDeadline(time.Now().Add(10 * time.Second))
	if _, err := conn.Read(make([]byte, 1)); err == nil {
		t.Fatal("expected the connection to be closed")
	}
}

func TestConnectionsBeyondTheCapAreClosed(t *testing.T) {
	hold := listen(t) // accepts nothing, so relayed connections stay open
	front := listen(t)
	go serve(front, hold.Addr().String(), 1)

	first, err := net.Dial("tcp", front.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer first.Close()
	time.Sleep(200 * time.Millisecond)
	second, err := net.Dial("tcp", front.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer second.Close()
	second.SetReadDeadline(time.Now().Add(5 * time.Second))
	if _, err := second.Read(make([]byte, 1)); err == nil || strings.Contains(err.Error(), "timeout") {
		t.Fatalf("second connection should be closed by the cap, got %v", err)
	}
}

func TestProbe(t *testing.T) {
	ln := listen(t)
	if probe(ln.Addr().String()) != 0 {
		t.Fatal("probe of a live listener failed")
	}
	addr := ln.Addr().String()
	ln.Close()
	if probe(addr) != 1 {
		t.Fatal("probe of a closed port succeeded")
	}
}
