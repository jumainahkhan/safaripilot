// Runs inside a Safari tab through AppleScript's `do JavaScript`. Python sends this whole file on
// every call followed by `(CMD, ARGS, TOKEN)`, so nothing of ours stays on the page between calls
// except: refs (an attribute named after the session token on elements we've listed) and one small
// store object (window["__safaripilot_" + TOKEN]) holding the badge state, captured console lines and
// the answer for the page's next confirm()/prompt(). `do JavaScript` runs in the page's own world, so
// the page can see and tamper with all of it; everything read here is untrusted.
// Returns a JSON string: {ok: true, ...} or {ok: false, error}.
(function sp(CMD, ARGS, TOKEN, FN) {
  "use strict";
  const ATTR = "data-sp-" + TOKEN;
  const COUNTER = ATTR + "-n";
  const FATTR = ATTR + "-f";
  const FCOUNTER = ATTR + "-fn";
  const KEY = "__safaripilot_" + TOKEN;

  const INTERACTIVE = [
    "a[href]", "button", "input:not([type=hidden])", "select", "textarea", "summary",
    "[contenteditable='']", "[contenteditable=true]", "[onclick]", "[tabindex]:not([tabindex='-1'])",
    ...["button", "link", "checkbox", "radio", "tab", "menuitem", "menuitemcheckbox", "menuitemradio",
      "option", "switch", "textbox", "combobox", "searchbox", "slider", "spinbutton", "treeitem"]
      .map((r) => `[role=${r}]`),
  ].join(",");
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "svg", "math", "LINK", "META"]);
  const LANDMARKS = { HEADER: "header", NAV: "nav", MAIN: "main", ASIDE: "aside", FOOTER: "footer",
    FORM: "form", DIALOG: "dialog", FIELDSET: "group", TABLE: "table" };
  const LANDMARK_ROLES = new Set(["banner", "navigation", "main", "complementary", "contentinfo",
    "form", "dialog", "alertdialog", "search", "region", "tablist", "menu", "listbox"]);
  const BLOCKS = new Set(["P", "LI", "TD", "TH", "DT", "DD", "BLOCKQUOTE", "PRE", "FIGCAPTION", "CAPTION",
    "LABEL", "LEGEND", "DIV", "SECTION", "ARTICLE", "SPAN", "TIME", "ADDRESS", "SMALL", "STRONG", "EM", "B", "I"]);
  const INPUT_ROLES = { checkbox: "checkbox", radio: "radio", button: "button", submit: "button",
    reset: "button", image: "button", range: "slider", search: "searchbox", file: "file", email: "textbox",
    password: "password", number: "spinbutton", tel: "textbox", url: "textbox", text: "textbox",
    date: "date", "datetime-local": "date", time: "time", month: "date", week: "date", color: "color" };

  const clip = (s, n) => {
    s = (s || "").replace(/\s+/g, " ").trim();
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  };
  const q = (s) => JSON.stringify(s);

  // ---------- store, dialogs, console ----------
  const store = (() => {
    let s = window[KEY];
    if (!s || typeof s !== "object") {
      s = { stop: false, paused: false, log: [], dialogs: [], answer: null, console: [], hideAt: 0 };
      try {
        Object.defineProperty(window, KEY, { value: s, enumerable: false, configurable: true });
      } catch (e) {
        window[KEY] = s;
      }
    }
    return s;
  })();

  const installShims = () => {
    if (!store.dialogShim) {
      store.dialogShim = true;
      const take = (kind, message, fallback) => {
        const a = store.answer;
        store.answer = null;
        const accept = a ? a.accept : fallback;
        store.dialogs.push({ kind, message: String(message ?? "").slice(0, 500), accepted: accept });
        if (store.dialogs.length > 20) store.dialogs.shift();
        return { accept, text: a && a.text != null ? String(a.text) : null };
      };
      window.alert = function (m) { take("alert", m, true); };
      window.confirm = function (m) { return take("confirm", m, false).accept; };
      window.prompt = function (m, d) {
        const r = take("prompt", m, false);
        return r.accept ? (r.text ?? (d == null ? "" : String(d))) : null;
      };
    }
    if (!store.consoleShim) {
      store.consoleShim = true;
      const push = (level, args) => {
        let text;
        try {
          text = Array.from(args).map((a) => (a instanceof Error ? a.stack || String(a) :
            typeof a === "object" ? JSON.stringify(a) : String(a))).join(" ");
        } catch (e) {
          text = Array.from(args).map(String).join(" ");
        }
        store.console.push({ level, text: text.slice(0, 2000), t: Date.now() });
        if (store.console.length > 200) store.console.shift();
      };
      for (const level of ["log", "info", "warn", "error", "debug"]) {
        const orig = console[level];
        console[level] = function (...a) { push(level, a); return orig.apply(this, a); };
      }
      window.addEventListener("error", (e) => push("error", [e.message + (e.filename ? ` (${e.filename}:${e.lineno})` : "")]));
      window.addEventListener("unhandledrejection", (e) => push("error", ["Unhandled rejection: " + (e.reason?.stack || e.reason)]));
    }
  };

  // ---------- badge and glow ----------
  // They stay on the tab Claude works in while it's active: working (glow on), waiting between calls or
  // paused (glow dimmed), stopped (glow off). Python removes them ("unbadge") when Claude moves to another
  // tab; the page's own timer removes them after `release` ms without a call (Python also does it lazily
  // on its next call, since timers in background tabs can be slowed down).
  const badge = (text, opts = {}) => {
    let host = document.getElementById(KEY);
    if (!host) {
      host = document.createElement("div");
      host.id = KEY;
      host.style.cssText = "all:initial;position:fixed;inset:0;pointer-events:none;z-index:2147483647";
      const root = host.attachShadow({ mode: "closed" });
      root.innerHTML = `<style>
        .glow{position:fixed;inset:0;box-shadow:inset 0 0 0 3px #0a84ff,inset 0 0 28px rgba(10,132,255,.55);
          border-radius:4px;transition:opacity .4s;pointer-events:none}
        .glow.dim{opacity:.35}
        .badge{position:fixed;left:12px;bottom:12px;display:flex;gap:6px;align-items:center;pointer-events:auto;
          font:12px -apple-system,system-ui,sans-serif;color:#fff;background:rgba(20,20,24,.92);padding:6px 8px;
          border-radius:10px;box-shadow:0 4px 18px rgba(0,0,0,.3);max-width:60vw;transition:opacity .4s}
        .dot{width:8px;height:8px;border-radius:50%;background:#0a84ff;flex:none}
        .waiting .dot{background:#8e8e93}.paused .dot{background:#ff9f0a}.stopped .dot{background:#ff453a}
        .t{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
        button{font:inherit;color:#fff;background:#3a3a40;border:0;border-radius:6px;padding:2px 8px;cursor:pointer}
        button:hover{background:#505058}
        .hidden{opacity:0;pointer-events:none}
      </style><div class="glow"></div><div class="badge"><span class="dot"></span><b>safaripilot</b>
      <span class="t"></span><button class="p">Pause</button><button class="s">Stop</button></div>`;
      const b = root.querySelector(".badge");
      root.querySelector(".p").addEventListener("click", (e) => {
        e.stopPropagation();
        store.paused = !store.paused;
        refreshBadge();
      });
      root.querySelector(".s").addEventListener("click", (e) => {
        e.stopPropagation();
        store.stop = true;
        store.paused = false;
        refreshBadge();
      });
      host._root = root;
      host._badge = b;
      (document.documentElement || document.body).appendChild(host);
      store.host = host;
    }
    if (opts.wait) store.waitMs = opts.wait;
    if (opts.release) store.releaseMs = opts.release;
    host.style.visibility = "visible";
    if (text != null) store.text = text;
    store.lastCall = Date.now();
    refreshBadge();
    if (!store.tick) store.tick = setInterval(() => {
      if (Date.now() - store.lastCall > (store.releaseMs || 120000)) unbadge();
      else refreshBadge();
    }, 1000);
  };
  const unbadge = () => {
    clearInterval(store.tick);
    store.tick = null;
    if (store.host) store.host.remove();
    store.host = null;
  };
  // Any call counts as Claude being active in this tab.
  const touch = () => {
    if (!store.host) return;
    store.host.style.visibility = "visible"; // "rect" hides it for a screenshot; any later call shows it again
    store.lastCall = Date.now();
    refreshBadge();
  };
  const badgeState = () => store.stop ? "stopped" : store.paused ? "paused"
    : Date.now() - (store.lastCall || 0) > (store.waitMs || 5000) ? "waiting" : "working";
  const refreshBadge = () => {
    const host = store.host;
    if (!host || !host._root) return;
    const root = host._root, state = badgeState();
    host.setAttribute("data-state", state);
    const glow = root.querySelector(".glow");
    glow.classList.toggle("hidden", state === "stopped");
    glow.classList.toggle("dim", state === "waiting" || state === "paused");
    const b = host._badge;
    for (const k of ["waiting", "paused", "stopped"]) b.classList.toggle(k, state === k);
    root.querySelector(".p").textContent = store.paused ? "Resume" : "Pause";
    root.querySelector(".p").style.display = store.stop ? "none" : "";
    root.querySelector(".s").style.display = store.stop ? "none" : "";
    root.querySelector(".t").textContent = state === "stopped" ? "Stopped. Claude will ask you how to go on."
      : state === "paused" ? "Paused. Press Resume to let Claude continue."
      : state === "waiting" ? "Claude is working in this tab" : store.text || "";
  };

  // ---------- leaving the page ----------
  // Would leaving show "Leave this page?" Fire a synthetic beforeunload in this window and its same-origin
  // frames and see whether a handler asks to stay (preventDefault, a returnValue, or onbeforeunload
  // returning a string). A synthetic event can't make the browser show the dialog or leave; the only
  // patching is on the event object itself. The handlers do run, so one with other side effects (saving a
  // draft, sending a beacon) does that too. Not detected: handlers that ignore untrusted events
  // (event.isTrusted), other sites' frames, and pages that decide only at the real unload.
  const wouldWarn = (win, depth = 0) => {
    let ev;
    try {
      ev = win.document.createEvent("BeforeUnloadEvent");
      ev.initEvent("beforeunload", false, true);
    } catch (e) {
      ev = new win.Event("beforeunload", { cancelable: true });
    }
    let asked = false;
    const prevent = ev.preventDefault;
    Object.defineProperty(ev, "preventDefault", { value: function () { asked = true; return prevent.call(this); } });
    let rv = "";
    Object.defineProperty(ev, "returnValue", {
      get: () => rv,
      set: (v) => {
        rv = v;
        if (typeof v === "string" ? v !== "" : v === false) asked = true;
      },
    });
    const real = win.BeforeUnloadEvent && ev instanceof win.BeforeUnloadEvent;
    const own = win.onbeforeunload;
    if (real || typeof own !== "function") {
      // On a BeforeUnloadEvent the browser itself counts onbeforeunload's return value (it cancels the event).
      try { win.dispatchEvent(ev); } catch (e) { /* a throwing handler doesn't stop the unload */ }
    } else {
      // A plain Event: call onbeforeunload by hand for its return value, and keep it out of the dispatch.
      try {
        win.onbeforeunload = null;
        const r = own.call(win, ev);
        if (r !== undefined && r !== null) asked = true;
        win.dispatchEvent(ev);
      } catch (e) { /* as above */ } finally {
        win.onbeforeunload = own;
      }
    }
    if (ev.defaultPrevented) asked = true;
    if (asked) return true;
    if (depth > 5) return false;
    for (const f of win.document.querySelectorAll("iframe,frame")) {
      const d = sameOriginDoc(f);
      if (d && d.defaultView && wouldWarn(d.defaultView, depth + 1)) return true;
    }
    return false;
  };
  // The user chose to discard: let the page go without asking. Only used right before leaving.
  const discardChanges = (win, depth = 0) => {
    win.onbeforeunload = null;
    win.addEventListener("beforeunload", (e) => e.stopImmediatePropagation(), true);
    const P = win.Event.prototype, prevent = P.preventDefault;
    P.preventDefault = function () { if (this.type !== "beforeunload") return prevent.call(this); };
    if (win.BeforeUnloadEvent) {
      Object.defineProperty(win.BeforeUnloadEvent.prototype, "returnValue", { get: () => "", set: () => {}, configurable: true });
    }
    if (depth > 5) return;
    for (const f of win.document.querySelectorAll("iframe,frame")) {
      const d = sameOriginDoc(f);
      if (d && d.defaultView) discardChanges(d.defaultView, depth + 1);
    }
  };

  // ---------- tree helpers ----------
  const HTML_NS = "http://www.w3.org/1999/xhtml";
  const isFrame = (el) => el.tagName === "IFRAME" || el.tagName === "FRAME";
  const parentOf = (el) => el.assignedSlot || el.parentElement || el.getRootNode().host ||
    (el.ownerDocument !== document ? el.ownerDocument.defaultView?.frameElement : null) || null;
  const styleOf = (el) => (el.ownerDocument.defaultView || window).getComputedStyle(el);
  const rendered = (el) => {
    try {
      if (el.checkVisibility) return el.checkVisibility({ checkVisibilityCSS: true, checkOpacity: false });
    } catch (e) { /* older Safari */ }
    const cs = styleOf(el);
    return cs.display !== "none" && cs.visibility !== "hidden";
  };
  const hasBox = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const sameOriginDoc = (frame) => {
    try {
      return frame.contentDocument && frame.contentDocument.body ? frame.contentDocument : null;
    } catch (e) {
      return null;
    }
  };
  // Find the first element matching sel in the document, its open shadow roots and same-origin frames.
  const deepQuery = (sel) => {
    const search = (root) => {
      const hit = root.querySelector(sel);
      if (hit) return hit;
      for (const el of root.querySelectorAll("*")) {
        if (el.shadowRoot) {
          const h = search(el.shadowRoot);
          if (h) return h;
        }
        if (isFrame(el)) {
          const d = sameOriginDoc(el);
          if (d) {
            const h = search(d);
            if (h) return h;
          }
        }
      }
      return null;
    };
    return search(document);
  };
  // Where a document's viewport sits in the top viewport (0,0 for the top document, or in a frame
  // whose parent we can't see into).
  const frameOffset = (doc) => {
    let x = 0, y = 0;
    let w = doc.defaultView;
    for (let i = 0; i < 20 && w && w !== window; i++) {
      let fe = null;
      try { fe = w.frameElement; } catch (e) { fe = null; }
      if (!fe) break;
      const r = fe.getBoundingClientRect(), cs = styleOf(fe);
      x += r.left + fe.clientLeft + (parseFloat(cs.paddingLeft) || 0);
      y += r.top + fe.clientTop + (parseFloat(cs.paddingTop) || 0);
      w = fe.ownerDocument.defaultView;
    }
    return { x, y };
  };

  const labelledBy = (el) => {
    const lb = el.getAttribute("aria-labelledby");
    if (!lb) return "";
    const root = el.getRootNode();
    return lb.split(/\s+/).map((id) => root.getElementById?.(id)?.innerText || "").join(" ").trim();
  };
  const roleOf = (el) => {
    const r = el.getAttribute("role");
    if (r) return r.split(" ")[0];
    const t = el.tagName;
    if (t === "A") return "link";
    if (t === "BUTTON" || t === "SUMMARY") return "button";
    if (t === "SELECT") return el.multiple ? "listbox" : "combobox";
    if (t === "TEXTAREA") return "textbox";
    if (t === "INPUT") return INPUT_ROLES[(el.type || "text").toLowerCase()] || "textbox";
    if (/^H[1-6]$/.test(t)) return "heading";
    if (el.isContentEditable) return "textbox";
    if (t === "CANVAS" || t === "VIDEO") return t.toLowerCase();
    return "clickable";
  };
  const textOf = (el) => clip(el.innerText ?? el.textContent, 120);
  const nameOf = (el) => {
    const lb = labelledBy(el);
    if (lb) return clip(lb, 120);
    const al = el.getAttribute("aria-label");
    if (al && al.trim()) return clip(al, 120);
    if (el.labels && el.labels.length) {
      const s = Array.from(el.labels).map((l) => l.innerText).join(" ");
      if (s.trim()) return clip(s, 120);
    }
    if (el.tagName === "INPUT" && ["button", "submit", "reset"].includes(el.type)) return clip(el.value || el.type, 120);
    if (el.tagName === "INPUT" && el.type === "image") return clip(el.alt || "submit", 120);
    const isField = el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT";
    if (!isField) {
      const t = textOf(el);
      if (t) return t;
      const img = el.querySelector("img[alt]");
      if (img && img.alt.trim()) return clip(img.alt, 120);
    }
    return clip(el.getAttribute("placeholder") || el.getAttribute("title") || el.getAttribute("name") || "", 120);
  };

  const refOf = (el) => {
    let r = el.getAttribute(ATTR);
    if (r) return r;
    const de = document.documentElement;
    const n = (parseInt(de.getAttribute(COUNTER) || "0", 10) || 0) + 1;
    de.setAttribute(COUNTER, String(n));
    r = "r" + n;
    el.setAttribute(ATTR, r);
    return r;
  };
  const byRef = (ref) => {
    const el = deepQuery(`[${ATTR}="${String(ref).replace(/[^a-z0-9]/gi, "")}"]`);
    if (!el) throw new Error(`ref ${ref} is gone from the page (it changed or reloaded). Call read_page or find for fresh refs.`);
    return el;
  };
  // Frames get their own ids (f1, f2...). Refs inside another site's frame are written f2:r14.
  const frameIdOf = (el) => {
    let f = el.getAttribute(FATTR);
    if (f) return f;
    const de = document.documentElement;
    const n = (parseInt(de.getAttribute(FCOUNTER) || "0", 10) || 0) + 1;
    de.setAttribute(FCOUNTER, String(n));
    f = "f" + n;
    el.setAttribute(FATTR, f);
    return f;
  };
  const byFrame = (id) => {
    const el = deepQuery(`[${FATTR}="${String(id).replace(/[^a-z0-9]/gi, "")}"]`);
    if (!el || !isFrame(el)) throw new Error(`frame ${id} is gone from the page. Call read_page for fresh ids.`);
    return el;
  };

  const controlLine = (el) => {
    const role = roleOf(el);
    let line = `${role} ${q(nameOf(el))}`;
    const t = el.tagName;
    if (t === "A") {
      const h = el.getAttribute("href") || "";
      if (h && !h.startsWith("javascript:") && h !== "#") line += ` -> ${clip(h, 80)}`;
    }
    if (t === "INPUT" || t === "TEXTAREA") {
      if (el.type === "checkbox" || el.type === "radio") {
        if (el.checked) line += " checked";
      } else if (el.type === "password") {
        if (el.value) line += " value=(hidden)";
      } else if (el.type === "file") {
        if (el.files && el.files.length) line += ` files=${el.files.length}`;
      } else if (!["button", "submit", "reset", "image"].includes(el.type)) {
        if (el.value) line += ` value=${q(clip(el.value, 80))}`;
        const ph = el.getAttribute("placeholder");
        if (ph && ph !== nameOf(el)) line += ` placeholder=${q(clip(ph, 40))}`;
      }
      if (el.required) line += " required";
    } else if (t === "SELECT") {
      const opts = Array.from(el.options);
      const sel = opts.filter((o) => o.selected).map((o) => clip(o.text, 40));
      line += ` selected=${q(sel.join(", "))}`;
      const shown = opts.slice(0, 15).map((o) => clip(o.text, 30));
      line += ` options=[${shown.map(q).join(", ")}${opts.length > 15 ? `, …${opts.length - 15} more` : ""}]`;
    }
    const aria = (a) => el.getAttribute(a);
    if (aria("aria-checked") === "true") line += " checked";
    if (aria("aria-selected") === "true") line += " selected";
    if (aria("aria-expanded") === "true") line += " expanded";
    if (aria("aria-expanded") === "false") line += " collapsed";
    if (aria("aria-pressed") === "true") line += " pressed";
    if (el.disabled || aria("aria-disabled") === "true") line += " disabled";
    if (t === "DETAILS" || (t === "SUMMARY" && el.parentElement?.open)) line += " open";
    return line + ` [${refOf(el)}]`;
  };

  // A box that scrolls its own content (a list, a panel): it gets a ref, so scroll can aim at it.
  const SCROLLS = /^(auto|scroll|overlay)$/;
  const isScroller = (el) => {
    if (el === el.ownerDocument.documentElement || el === el.ownerDocument.body) return false;
    const y = el.scrollHeight > el.clientHeight + 1, x = el.scrollWidth > el.clientWidth + 1;
    if (!x && !y) return false;
    const cs = styleOf(el);
    return (y && SCROLLS.test(cs.overflowY)) || (x && SCROLLS.test(cs.overflowX));
  };
  const scrollLine = (el) => {
    const name = el.getAttribute("aria-label") || labelledBy(el) || el.getAttribute("title") || "";
    return `scrollable${name ? " " + q(clip(name, 60)) : ""} [${refOf(el)}]`;
  };

  // ---------- outline ----------
  // Overlay layers: dialogs, menus, popovers and the portals UI kits append to <body> (Fluent's
  // .ms-Layer and .fui-Portal). They are listed first, under "layers:".
  const LAYER_SEL = "[role=dialog],[role=alertdialog],[aria-modal=true],dialog[open],[popover],.ms-Layer," +
    ".fui-Portal,[role=menu],[role=listbox]";
  const LAYER_KIND_SEL = "[role=dialog],[role=alertdialog],[role=menu],[role=listbox],dialog,[aria-modal=true]";
  const NOT_CLICKABLE = new Set(["HTML", "BODY", "LABEL", "OPTION"]);
  const WORDY = /[\p{L}\p{N}]/u; // icon fonts draw with private-use characters, which aren't words

  const inside = (el, anc) => {
    for (let p = parentOf(el); p; p = parentOf(p)) if (p === anc) return true;
    return false;
  };
  const hiddenAncestor = (el, active) => {
    for (let p = el; p; p = parentOf(p)) {
      if (p.nodeType === 1 && p.getAttribute("aria-hidden") === "true" && !p.contains(active)) return true;
    }
    return false;
  };
  const floating = (el) => {
    for (let e = el, i = 0; e && e.nodeType === 1 && i < 3; e = parentOf(e), i++) {
      const p = styleOf(e).position;
      if (p === "fixed" || p === "absolute") return true;
    }
    return false;
  };
  const popoverOpen = (el) => {
    try { return el.matches(":popover-open"); } catch (e) { return true; }
  };
  // Not parked off the page (hidden carousel slides, "left: -9999px" tricks).
  const onPage = (el) => {
    const r = el.getBoundingClientRect(), v = el.ownerDocument.defaultView;
    return r.right + v.scrollX > 0 && r.bottom + v.scrollY > 0;
  };
  const visibleContent = (el) => {
    if (!(el.innerText || "").trim() && !el.querySelector(INTERACTIVE)) return false;
    if (hasBox(el)) return true;
    let n = 0;
    for (const d of el.querySelectorAll("*")) {
      if (hasBox(d)) return true;
      if (++n > 300) break;
    }
    return false;
  };
  const isLayer = (el) => {
    const doc = el.ownerDocument;
    if (el === doc.body || el === doc.documentElement || el.id === KEY) return false;
    if (!rendered(el) && styleOf(el).display !== "contents") return false;
    if (el.hasAttribute("popover") && !popoverOpen(el)) return false;
    const role = (el.getAttribute("role") || "").split(" ")[0];
    if ((role === "menu" || role === "listbox") &&
        !el.matches("[aria-modal=true],.ms-Layer,.fui-Portal,dialog,[popover]") && !floating(el)) return false;
    return visibleContent(el);
  };
  const layerKindEl = (el) => (el.matches(LAYER_KIND_SEL) ? el : el.querySelector(LAYER_KIND_SEL) || el);
  const layerLabel = (el) => {
    const kindEl = layerKindEl(el);
    let kind = (kindEl.getAttribute("role") || "").split(" ")[0] || (kindEl.tagName === "DIALOG" ? "dialog" : "");
    if (!kind || !["dialog", "alertdialog", "menu", "listbox"].includes(kind)) {
      kind = kindEl.matches("[aria-modal=true]") ? "dialog" : el.hasAttribute("popover") ? "popover" : "layer";
    }
    let name = kindEl.getAttribute("aria-label") || labelledBy(kindEl) || "";
    if (!name.trim()) {
      const h = el.querySelector("h1,h2,h3,h4,h5,h6,[role=heading]");
      if (h) name = h.innerText || "";
    }
    const modal = el.matches("[aria-modal=true]") || !!el.querySelector("[aria-modal=true]") ||
      (el.tagName === "DIALOG" && safeModal(el));
    return `${kind}${name.trim() ? " " + q(clip(name, 80)) : ""}${modal ? " (modal)" : ""}`;
  };
  const safeModal = (el) => {
    try { return el.matches(":modal"); } catch (e) { return false; }
  };

  // Elements that are controls by markup or role, plus ones that only look clickable: an onclick
  // property or cursor:pointer (outermost one, without a real control inside).
  const scan = (root, wantLayers) => {
    const interactive = new Set(), hasInner = new Set(), cands = [];
    const cursors = new Map();
    const cursor = (el) => {
      let c = cursors.get(el);
      if (c === undefined) {
        c = styleOf(el).cursor;
        cursors.set(el, c);
      }
      return c;
    };
    const pointerish = (el) => {
      if (el.namespaceURI !== HTML_NS || NOT_CLICKABLE.has(el.tagName) || SKIP.has(el.tagName) || el.id === KEY) return false;
      if (typeof el.onclick === "function") return true;
      if (cursor(el) !== "pointer") return false;
      const p = parentOf(el);
      if (p && p.nodeType === 1 && !isFrame(p) && cursor(p) === "pointer") return false;
      return !el.querySelector(INTERACTIVE);
    };
    const scanRoots = [root];
    for (let i = 0; i < scanRoots.length; i++) {
      const all = scanRoots[i].querySelectorAll("*");
      // The root itself counts too (read_page with a control's ref).
      for (const el of i === 0 && root.nodeType === 1 ? [root, ...all] : all) {
        if (el.shadowRoot) scanRoots.push(el.shadowRoot);
        if (isFrame(el)) {
          const d = sameOriginDoc(el);
          if (d) scanRoots.push(d.body);
        }
        const inter = el.matches(INTERACTIVE) || pointerish(el);
        if (inter) interactive.add(el);
        if (inter || /^H[1-6]$/.test(el.tagName) || el.tagName === "IMG" || isFrame(el) || el.shadowRoot) {
          for (let p = parentOf(el); p && !hasInner.has(p); p = parentOf(p)) hasInner.add(p);
        }
        if (wantLayers && el.matches(LAYER_SEL)) cands.push(el);
      }
    }
    const ok = wantLayers ? cands.filter(isLayer) : [];
    const layers = ok.filter((el) => !ok.some((o) => o !== el && inside(el, o)));
    return { interactive, hasInner, layers };
  };

  const children = (el) => {
    if (el.shadowRoot) return Array.from(el.shadowRoot.childNodes);
    if (el.tagName === "SLOT") {
      const a = el.assignedElements({ flatten: true });
      return a.length ? a : Array.from(el.children);
    }
    if (isFrame(el)) {
      const d = sameOriginDoc(el);
      return d ? [d.body] : [];
    }
    return Array.from(el.childNodes);
  };

  // Walk the rendered tree. Returns {lines, total, frames}: frames are other sites' frames, which
  // Python asks through the frame relay (see "relay" below).
  const outline = (root, opts) => {
    const maxLines = opts.max || 400;
    const qx = opts.query ? String(opts.query).toLowerCase() : null;
    const onlyControls = opts.filter === "interactive";
    const showHidden = opts.hidden !== false;
    const doc = root.ownerDocument || document;
    const whole = root === doc.body || root === doc.documentElement;
    const { interactive, hasInner, layers } = scan(root, whole && opts.layers !== false);
    const layerSet = new Set(layers);
    const named = new Set(layers.map(layerKindEl)); // their header line already names them
    const active = document.activeElement;
    const entries = [];
    const frames = [];
    const emit = (d, s, k) => {
      if (onlyControls && (k === "text" || k === "heading" || k === "img" || k === "landmark")) return;
      if (qx && k !== "section" && k !== "layer" && !s.toLowerCase().includes(qx)) return;
      entries.push({ d, s, k });
    };
    const walk = (node, depth, hid) => {
      if (node.nodeType === Node.TEXT_NODE) {
        // Loose text next to controls (text inside leaf blocks is emitted with its block).
        const t = clip(node.textContent, 300);
        if (t && node.parentElement && hasInner.has(node.parentElement) && (!hid || WORDY.test(t))) emit(depth, `text: ${t}`, "text");
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      const el = node;
      if (SKIP.has(el.tagName) || el.id === KEY || layerSet.has(el)) return;
      if (el.getAttribute("aria-hidden") === "true" && !el.contains(active)) {
        // Hidden from screen readers. Pages (and modal dialogs) also hide things that are on screen
        // and clickable, so by default we keep walking and only list what's really visible.
        if (!showHidden) return;
        hid = true;
      }
      if (!rendered(el)) {
        const cs = styleOf(el);
        if (cs.display === "none") return;
        if (cs.display !== "contents") {
          // visibility:hidden hides the element, but a child can be visibility:visible again.
          if (cs.visibility !== "visible") for (const c of children(el)) walk(c, depth, hid);
          return;
        }
      }
      if (hid && styleOf(el).opacity === "0") return;
      const t = el.tagName;
      if (interactive.has(el)) {
        const box = hasBox(el) && (!hid || onPage(el));
        if (!box && (hid || !(t === "INPUT" && (el.type === "checkbox" || el.type === "radio")))) {
          if (!hasInner.has(el)) return;
        }
        emit(depth, controlLine(el), "control");
        if (t === "SELECT" || !hasInner.has(el)) return;
        for (const c of children(el)) walk(c, depth + 1, hid);
        return;
      }
      if (/^H[1-6]$/.test(t) || el.getAttribute("role") === "heading") {
        const text = clip(el.innerText, 150);
        if (!hid || WORDY.test(text)) emit(depth, `heading${t[0] === "H" ? t[1] : ""} ${q(text)}`, "heading");
        if (hasInner.has(el)) for (const c of children(el)) walk(c, depth + 1, hid);
        return;
      }
      if (t === "IMG") {
        const alt = (el.getAttribute("alt") || "").trim();
        if (alt && hasBox(el)) emit(depth, `img ${q(clip(alt, 100))}`, "img");
        return;
      }
      if (isFrame(el)) {
        const d = sameOriginDoc(el);
        const title = q(clip(el.title || el.getAttribute("aria-label") || el.getAttribute("src") || "", 80));
        if (!d) {
          if (!hasBox(el)) return;
          const fid = frameIdOf(el);
          frames.push({ id: fid, src: el.src || "", live: !!(store.live && store.live.has(el.contentWindow)) });
          emit(depth, `iframe ${title} [${fid}] (another site's frame)`, "frame");
          return;
        }
        emit(depth, `iframe ${title} [${frameIdOf(el)}]:`, "frame");
        walk(d.body, depth + 1, hid);
        return;
      }
      if (!hid && hasBox(el) && isScroller(el)) {
        emit(depth, scrollLine(el), "control");
        for (const c of children(el)) walk(c, depth + 1, hid);
        return;
      }
      const role = el.getAttribute("role");
      const landmark = LANDMARKS[t] || (role && LANDMARK_ROLES.has(role) ? role : null);
      if (landmark && named.has(el)) {
        for (const c of children(el)) walk(c, depth, hid);
        return;
      }
      if (landmark && hasInner.has(el)) {
        const label = el.getAttribute("aria-label") || (t === "TABLE" ? el.caption?.innerText : "") || "";
        emit(depth, `${landmark}${label ? " " + q(clip(label, 60)) : ""}:`, "landmark");
        const sub = onlyControls ? depth : depth + 1;
        for (const c of children(el)) walk(c, sub, hid);
        return;
      }
      if (!hasInner.has(el)) {
        // A leaf block: one text line.
        if (BLOCKS.has(t) || !el.children.length || role) {
          const text = clip(el.innerText, 300);
          if (text && (!hid || WORDY.test(text))) emit(depth, `text: ${text}`, "text");
          return;
        }
      }
      for (const c of children(el)) walk(c, depth, hid);
    };

    const shown = layers.map((L) => ({ L, hid: hiddenAncestor(L, active) })).filter((x) => showHidden || !x.hid);
    let base = 0;
    if (shown.length) {
      emit(0, "layers:", "section");
      for (const { L, hid } of shown) {
        emit(1, layerLabel(L) + ":", "layer");
        if (interactive.has(L)) emit(2, controlLine(L), "control");
        for (const c of children(L)) walk(c, 2, hid);
      }
      emit(0, "page:", "section");
      base = 1;
    }
    walk(root, base, showHidden && root !== doc.body && hiddenAncestor(root, active));

    // Collapse identical consecutive lines (nested leaf blocks can repeat text), then drop section
    // headers that ended up with nothing under them.
    const dedup = [];
    for (const e of entries) {
      const p = dedup[dedup.length - 1];
      if (!(p && p.d === e.d && p.s === e.s)) dedup.push(e);
    }
    const kept = [];
    for (let i = dedup.length - 1; i >= 0; i--) {
      const e = dedup[i];
      if ((e.k === "section" || e.k === "layer") && !(kept.length && kept[kept.length - 1].d > e.d)) continue;
      kept.push(e);
    }
    kept.reverse();
    return {
      lines: kept.slice(0, maxLines).map((e) => "  ".repeat(e.d) + e.s),
      total: kept.length,
      frames,
      layers: shown.length,
    };
  };

  // ---------- actions ----------
  const center = (el) => {
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2, r };
  };
  const coveredBy = (el, x, y) => {
    const top = el.ownerDocument.elementFromPoint(x, y);
    if (!top || el.contains(top) || top.contains(el) || top.id === KEY) return null;
    if (el.labels && Array.from(el.labels).some((l) => l.contains(top))) return null;
    return clip(`${top.tagName.toLowerCase()} ${q(nameOf(top) || top.className || "")}`, 80);
  };
  const mouse = (el, type, x, y, extra = {}) => {
    const view = el.ownerDocument.defaultView;
    const init = { bubbles: true, cancelable: true, composed: true, view, clientX: x, clientY: y,
      screenX: x, screenY: y, button: 0, buttons: type.endsWith("down") ? 1 : 0, detail: 1, ...extra };
    const Ctor = type.startsWith("pointer") ? view.PointerEvent || view.MouseEvent : view.MouseEvent;
    const ev = new Ctor(type, type.startsWith("pointer") ? { pointerId: 1, pointerType: "mouse", isPrimary: true, ...init } : init);
    return el.dispatchEvent(ev);
  };
  const hoverAt = (el, x, y) => {
    for (const t of ["pointerover", "pointerenter", "mouseover", "mouseenter", "pointermove", "mousemove"]) mouse(el, t, x, y);
    return { x, y };
  };
  const hover = (el, at) => {
    const p = at || center(el);
    return hoverAt(el, p.x, p.y);
  };
  const FOCUSABLE = "a[href],button,input,select,textarea,summary,iframe,[contenteditable=''],[contenteditable=true],[tabindex]";
  // A real click focuses the nearest focusable element around the point.
  const focusTarget = (el) => (el.closest ? el.closest(FOCUSABLE) : null) || el;
  const click = (el, opts) => {
    const at = opts.at;
    const { x, y } = at ? hoverAt(el, at.x, at.y) : hover(el);
    const covered = at ? null : coveredBy(el, x, y);
    const button = opts.button === "right" ? 2 : 0;
    const times = opts.double ? 2 : 1;
    const f = focusTarget(el);
    for (let i = 1; i <= times; i++) {
      mouse(el, "pointerdown", x, y, { button, detail: i });
      mouse(el, "mousedown", x, y, { button, detail: i });
      if (i === 1 && f.focus) f.focus({ preventScroll: true });
      mouse(el, "pointerup", x, y, { button, detail: i });
      mouse(el, "mouseup", x, y, { button, detail: i });
      if (button === 2) mouse(el, "contextmenu", x, y, { button, detail: i });
      else mouse(el, "click", x, y, { button, detail: i });
    }
    if (opts.double) mouse(el, "dblclick", x, y, { detail: 2 });
    return covered;
  };

  // What's at (x, y) in CSS pixels of the top viewport: goes into open shadow roots and same-origin
  // frames. In another site's frame it returns the frame and the point inside it.
  const hitAt = (x, y) => {
    const host = store.host;
    const was = host ? host.style.display : "";
    if (host) host.style.display = "none"; // the badge isn't part of the page
    try {
      let root = document, lx = x, ly = y;
      for (let depth = 0; depth < 10; depth++) {
        let el = root.elementFromPoint(lx, ly);
        if (!el) return null;
        for (let i = 0; i < 20 && el.shadowRoot; i++) {
          const inner = el.shadowRoot.elementFromPoint(lx, ly);
          if (!inner || inner === el) break;
          el = inner;
        }
        if (isFrame(el)) {
          const r = el.getBoundingClientRect(), cs = styleOf(el);
          const fx = lx - r.left - el.clientLeft - (parseFloat(cs.paddingLeft) || 0);
          const fy = ly - r.top - el.clientTop - (parseFloat(cs.paddingTop) || 0);
          const d = sameOriginDoc(el);
          if (d) {
            root = d;
            lx = fx;
            ly = fy;
            continue;
          }
          return { el, frame: frameIdOf(el), x: fx, y: fy };
        }
        return { el, x: lx, y: ly };
      }
      return null;
    } finally {
      if (host) host.style.display = was;
    }
  };
  // The control a point belongs to, for describing it: the nearest control around it.
  const controlAround = (el) => {
    const c = el.closest ? el.closest(INTERACTIVE) : null;
    if (c) return c;
    let top = null;
    for (let e = el; e && e.nodeType === 1 && styleOf(e).cursor === "pointer"; e = e.parentElement) top = e;
    return top || el;
  };

  const nativeSetter = (el) => {
    const proto = el instanceof el.ownerDocument.defaultView.HTMLTextAreaElement
      ? el.ownerDocument.defaultView.HTMLTextAreaElement.prototype
      : el instanceof el.ownerDocument.defaultView.HTMLSelectElement
        ? el.ownerDocument.defaultView.HTMLSelectElement.prototype
        : el.ownerDocument.defaultView.HTMLInputElement.prototype;
    return Object.getOwnPropertyDescriptor(proto, "value").set;
  };
  const fire = (el, type, Ctor = Event, init = {}) =>
    el.dispatchEvent(new Ctor(type, { bubbles: true, cancelable: true, composed: true, ...init }));

  const key = (el, k, mods = {}) => {
    const init = { key: k, code: k.length === 1 ? (/[a-z]/i.test(k) ? "Key" + k.toUpperCase() : "") : k,
      keyCode: { Enter: 13, Tab: 9, Escape: 27, Backspace: 8, ArrowUp: 38, ArrowDown: 40, ArrowLeft: 37,
        ArrowRight: 39, " ": 32, Delete: 46, Home: 36, End: 35, PageUp: 33, PageDown: 34 }[k] ||
        (k.length === 1 ? k.toUpperCase().charCodeAt(0) : 0), ...mods };
    init.which = init.keyCode;
    const KE = el.ownerDocument.defaultView.KeyboardEvent;
    const down = fire(el, "keydown", KE, init);
    if (down && (k.length === 1 || k === "Enter")) fire(el, "keypress", KE, init);
    fire(el, "keyup", KE, init);
    return down;
  };

  const TEXT_INPUTS = new Set(["text", "search", "email", "url", "tel", "password", "number", ""]);
  const isTextField = (el) => !!el && ((el.tagName === "TEXTAREA") ||
    (el.tagName === "INPUT" && TEXT_INPUTS.has((el.getAttribute("type") || "").toLowerCase())) || el.isContentEditable);
  const editingHost = (el) => {
    if (!el || !el.isContentEditable) return el;
    while (el.parentElement && el.parentElement.isContentEditable) el = el.parentElement;
    return el;
  };
  const deepActive = (doc) => {
    let a = doc.activeElement;
    for (let i = 0; i < 20 && a; i++) {
      if (a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
      else if (isFrame(a) && sameOriginDoc(a)) a = sameOriginDoc(a).activeElement;
      else break;
    }
    return a;
  };

  const typeInto = (el, text, clear) => {
    el.scrollIntoView({ block: "center", behavior: "instant" });
    if (el.focus) el.focus({ preventScroll: true });
    const t = el.tagName;
    if (t === "INPUT" || t === "TEXTAREA") {
      if (["checkbox", "radio", "file", "submit", "button", "reset", "image"].includes(el.type))
        throw new Error(`can't type into a ${el.type} input`);
      if (el.readOnly || el.disabled) throw new Error("that field is read-only or disabled");
      const next = clear ? text : el.value + text;
      fire(el, "beforeinput", InputEvent, { inputType: "insertText", data: text });
      nativeSetter(el).call(el, next);
      fire(el, "input", InputEvent, { inputType: "insertText", data: text });
      fire(el, "change");
      return;
    }
    if (el.isContentEditable) {
      const sel = el.ownerDocument.getSelection();
      const range = el.ownerDocument.createRange();
      range.selectNodeContents(el);
      if (!clear) range.collapse(false);
      sel.removeAllRanges();
      sel.addRange(range);
      if (!el.ownerDocument.execCommand("insertText", false, text)) {
        if (clear) el.textContent = text;
        else el.append(text);
        fire(el, "input", InputEvent, { inputType: "insertText", data: text });
      }
      return;
    }
    throw new Error(`${roleOf(el)} ${q(nameOf(el))} isn't a text field`);
  };

  // Focus an element for a native paste or keystrokes: caret at the end of a field or editor.
  const focusFor = (el) => {
    el = editingHost(el);
    el.scrollIntoView({ block: "center", behavior: "instant" });
    if (el.focus) el.focus({ preventScroll: true });
    if (el.isContentEditable) {
      const doc = el.ownerDocument;
      const range = doc.createRange();
      range.selectNodeContents(el);
      range.collapse(false);
      const sel = doc.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    } else if ((el.tagName === "INPUT" || el.tagName === "TEXTAREA") && el.setSelectionRange) {
      try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) { /* not a text input */ }
    }
    return el;
  };

  const submitFrom = (el) => {
    const form = el.form || el.closest?.("form");
    key(el, "Enter");
    if (form) {
      if (form.requestSubmit) form.requestSubmit();
      else form.submit();
      return "submitted the form";
    }
    return "pressed Enter";
  };

  const selectOption = (el, option) => {
    if (el.tagName !== "SELECT")
      throw new Error(`${roleOf(el)} ${q(nameOf(el))} isn't a native dropdown: click it, then click the option`);
    const want = String(option).trim().toLowerCase();
    const opts = Array.from(el.options);
    const o = opts.find((o) => o.text.trim().toLowerCase() === want) ||
      opts.find((o) => o.value.toLowerCase() === want) ||
      opts.find((o) => o.text.trim().toLowerCase().includes(want));
    if (!o) throw new Error(`no option ${q(option)}. Options: ${opts.slice(0, 30).map((o) => q(clip(o.text, 30))).join(", ")}`);
    if (o.disabled) throw new Error(`option ${q(o.text)} is disabled`);
    el.focus();
    nativeSetter(el).call(el, o.value);
    o.selected = true;
    fire(el, "input");
    fire(el, "change");
    return o.text.trim();
  };

  // Where a click would send the page. leaves: a link that would replace the top document (so the page's
  // beforeunload runs): in the top document or aimed at _top, not opening a new tab, not a download, not a
  // jump within the same page. Form submits aren't marked: a page usually drops its beforeunload handler
  // when its form is submitted (saving), which can't be seen before the submit.
  const linkTarget = (el) => {
    const a = el.closest?.("a[href]");
    const out = {};
    const topLevel = (doc, target) => {
      const t = (target || "").toLowerCase();
      return t === "_top" || ((t === "" || t === "_self") && doc === document) || (t === "_parent" && doc.defaultView?.parent === window);
    };
    const sameDoc = (u, doc) => {
      try {
        const x = new URL(u, doc.baseURI), here = new URL(doc.URL);
        return x.hash !== "" && x.origin === here.origin && x.pathname === here.pathname && x.search === here.search;
      } catch (e) { return false; }
    };
    if (a) {
      out.href = a.href;
      const h = (a.getAttribute("href") || "").trim();
      if (!h.startsWith("javascript:") && !a.hasAttribute("download") && !sameDoc(a.href, a.ownerDocument) &&
        topLevel(a.ownerDocument, a.target)) out.leaves = true;
    }
    const btn = el.closest?.("button, input[type=submit], input[type=image]");
    if (btn && btn.form && (btn.type === "submit" || btn.type === "image")) out.form = btn.formAction || btn.form.action;
    if (el.form && (el.tagName === "INPUT" || el.tagName === "SELECT")) out.form = el.form.action;
    return out;
  };

  // An element's box in CSS pixels of the top viewport (frames' offsets added).
  const rectOf = (el) => {
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const r = el.getBoundingClientRect();
    const o = frameOffset(el.ownerDocument);
    return { x: r.left + o.x, y: r.top + o.y, w: r.width, h: r.height };
  };

  // ---------- scrolling ----------
  const scrollerOf = (el, dx, dy) => {
    for (let e = el; e && e.nodeType === 1; e = e.parentElement || e.getRootNode().host) {
      const doc = e.ownerDocument;
      if (e === doc.documentElement || e === doc.body) return null;
      const cs = styleOf(e);
      const y = dy && e.scrollHeight > e.clientHeight + 1 && /(auto|scroll|overlay)/.test(cs.overflowY);
      const x = dx && e.scrollWidth > e.clientWidth + 1 && /(auto|scroll|overlay)/.test(cs.overflowX);
      if (x || y) return e;
    }
    return null;
  };
  // Where to aim at an element: the middle of the part of it inside its viewport.
  const aimAt = (el) => {
    const r = el.getBoundingClientRect();
    const v = el.ownerDocument.defaultView;
    const l = Math.max(0, r.left), t = Math.max(0, r.top);
    const rr = Math.min(v.innerWidth, r.right), b = Math.min(v.innerHeight, r.bottom);
    if (rr <= l || b <= t) return center(el);
    return { x: (l + rr) / 2, y: (t + b) / 2 };
  };
  // Real wheel events, in steps like a trackpad sends. True if the page cancelled them (handled them itself).
  const wheel = (el, x, y, dx, dy) => {
    const view = el.ownerDocument.defaultView;
    mouse(el, "pointermove", x, y);
    mouse(el, "mousemove", x, y);
    const steps = Math.max(1, Math.min(20, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy)) / 100)));
    let cancelled = false;
    let target = el;
    for (let i = 0; i < steps; i++) {
      // Virtualized canvases re-render under the pointer: aim each step at what's there now.
      if (!target.isConnected) target = el.ownerDocument.elementFromPoint(x, y) || el.ownerDocument.body;
      const ev = new view.WheelEvent("wheel", { bubbles: true, cancelable: true, composed: true, view,
        clientX: x, clientY: y, screenX: x, screenY: y, deltaX: dx / steps, deltaY: dy / steps, deltaMode: 0 });
      if (!target.dispatchEvent(ev)) cancelled = true;
    }
    return cancelled;
  };
  const scrollCmd = (A) => {
    const dx = A.dx || 0, dy = A.dy || 0, mode = A.mode || "auto";
    const page = () => ({ y: Math.round(scrollY), height: document.documentElement.scrollHeight, view: innerHeight });
    let el = A.ref ? byRef(A.ref) : null;
    if (!el && mode === "wheel" && (dx || dy)) el = hitAt(innerWidth / 2, innerHeight / 2)?.el || document.body;
    if (!el) {
      if (A.to === "top") window.scrollTo(0, 0);
      else if (A.to === "bottom") window.scrollTo(0, document.documentElement.scrollHeight);
      else window.scrollBy({ left: dx, top: dy, behavior: "instant" });
      return page();
    }
    const name = describe(el);
    if (!dx && !dy) {
      el.scrollIntoView({ block: "center", behavior: "instant" });
      return { ...page(), how: `brought ${name} into view` };
    }
    if (mode === "scrollTop") {
      el.scrollBy({ left: dx, top: dy, behavior: "instant" });
      return { ...page(), how: `set the scroll position of ${name} (top=${Math.round(el.scrollTop)} of ${el.scrollHeight})` };
    }
    const { x, y } = A.at || aimAt(el);
    badge(`Scrolling ${name}`);
    const cancelled = wheel(el, x, y, dx, dy);
    if (cancelled) return { ...page(), how: `sent wheel events to ${name}; the page handled them` };
    if (mode === "wheel") return { ...page(), how: `sent wheel events to ${name}; the page didn't cancel them` };
    const s = scrollerOf(el, dx, dy);
    if (s) {
      s.scrollBy({ left: dx, top: dy, behavior: "instant" });
      return { ...page(), how: `sent wheel events to ${name}, then scrolled ${describe(s)} (top=${Math.round(s.scrollTop)} of ${s.scrollHeight})` };
    }
    const v = el.ownerDocument.defaultView;
    v.scrollBy({ left: dx, top: dy, behavior: "instant" });
    return { ...page(), how: `sent wheel events to ${name}; nothing inside scrolls, so the ${v === window ? "page" : "frame"} scrolled` };
  };

  // ---------- run_js ----------
  const AsyncFn = Object.getPrototypeOf(async function () {}).constructor;
  // Compiled in win's realm, so a frame's code sees the frame's own globals (location, self, its variables).
  const compile = (code, win) => {
    const AF = win === window ? AsyncFn : win.Function("return Object.getPrototypeOf(async function () {}).constructor")();
    try {
      return new AF("window", "document", "$ref", "return (" + code + "\n)");
    } catch (e) {
      if (e.name !== "SyntaxError") throw e;
    }
    return new AF("window", "document", "$ref", code);
  };
  const serialize = (v, max) => {
    if (v === undefined) return "undefined";
    const seen = new WeakSet();
    const s = JSON.stringify(v, function (k, x) {
      if (x === undefined) return null;
      if (typeof x === "bigint") return x.toString() + "n";
      if (typeof x === "function") return `[function ${x.name || "anonymous"}]`;
      if (typeof x === "symbol") return x.toString();
      if (x && typeof x === "object") {
        if (typeof x.nodeType === "number" && typeof x.nodeName === "string") {
          return x.nodeType === 1 ? `<${describe(x)} [${refOf(x)}]>` : `[${x.nodeName}]`;
        }
        if (x.window === x) return "[Window]";
        if (x instanceof Error || (typeof x.message === "string" && typeof x.stack === "string")) {
          return { error: String(x.name || "Error"), message: String(x.message) };
        }
        if (x instanceof Map) return { "[Map]": Array.from(x.entries()) };
        if (x instanceof Set) return Array.from(x);
        if (seen.has(x)) return "[seen before]";
        seen.add(x);
      }
      return x;
    });
    return s === undefined ? "undefined" : s;
  };
  const errText = (e) => {
    if (e && typeof e === "object" && "message" in e) return `${e.name || "Error"}: ${e.message}`;
    try { return "Thrown: " + JSON.stringify(e); } catch (x) { return "Thrown: " + String(e); }
  };
  const evalCmd = (A) => {
    let win = window, doc = document;
    if (A.frame) {
      const fe = byFrame(A.frame);
      const d = sameOriginDoc(fe);
      if (!d) throw new Error(`frame ${A.frame} is another site's frame`);
      win = d.defaultView;
      doc = d;
    }
    let fn = FN;
    if (!fn) {
      try {
        fn = compile(String(A.code || ""), win);
      } catch (e) {
        throw new Error(`${e.name}: ${e.message}`); // a SyntaxError, or EvalError when the page's CSP forbids eval
      }
    }
    store.evals = store.evals || {};
    const id = "e" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    const slot = { done: false };
    store.evals[id] = slot;
    const max = A.max || 20000;
    let p;
    try {
      // The extra arguments fill the parameters run_js's inline functions add, so code compiled in the top
      // page (when a frame forbids eval) still gets the frame's self, globalThis and location.
      p = Promise.resolve(fn.call(win, win, doc, (r) => byRef(r), win, win, win.location));
    } catch (e) {
      p = Promise.reject(e);
    }
    p.then((v) => {
      try {
        const s = serialize(v, max);
        slot.json = s.length > max ? s.slice(0, max) : s;
        slot.total = s.length;
      } catch (e) {
        slot.error = "the result couldn't be turned into JSON: " + errText(e);
      }
      slot.done = true;
    }, (e) => {
      slot.error = errText(e);
      slot.done = true;
    });
    return { id };
  };

  // ---------- frame relay ----------
  // Safari's `do JavaScript` only runs in a tab's top frame, and the browser keeps the top frame out
  // of another site's frame. If page.js is running inside such a frame anyway (in our test harness,
  // which can evaluate in any frame), it answers requests the top frame posts to it: page.js in the
  // top frame sends {cmd, args} with postMessage and keeps the answer, which Python then collects.
  // The frame only takes requests from its parent or the top window that carry this session's token,
  // and the top only accepts answers from the frame window it asked. The token isn't a secret from the
  // top page (refs carry it): this keeps stray messages out, and Python only relays to frames on
  // allowed sites.
  const installRelay = () => {
    if (store.relay) return;
    store.relay = true;
    store.pending = {};
    store.results = {};
    window.addEventListener("message", (e) => {
      const d = e.data;
      if (!d || typeof d !== "object" || d.sp !== "safaripilot") return;
      if (d.kind === "req") {
        if (window === window.top || (e.source !== window.parent && e.source !== window.top)) return;
        if (d.token !== TOKEN || typeof d.cmd !== "string") return;
        let res;
        try {
          res = sp(d.cmd, d.args || {}, TOKEN);
        } catch (err) {
          res = JSON.stringify({ ok: false, error: String(err && err.message || err) });
        }
        e.source.postMessage({ sp: "safaripilot", kind: "res", id: d.id, res, url: location.href },
          e.origin && e.origin !== "null" ? e.origin : "*");
      } else if (d.kind === "hello") {
        // A frame's agent just started (no token in it: the page around the frame sees this too). Outlines
        // then ask that frame again even if it didn't answer before.
        store.live = store.live || new WeakSet();
        if (e.source) store.live.add(e.source);
      } else if (d.kind === "res") {
        const p = store.pending[d.id];
        if (!p || e.source !== p.win) return;
        delete store.pending[d.id];
        store.results[d.id] = { res: String(d.res), url: String(d.url || ""), t: Date.now() };
      }
    });
    if (window !== window.top) {
      for (const w of new Set([window.parent, window.top])) {
        try { w.postMessage({ sp: "safaripilot", kind: "hello" }, "*"); } catch (e) { /* gone */ }
      }
    }
  };

  const pageText = (root) => (root.innerText || root.textContent || "").replace(/\n{3,}/g, "\n\n").trim();

  const describe = (el) => `${roleOf(el)} ${q(nameOf(el))}`;

  // ---------- file uploads ----------
  // Python sends each file's bytes as base64 in chunks (a call's arguments are limited in size); the page
  // keeps them in store.files until "upload" makes File objects and puts them in the file input through a
  // DataTransfer, so no file picker opens. Upload buttons usually sit next to a hidden <input type=file>,
  // which is found from the button; with no input anywhere near, the files are dropped on the element.
  const FILE_SEL = "input[type=file]";
  const deepAll = (sel, root) => {
    const out = [...root.querySelectorAll(sel)];
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot) out.push(...deepAll(sel, el.shadowRoot));
      if (isFrame(el)) {
        const d = sameOriginDoc(el);
        if (d) out.push(...deepAll(sel, d));
      }
    }
    return out;
  };
  const fileInputFor = (el) => {
    if (!el) {
      const all = deepAll(FILE_SEL, document).filter((i) => !i.disabled);
      if (all.length === 1) return all[0];
      if (!all.length) throw new Error("the page has no file field. Pass the ref of the upload button or drop area");
      throw new Error(`the page has ${all.length} file fields. Pass the ref of the upload button or area for the one you mean`);
    }
    if (el.matches(FILE_SEL)) return el;
    if (el.control && el.control.matches && el.control.matches(FILE_SEL)) return el.control;
    const lab = el.closest("label");
    if (lab && lab.control && lab.control.matches(FILE_SEL)) return lab.control;
    // The nearest container with exactly one file field: the button's own upload widget.
    for (let a = el, i = 0; a && i < 6; i++) {
      const found = deepAll(FILE_SEL, a.shadowRoot || a);
      if (a.shadowRoot) found.push(...deepAll(FILE_SEL, a));
      if (found.length === 1) return found[0];
      if (found.length > 1) break;
      a = a.parentElement || (a.getRootNode() instanceof a.ownerDocument.defaultView.ShadowRoot ? a.getRootNode().host : null);
    }
    return null;
  };
  const accepts = (input, f) => {
    const acc = (input.getAttribute("accept") || "").split(",").map((x) => x.trim().toLowerCase()).filter(Boolean);
    if (!acc.length) return true;
    const name = f.name.toLowerCase(), type = (f.type || "").toLowerCase();
    return acc.some((a) => a.startsWith(".") ? name.endsWith(a)
      : a.endsWith("/*") ? type.startsWith(a.slice(0, -1)) : type === a);
  };
  const upload = (el, specs) => {
    const input = fileInputFor(el);
    const target = input || el;
    const win = target.ownerDocument.defaultView;
    const files = specs.map((f) => {
      const b64 = ((store.files || {})[f.id] || []).join("");
      if (store.files) delete store.files[f.id];
      const bin = win.atob(b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      if (bytes.length !== f.size) throw new Error(`${f.name} didn't arrive whole (${bytes.length} of ${f.size} bytes)`);
      return new win.File([bytes], f.name, { type: f.type || "", lastModified: f.mtime || Date.now() });
    });
    const dt = new win.DataTransfer();
    files.forEach((f) => dt.items.add(f));
    const names = files.map((f) => f.name).join(", ");
    if (input) {
      if (input.disabled) throw new Error(`${describe(input)} is disabled`);
      if (files.length > 1 && !input.multiple) throw new Error(`${describe(el || input)} takes one file, not ${files.length}`);
      badge(`Attaching ${names}`);
      input.files = dt.files;
      if (input.files.length !== files.length) throw new Error("the browser didn't take the files");
      fire(input, "input");
      fire(input, "change");
      const bad = files.filter((f) => !accepts(input, f)).map((f) => f.name);
      const note = bad.length ? `the field asks for ${input.getAttribute("accept")}, and ${bad.join(", ")} isn't that; check the page took it` : null;
      return { name: describe(el && el !== input ? el : input), field: describe(input), how: "input", note };
    }
    badge(`Dropping ${names}`);
    el.scrollIntoView({ block: "center", behavior: "instant" });
    const r = el.getBoundingClientRect();
    const at = { clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, dataTransfer: dt };
    const Drag = win.DragEvent || win.Event;
    for (const t of ["dragenter", "dragover", "drop"]) fire(el, t, Drag, at);
    fire(el, "dragleave", Drag, at);
    return { name: describe(el), how: "drop",
      note: "there was no file field near it, so the files were dropped on it; check the page shows them" };
  };

  // ---------- dispatch ----------
  const run = () => {
    const A = ARGS || {};
    switch (CMD) {
      case "state":
        return { url: location.href, title: document.title, ready: document.readyState,
          stop: !!store.stop, paused: !!store.paused, marker: store.marker || null,
          dialogs: store.dialogs.splice(0), focus: document.activeElement && document.activeElement !== document.body
            ? describe(document.activeElement) : null };
      case "mark":
        store.marker = A.marker;
        return {};
      case "resume":
        store.stop = false;
        store.paused = false;
        refreshBadge();
        return {};
      case "badge":
        badge(A.text, { wait: A.wait, release: A.release });
        return {};
      case "unbadge":
        unbadge();
        return {};
      case "would_warn":
        return { warn: wouldWarn(window) };
      case "discard":
        discardChanges(window);
        return {};
      case "outline": {
        const root = A.ref ? byRef(A.ref) : document.body || document.documentElement;
        const o = outline(root, { max: A.max || 400, query: A.query || null, filter: A.filter, hidden: A.hidden });
        return { url: location.href, title: document.title, ...o };
      }
      case "text": {
        const root = A.ref ? byRef(A.ref) : document.body || document.documentElement;
        const all = pageText(root);
        const off = A.offset || 0;
        return { text: all.slice(off, off + (A.max || 8000)), total: all.length };
      }
      case "target":
        return linkTarget(byRef(A.ref));
      case "describe":
        return { name: describe(byRef(A.ref)) };
      case "hit": {
        const h = hitAt(Number(A.x), Number(A.y));
        if (!h) throw new Error(`nothing at (${A.x}, ${A.y}): that's outside the page's viewport (${innerWidth}x${innerHeight} CSS pixels)`);
        if (h.frame) return { frame: h.frame, x: h.x, y: h.y, src: h.el.src || "", name: describe(h.el) };
        const c = controlAround(h.el);
        return { ref: refOf(h.el), name: describe(c), control: refOf(c), x: h.x, y: h.y, text: isTextField(editingHost(h.el)),
          ...linkTarget(h.el) };
      }
      case "click": {
        const el = byRef(A.ref);
        const name = describe(A.at ? controlAround(el) : el);
        badge(`Clicking ${name}`);
        const covered = click(el, A);
        return { name, covered };
      }
      case "hover": {
        const el = byRef(A.ref);
        const name = describe(A.at ? controlAround(el) : el);
        badge(`Hovering ${name}`);
        hover(el, A.at);
        return { name };
      }
      case "type": {
        let el = byRef(A.ref);
        if (A.focused) {
          // type_at: the field at the point, or what the click there focused.
          el = editingHost(el);
          if (!isTextField(el)) {
            const a = editingHost(deepActive(el.ownerDocument));
            if (a && isTextField(a)) el = a;
            else throw new Error(`${describe(controlAround(el))} isn't a text field, and clicking it didn't focus one`);
          }
        }
        badge(`Typing into ${describe(el)}`);
        typeInto(el, A.text, A.clear !== false);
        const note = A.submit ? submitFrom(el) : null;
        return { name: describe(el), note };
      }
      case "focus": {
        const el = focusFor(byRef(A.ref));
        badge(`Pasting into ${describe(el)}`);
        return { name: describe(el) };
      }
      case "check": {
        const el = byRef(A.ref);
        const on = el.type === "checkbox" || el.type === "radio" ? el.checked : el.getAttribute("aria-checked") === "true";
        if (on !== !!A.value) click(el, {});
        return { name: describe(el) };
      }
      case "select": {
        const el = byRef(A.ref);
        badge(`Choosing ${q(A.option)}`);
        return { name: describe(el), chosen: selectOption(el, A.option) };
      }
      case "submit": {
        const el = byRef(A.ref);
        return { note: submitFrom(el) };
      }
      case "upload_chunk":
        if (A.first || !store.files) store.files = {};
        (store.files[A.id] = store.files[A.id] || []).push(String(A.data));
        return {};
      case "upload":
        return upload(A.ref ? byRef(A.ref) : null, A.files || []);
      case "key": {
        // The focused element itself: inside shadow roots and same-origin frames, not their host.
        const target = deepActive(document) || document.body;
        badge(`Pressing ${A.keys}`);
        const parts = String(A.keys).split("+");
        const k = parts.pop();
        const mods = { ctrlKey: parts.includes("Control"), metaKey: parts.includes("Meta"),
          altKey: parts.includes("Alt"), shiftKey: parts.includes("Shift") };
        const proceed = key(target, k, mods);
        let note = null;
        if (proceed && k === "Enter" && (target.form || target.tagName === "A" || target.tagName === "BUTTON")) {
          if (target.tagName === "A" || target.tagName === "BUTTON") { target.click(); note = "activated the focused control"; }
          else if (target.form) { target.form.requestSubmit ? target.form.requestSubmit() : target.form.submit(); note = "submitted the form"; }
        } else if (proceed && k === "Tab") {
          const f = Array.from(target.getRootNode().querySelectorAll("a[href],button,input:not([type=hidden]),select,textarea,[tabindex]:not([tabindex='-1'])"))
            .filter((e) => !e.disabled && hasBox(e));
          const i = f.indexOf(target);
          const n = f[(i + (mods.shiftKey ? -1 : 1) + f.length) % f.length];
          if (n) { n.focus(); note = `focus moved to ${describe(n)}`; }
        } else if (proceed && k === " " && target !== document.body && target.click) {
          target.click();
        }
        const now = deepActive(document);
        return { note, focus: now ? describe(now) : null };
      }
      case "scroll":
        return scrollCmd(A);
      case "rect":
        if (store.host) store.host.style.visibility = "hidden";  // keep the glow and badge out of screenshots
        return { ...(A.ref ? rectOf(byRef(A.ref)) : {}), innerW: innerWidth, innerH: innerHeight,
          outerW: outerWidth, outerH: outerHeight, dpr: devicePixelRatio, screenX, screenY };
      case "nav":
        if (A.dir === "back") history.back();
        else if (A.dir === "forward") history.forward();
        else location.reload();
        return {};
      case "dialog_answer":
        store.answer = { accept: !!A.accept, text: A.text ?? null };
        return {};
      case "console": {
        const lines = store.console.filter((c) => !A.errors || c.level === "error" || c.level === "warn");
        if (A.clear) store.console = [];
        return { lines: lines.slice(-(A.limit || 50)) };
      }
      case "network": {
        const entries = performance.getEntriesByType("navigation").concat(performance.getEntriesByType("resource"));
        const f = (A.filter || "").toLowerCase();
        return { entries: entries.filter((e) => !f || e.name.toLowerCase().includes(f)).slice(-(A.limit || 50)).map((e) => ({
          url: e.name, type: e.initiatorType || e.entryType, ms: Math.round(e.duration),
          status: e.responseStatus || null, bytes: e.transferSize || null })) };
      }
      case "find_text": {
        const body = pageText(document.body || document.documentElement).toLowerCase();
        return { found: body.includes(String(A.text).toLowerCase()) };
      }
      case "captcha": {
        const sel = "iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='challenges.cloudflare.com'], .g-recaptcha, .h-captcha, #challenge-form, .cf-turnstile";
        const el = document.querySelector(sel);
        return { captcha: !!(el && hasBox(el)) };
      }
      case "eval":
        badge("Running a script");
        return evalCmd(A);
      case "eval_result": {
        const slot = (store.evals || {})[A.id];
        if (!slot) throw new Error("that script's result is gone (the page reloaded?)");
        if (!slot.done) return { pending: true };
        delete store.evals[A.id];
        return { done: true, json: slot.json ?? null, total: slot.total || 0, error: slot.error || null };
      }
      case "frame_info": {
        const fe = byFrame(A.frame);
        const r = fe.getBoundingClientRect(), cs = styleOf(fe);
        const o = frameOffset(fe.ownerDocument);
        return { src: fe.src || "", same: !!sameOriginDoc(fe),
          x: o.x + r.left + fe.clientLeft + (parseFloat(cs.paddingLeft) || 0),
          y: o.y + r.top + fe.clientTop + (parseFloat(cs.paddingTop) || 0), w: fe.clientWidth, h: fe.clientHeight };
      }
      case "relay": {
        const fe = byFrame(A.frame);
        const win = fe.contentWindow;
        if (!win) throw new Error(`frame ${A.frame} has no document`);
        const id = "m" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
        for (const box of [store.pending, store.results]) {
          for (const [k, v] of Object.entries(box)) if (Date.now() - v.t > 60000) delete box[k]; // never collected
        }
        store.pending[id] = { win, t: Date.now() };
        win.postMessage({ sp: "safaripilot", kind: "req", id, token: TOKEN, cmd: A.cmd, args: A.args || {} }, A.origin);
        return { id };
      }
      case "relay_result": {
        const out = {};
        for (const id of A.ids || []) {
          if (store.results[id]) {
            out[id] = { res: store.results[id].res, url: store.results[id].url };
            delete store.results[id];
          }
        }
        return { results: out };
      }
      default:
        throw new Error("unknown command " + CMD);
    }
  };

  try {
    installShims();
    installRelay();
    if (ARGS && ARGS._glow && !(store.host && store.host.isConnected) && CMD !== "rect") badge(ARGS._glow.text, ARGS._glow);
    if (CMD !== "unbadge") touch();
    if (store.stop && !["state", "resume", "outline", "text", "rect", "console", "network", "find_text", "captcha",
      "describe", "target", "mark", "hit", "frame_info", "relay", "relay_result", "eval_result", "unbadge",
      "would_warn", "badge"].includes(CMD)) {
      return JSON.stringify({ ok: false, stopped: true, error: "The user pressed Stop in Safari." });
    }
    return JSON.stringify({ ok: true, ...run() });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String((e && e.message) || e) });
  }
})
