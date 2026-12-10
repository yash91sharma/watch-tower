// App entry: registers the service worker and mounts the React app.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "@/App";
import { registerServiceWorker } from "@/lib/swUpdate";
import "@/index.css";

// Not in the Vite dev server: it has no /sw.js.
if (import.meta.env.PROD) {
  void registerServiceWorker("serviceWorker" in navigator ? navigator.serviceWorker : undefined);
}

const root = document.getElementById("root");
if (!root) throw new Error("No #root element");

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
