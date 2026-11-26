// Injected into the local test page before the packaged entry scripts.
(() => {
  const endpoint = document.currentScript.dataset.endpoint;
  const words = JSON.parse(document.currentScript.dataset.words);
  const display = new Set([
    "createStartUpPageContainer",
    "rebuildPageContainer",
    "textContainerUpgrade",
    "imageRawDataUpdate",
    "updateImageRawData",
  ]);
  let next = 0;

  function report(event) {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", endpoint, false);
    xhr.setRequestHeader("Content-Type", "application/json");
    xhr.send(JSON.stringify(event));
    return JSON.parse(xhr.responseText);
  }

  function decode(value) {
    if (typeof value === "string") {
      try {
        return JSON.parse(value);
      } catch {
        return value;
      }
    }
    return value;
  }

  function screenText(payload) {
    const data = decode(payload);
    if (typeof data?.content === "string") return data.content;
    const texts = (data?.textObject ?? []).map((item) => item.content);
    const lists = (data?.listObject ?? []).flatMap(
      (item) => item.itemContainer?.itemName ?? [],
    );
    return [...texts, ...lists].join("\n");
  }

  function install() {
    const host = window.flutter_inappwebview;
    if (typeof host?.callHandler !== "function") return false;
    const native = host.callHandler.bind(host);
    host.callHandler = function (handler, ...args) {
      const msg = decode(args[0]);
      if (handler !== "evenAppMessage" || !display.has(msg?.method))
        return native(handler, ...args);
      const id = ++next;
      const method = msg.method;
      const matches = words.filter((word) =>
        screenText(msg.data).includes(word),
      );
      const fault = report({ kind: "request", id, method, matches });
      function emit(kind, extra = {}) {
        report({ kind, id, method, ...extra });
      }
      async function applyFault(stage) {
        if (fault?.stage !== stage) return;
        emit("fault", { stage, mode: fault.mode });
        if (fault.mode === "drop") await new Promise(() => {});
        else
          await new Promise((resolve) => setTimeout(resolve, fault.delay_ms));
      }
      return (async () => {
        try {
          if (fault?.stage === "write") await applyFault("write");
          emit("dispatch");
          const value = await native(handler, ...args);
          // Fulfillment is a transport observation. Pixel checks verify rendering separately.
          emit("host-reply", { matches });
          if (fault?.stage === "reply") await applyFault("reply");
          emit("reply-delivered", { matches });
          return value;
        } catch (error) {
          emit("rejected");
          throw error;
        }
      })();
    };
    report({ kind: "bridge-ready" });
    return true;
  }
  if (!install())
    window.addEventListener("flutterInAppWebViewPlatformReady", install, {
      once: true,
    });
})();
