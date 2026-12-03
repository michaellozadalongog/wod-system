/* West Oahu Digital chat + booking widget.
   Paste on a client's site:
   <script src="https://YOUR-SERVER/static/widget.js" data-key="CLIENT_PUBLIC_KEY" data-color="#0f766e"></script>
*/
(function () {
  var s = document.currentScript, key = s.dataset.key, color = s.dataset.color || "#0f766e";
  var api = new URL(s.src).origin + "/api/public/" + encodeURIComponent(key);
  var sid = null;
  try { sid = sessionStorage.getItem("wod_sid"); } catch (e) {}
  sid = sid || (Math.random().toString(36).slice(2) + Date.now().toString(36));
  try { sessionStorage.setItem("wod_sid", sid); } catch (e) {}

  var css = document.createElement("style");
  css.textContent = `
  .wod-btn{position:fixed;right:20px;bottom:20px;width:58px;height:58px;border-radius:50%;border:0;background:${color};color:#fff;font-size:26px;cursor:pointer;box-shadow:0 6px 20px rgba(0,0,0,.25);z-index:99999}
  .wod-box{position:fixed;right:20px;bottom:90px;width:340px;max-width:calc(100vw - 40px);height:480px;max-height:70vh;background:#fff;border-radius:16px;box-shadow:0 10px 40px rgba(0,0,0,.25);display:none;flex-direction:column;overflow:hidden;font:14px system-ui,sans-serif;z-index:99999}
  .wod-head{background:${color};color:#fff;padding:12px 14px;font-weight:600;display:flex;justify-content:space-between;align-items:center}
  .wod-head button{background:rgba(255,255,255,.2);color:#fff;border:0;border-radius:8px;padding:5px 10px;cursor:pointer}
  .wod-log{flex:1;overflow:auto;padding:12px;display:flex;flex-direction:column;gap:8px}
  .wod-m{padding:8px 11px;border-radius:12px;max-width:85%;line-height:1.4;white-space:pre-wrap}
  .wod-u{background:${color};color:#fff;align-self:flex-end}.wod-a{background:#f1f5f9;color:#0f172a;align-self:flex-start}
  .wod-in{display:flex;border-top:1px solid #e2e8f0}.wod-in input{flex:1;border:0;padding:12px;font:inherit;outline:none}
  .wod-in button{border:0;background:none;color:${color};font-weight:600;padding:0 14px;cursor:pointer}
  .wod-slot{display:inline-block;margin:3px;padding:6px 9px;border:1px solid ${color};border-radius:8px;cursor:pointer;color:${color};background:#fff}`;
  document.head.appendChild(css);

  var btn = el("button", "wod-btn", "💬"), box = el("div", "wod-box");
  box.innerHTML = '<div class="wod-head"><span>Chat with us</span><button>Book</button></div><div class="wod-log"></div><form class="wod-in"><input placeholder="Type a message..." maxlength="1000"><button>Send</button></form>';
  document.body.append(btn, box);
  var log = box.querySelector(".wod-log"), form = box.querySelector("form"), input = form.querySelector("input");

  var consentText = "Get texts with offers and updates?";
  fetch(api + "/consent-text").then(r => r.json()).then(d => { consentText = d.text; });
  fetch(api + "/info").then(r => r.json()).then(i => { box.querySelector(".wod-head span").textContent = i.name; });
  add("a", "Aloha! How can we help you today?");

  btn.onclick = () => { box.style.display = box.style.display === "flex" ? "none" : "flex"; };
  form.onsubmit = e => {
    e.preventDefault(); var t = input.value.trim(); if (!t) return;
    add("u", t); input.value = ""; var w = add("a", "…");
    fetch(api + "/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session: sid, message: t }) })
      .then(r => r.json()).then(d => { w.textContent = d.reply || d.detail || "Sorry, try again."; })
      .catch(() => { w.textContent = "Connection problem, please call us."; });
  };
  box.querySelector(".wod-head button").onclick = booking;

  function booking() {
    var w = add("a", "Loading open times…");
    fetch(api + "/slots").then(r => r.json()).then(slots => {
      if (!slots.length) { w.textContent = "No open times this week, please call us."; return; }
      w.innerHTML = "Pick a time:<br>";
      slots.slice(0, 12).forEach(sl => {
        var b = el("span", "wod-slot", new Date(sl).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }));
        b.onclick = () => confirmSlot(sl); w.appendChild(b);
      });
    });
  }
  function confirmSlot(sl) {
    var name = prompt("Your name?"); if (!name) return;
    var contact = prompt("Phone or email?"); if (!contact) return;
    var service = prompt("What service? (optional)") || "";
    var isEmail = contact.indexOf("@") > -1;
    // Opt-in is optional and unchecked by default; booking works either way.
    var optin = confirm(isEmail ? "Also email me news and offers? (OK = yes, Cancel = no thanks)"
                                : consentText + "\n\nOK = yes, sign me up · Cancel = no thanks");
    fetch(api + "/book", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: name, contact: contact, service: service, start: sl, sms_consent: optin && !isEmail, email_consent: optin && isEmail }) })
      .then(r => r.json()).then(d => add("a", d.message || d.detail || "Could not book, please call."));
  }
  function add(who, text) { var m = el("div", "wod-m wod-" + who, text); log.appendChild(m); log.scrollTop = 1e9; return m; }
  function el(tag, cls, text) { var e = document.createElement(tag); e.className = cls; if (text) e.textContent = text; return e; }
})();
