// FastPrint Bridge — wrapper over pywebview.api + Python push events.
(function () {
  const listeners = new Map();

  function on(eventName, handler) {
    if (!listeners.has(eventName)) listeners.set(eventName, new Set());
    listeners.get(eventName).add(handler);
    return () => listeners.get(eventName)?.delete(handler);
  }

  window.__fpOnEvent = function (eventName, payload) {
    const handlers = listeners.get(eventName);
    if (!handlers) return;
    handlers.forEach((fn) => {
      try {
        fn(payload);
      } catch (err) {
        console.error("FP event handler error:", eventName, err);
      }
    });
  };

  function api() {
    return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
  }

  async function call(method, ...args) {
    const target = api();
    if (!target || typeof target[method] !== "function") {
      throw new Error("Cầu nối FastPrint chưa sẵn sàng: " + method);
    }
    return target[method](...args);
  }

  function ready(cb) {
    if (api()) {
      cb();
      return;
    }
    window.addEventListener("pywebviewready", cb, { once: true });
  }

  window.FPBridge = { call, on, ready };
})();
