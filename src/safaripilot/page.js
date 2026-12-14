// Runs inside a Safari tab through AppleScript's `do JavaScript`. Python sends this whole file on
// every call followed by `(CMD, ARGS, TOKEN)`, so nothing of ours stays on the page between calls
// except: refs (an attribute named after the session token on elements we've listed) and one small
// store object (window["__safaripilot_" + TOKEN]) holding the badge state, captured console lines and
// the answer for the page's next confirm()/prompt(). `do JavaScript` runs in the page's own world, so
// the page can see and tamper with all of it; everything read here is untrusted.
// Returns a JSON string: {ok: true, ...} or {ok: false, error}.
(function (CMD, ARGS, TOKEN) {
  "use strict";
  const ATTR = "data-sp-" + TOKEN;
  const COUNTER = ATTR + "-n";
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
  const badge = (text) => {
    let host = document.getElementById(KEY);
    if (!host) {
      host = document.createElement("div");
      host.id = KEY;
      host.style.cssText = "all:initial;position:fixed;inset:0;pointer-events:none;z-index:2147483647";
      const root = host.attachShadow({ mode: "closed" });
      root.innerHTML = `<style>
        .glow{position:fixed;inset:0;box-shadow:inset 0 0 0 3px #0a84ff,inset 0 0 28px rgba(10,132,255,.55);
          border-radius:4px;transition:opacity .4s;pointer-events:none}
        .badge{position:fixed;left:12px;bottom:12px;display:flex;gap:6px;align-items:center;pointer-events:auto;
          font:12px -apple-system,system-ui,sans-serif;color:#fff;background:rgba(20,20,24,.92);padding:6px 8px;
          border-radius:10px;box-shadow:0 4px 18px rgba(0,0,0,.3);max-width:60vw;transition:opacity .4s}
        .dot{width:8px;height:8px;border-radius:50%;background:#0a84ff;flex:none}
        .paused .dot{background:#ff9f0a}.stopped .dot{background:#ff453a}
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
    host.style.visibility = "visible";
    if (text != null) store.text = text;
    store.hideAt = Date.now() + 6000;
    refreshBadge();
    clearTimeout(store.timer);
    store.timer = setTimeout(() => refreshBadge(), 6100);
  };
  const refreshBadge = () => {
    const host = store.host;
    if (!host || !host._root) return;
    const root = host._root;
    const idle = Date.now() >= store.hideAt && !store.paused && !store.stop;
    root.querySelector(".glow").classList.toggle("hidden", idle || store.paused || store.stop);
    root.querySelector(".badge").classList.toggle("hidden", idle);
    const b = host._badge;
    b.classList.toggle("paused", !!store.paused);
    b.classList.toggle("stopped", !!store.stop);
    root.querySelector(".p").textContent = store.paused ? "Resume" : "Pause";
    root.querySelector(".p").style.display = store.stop ? "none" : "";
    root.querySelector(".s").style.display = store.stop ? "none" : "";
    root.querySelector(".t").textContent = store.stop ? "Stopped. Claude will ask you how to go on."
      : store.paused ? "Paused. Press Resume to let Claude continue." : store.text || "";
  };

  // ---------- tree helpers ----------
  const parentOf = (el) => el.assignedSlot || el.parentElement || el.getRootNode().host ||
    (el.ownerDocument !== document ? el.ownerDocument.defaultView?.frameElement : null) || null;
  const rendered = (el) => {
    try {
      if (el.checkVisibility) return el.checkVisibility({ checkVisibilityCSS: true, checkOpacity: false });
    } catch (e) { /* older Safari */ }
    const cs = getComputedStyle(el);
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
    return "clickable";
  };
  const textOf = (el) => clip(el.innerText ?? el.textContent, 120);
  const nameOf = (el) => {
    const lb = el.getAttribute("aria-labelledby");
    if (lb) {
      const root = el.getRootNode();
      const s = lb.split(/\s+/).map((id) => root.getElementById?.(id)?.innerText || "").join(" ");
      if (s.trim()) return clip(s, 120);
    }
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
    const sel = `[${ATTR}="${String(ref).replace(/[^a-z0-9]/gi, "")}"]`;
    const search = (root) => {
      const hit = root.querySelector(sel);
      if (hit) return hit;
      for (const el of root.querySelectorAll("*")) {
        if (el.shadowRoot) {
          const h = search(el.shadowRoot);
          if (h) return h;
        }
        if (el.tagName === "IFRAME" || el.tagName === "FRAME") {
          const d = sameOriginDoc(el);
          if (d) {
            const h = search(d);
            if (h) return h;
          }
        }
      }
      return null;
    };
    const el = search(document);
    if (!el) throw new Error(`ref ${ref} is gone from the page (it changed or reloaded). Call read_page or find for fresh refs.`);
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
    } else if (el.isContentEditable && !el.getAttribute("role")) {
      // name already holds its text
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

  // Walk the rendered tree and return outline lines [{depth, line}].
  const outline = (root, maxLines, query) => {
    const lines = [];
    let total = 0;
    const interactive = new Set();
    const hasInner = new Set();
    const docs = [root.ownerDocument || document];
    const scanRoots = [root];
    for (let i = 0; i < scanRoots.length; i++) {
      for (const el of scanRoots[i].querySelectorAll("*")) {
        if (el.shadowRoot) scanRoots.push(el.shadowRoot);
        if (el.tagName === "IFRAME" || el.tagName === "FRAME") {
          const d = sameOriginDoc(el);
          if (d) {
            docs.push(d);
            scanRoots.push(d.body);
          }
        }
        if (el.matches(INTERACTIVE) || /^H[1-6]$/.test(el.tagName) || el.tagName === "IMG" ||
            el.tagName === "IFRAME" || el.shadowRoot) {
          if (el.matches(INTERACTIVE)) interactive.add(el);
          for (let p = parentOf(el); p && !hasInner.has(p); p = parentOf(p)) hasInner.add(p);
        }
      }
    }
    const qx = query ? query.toLowerCase() : null;
    const emit = (depth, line) => {
      if (qx && !line.toLowerCase().includes(qx)) return;
      total++;
      if (lines.length < maxLines) lines.push("  ".repeat(depth) + line);
    };
    const children = (el) => {
      if (el.shadowRoot) return Array.from(el.shadowRoot.children);
      if (el.tagName === "SLOT") {
        const a = el.assignedElements({ flatten: true });
        return a.length ? a : Array.from(el.children);
      }
      if (el.tagName === "IFRAME" || el.tagName === "FRAME") {
        const d = sameOriginDoc(el);
        return d ? [d.body] : [];
      }
      return Array.from(el.childNodes);
    };
    const walk = (node, depth) => {
      if (node.nodeType === Node.TEXT_NODE) {
        // Loose text next to controls (text inside leaf blocks is emitted with its block).
        const t = clip(node.textContent, 300);
        if (t && node.parentElement && hasInner.has(node.parentElement)) emit(depth, `text: ${t}`);
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      const el = node;
      if (SKIP.has(el.tagName) || el.id === KEY) return;
      if (el.getAttribute("aria-hidden") === "true" && !el.contains(document.activeElement)) return;
      if (!rendered(el) && getComputedStyle(el).display !== "contents") return;
      const t = el.tagName;
      if (interactive.has(el)) {
        if (!hasBox(el) && !(t === "INPUT" && (el.type === "checkbox" || el.type === "radio"))) {
          if (!hasInner.has(el)) return;
        }
        emit(depth, controlLine(el));
        if (t === "SELECT" || !hasInner.has(el)) return;
        for (const c of children(el)) walk(c, depth + 1);
        return;
      }
      if (/^H[1-6]$/.test(t) || el.getAttribute("role") === "heading") {
        emit(depth, `heading${t[0] === "H" ? t[1] : ""} ${q(clip(el.innerText, 150))}`);
        if (hasInner.has(el)) for (const c of children(el)) walk(c, depth + 1);
        return;
      }
      if (t === "IMG") {
        const alt = (el.getAttribute("alt") || "").trim();
        if (alt && hasBox(el)) emit(depth, `img ${q(clip(alt, 100))}`);
        return;
      }
      if (t === "IFRAME" || t === "FRAME") {
        const d = sameOriginDoc(el);
        if (!d) {
          if (hasBox(el)) emit(depth, `iframe ${q(clip(el.title || el.src, 80))} (another site's frame: can't read or act inside it)`);
          return;
        }
        emit(depth, `iframe ${q(clip(el.title || el.src, 80))}:`);
        walk(d.body, depth + 1);
        return;
      }
      const role = el.getAttribute("role");
      const landmark = LANDMARKS[t] || (role && LANDMARK_ROLES.has(role) ? role : null);
      if (landmark && hasInner.has(el)) {
        const label = el.getAttribute("aria-label") || (t === "TABLE" ? el.caption?.innerText : "") || "";
        emit(depth, `${landmark}${label ? " " + q(clip(label, 60)) : ""}:`);
        for (const c of children(el)) walk(c, depth + 1);
        return;
      }
      if (!hasInner.has(el)) {
        // A leaf block: one text line.
        if (BLOCKS.has(t) || !el.children.length || role) {
          const text = clip(el.innerText, 300);
          if (text) emit(depth, `text: ${text}`);
          return;
        }
      }
      for (const c of children(el)) walk(c, depth);
    };
    walk(root, 0);
    // Collapse identical consecutive text lines (nested leaf blocks can repeat text).
    const out = [];
    for (const l of lines) if (out[out.length - 1] !== l) out.push(l);
    return { lines: out, total };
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
  const hover = (el) => {
    const { x, y } = center(el);
    for (const t of ["pointerover", "pointerenter", "mouseover", "mouseenter", "pointermove", "mousemove"]) mouse(el, t, x, y);
    return { x, y };
  };
  const click = (el, opts) => {
    const { x, y } = hover(el);
    const covered = coveredBy(el, x, y);
    const button = opts.button === "right" ? 2 : 0;
    const times = opts.double ? 2 : 1;
    for (let i = 1; i <= times; i++) {
      mouse(el, "pointerdown", x, y, { button, detail: i });
      mouse(el, "mousedown", x, y, { button, detail: i });
      if (i === 1 && el.focus) el.focus({ preventScroll: true });
      mouse(el, "pointerup", x, y, { button, detail: i });
      mouse(el, "mouseup", x, y, { button, detail: i });
      if (button === 2) mouse(el, "contextmenu", x, y, { button, detail: i });
      else mouse(el, "click", x, y, { button, detail: i });
    }
    if (opts.double) mouse(el, "dblclick", x, y, { detail: 2 });
    return covered;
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

  const linkTarget = (el) => {
    const a = el.closest?.("a[href]");
    const out = {};
    if (a) out.href = a.href;
    const btn = el.closest?.("button, input[type=submit], input[type=image]");
    if (btn && btn.form && (btn.type === "submit" || btn.type === "image")) out.form = btn.formAction || btn.form.action;
    if (el.form && (el.tagName === "INPUT" || el.tagName === "SELECT")) out.form = el.form.action;
    return out;
  };

  const rectOf = (el) => {
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const r = el.getBoundingClientRect();
    return { x: r.left, y: r.top, w: r.width, h: r.height };
  };

  const pageText = (root) => (root.innerText || root.textContent || "").replace(/\n{3,}/g, "\n\n").trim();

  const describe = (el) => `${roleOf(el)} ${q(nameOf(el))}`;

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
        badge(A.text);
        return {};
      case "outline": {
        const root = A.ref ? byRef(A.ref) : document.body || document.documentElement;
        const o = outline(root, A.max || 400, A.query || null);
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
      case "click": {
        const el = byRef(A.ref);
        const name = describe(el);
        badge(`Clicking ${name}`);
        const covered = click(el, A);
        return { name, covered };
      }
      case "hover": {
        const el = byRef(A.ref);
        badge(`Hovering ${describe(el)}`);
        hover(el);
        return { name: describe(el) };
      }
      case "type": {
        const el = byRef(A.ref);
        badge(`Typing into ${describe(el)}`);
        typeInto(el, A.text, A.clear !== false);
        const note = A.submit ? submitFrom(el) : null;
        return { name: describe(el), note };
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
      case "key": {
        const target = document.activeElement || document.body;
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
          const f = Array.from(document.querySelectorAll("a[href],button,input:not([type=hidden]),select,textarea,[tabindex]:not([tabindex='-1'])"))
            .filter((e) => !e.disabled && hasBox(e));
          const i = f.indexOf(target);
          const n = f[(i + (mods.shiftKey ? -1 : 1) + f.length) % f.length];
          if (n) { n.focus(); note = `focus moved to ${describe(n)}`; }
        } else if (proceed && k === " " && target !== document.body && target.click) {
          target.click();
        }
        return { note, focus: document.activeElement ? describe(document.activeElement) : null };
      }
      case "scroll": {
        if (A.ref) {
          const el = byRef(A.ref);
          if (A.dy || A.dx) el.scrollBy({ left: A.dx || 0, top: A.dy || 0, behavior: "instant" });
          else el.scrollIntoView({ block: "center", behavior: "instant" });
        } else if (A.to === "top") window.scrollTo(0, 0);
        else if (A.to === "bottom") window.scrollTo(0, document.documentElement.scrollHeight);
        else window.scrollBy({ left: A.dx || 0, top: A.dy || 0, behavior: "instant" });
        return { y: Math.round(window.scrollY), height: document.documentElement.scrollHeight, view: innerHeight };
      }
      case "rect":
        if (store.host) store.host.style.visibility = "hidden";  // keep the glow and badge out of screenshots
        return { ...(A.ref ? rectOf(byRef(A.ref)) : {}), innerW: innerWidth, innerH: innerHeight,
          outerW: outerWidth, outerH: outerHeight, dpr: devicePixelRatio };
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
      default:
        throw new Error("unknown command " + CMD);
    }
  };

  try {
    installShims();
    if (store.stop && !["state", "resume", "outline", "text", "rect", "console", "network", "find_text", "captcha",
      "describe", "target", "mark"].includes(CMD)) {
      return JSON.stringify({ ok: false, stopped: true, error: "The user pressed Stop in Safari." });
    }
    return JSON.stringify({ ok: true, ...run() });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String((e && e.message) || e) });
  }
})
