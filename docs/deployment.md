# One Hub on the MacBook

The MacBook is the intended sole authority. These are operator instructions for the next rollout. This implementation pass has not changed any running service, moved a database or verified a route.

```mermaid
flowchart TB
  clients["Bryce · Codex / Nicholas, Vihaan and Jayus · Claude Code"]
  clients --> cf["Cloudflare Tunnel · primary remote"]
  clients --> zt["ZeroTier peers · alternate remote"]
  clients --> lan["Mango LAN · local HTTPS"]
  subgraph MacBook
    cf --> tunnel["cloudflared"]
    zt --> proxy["TLS reverse proxy"]
    lan --> proxy
    proxy --> hub["One loopback coordinator · dashboard, API, events, MCP, Setup"]
    tunnel --> hub
    hub --> db["SQLite · tasks, files, permissions, review and device records"]
    hub --> vault["Obsidian-compatible Markdown vault"]
    graph["Project-local Graphify index"] -->|approved excerpts| hub
    companion["Saver companion · private controls"] -->|outbound jobs| hub
    db --> backup["Fenced snapshots and integrity checks"]
    vault --> backup
  end
  companion --> jev["Hosted TypeSafe Jev"]
  hub -->|personal opt-in| venice["Venice · separate Bryce and Jayus accounts"]
  backup --> disk["Encrypted off-device storage"]
```

Three implementation workers and one orchestrator use their own laptops, native sign-ins, repositories, task branches and project credentials. The setup helper runs on the device being onboarded. The Mac serves the setup API, shared data and optional provider adapters. Use [Graphify](skills.md) for trusted local indexes and share only approved excerpts. No inference server or weights are installed. No route provides an independent copy of the application or data.

## Prepare once

1. Identify the current writer and the latest data. If another deployment is authoritative, follow the [deliberate handoff](recovery.md) before admitting traffic. Never start a second writable copy. Keep the existing project, human identities, native settings and scoped credentials. Do not bootstrap an existing team.
2. Keep the Mac plugged in and awake with the lid open, in a trusted physical location. Use local encrypted storage, enough free space for the database, WAL, files, migration copies and vault, and a private non-synced directory. Avoid a checkout that launchd cannot read under macOS privacy controls. Run as a normal user. Build from the checkout with `uv sync --locked`, `npm --prefix frontend ci` and `npm --prefix frontend run build`. Build before switching production or use a separate release directory.
3. Copy [mac.env.example](../deploy/mac.env.example) outside this checkout into an owner-only directory, set permissions to 0600 and edit the copy. Use literal values without quotes, shell substitutions or inline comments. Select the absolute path of the live database. Preserve its sibling `HackathonMemory`. For Venice, point `HUB_VENICE_MASTER_KEY_FILE` to a separate private file containing the same existing master key. The launcher reads it only for the Hub process. Keep all client, companion and tunnel credentials out of this profile.
4. Set `HACKATHON_PUBLIC_URL` to the primary HTTPS origin. Uncomment only configured connection profiles. Each alternate origin has a different DNS hostname. Do not include a path, trailing slash, credentials or wildcard. Keep the loopback port consistent in the proxy templates. The launcher expects one existing unfenced live database with a project. For a genuinely new team only, first use the bootstrap instructions in [README](../README.md) with an explicit matching `--db` and `--url`.
5. Take a [verified off-device backup](recovery.md) before an upgrade. Start with external routes isolated. The existing schema migration runs on startup.

## Operate the Mac

From the release directory, substitute the private profile path. Run one control at a time.

```sh
PROFILE="$HOME/.config/hackathon-hub/mac.env"
.venv/bin/python scripts/mac_host.py start --env "$PROFILE"
.venv/bin/python scripts/mac_host.py status
.venv/bin/python scripts/recovery.py probe http://127.0.0.1:8000
```

The user LaunchAgent registers for the current login. It retries failed exits with a 30-second throttle. Status reports registration only. Use the probe for live Hub and database readiness, then check a known project and the event feed through the selected origin. Inspect `~/Library/Application Support/Hackathon Hub/Host/service.log` privately if startup fails. Stop repeated failures before changing the profile. After login or reboot, confirm this Mac is still authoritative before starting again.

- Restart the coordinator with `.venv/bin/python scripts/mac_host.py restart --env "$PROFILE"`. Pause dispatch and settle active work first.
- Stop the LaunchAgent with `.venv/bin/python scripts/mac_host.py stop`. Confirm shutdown before a handoff.
- For interactive operation only, with the LaunchAgent stopped, run `.venv/bin/python scripts/mac_host.py foreground --env "$PROFILE"`. Stop with Control-C. The launcher takes a per-user lock. It cannot fence a manually started service on another account or computer.
- Start the separate Mac companion with `scripts/start-saver.command`. Use its loopback panel for Pause, Stop and Quit. After a failure, reconcile prior jobs and charges before relaunching and re-entering the project credential and hosted provider key. See [Saver](saver.md). Never publish port 8768. A companion or provider outage need not interrupt Hub coordination.

## Connect through authorized HTTPS

All three paths must preserve the external Host, Authorization and Origin headers, methods, paths, SSE and Streamable HTTP. Forward to the same `127.0.0.1:8000` process. Avoid proxy caching, response buffering and browser-only challenges on API or MCP routes. Never expose the plain HTTP listener to the LAN or disable certificate verification. Confirm certificate chains and DNS on each browser, Python helper and native client.

| Path | Operator configuration |
|---|---|
| Cloudflare Tunnel | Set `HACKATHON_CLOUDFLARE_URL` to the primary public origin. Configure the Mac connector with [this ingress template](../deploy/cloudflared.yml.example), the real hostname, tunnel ID and private credential path. Route DNS to that tunnel. Use [Cloudflare’s configuration guide](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/configuration-file/). |
| ZeroTier | Set `HACKATHON_ZEROTIER_URL`. Join the Mac and authorized laptops to a [private network](https://docs.zerotier.com/start/). Limit the listener to authorized peers. Provide private DNS to the Mac’s assigned overlay address. Use the [overlay Caddy site](../deploy/zerotier.Caddyfile.example). |
| GL.iNet Mango | Set `HACKATHON_LAN_URL`. Reserve the Mac’s LAN address, restrict access to approved team devices and provide local DNS that works without WAN. Allow peer access within this trusted network. Use the [LAN Caddy site](../deploy/lan.Caddyfile.example). The Mango supplies networking only. An approved venue connection, Ethernet or compatible cellular uplink can supply internet. Do not forward application ports to the WAN. |

For direct paths, provision valid certificates and keys in advance. Use one private Caddyfile with a global block containing `auto_https disable_redirects` and import the configured sites. Bind only to addresses present on the Mac. Remove an unavailable interface’s site before starting a proxy on the remaining interface. Keep [streaming](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) enabled. Verify from an authorized laptop with `python scripts/recovery.py probe https://YOUR_HOSTNAME` using the project environment. Configuration or recent traffic alone does not establish reachability from every laptop.

When switching to an alternate origin, sign in again there. Confirm the same project, use that origin’s `/mcp` endpoint and update the companion and runner addresses as needed. Helper records are origin-bound. Use a separate device registration for a second route to retain the original pairing, then verify identity and project again. A manual credential can be reused for its authorized project. Never send secrets to a redirected or unfamiliar address. See [outages and recovery](recovery.md).
