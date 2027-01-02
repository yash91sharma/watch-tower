// Service worker registration and updates. pwa.config.ts sets injectRegister: false, so
// main.tsx calls this.
//
// The service worker gives the app shell from its cache. Thus after a deploy, the page
// shows the old version first. The new service worker then installs and takes control at
// once (registerType: "autoUpdate"), and the page reloads one time into the new version.
// A server restart with the same image does not change sw.js, so it does not reload.
//
// Android can resume a closed PWA from memory with no page load. Thus the page also checks
// for a new service worker each time it becomes visible.

/**
 * Register /sw.js, reload the page when a new service worker takes control, and check for
 * updates when the page becomes visible.
 *
 * @param container The browser service worker API, or undefined with no support (for
 *   example on plain HTTP).
 * @param doc The document that sends visibilitychange events.
 * @param reload Reloads the page.
 */
export async function registerServiceWorker(
  container: ServiceWorkerContainer | undefined,
  doc: Document = document,
  reload: () => void = () => {
    window.location.reload();
  },
): Promise<void> {
  if (!container) return;

  // On the first install no service worker controls the page: do not reload then, but reload after the next deploy.
  let controlled = container.controller !== null;
  let reloading = false;
  container.addEventListener("controllerchange", () => {
    if (!controlled) {
      controlled = true;
      return;
    }
    if (reloading) return;
    reloading = true;
    reload();
  });

  let registration: ServiceWorkerRegistration;
  try {
    registration = await container.register("/sw.js", { scope: "/" });
  } catch {
    return; // The app works with no service worker, only not offline.
  }

  doc.addEventListener("visibilitychange", () => {
    if (doc.visibilityState !== "visible") return;
    // An update check fails when the server is offline. The next check tries again.
    registration.update().catch(() => undefined);
  });
}
