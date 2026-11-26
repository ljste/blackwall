// Offline, deterministic answer for the Helper reader test.
(() => {
  const answer = [
    "Before: K_i = (1/2)*m1*u1^2 + (1/2)*m2*u2^2",
    "After: K_f = (1/2)*m1*v1^2 + (1/2)*m2*v2^2",
    "",
    "Symbols",
    "K_i = total initial kinetic energy (J).",
    "K_f = total final kinetic energy (J).",
    "m1 = first mass (kg).",
    "m2 = second mass (kg).",
    "u1, u2 = initial speeds (m/s).",
    "v1, v2 = final speeds (m/s).",
  ].join("\n");
  const realFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const url = new URL(
      input instanceof Request ? input.url : input,
      location.href,
    );
    if (url.origin === location.origin) return realFetch(input, init);
    if (url.origin !== "https://api.openai.com")
      return Promise.reject(new Error("Offline fixture"));
    const events = [
      { type: "response.output_text.delta", delta: answer },
      { type: "response.completed" },
    ];
    return Promise.resolve(
      new Response(
        events.map((e) => "data: " + JSON.stringify(e) + "\n\n").join(""),
        { headers: { "Content-Type": "text/event-stream" } },
      ),
    );
  };
  window.addEventListener("load", () => {
    const id = (name) => document.getElementById(name);
    const prepare = () => {
      if (
        !id("settings-open") ||
        id("settings-open").disabled ||
        !id("status").textContent.includes("Add your OpenAI key")
      )
        return;
      observer.disconnect();
      id("settings-open").click();
      id("api-key").value = "offline-simulator-fixture";
      id("settings-form").requestSubmit();
    };
    const observer = new MutationObserver(prepare);
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
    });
    prepare();
  });
})();
