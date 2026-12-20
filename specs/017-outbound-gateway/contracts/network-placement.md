# Contract: where the browser and SearxNG sit

**Status**: built. Proven by `INV-GWY-06` (and `INV-GWY-05` for SearxNG's way out)
in every compose file and generator that the repository ships, found by the suite itself
(`every_compose_document`, research E16).

## 1. The networks

| Network | Kind | Members | Why |
|---|---|---|---|
| `web_render_network` | `internal: true`, isolated gateway (IPv4 and IPv6), as `sandbox_network` | `api`, `browser` | Core drives the browser over CDP (`ws://browser:3000`); the browser needs nothing else |
| `search_network` | `internal: true`, isolated gateway, as `sandbox_network` | `api`, `searxng` (`searxng-relay` shares SearxNG's namespace) | Core queries SearxNG (`http://searxng:8080`) |
| `agent_egress_network` | bridge, with a route out | `agent-egress` alone | the plane's way to the internet |

`browser` and `searxng` join no other network: not `my_custom_network`, where the database, Redis,
the vector store and the file share are (research E8).

## 2. The browser

- No change to the browser's image or settings: the web reader keeps pointing the page at a proxy
  that does not exist and fetching every request in Core (`PI-06`).
- The network adds a second wall behind those settings: a request that escapes them (a browser
  feature that bypasses the interception, a renderer exploit) has no route anywhere but the API.
- `BROWSER_WS_ENDPOINT` stays `ws://browser:3000`: the API reaches the browser on
  `web_render_network`.

## 3. SearxNG

- Settings (the shipped `docker/searxng/settings.yml` and its copies):
  - `outgoing.proxies` sends every engine request to `http://127.0.0.1:3128` (`all://`);
  - its Redis is off (`redis.url: false`; `valkey.url: false` on images that read it), and its
    `depends_on: redis` goes (M3 decides whether it gets a cache of its own);
  - `server.secret_key` is deleted; compose passes the deployment's generated key as
    `SEARXNG_SECRET`, the name that SearxNG reads (research E7, O8); the example environment file
    and the generator name it so;
  - the engines stay as they are; their hosts form the default of `AGENT_EGRESS_SEARCH_HOSTS`
    (M5), which the build reads from the pinned SearxNG image's engine modules and proves with a
    query in the real-image job.
- `SEARXNG_URL` stays `http://searxng:8080`: the API reaches SearxNG on `search_network`.

## 4. The relay

A service `searxng-relay`:

- the API's image, entry point `python -m src.api.entities_api.agentegress.relay`;
- `network_mode: "service:searxng"` (O7), so it shares SearxNG's namespace and nothing else;
- `user: "65534:65534"`, `cap_drop: [ALL]`, `no-new-privileges:true`, `read_only: true`;
- the volume `agent_egress_search` only, and the settings `AGENT_EGRESS_SEARCH_DIR` only;
- listens on `127.0.0.1:3128`; for each connection, opens `search.sock` and copies bytes both ways
  until either side closes; it reads nothing, decides nothing and logs only its start and a failure
  to reach the socket (at most once a minute);
- depends on `searxng` and on `agent-egress`; recreated with SearxNG (research R8).

## 5. What the suite checks, in every shipped compose file and generator

1. A file that defines `browser` gives it exactly `web_render_network`; that network is internal
   with the isolated gateway modes; `api` and `browser` are its only members.
2. A file that defines `searxng` gives it exactly `search_network`, internal and isolated, whose
   only members are `api` and `searxng`; it defines `searxng-relay` with `network_mode:
   service:searxng`, the search volume and nothing else mounted; SearxNG has no `depends_on` on
   Redis and its settings file has the outgoing proxy, no Redis and no secret key.
3. A file that defines `browser` or `searxng` (only whole stacks do; the overlays that change `api`
   define neither) defines `agent-egress` on `agent_egress_network`, which no other service joins,
   with the two volumes, each mounted only by the plane and its one client; its `api` mounts
   `agent_egress` and does not set `AGENT_EGRESS_UNSAFE_DIRECT`.
4. No shipped file, generator or example environment file sets `AGENT_EGRESS_UNSAFE_DIRECT` or
   `SEARXNG_SECRET_KEY`. As built (research, section 11): the deployment's environment keeps the
   generated key as `SEARXNG_SECRET_KEY`, which both setup tools generate and each example file
   names only with its placeholder (`__GENERATED__`); every compose file passes it to SearxNG as
   `SEARXNG_SECRET=${SEARXNG_SECRET_KEY:?...}`, which refuses to start without it, and no service's
   environment names `SEARXNG_SECRET_KEY` itself.

A compose file that the repository adds later is found by the same search, so it cannot escape
the checks (constitution, development workflow).
