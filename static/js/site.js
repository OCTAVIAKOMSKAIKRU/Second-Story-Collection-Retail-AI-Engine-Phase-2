/* Second Story Collective: cart, checkout and the shop assistant.
   The cart holds item ids only; prices and availability always come from the server.
   Text from the server or the shopper is inserted with textContent, never as HTML. */
(function () {
  "use strict";
  var CART_KEY = "ss_cart";
  var LAST_ORDER_KEY = "ss_last_order";
  var SAVED_KEY = "ss_saved";  // saved pieces: item ids only, on this browser
  var MAX_SAVED = 50;  // this tab's latest order, so "back" after checkout doesn't look lost
  var body = document.body;
  var frame = body.getAttribute("data-frame") || "01_Home";
  var productId = body.getAttribute("data-product-id");

  // ---- small helpers ----------------------------------------------------------------------
  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") node.textContent = attrs[k];
      else if (k === "className") node.className = attrs[k];
      else node.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { if (c) node.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return node;
  }
  function rand(n) { return "R" + Number(n).toLocaleString("en-ZA"); }
  function post(url, data) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data), credentials: "same-origin" })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, status: r.status, body: j }; }); });
  }
  // ---- sign-in link: the token arrives after "#", so it never reaches a server log ------------
  (function () {
    var input = document.querySelector("[data-link-token]");
    if (!input || input.value) return;  // not the confirm page, or an older "?t=" link
    var m = /[#&]t=([A-Za-z0-9_-]{20,100})/.exec(window.location.hash);
    if (m) {
      input.value = m[1];
      // Drop the token from the address bar and history, so it can't be bookmarked or shared by accident.
      try { history.replaceState(null, "", window.location.pathname); } catch (e) { /* old browser: fine */ }
    } else {
      var missing = document.querySelector("[data-link-missing]");
      var form = document.querySelector("[data-link-form]");
      if (missing) missing.hidden = false;
      if (form) form.hidden = true;
    }
  })();

  function track(type, itemId) { post("/api/events", { event_type: type, frame: frame, item_id: itemId || null }).catch(function () {}); }

  // ---- cart storage -----------------------------------------------------------------------
  function readCart() {
    try { var c = JSON.parse(localStorage.getItem(CART_KEY) || "[]"); return Array.isArray(c) ? c.filter(function (x) { return typeof x === "string"; }) : []; }
    catch (e) { return []; }
  }
  function writeCart(ids) {
    localStorage.setItem(CART_KEY, JSON.stringify(ids.filter(function (v, i, a) { return a.indexOf(v) === i; })));
    updateCount();
  }
  function updateCount() {
    var n = readCart().length;
    document.querySelectorAll("[data-cart-count]").forEach(function (node) { node.textContent = String(n); });
  }
  updateCount();

  document.querySelectorAll("[data-add-to-cart]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var id = btn.getAttribute("data-add-to-cart");
      var cart = readCart();
      if (cart.indexOf(id) === -1) { cart.push(id); writeCart(cart); track("add_to_cart", id); }
      var note = document.querySelector("[data-added-note]");
      if (note) note.hidden = false;
      btn.textContent = "In your cart";
    });
  });

  // ---- saved pieces ("Your pieces") ---------------------------------------------------------
  function readSaved() {
    try { var c = JSON.parse(localStorage.getItem(SAVED_KEY) || "[]"); return Array.isArray(c) ? c.filter(function (x) { return typeof x === "string"; }) : []; }
    catch (e) { return []; }
  }
  function writeSaved(ids) {
    try { localStorage.setItem(SAVED_KEY, JSON.stringify(ids.filter(function (v, i, a) { return a.indexOf(v) === i; }).slice(-MAX_SAVED))); }
    catch (e) { /* storage off: saving just doesn't persist */ }
    updateSavedCount();
  }
  function updateSavedCount() {
    var n = readSaved().length;
    document.querySelectorAll("[data-saved-count]").forEach(function (node) { node.textContent = String(n); node.hidden = n === 0; });
    document.querySelectorAll("[data-saved-count-inline]").forEach(function (node) { node.textContent = String(n); });
  }
  updateSavedCount();
  function setSaveButton(btn, saved) {
    btn.setAttribute("aria-pressed", saved ? "true" : "false");
    var label = btn.querySelector("[data-save-label]");
    if (label) label.textContent = saved ? "Saved" : "Save";
  }
  document.querySelectorAll("[data-save-item]").forEach(function (btn) {
    var id = btn.getAttribute("data-save-item");
    setSaveButton(btn, readSaved().indexOf(id) !== -1);
    btn.addEventListener("click", function () {
      var saved = readSaved(), at = saved.indexOf(id);
      if (at === -1) { saved.push(id); track("save_item", id); } else { saved.splice(at, 1); track("unsave_item", id); }
      writeSaved(saved);
      setSaveButton(btn, at === -1);
      btn.classList.remove("is-popping"); void btn.offsetWidth; if (at === -1) btn.classList.add("is-popping");
    });
  });

  function lastOrder() {
    try { var id = sessionStorage.getItem(LAST_ORDER_KEY) || ""; return /^SS-[0-9A-F]{12}$/.test(id) ? id : null; }
    catch (e) { return null; }
  }

  // ---- cart page --------------------------------------------------------------------------
  function renderLines(container, quote, removable) {
    container.textContent = "";
    if (quote.unavailable.length) {
      container.appendChild(el("p", { className: "unavailable-note", text:
        quote.unavailable.length === 1 ? "One piece in your cart has just been ordered by someone else and was removed."
                                       : quote.unavailable.length + " pieces in your cart were just ordered by someone else and were removed." }));
      writeCart(readCart().filter(function (id) { return quote.unavailable.indexOf(id) === -1; }));
    }
    if (!quote.lines.length) {
      var placed = lastOrder();
      container.appendChild(placed
        ? el("p", { className: "order-placed-note" }, ["Your order " + placed + " is placed, and your cart was emptied. ",
            el("a", { href: "/order/" + encodeURIComponent(placed), text: "View your order" }), " · ",
            el("a", { href: "/shop", text: "Keep browsing" })])
        : el("p", { className: "empty" }, ["Your cart is empty. ", el("a", { href: "/shop", text: "Browse the collection" })]));
      return false;
    }
    var rows = quote.lines.map(function (l) {
      var title = el("td", {}, [el("a", { href: "/item/" + encodeURIComponent(l.item_id), text: l.title }),
                               el("span", { className: "line-sub", text: "Grade " + l.grade + " · one of a kind" })]);
      if (removable) {
        var rm = el("button", { type: "button", className: "link-button", text: "Remove" });
        rm.addEventListener("click", function () {
          writeCart(readCart().filter(function (id) { return id !== l.item_id; }));
          track("remove_from_cart", l.item_id);
          loadCart();
        });
        title.appendChild(rm);
      }
      return el("tr", {}, [title, el("td", { className: "num", text: rand(l.price_zar) })]);
    });
    rows.push(el("tr", {}, [el("td", { text: "Subtotal" }), el("td", { className: "num", text: rand(quote.subtotal) })]));
    if (quote.delivery_id) {
      rows.push(el("tr", {}, [el("td", { text: "Delivery" }), el("td", { className: "num", text: quote.delivery_fee ? rand(quote.delivery_fee) : "Free" })]));
      rows.push(el("tr", { className: "total" }, [el("td", { text: "Total" }), el("td", { className: "num", text: rand(quote.total) })]));
    }
    container.appendChild(el("table", { className: "lines" }, [el("tbody", {}, rows)]));
    return true;
  }

  var cartView = document.querySelector("[data-cart-view]");
  function loadCart() {
    if (!cartView) return;
    post("/api/cart/quote", { items: readCart() }).then(function (r) {
      var hasItems = renderLines(cartView, r.body, true);
      if (hasItems) {
        var range = cartView.getAttribute("data-delivery-range");
        cartView.appendChild(el("p", { className: "cart-delivery", text: range ? "Delivery: " + range + ". You choose at checkout." : "Delivery is chosen at checkout." }));
        cartView.appendChild(el("a", { className: "button button-wide", href: "/checkout", text: "Checkout · " + rand(r.body.subtotal) + " + delivery" }));
      }
    }).catch(function () { cartView.textContent = "We couldn't load your cart. Please refresh the page."; });
  }
  loadCart();

  // ---- checkout ---------------------------------------------------------------------------
  var form = document.querySelector("[data-checkout-form]");
  var summary = document.querySelector("[data-checkout-summary]");
  var placeLabel = "Place order";
  function selectedDelivery() { var r = form && form.querySelector("input[name=delivery_id]:checked"); return r ? r.value : null; }
  function loadSummary() {
    if (!summary) return;
    post("/api/cart/quote", { items: readCart(), delivery_id: selectedDelivery() }).then(function (r) {
      var hasItems = renderLines(summary, r.body, false);
      form.hidden = !hasItems;
      var place = form.querySelector("[data-place-order]");
      placeLabel = hasItems && r.body.delivery_id ? "Place order · " + rand(r.body.total) : "Place order";
      if (!place.disabled) place.textContent = placeLabel;
    });
  }
  if (form) {
    loadSummary();
    track("checkout_started");
    form.querySelectorAll("input[name=delivery_id]").forEach(function (r) { r.addEventListener("change", loadSummary); });
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var err = form.querySelector("[data-form-error]");
      var btn = form.querySelector("[data-place-order]");
      form.querySelectorAll("[aria-invalid]").forEach(function (n) { n.removeAttribute("aria-invalid"); });
      err.hidden = true;
      btn.disabled = true; btn.textContent = "Placing order…";
      post("/api/orders", {
        items: readCart(), delivery_id: selectedDelivery(),
        name: form.elements.name.value, email: form.elements.email.value, phone: form.elements.phone.value,
        consent: form.elements.consent.checked
      }).then(function (r) {
        if (r.ok && r.body.status === "success") {
          try { sessionStorage.setItem(LAST_ORDER_KEY, r.body.order_id); } catch (e) { /* storage off: fine */ }
          writeCart([]);
          window.location.assign("/order/" + encodeURIComponent(r.body.order_id));
          return;
        }
        err.textContent = r.body.message || "Something went wrong. Please try again.";
        err.hidden = false;
        var field = r.body.field && form.elements[r.body.field];
        if (field && field.setAttribute) { field.setAttribute("aria-invalid", "true"); field.focus(); }
        if (r.status === 409) loadSummary();
      }).catch(function () {
        err.textContent = "We couldn't reach the shop. Your cart is safe; please try again.";
        err.hidden = false;
      }).then(function () { btn.disabled = false; btn.textContent = placeLabel; });
    });
  }

  // Back/forward can restore a page from the browser's cache exactly as it was left, with a cart that has
  // since been ordered. Re-read the cart so the page shows the truth (and the order just placed).
  window.addEventListener("pageshow", function (e) {
    if (!e.persisted) return;
    loadCart();
    if (form) loadSummary();
  });

  // ---- pay for an order ------------------------------------------------------------------
  // The server creates the payment with the provider and answers with the provider's https page.
  var pay = document.querySelector("[data-pay]");
  if (pay) {
    var payErr = pay.querySelector("[data-pay-error]");
    pay.querySelectorAll("[data-provider]").forEach(function (b) {
      b.addEventListener("click", function () {
        var buttons = pay.querySelectorAll("[data-provider]");
        buttons.forEach(function (x) { x.disabled = true; });
        payErr.hidden = true;
        post("/api/orders/" + encodeURIComponent(pay.getAttribute("data-order-id")) + "/pay",
             { provider: b.getAttribute("data-provider") }).then(function (r) {
          var url = r.body && r.body.redirect_url;
          if (r.ok && url && (/^https:\/\//.test(url) || /^\/pay\/demo\//.test(url))) { window.location.assign(url); return; }
          payErr.textContent = (r.body && r.body.message) || "We couldn't start the payment. Please try again.";
          payErr.hidden = false;
          buttons.forEach(function (x) { x.disabled = false; });
        }).catch(function () {
          payErr.textContent = "We couldn't reach the shop. Please try again.";
          payErr.hidden = false;
          buttons.forEach(function (x) { x.disabled = false; });
        });
      });
    });
  }

  // ---- WhatsApp: which point in the journey brought someone to a conversation ---------------
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("[data-wa]");
    if (a) post("/api/events", { event_type: "whatsapp_opened", frame: frame, item_id: productId || null,
                                 reason: a.getAttribute("data-wa") }).catch(function () {});
  });

  // ---- motion preferences -----------------------------------------------------------------
  var CALM = window.matchMedia && (window.matchMedia("(prefers-reduced-motion: reduce)").matches ||
             !!(navigator.connection && navigator.connection.saveData));

  // ---- scroll reveal: only for what starts below the fold, so nothing visible ever blinks --
  if (!CALM && "IntersectionObserver" in window) {
    var reveal = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting) { e.target.classList.add("is-revealed"); reveal.unobserve(e.target); }
      });
    }, { rootMargin: "0px 0px -8% 0px" });
    document.querySelectorAll("[data-reveal-group]").forEach(function (group) {
      Array.prototype.forEach.call(group.children, function (child, n) {
        if (child.getBoundingClientRect().top < window.innerHeight) return;
        child.classList.add("reveal");
        child.style.setProperty("--reveal-delay", (n % 6) * 70 + "ms");
        reveal.observe(child);
      });
    });
  }

  // ---- landing page: how a piece reaches you ------------------------------------------------
  var journey = document.querySelector("[data-journey]");
  if (journey) {
    var steps = journey.querySelectorAll("[data-step]");
    var panels = journey.querySelectorAll("[data-panel]");
    var playBtn = journey.querySelector("[data-journey-toggle]");
    var STEP_MS = 3400, current = 0, timer = null, playing = !CALM, inView = false, held = false;
    var fill = journey.querySelector(".flow-fill"), track = journey.querySelector(".flow-track"), glide = null;
    // The progress line never stops while playing: it settles on the current step, then
    // creeps linearly towards the next one for the rest of the step, so the hand-off is seamless.
    function setFill(value, ms, ease) {
      journey.style.setProperty("--flow-dur", ms + "ms");
      journey.style.setProperty("--flow-ease", ease || "cubic-bezier(.2,.7,.2,1)");
      journey.style.setProperty("--flow-progress", String(value));
    }
    function freezeFill() {
      cancelAnimationFrame(glide);
      if (fill && track && track.offsetWidth) setFill(fill.offsetWidth / track.offsetWidth, 0);
    }
    journey.classList.add("is-live");
    function show(n) {
      current = (n + steps.length) % steps.length;
      steps.forEach(function (s, i) {
        s.classList.toggle("is-current", i === current);
        s.classList.toggle("is-done", i < current);
        var b = s.querySelector("button");
        if (i === current) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
      });
      panels.forEach(function (p, i) {
        p.hidden = i !== current;
        if (i === current) { p.classList.remove("is-playing"); void p.offsetWidth; p.classList.add("is-playing"); }
      });
      setFill(current / (steps.length - 1), 450);
    }
    function schedule() {
      clearTimeout(timer);
      var last = steps.length - 1;
      if (!playing) { cancelAnimationFrame(glide); setFill(current / last, 450); return; }  // paused: settle on the step
      if (!inView || held) { freezeFill(); return; }  // held: stop the line exactly where it is
      timer = setTimeout(function () { show(current + 1); schedule(); }, STEP_MS);
      if (current < last) {
        cancelAnimationFrame(glide);
        glide = requestAnimationFrame(function () {
          glide = requestAnimationFrame(function () { setFill((current + 1) / last, STEP_MS - 450, "linear"); });
        });
      }
    }
    function setPlaying(on) {
      playing = on;
      playBtn.textContent = on ? "Pause" : "Play";
      playBtn.setAttribute("aria-pressed", String(!on));
      journey.classList.toggle("is-paused", !on);
      schedule();
    }
    playBtn.hidden = CALM;  // with reduced motion nothing moves on its own, so there is nothing to pause
    playBtn.addEventListener("click", function () { setPlaying(!playing); });
    journey.querySelectorAll("[data-journey-go]").forEach(function (b) {
      b.addEventListener("click", function () { show(Number(b.getAttribute("data-journey-go"))); if (playing) setPlaying(false); });
    });
    // Hovering or tabbing into the section holds the current step; leaving lets it carry on.
    journey.addEventListener("mouseenter", function () { held = true; schedule(); });
    journey.addEventListener("mouseleave", function () { held = false; schedule(); });
    journey.addEventListener("focusin", function () { held = true; schedule(); });
    journey.addEventListener("focusout", function (e) { if (!journey.contains(e.relatedTarget)) { held = false; schedule(); } });
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (entries) { inView = entries[0].isIntersecting; schedule(); }, { threshold: 0.35 }).observe(journey);
    } else { inView = true; }
    show(0);
    setPlaying(playing);
  }

  // ---- "Your pieces": saved pieces, with the next step for each ---------------------------------
  var savedView = document.querySelector("[data-saved-view]");
  var addAll = document.querySelector("[data-add-all]");
  var profileCart = document.querySelector("[data-profile-cart]");
  function renderProfileCart() {
    if (!profileCart) return;
    var n = readCart().length;
    profileCart.textContent = "";
    profileCart.hidden = n === 0;
    if (n) profileCart.appendChild(el("span", {}, [n + (n === 1 ? " piece is" : " pieces are") + " waiting in your cart. ",
      el("a", { className: "button", href: "/checkout", text: "Go to checkout" })]));
  }
  function leave(card, then) {
    if (CALM) { then(); return; }
    card.style.setProperty("--h", card.offsetHeight + "px");
    card.classList.add("is-leaving");
    var done = false;
    function finish() { if (!done) { done = true; then(); } }
    card.addEventListener("transitionend", finish);
    setTimeout(finish, 450);
  }
  function savedCard(item, n) {
    var inCart = readCart().indexOf(item.id) !== -1;
    var url = "/item/" + encodeURIComponent(item.id);
    var action;
    if (item.your_order) {
      action = el("p", { className: "saved-status is-yours" }, ["In your order " + item.your_order + ". ",
        el("a", { href: "/order/" + encodeURIComponent(item.your_order), text: "View order" })]);
    } else if (item.availability === "available" && inCart) {
      action = el("a", { className: "button button-quiet", href: "/checkout", text: "In your cart · Checkout" });
    } else if (item.availability === "available") {
      action = el("button", { className: "button", type: "button", text: "Add to cart · " + rand(item.price_zar) });
      action.addEventListener("click", function () {
        var cart = readCart();
        if (cart.indexOf(item.id) === -1) { cart.push(item.id); writeCart(cart); track("add_to_cart", item.id); }
        loadSaved(false);
      });
    } else if (item.availability === "reserved") {
      action = el("p", { className: "saved-status", text: "Reserved by someone else. If their order is cancelled, it comes back here." });
    } else {
      action = el("a", { className: "saved-status", href: "/shop?category=" + encodeURIComponent(item.category),
                         text: "Sold. See more " + item.category.toLowerCase() });
    }
    var remove = el("button", { className: "saved-remove", type: "button", "aria-label": "Remove " + item.title + " from saved" }, ["×"]);
    var card = el("article", { className: "saved-card is-" + (item.your_order ? "yours" : item.availability) }, [
      el("a", { className: "saved-art", href: url, "aria-hidden": "true", tabindex: "-1" }, [el("span", { text: item.category })]),
      el("div", { className: "saved-body" }, [
        el("h3", {}, [el("a", { href: url, text: item.title })]),
        el("p", { className: "saved-meta" }, [el("span", { className: "grade grade-" + item.grade.toLowerCase(), text: "Grade " + item.grade + " · " + item.grade_label }),
                                               el("span", { className: "price", text: rand(item.price_zar) })]),
        action
      ]),
      remove
    ]);
    remove.addEventListener("click", function () {
      writeSaved(readSaved().filter(function (x) { return x !== item.id; }));
      track("unsave_item", item.id);
      leave(card, function () { loadSaved(false); });
    });
    if (!CALM) { card.classList.add("is-entering"); card.style.setProperty("--i", String(n)); }
    return card;
  }
  function loadSaved(animate) {
    if (!savedView) return;
    renderProfileCart();
    var ids = readSaved();
    if (!ids.length) { showSaved([], animate); return; }
    post("/api/items", { items: ids }).then(function (r) {
      var items = (r.body && r.body.items) || [];
      if (items.length !== ids.length) writeSaved(items.map(function (i) { return i.id; }));  // drop pieces no longer listed
      showSaved(items, animate);
    }).catch(function () { savedView.textContent = "We couldn't load your saved pieces. Please refresh the page."; });
  }
  function showSaved(items, animate) {
    savedView.textContent = "";
    // Available first (what you can still buy), newest save first within each group.
    var order = { available: 0, yours: 1, reserved: 2, sold: 3 };
    function rank(i) { return order[i.your_order ? "yours" : i.availability]; }
    items = items.slice().reverse().sort(function (a, b) { return rank(a) - rank(b); });
    if (!items.length) {
      savedView.appendChild(el("p", { className: "empty" }, ["Nothing saved yet. Tap Save on any piece to keep it here. ",
        el("a", { href: "/shop", text: "Browse the collection" })]));
    }
    items.forEach(function (item, n) {
      var card = savedCard(item, n);
      if (!animate) card.classList.remove("is-entering");
      savedView.appendChild(card);
    });
    var cart = readCart();
    var buyable = items.filter(function (i) { return i.availability === "available" && cart.indexOf(i.id) === -1; });
    if (addAll) {
      addAll.hidden = buyable.length < 2;
      var sum = buyable.reduce(function (t, i) { return t + i.price_zar; }, 0);
      addAll.textContent = "Add all " + buyable.length + " to cart · " + rand(sum);
      addAll.onclick = function () {
        var c = readCart();
        buyable.forEach(function (i) { if (c.indexOf(i.id) === -1) { c.push(i.id); track("add_to_cart", i.id); } });
        writeCart(c);
        loadSaved(false);
      };
    }
  }
  loadSaved(true);
  window.addEventListener("pageshow", function (e) { if (e.persisted) { updateSavedCount(); loadSaved(false); } });

  // ---- the launcher flips to its light form over dark sections, so it never sinks into them --
  var launcher = document.querySelector("[data-assistant]");
  var darks = document.querySelectorAll("[data-surface='dark']");
  if (launcher && darks.length) {
    var ticking = false;
    var checkSurface = function () {
      ticking = false;
      var btn = launcher.querySelector("[data-assistant-toggle]");
      var r = (btn && btn.offsetParent ? btn : launcher).getBoundingClientRect();
      var y = r.top + r.height / 2, onDark = false;
      darks.forEach(function (d) { var b = d.getBoundingClientRect(); if (y >= b.top && y <= b.bottom) onDark = true; });
      launcher.classList.toggle("on-dark", onDark);
    };
    var queue = function () { if (!ticking) { ticking = true; requestAnimationFrame(checkSurface); } };
    window.addEventListener("scroll", queue, { passive: true });
    window.addEventListener("resize", queue);
    checkSurface();
  }

  // ---- assistant --------------------------------------------------------------------------
  var toggle = document.querySelector("[data-assistant-toggle]");
  var panel = document.getElementById("assistant-panel");
  var log = document.querySelector("[data-assistant-log]");
  var askForm = document.querySelector("[data-assistant-form]");
  var typing = document.querySelector("[data-assistant-typing]");
  var suggest = document.querySelector("[data-assistant-suggest]");
  var CHAT_KEY = "ss_chat";   // this tab only, cleared when it closes; never sent anywhere
  var SOURCE_LABELS = { "fact:delivery": "Delivery options", "fact:collection": "Collection", "fact:grading": "Grading",
    "fact:warranty": "Warranty", "fact:payment": "Payment", "fact:returns": "Returns", "fact:one_of_a_kind": "One of a kind" };

  function readChat() {
    try { var c = JSON.parse(sessionStorage.getItem(CHAT_KEY) || "[]"); return Array.isArray(c) ? c : []; } catch (e) { return []; }
  }
  function saveChat(entry) {
    try { var c = readChat(); c.push(entry); sessionStorage.setItem(CHAT_KEY, JSON.stringify(c.slice(-30))); } catch (e) { /* storage off: fine */ }
  }
  // A server-built WhatsApp link (with the shopper's question already typed) is the only link a reply can carry.
  var WA_URL = /^https:\/\/wa\.me\/\d{11}(\?text=[A-Za-z0-9%._~-]*)?$/;
  function linkify(text) {
    // Only https://wa.me links (the handoff) become links; everything else stays plain text.
    var parts = String(text).split(/(https:\/\/wa\.me\/\d+)/);
    return parts.map(function (p) {
      return /^https:\/\/wa\.me\/\d+$/.test(p) ? el("a", { href: p, target: "_blank", rel: "noopener", className: "msg-handoff-link", text: "WhatsApp us" }) : p;
    });
  }
  function sourceChip(s) {
    var label = SOURCE_LABELS[s] || (s.indexOf("item:") === 0 ? "Listing" : s);
    var href = s.indexOf("fact:") === 0 ? "/policies#" + encodeURIComponent(s.slice(5))
             : s.indexOf("item:") === 0 ? "/item/" + encodeURIComponent(s.slice(5)) : null;
    return href ? el("a", { className: "msg-chip", href: href, text: label }) : el("span", { className: "msg-chip", text: label });
  }
  function render(entry, animate) {
    var who = entry.who, extra = entry.extra || {};
    var li = el("li", { className: "msg msg-" + who + (extra.handoff ? " is-handoff" : "") + (animate && !CALM ? " is-new" : "") });
    if (who === "bot" && extra.handoff) li.appendChild(el("span", { className: "msg-flag", text: "Passing you to a person" }));
    var wa = who === "bot" && extra.handoff && WA_URL.test(extra.whatsapp || "") ? extra.whatsapp : null;
    var text = wa ? String(entry.text).replace(/\s*https:\/\/wa\.me\/\d+\s*$/, "") : entry.text;
    var textNode = el("p", { className: "msg-text" }, who === "bot" ? linkify(text) : [text]);
    li.appendChild(textNode);
    if (who === "bot" && extra.lang_label && extra.reply_en) {
      // Translated replies say so, and the English original (what our records say) is one tap away.
      var showing = false;
      var swap = el("button", { type: "button", className: "msg-lang-toggle", text: "Show English" });
      swap.addEventListener("click", function () {
        showing = !showing;
        textNode.textContent = "";
        (showing ? linkify(extra.reply_en.replace(/\s*https:\/\/wa\.me\/\d+\s*$/, "")) : linkify(text)).forEach(function (n) {
          textNode.appendChild(typeof n === "string" ? document.createTextNode(n) : n);
        });
        swap.textContent = showing ? "Show " + extra.lang_label : "Show English";
      });
      li.appendChild(el("p", { className: "msg-lang" }, [el("span", { text: "Translated into " + extra.lang_label + " by Botlhale AI" }), swap]));
    }
    if (wa) {
      li.appendChild(el("a", { href: wa, target: "_blank", rel: "noopener", className: "msg-handoff-link", "data-wa": "handoff",
                               text: "Continue on WhatsApp" }));
      li.appendChild(el("span", { className: "msg-handoff-note", text: "Your question is already typed in; you choose whether to send it." }));
    }
    if (extra.items && extra.items.length) {
      li.appendChild(el("ul", { className: "msg-items" }, extra.items.map(function (i) {
        return el("li", {}, [el("a", { className: "msg-item", href: "/item/" + encodeURIComponent(i.id) }, [
          el("span", { className: "msg-item-title", text: i.title }),
          el("span", { className: "msg-item-meta", text: "Grade " + i.grade + (i.grade_label ? " · " + i.grade_label : "") + " · " + rand(i.price_zar) })
        ])]);
      })));
    }
    if (extra.sources && extra.sources.length) {
      li.appendChild(el("p", { className: "msg-sources" }, [el("span", { text: "Based on" })].concat(extra.sources.map(sourceChip))));
    }
    log.appendChild(li);
    log.scrollTop = log.scrollHeight;
  }
  function say(who, text, extra) {
    var entry = { who: who, text: String(text), extra: extra ? { handoff: !!extra.handoff, items: extra.items || [], sources: extra.sources || [],
                                                                 whatsapp: extra.whatsapp || null,
                                                                 lang_label: extra.lang_label || null, reply_en: extra.reply_en || null } : null };
    saveChat(entry);
    render(entry, true);
  }
  function busy(on) {
    typing.hidden = !on;
    log.setAttribute("aria-busy", String(on));
    askForm.querySelector("button").disabled = on;
    if (on) log.scrollTop = log.scrollHeight;
  }
  function ask(q) {
    q = String(q || "").trim();
    if (!q) return;
    say("user", q);
    busy(true);
    post("/chat", { message: q, frame: frame, product_id: productId || null }).then(function (r) {
      if (!r.ok) {
        // 429 (asking too fast) and 413 (too long) carry a message written for the shopper.
        var known = (r.status === 429 || r.status === 413) && r.body && r.body.message;
        say("bot", known ? String(r.body.message) : "Sorry, I couldn't answer that just now.");
        return;
      }
      say("bot", r.body.reply, r.body);
    }).catch(function () { say("bot", "I couldn't reach the shop. Please try again."); })
      .then(function () { busy(false); });
  }
  function setOpen(open) {
    toggle.setAttribute("aria-expanded", String(open));
    panel.hidden = !open;
    document.body.classList.toggle("assistant-open", open);
    if (open) {
      if (!log.children.length) {
        var past = readChat();
        if (past.length) past.forEach(function (e) { render(e, false); });
        else say("bot", productId ? "Ask me anything about this piece: its condition, size or delivery." : "Hello! Ask me about a piece, how we grade, or delivery.");
      }
      if (!CALM) { panel.classList.remove("is-opening"); void panel.offsetWidth; panel.classList.add("is-opening"); }
      askForm.elements.message.focus();
    } else {
      toggle.focus();
    }
  }
  if (toggle && panel) {
    toggle.addEventListener("click", function () { setOpen(toggle.getAttribute("aria-expanded") !== "true"); });
    document.querySelectorAll("[data-assistant-open]").forEach(function (b) {
      b.addEventListener("click", function () { setOpen(true); });
    });
    panel.querySelector("[data-assistant-close]").addEventListener("click", function () { setOpen(false); });
    panel.querySelector("[data-assistant-clear]").addEventListener("click", function () {
      try { sessionStorage.removeItem(CHAT_KEY); } catch (e) { /* fine */ }
      log.textContent = "";
      say("bot", productId ? "Fresh start. What would you like to know about this piece?" : "Fresh start. What would you like to know?");
      askForm.elements.message.focus();
    });
    panel.addEventListener("keydown", function (e) { if (e.key === "Escape") setOpen(false); });
    suggest.querySelectorAll("[data-ask]").forEach(function (b) {
      b.addEventListener("click", function () { ask(b.getAttribute("data-ask")); });
    });
    askForm.addEventListener("submit", function (e) {
      e.preventDefault();
      var input = askForm.elements.message;
      var q = input.value;
      input.value = "";
      ask(q);
    });
  }
})();
