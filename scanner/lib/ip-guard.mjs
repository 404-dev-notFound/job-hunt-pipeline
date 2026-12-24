// SSRF address and hostname policy for every outbound request the scanner makes.
//
// Adapted from the MIT-licensed address guard listed in vendor/VENDOR.md.
// Extended: LAN and special-use ranges (IPv4 and IPv6, including NAT64, 6to4 and Teredo
// wrappers around private IPv4), `host.docker.internal`, single-label and internal-suffix
// hostnames, and every IP literal host. No process-wide patching: the guard runs inside the
// dial path of the scanner's own undici agent (see transport.mjs).

import { isIP } from "node:net";

/** @type {[number, number][]} [network, prefixLength] */
const V4_BLOCKED = [
  [0x00000000, 8], // 0.0.0.0/8 "this network"
  [0x0a000000, 8], // 10.0.0.0/8 RFC1918
  [0x64400000, 10], // 100.64.0.0/10 CGNAT
  [0x7f000000, 8], // 127.0.0.0/8 loopback
  [0xa9fe0000, 16], // 169.254.0.0/16 link-local and cloud metadata
  [0xac100000, 12], // 172.16.0.0/12 RFC1918
  [0xc0000000, 24], // 192.0.0.0/24 IETF protocol assignments
  [0xc0000200, 24], // 192.0.2.0/24 TEST-NET-1
  [0xc01fc400, 24], // 192.31.196.0/24 AS112-v4
  [0xc034c100, 24], // 192.52.193.0/24 AMT
  [0xc0586300, 24], // 192.88.99.0/24 6to4 relay anycast
  [0xc0af3000, 24], // 192.175.48.0/24 AS112 direct delegation
  [0xc0a80000, 16], // 192.168.0.0/16 RFC1918
  [0xc6120000, 15], // 198.18.0.0/15 benchmarking
  [0xc6336400, 24], // 198.51.100.0/24 TEST-NET-2
  [0xcb007100, 24], // 203.0.113.0/24 TEST-NET-3
  [0xe0000000, 4], // 224.0.0.0/4 multicast
  [0xf0000000, 4], // 240.0.0.0/4 reserved, includes 255.255.255.255
];

/** Dotted quad to uint32, or null when it is not a canonical IPv4 literal. */
function v4ToInt(address) {
  const parts = String(address).split(".");
  if (parts.length !== 4) return null;
  let value = 0;
  for (const part of parts) {
    // Canonical decimal octets only: `0177.0.0.1` is octal loopback to some parsers.
    if (!/^(0|[1-9]\d{0,2})$/.test(part)) return null;
    const octet = Number(part);
    if (octet > 255) return null;
    value = value * 256 + octet;
  }
  return value >>> 0;
}

function v4Blocked(asInt) {
  return V4_BLOCKED.some(([net, bits]) => {
    const mask = bits === 0 ? 0 : (0xffffffff << (32 - bits)) >>> 0;
    return ((asInt & mask) >>> 0) === net;
  });
}

/** Expand an IPv6 literal to eight 16-bit groups, or null when malformed. */
function v6Groups(addr) {
  let text = addr;
  // Trailing dotted quad (::ffff:1.2.3.4) becomes two hex groups.
  const lastColon = text.lastIndexOf(":");
  const tail = text.slice(lastColon + 1);
  if (tail.includes(".")) {
    const v4 = v4ToInt(tail);
    if (v4 === null) return null;
    text = `${text.slice(0, lastColon + 1)}${((v4 >>> 16) & 0xffff).toString(16)}:${(v4 & 0xffff).toString(16)}`;
  }
  const halves = text.split("::");
  if (halves.length > 2) return null;
  const head = halves[0] === "" ? [] : halves[0].split(":");
  const rest = halves.length === 2 ? (halves[1] === "" ? [] : halves[1].split(":")) : null;
  let groups;
  if (rest === null) {
    groups = head;
  } else {
    const missing = 8 - head.length - rest.length;
    if (missing < 1) return null;
    groups = [...head, ...Array(missing).fill("0"), ...rest];
  }
  if (groups.length !== 8) return null;
  const out = [];
  for (const g of groups) {
    if (!/^[0-9a-f]{1,4}$/.test(g)) return null;
    out.push(Number.parseInt(g, 16));
  }
  return out;
}

