/* Service worker do painel Agendbarber — cache leve do shell para uso como app. */
const CACHE = "agendbarber-shell-v4";
const SHELL = [
  "/static/manifest.webmanifest",
  "/static/logo-agendbarber.png",
  "/static/logo-agendbarber-claro.png",
  "/static/capa-agendbarber.png",
  "/static/favicon.ico",
  "/static/icons/favicon-32.png",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/icon-192-maskable.png",
  "/static/icons/icon-512-maskable.png",
  "/static/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))),
    ).then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // HTML/páginas do painel: rede primeiro (dados ao vivo)
  if (req.headers.get("accept")?.includes("text/html")) {
    event.respondWith(
      fetch(req).catch(() =>
        new Response(
          "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
          + "<title>Sem conexão</title><body style='font-family:system-ui;padding:24px'>"
          + "<h1>Sem conexão</h1><p>Abra de novo quando a internet voltar.</p></body>",
          { headers: { "Content-Type": "text/html; charset=utf-8" } },
        ),
      ),
    );
    return;
  }

  // estáticos: cache com atualização em segundo plano
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      caches.open(CACHE).then(async (cache) => {
        const cached = await cache.match(req);
        const net = fetch(req).then((res) => {
          if (res.ok) cache.put(req, res.clone());
          return res;
        }).catch(() => cached);
        return cached || net;
      }),
    );
  }
});
