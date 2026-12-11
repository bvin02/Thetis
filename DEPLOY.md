# Deploy for a pilot

How to put Thetis on the internet for one pilot hatchery, for free or close to it. Localhost dev
(`npm run dev`) is unchanged by all of this.

In production one process serves everything: FastAPI answers `/api/...` and serves the built
frontend (`frontend/dist`) for every other path. The database (`thetis.db`) and the photos live in
one data folder, which must be on a disk that survives restarts.

## 1. Before you start

1. **Make an access code.** Anyone with it can use the app, so make it long and random:
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(18))"
   ```
   Give it to the hatchery privately. To lock everyone out (someone left, the code leaked), set a new
   code and restart: every session signed with the old one stops working.
2. **Decide on Claude.** Without `ANTHROPIC_API_KEY` the Claude features stay hidden and the app works
   fully. If you want them in the pilot, set the key as a secret on the host (never in the image,
   `fly.toml` or git), and keep `CLAUDE_DAILY_LIMIT` low.
3. **Don't seed the pilot.** `python -m app.seed --reset` replaces the hatchery's data with the example
   hatchery. Use it only on a demo copy.

### Settings

| Variable | Default | What it does |
|---|---|---|
| `THETIS_ACCESS_CODE` | unset | When set, every `/api` route except `/api/health` needs a session from the sign-in screen, photo files included. **Always set it on the internet.** Unset means open, as on localhost |
| `THETIS_DATA_DIR` | `<repo>/data` (`/data` in the image) | Database and photos. Put it on the persistent disk |
| `THETIS_HOST` | `127.0.0.1` (`0.0.0.0` in the image) | Address `npm start` / `python -m app.serve` listens on |
| `THETIS_PORT` | `PORT`, else `8000` | Port. Render and Railway set `PORT` themselves |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1,::1` (`*` in the image) | Proxies uvicorn trusts for `X-Forwarded-*`. The session cookie is marked `Secure` when the request came in over https, so this must include the proxy that terminates https. `*` is right only when nothing but the host's proxy can reach the app |
| `TZ` | the host's zone (`America/Los_Angeles` in the image) | The hatchery's time zone, as an IANA name such as `America/New_York`. Readings, checks and what counts as today are kept in this zone, and log times marked UTC are converted to it. Most hosts run in UTC, so **set it to the hatchery's zone** |
| `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `CLAUDE_DAILY_LIMIT` | unset, see `.env.example` | Optional Claude features |

Sign-in details: the code is compared in constant time; the session cookie is `HttpOnly`,
`SameSite=Lax`, `Secure` over https, and lasts 30 days. Five wrong codes from one address, or 50 from
all addresses together, pause sign-in for 15 minutes. These limits live in memory, so run **one**
process (the image and `npm start` do).

### Try the production build locally
```bash
npm run build                      # frontend/dist
THETIS_ACCESS_CODE=try-me npm start   # http://127.0.0.1:8000, sign in with try-me
```

## 2. Where to host it (checked 2026-12-11)

Thetis needs one small always-available Python process (about 230 MB of memory at peak while it
analyzes a photo, measured on the demo photo; larger microscope photos need more, so plan on 512 MB)
and a persistent disk for SQLite and photos (the demo data is about 12 MB; real photos add up).

| Option | Persistent storage free? | What you get free | Gotchas | Card |
|---|---|---|---|---|
| **Fly.io Free plan** | Yes, within the credit: volumes are $0.15/GB/month | $5 of usage every month with a card; up to 3 Machines; volumes up to 5 GB each. A shared-cpu-1x 512 MB Machine is $3.69/month | Without a card: a one-time $1 credit for 7 days, and Machines stop after 5 minutes of runtime. Past $5 the org moves to Pay As You Go and the whole month is billed. `fly deploy` makes 2 Machines unless you pass `--ha=false`. A volume lives on one server and isn't replicated; Fly takes daily snapshots, kept 5 days by default | Needed for the $5/month |
| Render Free web service | **No.** Free web services can't use a persistent disk; local SQLite files and uploads are lost on redeploy, restart or spin-down | 750 instance hours a month | Spins down after 15 minutes without traffic; about a minute to spin up. **Not usable for Thetis** | Not stated |
| Railway Free plan | Yes: 1 volume of 0.5 GB | $5 of usage a month; up to 3 services, each up to 1 vCPU and 0.5 GB RAM | Services sleep after 5 to 10 minutes without outbound traffic. When the credit runs out services stop until the next cycle. 0.5 GB fills with photos; 0.5 GB RAM is tight for photo analysis. Short downtime on every redeploy with a volume | Not required |
| Oracle Cloud Always Free | Yes: 200 GB of block volume in total (boot volumes count) | Two AMD micro VMs (1/8 OCPU, 1 GB) or Arm A1 up to 2 OCPUs and 12 GB; 10 TB/month outbound | A whole VM to run yourself (OS updates, https proxy, firewall). Oracle may reclaim an Always Free instance that's idle for 7 days (95th-percentile CPU under 20%, which a one-hatchery app will be). Must be in your home region | Not stated on the page read |
| Google Cloud e2-micro | Yes: 30 GB-months of standard persistent disk | 1 e2-micro VM in us-west1, us-central1 or us-east1 | A VM to run yourself. Only 1 GB of outbound transfer a month from North America, and every photo the hatchery views counts. Needs a billing account | Billing account required |
| **Your Mac Studio + Cloudflare Tunnel** | Yes, it's your disk | Tunnel's outbound-only connection is free for everyone; no open inbound ports | The Mac must stay on, awake and online; home internet and power are the uptime. The domain must be on Cloudflare (nameservers moved). Quick Tunnels (trycloudflare.com) are for testing only and don't support Server-Sent Events, which the Advisor's Claude analysis and questions stream over | None |

**Recommendation: Fly.io on the Free plan with a card.** It is the only managed option here with a
persistent disk that fits the free allowance: one 512 MB Machine ($3.69) plus a 1 GB volume ($0.15)
stays under the $5 monthly usage, Fly's proxy handles https (`force_https`) with no server to look
after, and it snapshots the volume daily. Fly emails when $1 or less of the $5 is left; going over
bills the whole month at standard rates. If you'd rather not add a card or want the data
on your own machine, use the Mac Studio with Cloudflare Tunnel (section 4).

## 3. Fly.io, step by step

1. Install `flyctl` and sign up (your step): see fly.io/docs. Add a card to get the Free plan's $5 a
   month.
2. From the repo root, create the app without deploying. Pick a region near the hatchery.
   ```bash
   fly launch --no-deploy
   ```
3. Make `fly.toml` look like this (keep the `app` name and region it chose):
   ```toml
   app = "your-app-name"
   primary_region = "your-region"

   [http_service]
     internal_port = 8000
     force_https = true
     auto_stop_machines = "stop"
     auto_start_machines = true
     min_machines_running = 0

   [[http_service.checks]]
     grace_period = "10s"
     interval = "30s"
     method = "GET"
     timeout = "5s"
     path = "/api/health"

   [mounts]
     source = "thetis_data"
     destination = "/data"

   [[vm]]
     memory = "512mb"
     cpus = 1
   ```
   `auto_stop_machines = "stop"` stops the Machine when idle and starts it on the next request (a short
   wait for the first visitor; the data stays on the volume). The always-on cost also fits in $5; set it to `"off"` if
   the first-request wait bothers the hatchery.
4. Create the volume in the same region, then set the secrets (they never go in `fly.toml`):
   ```bash
   fly volumes create thetis_data --size 1 -r your-region
   fly secrets set THETIS_ACCESS_CODE='the-code-from-step-1'
   # optional: fly secrets set ANTHROPIC_API_KEY='sk-ant-...' CLAUDE_DAILY_LIMIT=50
   ```
5. Deploy one Machine:
   ```bash
   fly deploy --ha=false
   ```
6. Open the app's address that Fly shows after the deploy, sign in with the code, save a check with a
   photo, then restart the Machine and check that the photo is still there.

The container runs as root, so it can write to a freshly mounted volume whoever owns it. It holds no
secret, and only Fly's proxy can reach it.

## 4. Mac Studio + Cloudflare Tunnel, step by step

Use a separate clone for the pilot, so dev work, `npm run seed` and the committed `data/` snapshot
never touch the hatchery's data.

1. Clone the repo to its own folder and run `npm run setup` and `npm run build` there.
2. In that clone's `.env` (gitignored, read only by the backend), add:
   ```
   THETIS_ACCESS_CODE=the-code-from-step-1
   THETIS_DATA_DIR=/Users/you/ThetisPilotData
   ```
3. Start it: `npm start` (listens on 127.0.0.1:8000 only, so nothing on your network can reach it
   directly). Keep it running across reboots with a launchd agent or a login item, and set the Mac
   not to sleep.
4. Put a domain you own on Cloudflare (for example a `pilot.` subdomain of a domain whose nameservers
   are Cloudflare's), then:
   ```bash
   brew install cloudflared
   cloudflared tunnel login
   cloudflared tunnel create thetis-pilot
   ```
   Write `~/.cloudflared/config.yml`:
   ```yaml
   url: http://localhost:8000
   tunnel: <Tunnel-UUID>
   credentials-file: /Users/you/.cloudflared/<Tunnel-UUID>.json
   ```
   ```bash
   cloudflared tunnel route dns thetis-pilot pilot.yourdomain.com
   cloudflared tunnel run thetis-pilot      # try it
   cloudflared service install              # then run it at login
   ```
   cloudflared connects from localhost, so uvicorn's default `FORWARDED_ALLOW_IPS` already trusts it
   and the cookie is marked `Secure`.

## 5. Backups

`python -m app.backup [out.tar.gz]` writes one archive with an online SQLite backup of `thetis.db`
(safe while the app runs) and every saved photo. With no argument it writes to
`<data>/backups/thetis-YYYYmmdd-HHMM.tar.gz`. Keep copies off the host, and test a restore once.

- **Fly.io**: daily volume snapshots are automatic (5 days by default; first 10 GB of snapshots free
  each month). Also pull an archive to your own computer each week:
  ```bash
  fly ssh console -C "python -m app.backup /data/backups/latest.tar.gz"
  fly ssh sftp get /data/backups/latest.tar.gz thetis-$(date +%F).tar.gz
  fly ssh console -C "rm /data/backups/latest.tar.gz"
  ```
- **Mac Studio**: run `cd backend && uv run python -m app.backup /Volumes/Backup/thetis-$(date +%F).tar.gz`
  on a schedule, and let Time Machine cover the data folder too.

**Restore**: stop the app, unpack the archive into the data folder (`thetis.db` and `photos/` at its
top level), and start it again. Everyone signs in again, since the session key isn't in backups.

## Sources (read 2026-12-11)

- Fly.io Free plan: https://docs.fly.io/about/free-plan
- Fly.io Free plan announcement (Nov 23, 2026): https://fly.io/changelog/introducing-the-free-plan/
- Fly.io resource pricing: https://docs.fly.io/about/pricing
- Fly Volumes overview: https://docs.fly.io/volumes/overview
- Fly volume storage for an app: https://docs.fly.io/launch/volume-storage
- fly.toml reference: https://docs.fly.io/reference/configuration/
- fly volumes create: https://docs.fly.io/flyctl/cmd/fly_volumes_create
- fly ssh sftp get: https://docs.fly.io/flyctl/cmd/fly_ssh_sftp_get
- Render Free: https://render.com/docs/free
- Render web services (PORT): https://render.com/docs/web-services
- Railway Free plan: https://docs.railway.com/pricing/free-plan
- Railway volumes: https://docs.railway.com/volumes/reference
- Railway PORT: https://docs.railway.com/networking/troubleshooting/application-failed-to-respond
- Oracle Cloud Always Free resources: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
- Google Cloud free features: https://docs.cloud.google.com/free/docs/free-cloud-features
- Cloudflare Tunnel: https://developers.cloudflare.com/tunnel/
- Free tunnels for everyone: https://blog.cloudflare.com/tunnel-for-everyone
- Locally-managed tunnel: https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/create-local-tunnel/
- cloudflared as a macOS service: https://developers.cloudflare.com/tunnel/advanced/local-management/as-a-service/macos/
- Quick Tunnels limits: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/
