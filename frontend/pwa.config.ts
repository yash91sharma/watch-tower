// PWA: the web app manifest and the service worker (vite-plugin-pwa). vite.config.ts uses it.
// The icon PNGs come from public/icon.svg and assets/icon-maskable.svg.
// The service worker caches the app shell (build files) only. It never caches /api: the
// API data is private and live.
import type { VitePWAOptions } from "vite-plugin-pwa";

const THEME_COLOR = "#151923";

export const pwaOptions: Partial<VitePWAOptions> = {
  // A new service worker takes control at once. src/lib/swUpdate.ts registers it and
  // reloads the page after an update.
  registerType: "autoUpdate",
  injectRegister: false,
  manifest: {
    name: "WT",
    short_name: "WT",
    description: "Watches the containers of a home-lab server.",
    theme_color: THEME_COLOR,
    background_color: THEME_COLOR,
    display: "standalone",
    start_url: "/",
    icons: [
      { src: "pwa-192.png", sizes: "192x192", type: "image/png" },
      { src: "pwa-512.png", sizes: "512x512", type: "image/png" },
      { src: "pwa-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  },
  workbox: {
    // A new service worker takes control of open pages at once (see src/lib/swUpdate.ts).
    // With injectRegister: false the plugin does not set these for autoUpdate.
    skipWaiting: true,
    clientsClaim: true,
    globPatterns: ["**/*.{html,js,css,svg,png,woff2}"],
    importScripts: ["/push-sw.js"],
    // App routes (for example /containers/web) open index.html. /api requests go to WT.
    navigateFallback: "index.html",
    navigateFallbackDenylist: [/^\/api\//],
  },
};
