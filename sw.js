// 서비스워커: 앱 설치와 오프라인 보기를 담당
//  - 페이지와 분석 데이터: 항상 최신 데이터를 먼저 받고, 인터넷이 없으면 마지막 저장본을 보여줌
//  - 차트 라이브러리와 아이콘: 한 번 받으면 저장해 두고 재사용
// 이 파일을 수정하면 VERSION 숫자를 올려 주세요 (예: v2)
const VERSION = "stock-briefing-v3";
const LIB = "https://unpkg.com/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js";
const SHELL = ["./", "./index.html", "./manifest.webmanifest",
               "./icon-192.png", "./icon-512.png", "./apple-touch-icon.png", "./favicon.png"];

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(VERSION);
    await cache.addAll(SHELL);
    try { await cache.add(new Request(LIB, { mode: "cors" })); } catch (e) { /* 나중에 다시 시도 */ }
    // 처음 설치할 때 현재 분석 결과도 미리 저장 (첫 방문 직후에도 오프라인으로 볼 수 있게)
    try {
      const resp = await fetch("./data/summary.json", { cache: "no-store" });
      if (resp.ok) {
        await cache.put("./data/summary.json", resp.clone());
        const summary = await resp.json();
        await Promise.all(summary.stocks.filter((s) => !s.error).flatMap((s) => {
          const f = String(s.code).replace(/[^0-9A-Za-z._-]/g, "_") + ".json";
          return [cache.add(`./data/${f}`).catch(() => {}), cache.add(`./data/fin/${f}`).catch(() => {})];
        }));
      }
    } catch (e) { /* 결과가 아직 없으면 건너뜀 */ }
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k)));
    await self.clients.claim();
  })());
});

async function cacheFirst(request) {
  const hit = await caches.match(request);
  if (hit) return hit;
  const resp = await fetch(request);
  if (resp.ok) (await caches.open(VERSION)).put(request, resp.clone());
  return resp;
}

async function networkFirst(request) {
  try {
    const resp = await fetch(request);
    if (resp.ok) (await caches.open(VERSION)).put(request, resp.clone());
    return resp;
  } catch (e) {
    const hit = await caches.match(request, { ignoreSearch: true });
    if (hit) return hit;
    if (request.mode === "navigate") return caches.match("./index.html");
    throw e;
  }
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (req.url === LIB || /\.(png|webmanifest)$/.test(url.pathname)) {
    event.respondWith(cacheFirst(req));
  } else if (url.origin === self.location.origin) {
    event.respondWith(networkFirst(req));
  }
});
