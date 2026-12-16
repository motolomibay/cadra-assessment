# Deploying Tarnby

Target: VPS `root@169.58.1.250`, public URL `https://tarnby.169-58-1-250.sslip.io`.
The VPS runs Caddy on the host; the `nginx-tarnby.conf` file is an optional nginx + certbot variant.

## 1. Clone and install on the VPS

```bash
ssh root@169.58.1.250
git clone https://github.com/motolomibay/cadra-assessment.git /opt/tarnby
# if /opt/tarnby already exists: cd /opt/tarnby && git pull
cd /opt/tarnby
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/ingest.py
```

`index/` is gitignored, so ingest must run on the server.

## 2. Copy the environment file (from the laptop)

```powershell
scp .env root@169.58.1.250:/opt/tarnby/.env
ssh root@169.58.1.250 "chmod 600 /opt/tarnby/.env"
```

Never print or commit `.env`.

## 3. systemd service

```powershell
scp deploy/tarnby.service root@169.58.1.250:/tmp/tarnby.service
ssh root@169.58.1.250 "install -m 644 /tmp/tarnby.service /etc/systemd/system/tarnby.service && rm /tmp/tarnby.service && systemctl daemon-reload && systemctl enable --now tarnby"
```

Verify: `systemctl is-active tarnby` prints `active`.

## 4. HTTPS reverse proxy

### Caddy (active on this VPS)

Back up the Caddyfile, append the site block from `deploy/Caddyfile.tarnby` (ensure a blank line before it), validate and reload:

```bash
cp -a /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak-tarnby-$(date +%Y%m%d-%H%M%S)
cat deploy/Caddyfile.tarnby >> /etc/caddy/Caddyfile   # with a leading blank line
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy
```

Do not edit any existing site blocks.

### nginx (alternative)

```bash
cp deploy/nginx-tarnby.conf /etc/nginx/sites-available/tarnby
ln -s /etc/nginx/sites-available/tarnby /etc/nginx/sites-enabled/tarnby
nginx -t && systemctl reload nginx
certbot --nginx -d tarnby.169-58-1-250.sslip.io
```

## 5. Smoke test from the laptop

Use a small Python script that parses `.env` itself and never prints the key:

- `GET https://tarnby.169-58-1-250.sslip.io/health` -> 200
- `POST /ask` without `X-Cadra-Eval-Key` -> 401
- `POST /ask` with `X-Cadra-Eval-Key` (once) -> 200, `decision: "answer"`