const embeddedV4 = (hi, lo) => ((hi << 16) | lo) >>> 0;

/**
 * Is this IP literal one the scanner must never dial?
 * Anything unparseable is blocked: nothing to validate is not the same as safe.
 * @param {unknown} address
 */
export function isBlockedAddress(address) {
  const raw = String(address ?? "").trim();
  if (!raw) return true;
  const addr = raw.split("%")[0].replace(/^\[|\]$/g, "").toLowerCase();

  const asV4 = v4ToInt(addr);
  if (asV4 !== null) return v4Blocked(asV4);
  if (!addr.includes(":")) return true;

  const g = v6Groups(addr);
  if (!g) return true;
  const allZeroTo = (n) => g.slice(0, n).every((x) => x === 0);

  if (allZeroTo(7) && (g[7] === 0 || g[7] === 1)) return true; // :: and ::1
  if (allZeroTo(5) && (g[5] === 0xffff || g[5] === 0)) return v4Blocked(embeddedV4(g[6], g[7])); // mapped, compatible
  if (g[0] === 0x64 && g[1] === 0xff9b && g.slice(2, 6).every((x) => x === 0)) return v4Blocked(embeddedV4(g[6], g[7])); // NAT64
  if (g[0] === 0x64 && g[1] === 0xff9b && g[2] === 1) return true; // 64:ff9b:1::/48 local-use NAT64
  if (g[0] === 0 && g[1] === 0 && g[2] === 0 && g[3] === 0 && g[4] === 0xffff && g[5] === 0) return v4Blocked(embeddedV4(g[6], g[7])); // ::ffff:0:a.b.c.d (SIIT)
  if (g[0] === 0x2002) return v4Blocked(embeddedV4(g[1], g[2])); // 6to4
  if (g[0] === 0x2001 && g[1] === 0) return true; // Teredo
  if (g[0] === 0x2001 && g[1] === 0xdb8) return true; // documentation
  if (g[0] === 0x100 && g[1] === 0 && g[2] === 0 && g[3] === 0) return true; // discard prefix
  if ((g[0] & 0xfe00) === 0xfc00) return true; // fc00::/7 unique local
  if ((g[0] & 0xffc0) === 0xfe80) return true; // fe80::/10 link-local
  if ((g[0] & 0xffc0) === 0xfec0) return true; // fec0::/10 site-local (deprecated)
  if ((g[0] & 0xff00) === 0xff00) return true; // multicast
  return false;
}

const PRIVATE_SUFFIXES = [".localhost", ".local", ".internal", ".lan", ".home.arpa", ".localdomain", ".corp", ".intranet"];
const PRIVATE_NAMES = new Set(["localhost", "host.docker.internal", "gateway.docker.internal", "kubernetes.docker.internal"]);

/**
 * Reason a hostname must not be dialled, or null when it may be resolved.
 * Refuses IP literals of every kind (the URL parser has already folded decimal, octal
 * and hex spellings into dotted quads), single-label names (compose service names such
 * as `api` or `worker`), and well-known internal names.
 * @param {string} hostname
 * @returns {string | null}
 */
export function blockedHostnameReason(hostname) {
  const host = String(hostname ?? "").toLowerCase().replace(/^\[|\]$/g, "").replace(/\.$/, "");
  if (!host) return "empty_host";
  if (isIP(host) !== 0) return "ip_literal";
  if (PRIVATE_NAMES.has(host)) return "internal_name";
  if (PRIVATE_SUFFIXES.some((s) => host.endsWith(s))) return "internal_name";
  if (!host.includes(".")) return "single_label";
  if (host.length > 253) return "bad_host";
  return null;
}

/**
 * Error raised when a name or address is refused. `code` stays stable for callers.
 * @param {string} host @param {string} reason @param {string} [address]
 */
export function blockedError(host, reason, address) {
  const err = new Error(`refusing to connect to ${host}: ${reason}${address ? ` (${address})` : ""}`);
  err.code = "SCANNER_BLOCKED_ADDRESS";
  err.reason = reason;
  return err;
}
