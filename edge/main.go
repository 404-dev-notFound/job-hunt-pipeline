// edge: the only container with a published port. It relays raw TCP from
// 127.0.0.1:8765 on the host to the api on an internal-only network, so the api
// itself has no route out. No HTTP parsing (Host and Origin reach the api
// untouched), no files, no secrets, no logging of traffic.
package main

import (
	"flag"
	"io"
	"log"
	"net"
	"os"
	"sync"
	"time"
)

const dialTimeout = 5 * time.Second

func main() {
	listen := flag.String("listen", ":8765", "address to accept connections on")
	upstream := flag.String("upstream", "api:8765", "host:port of the api on the internal network")
	maxConns := flag.Int("max-conns", 256, "maximum concurrent connections; extra ones are closed")
	healthcheck := flag.String("healthcheck", "", "dial this address once (end to end through edge) and exit 0/1")
	flag.Parse()

	if *healthcheck != "" {
		os.Exit(probe(*healthcheck))
	}
	ln, err := net.Listen("tcp", *listen)
	if err != nil {
		log.Fatalf("edge: listen: %v", err)
	}
	log.Printf("edge: relaying %s -> %s", ln.Addr(), *upstream)
	serve(ln, *upstream, *maxConns)
}

// probe opens one TCP connection and reports whether it succeeded.
func probe(addr string) int {
	conn, err := net.DialTimeout("tcp", addr, dialTimeout)
	if err != nil {
		return 1
	}
	conn.Close()
	return 0
}

// serve accepts until the listener is closed, relaying each connection to upstream.
func serve(ln net.Listener, upstream string, maxConns int) {
	slots := make(chan struct{}, maxConns)
	for {
		conn, err := ln.Accept()
		if err != nil {
			if ne, ok := err.(net.Error); ok && ne.Timeout() {
				continue
			}
			return
		}
		select {
		case slots <- struct{}{}:
			go func() {
				defer func() { <-slots }()
				relay(conn, upstream)
			}()
		default:
			conn.Close()
		}
	}
}

// relay copies bytes both ways until each side has finished, then closes both.
func relay(client net.Conn, upstream string) {
	defer client.Close()
	server, err := net.DialTimeout("tcp", upstream, dialTimeout)
	if err != nil {
		return
	}
	defer server.Close()
	var wg sync.WaitGroup
	wg.Add(2)
	go pipe(&wg, server, client)
	go pipe(&wg, client, server)
	wg.Wait()
}

func pipe(wg *sync.WaitGroup, dst, src net.Conn) {
	defer wg.Done()
	if _, err := io.Copy(dst, src); err != nil {
		dst.Close()
		return
	}
	if tcp, ok := dst.(*net.TCPConn); ok {
		tcp.CloseWrite()
	}
}
