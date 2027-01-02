import { expect, test, vi } from "vitest";

import { registerServiceWorker } from "./swUpdate";

/** A fake ServiceWorkerContainer: events, the controller and register(). */
function fakeContainer(options: { controlled: boolean; registerFails?: boolean }) {
  const update = vi.fn().mockResolvedValue(undefined);
  const events = new EventTarget();
  const register = options.registerFails
    ? vi.fn().mockRejectedValue(new Error("register failed"))
    : vi.fn().mockResolvedValue({ update });
  const container = Object.assign(events, {
    controller: options.controlled ? {} : null,
    register,
  }) as unknown as ServiceWorkerContainer;
  return { container, register, update, takeControl: () => events.dispatchEvent(new Event("controllerchange")) };
}

/** A fake document with a visibility state that the test sets. */
function fakeDocument() {
  const events = new EventTarget();
  let state: DocumentVisibilityState = "hidden";
  Object.defineProperty(events, "visibilityState", { get: () => state });
  const doc = events as unknown as Document;
  const show = (next: DocumentVisibilityState) => {
    state = next;
    events.dispatchEvent(new Event("visibilitychange"));
  };
  return { doc, show };
}

test("registers /sw.js for the whole site", async () => {
  const { container, register } = fakeContainer({ controlled: false });

  await registerServiceWorker(container, fakeDocument().doc, vi.fn());

  expect(register).toHaveBeenCalledWith("/sw.js", { scope: "/" });
});

test("reloads the page once when a new service worker takes control after a deploy", async () => {
  const { container, takeControl } = fakeContainer({ controlled: true });
  const reload = vi.fn();

  await registerServiceWorker(container, fakeDocument().doc, reload);
  takeControl();
  takeControl();

  expect(reload).toHaveBeenCalledOnce();
});

test("does not reload the page on the first install", async () => {
  const { container, takeControl } = fakeContainer({ controlled: false });
  const reload = vi.fn();

  await registerServiceWorker(container, fakeDocument().doc, reload);
  takeControl();

  expect(reload).not.toHaveBeenCalled();
});

test("reloads the page after a deploy when the page is open since the first install", async () => {
  const { container, takeControl } = fakeContainer({ controlled: false });
  const reload = vi.fn();

  await registerServiceWorker(container, fakeDocument().doc, reload);
  takeControl();
  takeControl();

  expect(reload).toHaveBeenCalledOnce();
});

test("checks for a new service worker each time the page becomes visible", async () => {
  const { container, update } = fakeContainer({ controlled: true });
  const { doc, show } = fakeDocument();

  await registerServiceWorker(container, doc, vi.fn());
  show("hidden");
  expect(update).not.toHaveBeenCalled();
  show("visible");
  show("hidden");
  show("visible");

  expect(update).toHaveBeenCalledTimes(2);
});

test("an update check that fails (for example offline) does not throw", async () => {
  const { container, update } = fakeContainer({ controlled: true });
  update.mockRejectedValue(new Error("offline"));
  const { doc, show } = fakeDocument();

  await registerServiceWorker(container, doc, vi.fn());
  show("visible");
  await Promise.resolve();

  expect(update).toHaveBeenCalledOnce();
});

test("a failed registration does not throw and adds no update check", async () => {
  const { container, update } = fakeContainer({ controlled: true, registerFails: true });
  const { doc, show } = fakeDocument();

  await expect(registerServiceWorker(container, doc, vi.fn())).resolves.toBeUndefined();
  show("visible");

  expect(update).not.toHaveBeenCalled();
});

test("does nothing in a browser with no service worker support", async () => {
  await expect(registerServiceWorker(undefined, fakeDocument().doc, vi.fn())).resolves.toBeUndefined();
});
