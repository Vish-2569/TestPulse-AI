# Terminate HTTPS with Caddy on the application host

**Context.** The demo uses the same application images as local Compose. Public traffic needs HTTPS and the API needs the original visitor address for rate limiting.

**Decision.** Add Caddy through the production override. Only Caddy publishes ports. nginx serves the dashboard and trusts forwarding information only from Caddy. The API trusts nginx. Keep certificates and database data in persistent volumes.

**Alternatives considered.** nginx could terminate TLS with a separate renewal process. A managed load balancer would move that responsibility off the host but introduce another proxy and trust boundary.

**Consequences.** Local development needs no public domain. An instance outage stops every service. Off-host backups and restore drills matter. Adding a CDN would require a new review of proxy trust.

[Production override](../../deploy/docker-compose.prod.yml) · [Proxy check](../deploy.md#5-verify-client-ip-and-https-forwarding)
