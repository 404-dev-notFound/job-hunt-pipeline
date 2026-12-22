import { test } from "node:test";
import assert from "node:assert/strict";
import { isBlockedAddress, blockedHostnameReason } from "../lib/ip-guard.mjs";

test("loopback, rfc1918, link-local and metadata addresses are blocked", () => {
  for (const a of ["127.0.0.1", "127.255.255.254", "10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1",
    "169.254.169.254", "0.0.0.0", "100.64.0.1", "224.0.0.1", "255.255.255.255", "192.0.2.5"]) {
    assert.equal(isBlockedAddress(a), true, a);
  }
});

test("public addresses pass", () => {
  for (const a of ["8.8.8.8", "1.1.1.1", "93.184.216.34", "172.32.0.1", "2606:4700:4700::1111"]) {
    assert.equal(isBlockedAddress(a), false, a);
  }
});

test("ipv6 loopback, ula, link-local, multicast are blocked", () => {
  for (const a of ["::1", "::", "fc00::1", "fd12:3456::1", "fe80::1", "fe80::1%eth0", "ff02::1", "fec0::1", "2001:db8::1", "2001:0:4136:e378:8000:63bf:3fff:fdd2"]) {
    assert.equal(isBlockedAddress(a), true, a);
  }
});

test("ipv4-mapped, compatible, NAT64 and 6to4 wrappers are judged as the embedded IPv4", () => {
  for (const a of ["::ffff:127.0.0.1", "::ffff:7f00:1", "::ffff:10.0.0.1", "::127.0.0.1", "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe",
    "2002:7f00:1::", "2002:a9fe:a9fe::1", "0:0:0:0:0:ffff:c0a8:101"]) {
    assert.equal(isBlockedAddress(a), true, a);
  }
  assert.equal(isBlockedAddress("::ffff:8.8.8.8"), false);
  assert.equal(isBlockedAddress("2002:808:808::1"), false);
});

test("non-canonical and malformed literals fail closed", () => {
  for (const a of ["0177.0.0.1", "1.2.3", "1.2.3.4.5", "256.1.1.1", "", null, undefined, "not-an-ip", "1::2::3", "gggg::1"]) {
    assert.equal(isBlockedAddress(a), true, String(a));
  }
});

test("hostnames: internal names, compose service names and ip literals are refused", () => {
  for (const h of ["localhost", "LOCALHOST.", "host.docker.internal", "api", "worker", "scanner", "db.internal", "printer.local",
    "x.localhost", "nas.lan", "127.0.0.1", "[::1]", "2130706433", "gateway.docker.internal"]) {
    assert.notEqual(blockedHostnameReason(h), null, h);
  }
  for (const h of ["jobs.example.com", "boards-api.greenhouse.io", "careers.example.co.ae"]) {
    assert.equal(blockedHostnameReason(h), null, h);
  }
});

test("additional special-use ranges: SIIT, local-use NAT64, AS112, AMT", () => {
  for (const a of ["::ffff:0:127.0.0.1", "::ffff:0:7f00:1", "::ffff:0:10.1.2.3", "64:ff9b:1::1", "64:ff9b:1:ffff::1", "192.31.196.5", "192.52.193.9", "192.175.48.1"]) {
    assert.equal(isBlockedAddress(a), true, a);
  }
  assert.equal(isBlockedAddress("::ffff:0:8.8.8.8"), false);
  assert.equal(isBlockedAddress("192.31.197.1"), false);
  assert.equal(isBlockedAddress("192.175.49.1"), false);
});
