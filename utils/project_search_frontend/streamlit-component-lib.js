/**
 * Minimal Streamlit custom-component bridge (API version 1).
 * Parent expects postMessage payloads with isStreamlitMessage and type.
 */
(function () {
  "use strict";

  var RENDER_EVENT = "streamlit:render";

  function sendMessage(type, data) {
    var payload = { isStreamlitMessage: true, type: type };
    if (data) {
      Object.keys(data).forEach(function (key) {
        payload[key] = data[key];
      });
    }
    window.parent.postMessage(payload, "*");
  }

  var events = new EventTarget();

  window.addEventListener("message", function (event) {
    var data = event.data;
    if (!data || data.type !== RENDER_EVENT) return;
    events.dispatchEvent(new CustomEvent(RENDER_EVENT, { detail: data }));
  });

  window.Streamlit = {
    RENDER_EVENT: RENDER_EVENT,
    events: events,
    setComponentReady: function () {
      sendMessage("streamlit:componentReady", { apiVersion: 1 });
    },
    setFrameHeight: function (height) {
      sendMessage("streamlit:setFrameHeight", { height: height });
    },
    setComponentValue: function (value) {
      sendMessage("streamlit:setComponentValue", { value: value, dataType: "json" });
    },
  };
})();
