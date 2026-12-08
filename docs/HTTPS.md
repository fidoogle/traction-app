# Serving the app over HTTPS

By default the app serves plain HTTP on port 8000. An optional Caddy proxy adds
HTTPS with a free certificate that renews itself. If your district already has a
reverse proxy, use that instead and leave this off.

## Before you start

- A DNS A record for your host name (for example `traction.example.org`)
  pointing at this server.
- Ports 80 and 443 reachable from the internet, and outbound access from the
  server. The certificate authority needs both, so this does not work on an
  air-gapped network.

## Turn it on

1. Add to `.env` next to `docker-compose.yml`, then run `docker compose up -d`:

   ```
   COMPOSE_PROFILES=tls
   SITE_ADDRESS=traction.example.org
   ```

2. Open `https://traction.example.org` and sign in. The first certificate can
   take a minute; `docker compose logs caddy` shows progress.

3. Once that works, add these and run `docker compose up -d` again:

   ```
   COOKIE_SECURE=true
   APP_BIND=127.0.0.1
   FORWARDED_ALLOW_IPS=*
   BASE_URL=https://traction.example.org
   ```

   `APP_BIND` stops plain HTTP on port 8000 from being reachable from other
   machines. `FORWARDED_ALLOW_IPS=*` lets the app see each visitor's real address
   through the proxy; without it, everyone shares one failed-login limit. **Only
   use `*` together with `APP_BIND=127.0.0.1`**, or visitors could fake their
   address.
