/* Second Story Collective: cart, checkout and the shop assistant.
   The cart holds item ids only; prices and availability always come from the server.
   Text from the server or the shopper is inserted with textContent, never as HTML. */
(function () {
  "use strict";
  var CART_KEY = "ss_cart";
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
      container.appendChild(el("p", { className: "empty" }, ["Your cart is empty. ", el("a", { href: "/shop", text: "Browse the collection" })]));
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
        cartView.appendChild(el("p", { text: "Delivery is chosen at checkout." }));
        cartView.appendChild(el("a", { className: "button", href: "/checkout", text: "Checkout" }));
      }
    }).catch(function () { cartView.textContent = "We couldn't load your cart. Please refresh the page."; });
  }
  loadCart();

  // ---- checkout ---------------------------------------------------------------------------
  var form = document.querySelector("[data-checkout-form]");
  var summary = document.querySelector("[data-checkout-summary]");
  function selectedDelivery() { var r = form && form.querySelector("input[name=delivery_id]:checked"); return r ? r.value : null; }
  function loadSummary() {
    if (!summary) return;
    post("/api/cart/quote", { items: readCart(), delivery_id: selectedDelivery() }).then(function (r) {
      var hasItems = renderLines(summary, r.body, false);
      form.hidden = !hasItems;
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
      }).then(function () { btn.disabled = false; btn.textContent = "Place order"; });
    });
  }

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

  // ---- assistant --------------------------------------------------------------------------
  var toggle = document.querySelector("[data-assistant-toggle]");
  var panel = document.getElementById("assistant-panel");
  var log = document.querySelector("[data-assistant-log]");
  var askForm = document.querySelector("[data-assistant-form]");
  var SOURCE_LABELS = { "fact:delivery": "Delivery options", "fact:collection": "Collection", "fact:grading": "Grading",
    "fact:warranty": "Warranty", "fact:payment": "Payment", "fact:returns": "Returns", "fact:one_of_a_kind": "One of a kind" };

  function linkify(text) {
    // Only https://wa.me links (the handoff) become links; everything else stays plain text.
    var parts = String(text).split(/(https:\/\/wa\.me\/\d+)/);
    return parts.map(function (p) { return /^https:\/\/wa\.me\/\d+$/.test(p) ? el("a", { href: p, target: "_blank", rel: "noopener", text: "WhatsApp us" }) : p; });
  }
  function say(who, text, extra) {
    var li = el("li", { className: "msg msg-" + who + (extra && extra.handoff ? " is-handoff" : "") }, who === "bot" ? linkify(text) : [text]);
    if (extra && extra.items && extra.items.length) {
      li.appendChild(el("ul", { className: "msg-items" }, extra.items.map(function (i) {
        return el("li", {}, [el("a", { href: "/item/" + encodeURIComponent(i.id), text: i.title }), " · " + rand(i.price_zar)]);
      })));
    }
    if (extra && extra.sources && extra.sources.length) {
      var names = extra.sources.map(function (s) { return SOURCE_LABELS[s] || (s.indexOf("item:") === 0 ? "Listing " + s.slice(5) : s); });
      li.appendChild(el("span", { className: "msg-sources", text: "Based on: " + names.join(", ") }));
    }
    log.appendChild(li);
    log.scrollTop = log.scrollHeight;
  }
  if (toggle && panel) {
    toggle.addEventListener("click", function () {
      var open = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", String(!open));
      panel.hidden = open;
      toggle.textContent = open ? "Ask about a piece" : "Close";
      if (!open) {
        if (!log.children.length) say("bot", productId ? "Ask me anything about this piece: its condition, size or delivery." : "Hello! Ask me about a piece, how we grade, or delivery.");
        askForm.elements.message.focus();
      }
    });
    askForm.addEventListener("submit", function (e) {
      e.preventDefault();
      var input = askForm.elements.message;
      var q = input.value.trim();
      if (!q) return;
      say("user", q);
      input.value = "";
      post("/chat", { message: q, frame: frame, product_id: productId || null }).then(function (r) {
        if (!r.ok) { say("bot", "Sorry, I couldn't answer that just now."); return; }
        say("bot", r.body.reply, r.body);
      }).catch(function () { say("bot", "I couldn't reach the shop. Please try again."); });
    });
  }
})();
