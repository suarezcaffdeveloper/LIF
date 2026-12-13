// Service worker pasivo: no cachea páginas ni datos (los resultados cambian en vivo y el
// HTML varía según la sesión). Sirve para habilitar la instalación y, si una navegación
// falla por falta de conexión, mostrar /offline.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.mode !== 'navigate') return;
  event.respondWith(
    fetch(req).catch(() =>
      fetch('/offline').catch(() => new Response('Sin conexión', { status: 503 }))
    )
  );
});
