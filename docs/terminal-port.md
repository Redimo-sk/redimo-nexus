# Owner terminal on the temporary certificate (separate HTTPS port)

*Slovensky: [sk/terminalovy-port.md](sk/terminalovy-port.md)*

With the temporary LAN certificate the console has a single IP address and no second DNS name. The terminal is therefore served on a second HTTPS listener of the same IP address with the same certificate. The console stays on port 8443. The terminal uses port 8444, which `terminal_port` in `/etc/redimo-nexus/lan.json` can change (1024–65535, not the console port). The listener accepts only the approved LAN client subnet. A VPN terminal listener and its firewall rules are not part of this step. A temporary configuration with a console DNS name offers no terminal, because the IP terminal would be another site. The enrolled-certificate mode (`terminal_host` on port 8443) is unchanged.

## Request rules

- Each socket answers only its own exact `Host:port`. Any other single authority gets `421 Misdirected Request` on both sockets. A missing, duplicate or forwarded host stays `403`.
- The signed-in console issues a single-use entry ticket (`POST /terminal/open`). It is valid for at most 60 seconds, bound to the browser session and the terminal window, and stored on the server only as a SHA-256 hash.
- The first navigation is `POST /terminal/enter` on the terminal port with exactly `Origin: https://<ip>:8443`, `Sec-Fetch-Site: same-site` and the ticket. The answer is `303` with a partitioned, host-only grant cookie. A second use is refused.
- The redirected frame load (`GET`, no `Origin`, `Sec-Fetch-Site: same-site`, `Sec-Fetch-Dest: iframe`) is accepted only for the frame document and only with a current grant cookie.
- Every other request comes from the terminal document: `Sec-Fetch-Site` must be `same-origin` (or absent), and `Origin`, when present, must be exactly `https://<ip>:8444`. A WebSocket always needs this exact `Origin`. Other methods than `GET` are refused. The first-navigation rule and these rules are disjoint.
- A top-level load (`Sec-Fetch-Dest: document`), a cross-site request and any request carrying the console credential (`X-Nexus-Key`) are refused on the terminal port.

## Cookies and sign-out

Browsers do not isolate cookies by port (RFC 6265, section 8.5). Console and terminal therefore see each other's cookies. The console authenticates only with its session header and never with a cookie. The terminal accepts only its own grant and PAM cookies. The proxy builds each upstream request to Cockpit from scratch: fixed `Host: localhost`, `Origin: http://localhost` and, if any, only `cockpit+nexus=<PAM session>`. No Nexus cookie, console credential or unrelated cookie goes upstream, and none of them is logged.

Signing out of the console revokes all terminal grants and PAM sessions of the same Ubuntu owner, also those opened from another browser session. Open WebSockets get a Cockpit `logout` and an RFC 6455 close.

## sudo

The terminal is an ordinary PAM login of the owner through Cockpit (`X-Superuser: none`). Membership in the `sudo` group applies as in any other login, and `sudo` asks for the owner's own password. The installer adds nothing to sudoers or to groups.

## Tests

`sudo bash tools/test-terminal-port.sh` (needs `python3-wsproto` and a network namespace) runs the real TLS listeners on both ports against a recording Cockpit stand-in.
