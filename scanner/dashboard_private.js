/* ---------- your own pickups, stock, listings and money: Pickups, Stock, Listings and Finance tabs ----------
   None of this is in the page or in the public repository. It lives in data/stock.json (plus photos/ and
   invoices/) of your PRIVATE repository, which the page reads and writes with a key (token) that can only
   touch that repository. The key is stored only in this browser; you connect once per device. */
(function () {
  "use strict";
  var AD = window.__AD;
  if (!AD) return;
  var el = AD.el, money = AD.money, toast = AD.toast, store = AD.store, safeUrl = AD.safeUrl;
  var API = "https://api.github.com";
  var DATA_PATH = "data/stock.json";
  var STALE_DAYS = 7;  /* after a week an ad has sunk in the search results: time to place it again */
  var PLATFORMS = [
    { id: "marktplaats", label: "Marktplaats" },
    { id: "2dehands", label: "2dehands" },
    { id: "vinted", label: "Vinted" },
    { id: "ebay", label: "eBay.de" },
    { id: "other", label: "Other" }
  ];
  var STATUS = { stock: "For sale", kept: "Kept for myself", sold: "Sold" };
  var VIEWS = { pickup: 1, stock: 1, listings: 1, money: 1 };

  var P = {
    token: store.get("privToken", null),
    repo: store.get("privRepo", "") || (AD.OWNER ? AD.OWNER + "/auction-private" : ""),
    data: null, sha: null, loaded: false, loading: null, error: null, loadedAt: 0, saving: 0
  };
  var pui = Object.assign({ pickup: "todo", stock: "overview", listings: "online", q: "", cat: "", saleSort: "group" }, store.get("privUi", {}));
  var view = null;
  var box = document.getElementById("private");

  /* ---------- dates (Dutch calendar days) ---------- */
  var dayFmt = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Amsterdam", year: "numeric", month: "2-digit", day: "2-digit" });
  var showFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" });
  function today() { return dayFmt.format(new Date()); }
  function validDay(s) { return typeof s === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s); }
  function daysSince(iso) { return validDay(iso) ? Math.round((Date.parse(today()) - Date.parse(iso)) / 86400000) : null; }
  function showDay(iso) { return validDay(iso) ? showFmt.format(new Date(Date.parse(iso))) : "–"; }
  function ago(iso) {
    var d = daysSince(iso);
    return d == null ? "" : d <= 0 ? "today" : d === 1 ? "yesterday" : d + " days ago";
  }
  function amount(v) {  /* "1.149,00", "1149,5", "1149.50", "€ 300" */
    var s = String(v == null ? "" : v).replace(/[€\s]/g, "");
    if (!s) return null;
    if (s.indexOf(",") >= 0) s = s.replace(/\./g, "").replace(",", ".");
    var n = parseFloat(s);
    return isFinite(n) ? Math.round(n * 100) / 100 : null;
  }
  function money2(v) { return v == null || !isFinite(v) ? "–" : new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" }).format(v); }
  function pctOf(part, whole) { return whole > 0 ? Math.round(part / whole * 100) + "%" : "–"; }

  /* ---------- GitHub ---------- */
  function gh(path, opts) {
    opts = opts || {};
    var headers = { "Accept": opts.raw ? "application/vnd.github.raw+json" : "application/vnd.github+json",
                    "Authorization": "Bearer " + P.token, "X-GitHub-Api-Version": "2022-11-28" };
    if (opts.body) headers["Content-Type"] = "application/json";
    return fetch(API + path, { method: opts.method || "GET", headers: headers, cache: "no-store", keepalive: !!opts.keepalive,
                               body: opts.body ? JSON.stringify(opts.body) : undefined })
      .then(function (r) {
        if (!r.ok) { var e = new Error("GitHub answered " + r.status); e.status = r.status; throw e; }
        if (opts.raw) return r.blob();
        return r.status === 204 ? null : r.json();
      });
  }
  function filePath(path) { return "/repos/" + P.repo + "/contents/" + path.split("/").map(encodeURIComponent).join("/"); }
  function toB64(text) { return btoa(unescape(encodeURIComponent(text))); }
  function fromB64(b64) { return decodeURIComponent(escape(atob(String(b64).replace(/\s/g, "")))); }
  function emptyData() { return { version: 1, items: [] }; }

  function load() {
    if (P.loading) return P.loading;
    P.loading = gh(filePath(DATA_PATH)).then(function (f) {
      if (f.content) return { sha: f.sha, text: fromB64(f.content) };
      /* over 1 MB the contents API leaves the content out: read the blob instead */
      return gh("/repos/" + P.repo + "/git/blobs/" + f.sha).then(function (b) { return { sha: f.sha, text: fromB64(b.content) }; });
    }, function (e) {
      if (e.status === 404) return { sha: null, text: null };  /* a new, empty repository */
      throw e;
    }).then(function (r) {
      var d = null;
      try { d = r.text ? JSON.parse(r.text) : emptyData(); } catch (e) { throw new Error("data/stock.json in your repository isn't valid JSON"); }
      if (!d || !Array.isArray(d.items)) d = emptyData();
      P.data = d; P.sha = r.sha; P.loaded = true; P.error = null; P.loadedAt = Date.now();
      P.loading = null;
    }, function (e) {
      P.loading = null; P.error = e;
      if (e.status === 401) disconnect("GitHub no longer accepts your key (it may have expired). Create a new one below.");
      throw e;
    });
    return P.loading;
  }

  /* One save at a time. Each change is a function that edits a copy of the data; when another device saved
     in between (GitHub refuses the old version), the data is read again and the change is made once more. */
  var chain = Promise.resolve();
  function change(message, edit) {
    P.saving++; drawStatus();
    var files = fileQueue;  /* photos and invoices first: they're commits too */
    var p = chain.then(function () { return files; }).then(function () { return attempt(message, edit, 0); });
    chain = p.catch(function () { /* reported below */ });
    return p.then(function () { P.saving--; draw(); }, function (e) { P.saving--; saveFailed(e); draw(); throw e; });
  }
  function attempt(message, edit, tries) {
    var copy = JSON.parse(JSON.stringify(P.data || emptyData()));
    if (edit(copy) === false) return Promise.resolve();
    var body = { message: message, content: toB64(JSON.stringify(copy, null, 1) + "\n") };
    if (P.sha) body.sha = P.sha;
    return gh(filePath(DATA_PATH), { method: "PUT", body: body }).then(function (r) {
      P.data = copy; P.sha = r.content.sha;
    }, function (e) {
      if ((e.status === 409 || e.status === 422) && tries < 2) return load().then(function () { return attempt(message, edit, tries + 1); });
      throw e;
    });
  }
  function saveFailed(e) {
    if (e && e.status === 401) disconnect("GitHub no longer accepts your key (it may have expired). Create a new one below.");
    else if (e && (e.status === 403 || e.status === 404)) toast("GitHub refused to save: this key can't write to " + P.repo + ". Check that Contents is set to Read and write.");
    else toast("Couldn't save. Check your connection and try again.");
  }
  /* Files go up one at a time: each upload is a commit, and GitHub refuses (409) a commit that starts while
     another one is being written. If that still happens (another device), wait a moment and try again. */
  var fileQueue = Promise.resolve();
  function putFile(path, b64, message) {
    function once(tries) {
      return gh(filePath(path), { method: "PUT", body: { message: message, content: b64 } })
        .then(function (r) { return { path: path, sha: r.content.sha }; }, function (e) {
          if (e.status === 409 && tries < 4) return wait(700 * (tries + 1)).then(function () { return once(tries + 1); });
          throw e;
        });
    }
    var p = fileQueue.then(function () { return once(0); });
    fileQueue = p.catch(function () { /* the caller reports it */ });
    return p;
  }
  function wait(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }
  function removeFile(f, message) {
    if (!f || !f.path || !f.sha) return Promise.resolve();
    return gh(filePath(f.path), { method: "DELETE", body: { message: message, sha: f.sha } })
      .catch(function (e) { if (e.status !== 404 && e.status !== 409 && e.status !== 422) throw e; });
  }
  var blobs = {};
  function blobUrl(path, type) {
    var k = path + "|" + (type || "");
    if (!blobs[k]) {
      blobs[k] = gh(filePath(path), { raw: true }).then(function (b) { return URL.createObjectURL(type ? new Blob([b], { type: type }) : b); });
      blobs[k].catch(function () { delete blobs[k]; });
    }
    return blobs[k];
  }
  function fileB64(file) {
    return new Promise(function (resolve, reject) {
      var r = new FileReader();
      r.onload = function () { resolve(String(r.result).split(",")[1]); };
      r.onerror = function () { reject(r.error); };
      r.readAsDataURL(file);
    });
  }
  function photoB64(file) {  /* at most 1600 px as JPEG: plenty for Marktplaats and Vinted, a few hundred kB each */
    return new Promise(function (resolve, reject) {
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        var s = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
        var c = document.createElement("canvas");
        c.width = Math.max(1, Math.round(img.naturalWidth * s)); c.height = Math.max(1, Math.round(img.naturalHeight * s));
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url);
        resolve(c.toDataURL("image/jpeg", 0.85).split(",")[1]);
      };
      img.onerror = function () { URL.revokeObjectURL(url); reject(new Error("This browser can't read " + file.name)); };
      img.src = url;
    });
  }
  function slug(s) { return String(s || "file").toLowerCase().replace(/[^a-z0-9.]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "file"; }
  function newId() { return "s" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6); }

  /* ---------- the numbers ---------- */
  function statusOf(it) { return STATUS[it.status] ? it.status : "stock"; }
  function qtyOf(it) { return Math.max(1, Math.round(it.qty || 1)); }
  function sales(it) { return Array.isArray(it.sales) ? it.sales : []; }
  function soldQty(it) { return sales(it).reduce(function (s, x) { return s + (x.qty || 1); }, 0); }
  function revenue(it) { return sales(it).reduce(function (s, x) { return s + (x.price || 0); }, 0); }
  /* what the sold part cost you: all of it, or a share for a lot of several pieces (soldCost when you know better) */
  function costOfSold(it) {
    if (!sales(it).length) return 0;
    if (it.soldCost != null) return it.soldCost;
    return qtyOf(it) > 1 ? (it.paid || 0) * Math.min(1, soldQty(it) / qtyOf(it)) : (it.paid || 0);
  }
  function saleCost(it, s) {  /* one sale's share of costOfSold */
    var q = soldQty(it);
    return q ? costOfSold(it) * (s.qty || 1) / q : 0;
  }
  function piecesLeft(it) { return statusOf(it) === "stock" ? Math.max(0, qtyOf(it) - soldQty(it)) : 0; }
  function stockValue(it) { return statusOf(it) === "stock" ? Math.max(0, (it.paid || 0) - costOfSold(it)) : 0; }
  /* saved: only on what you kept for yourself, new price minus what it cost you (resales count under Earned).
     For a lot you partly sold, only the share you kept. */
  function savedOf(it) {
    if (it.newPrice == null || statusOf(it) !== "kept") return null;
    var keptShare = qtyOf(it) > 1 ? Math.max(0, 1 - soldQty(it) / qtyOf(it)) : (sales(it).length ? 0 : 1);
    return it.newPrice * keptShare - Math.max(0, (it.paid || 0) - costOfSold(it));
  }
  /* REAL profit (Diede, 2026-11-22): per purchase (one invoice, else the lot a piece was split from, else the item) a sale only
     makes profit once the whole purchase has been paid back; a loss counts once nothing of it is left for sale. Pieces you
     kept count only for what you sold of them (their value is under Saved). Same as scanner/finance_summary.py. */
  /* Diede 2026-12-14: profitPerPiece items (the 2-12 tool lots) count per machine, not per invoice */
  function lotKey(it) {
    if (it.profitPerPiece) return "id:" + it.id;
    var inv = String(it.invoice || "").trim();
    return inv ? "inv:" + inv : it.lotOf && it.lotOf.id ? "lot:" + it.lotOf.id : "id:" + it.id;
  }
  function lotCost(it) { return statusOf(it) === "kept" ? costOfSold(it) : (it.paid || 0); }
  function realProfits(withUnpaid) {
    var groups = {}, order = [], real = new Map(), lots = [];
    items().forEach(function (it) {
      if (it.personal) return;
      var k = lotKey(it);
      if (!groups[k]) { groups[k] = []; order.push(k); }
      groups[k].push(it);
    });
    order.forEach(function (k) {
      var members = groups[k], target = members.reduce(function (t, it) { return t + lotCost(it); }, 0), list = [];
      members.forEach(function (it) { sales(it).forEach(function (s) { if (withUnpaid || !s.unpaid) list.push(s); }); });
      list.sort(function (a, b) { return (validDay(a.date) ? a.date : "").localeCompare(validDay(b.date) ? b.date : ""); });
      var open = members.some(function (it) { return statusOf(it) === "stock"; }), cum = 0;
      list.forEach(function (s) {
        var before = cum; cum += s.price || 0;
        real.set(s, Math.max(0, cum - target) - Math.max(0, before - target));
      });
      if (list.length && !open && cum < target) { var last = list[list.length - 1]; real.set(last, real.get(last) + cum - target); }
      if (target > 0 || list.length) {
        var lot = members.filter(function (it) { return it.lotOf && it.lotOf.name; })[0];
        lots.push({ name: lot ? lot.lotOf.name : members[0].name + (members.length > 1 ? " + " + (members.length - 1) + " more" : ""),
          members: members, cost: target, back: cum, open: open, profit: open ? Math.max(0, cum - target) : cum - target,
          keptCost: members.reduce(function (t, it) { return t + (statusOf(it) === "kept" ? Math.max(0, (it.paid || 0) - costOfSold(it)) : 0); }, 0) });
      }
    });
    return { real: real, lots: lots };
  }
  function listings(it) { return statusOf(it) === "stock" && Array.isArray(it.listings) ? it.listings : []; }
  /* Diede 6-12: "Leave online" (l.leftUp) = an ad with likes stays up but counts as handled that day, like placing it again */
  function handled(l) { return validDay(l.leftUp) && (!validDay(l.since) || l.leftUp > l.since) ? l.leftUp : l.since; }
  function isStale(l) { var d = daysSince(handled(l)); return d != null && d >= STALE_DAYS; }
  /* When selling started: something you used yourself first (ownUse, or kept and later put up for sale) counts from the day it went up
     for sale, not from the day you bought it. Resale buys count from the purchase. Null = unknown, left out of "days" figures. */
  function saleStart(it) {
    if (validDay(it.forSaleSince)) return it.forSaleSince;
    if (!it.ownUse) return it.bought;
    return listings(it).reduce(function (m, l) { return validDay(l.since) && (!m || l.since < m) ? l.since : m; }, null);
  }
  /* Diede 6-12: when an ad first went online. "Placed again today" moves l.since but keeps the first date in l.firstSince. */
  function firstOnline(it) {
    return listings(it).reduce(function (m, l) { var d = validDay(l.firstSince) ? l.firstSince : l.since; return validDay(d) && (!m || d < m) ? d : m; }, null);
  }
  /* Diede 6-12 (later): placing an ad again counts as new. Sort and "online N days" use the oldest ad that is up now (l.since,
     which "Placed again today" moves to today), so an item only drops down once it is placed again on every site. */
  function currentOnline(it) {
    return listings(it).reduce(function (m, l) { var h = handled(l); return validDay(h) && (!m || h < m) ? h : m; }, null);
  }
  function platformLabel(id) { var p = PLATFORMS.filter(function (x) { return x.id === id; })[0]; return p ? p.label : (id || "Other"); }
  function items() { return P.data ? P.data.items : []; }
  function categories() {
    var set = {};
    (AD.categories || []).forEach(function (c) { set[c] = 1; });
    items().forEach(function (it) { if (it.category) set[it.category] = 1; });
    return Object.keys(set).sort(function (a, b) { return a.localeCompare(b); });
  }
  function matches(it) {
    var q = pui.q.trim().toLowerCase();
    if (pui.cat && (it.category || "") !== pui.cat) return false;
    return !q || [it.name, it.category, it.source, it.invoice, it.notes, it.ad && it.ad.title, it.lotOf && it.lotOf.name].join(" ").toLowerCase().indexOf(q) >= 0;
  }

  /* ---------- connecting ---------- */
  function tokenUrl() {
    var q = new URLSearchParams({ name: "Auction dashboard private data", target_name: AD.OWNER || "", expires_in: "366", contents: "write",
      description: "Lets the auction dashboard keep your stock, listings and sales in your private repository " + P.repo + "." });
    return "https://github.com/settings/personal-access-tokens/new?" + q.toString();
  }
  function disconnect(message) {
    P.token = null; store.set("privToken", null);
    P.data = null; P.loaded = false; P.sha = null;
    connectMessage = message || "";
    draw(); hiddenStatus();
  }
  var connectMessage = "";
  function connectCard() {
    var repoIn = el("input", { type: "text", id: "privRepo", value: P.repo, spellcheck: "false", autocomplete: "off" });
    var tokIn = el("input", { type: "password", id: "privToken", placeholder: "github_pat_…", spellcheck: "false", autocomplete: "off" });
    var err = el("p", { "class": "error", hidden: !connectMessage, text: connectMessage });
    var link = el("a", { href: tokenUrl(), target: "_blank", rel: "noopener", text: "Create the key on GitHub ↗" });
    repoIn.addEventListener("input", function () { P.repo = repoIn.value.trim(); link.href = tokenUrl(); });
    var ok = el("button", { type: "submit", "class": "primary", text: "Connect" });
    var form = el("form", { "class": "panel pconnect" },
      el("h2", { text: "Connect your private repository" }),
      el("p", null, "Your stock, purchase prices, invoices, ad texts, photos and profit are personal, and this dashboard is public. So they're kept in a ",
        el("strong", { text: "private" }), " GitHub repository of yours. This page reads and writes it with a key that can only touch that repository. You connect once per device (laptop, phone)."),
      el("ol", null,
        el("li", null, "Your private repository: ", el("label", { "for": "privRepo", "class": "sr", text: "Private repository" }), repoIn,
          el("div", { "class": "small" }, "Don't have one yet? ", el("a", { href: "https://github.com/new", target: "_blank", rel: "noopener", text: "Create it on GitHub ↗" }), " and choose Private.")),
        el("li", null, link, ". Name, 1-year expiry and the permission ", el("strong", { text: "Contents: Read and write" }), " are filled in for you."),
        el("li", null, "Under ", el("strong", { text: "Repository access" }), " choose ", el("strong", { text: "Only select repositories" }), " and pick your private repository."),
        el("li", null, "Click ", el("strong", { text: "Generate token" }), ", copy it and paste it here: ", el("label", { "for": "privToken", "class": "sr", text: "GitHub key" }), tokIn)),
      err,
      el("p", { "class": "fine", text: "The key is stored only in this browser. It can't see or change anything outside that one repository." }),
      el("div", { "class": "buttons" }, ok));
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var token = tokIn.value.trim(), repo = repoIn.value.trim().replace(/^https:\/\/github\.com\//i, "").replace(/\/+$/, "");
      var show = function (t) { err.textContent = t; err.hidden = !t; };
      if (!/^[\w.-]+\/[\w.-]+$/.test(repo)) { show("Fill in the repository as owner/name, for example " + (AD.OWNER || "you") + "/auction-private."); return; }
      if (!/^(github_pat_|ghp_)\w{20,}$/.test(token)) { show("That doesn't look like a GitHub key. It starts with github_pat_."); return; }
      if (AD.REPO && repo.toLowerCase() === AD.REPO.toLowerCase()) { show(repo + " is the public dashboard repository. Use a separate private one."); return; }
      ok.disabled = true; show("");
      P.token = token; P.repo = repo;
      gh("/repos/" + repo).then(function (r) {
        if (!r.private) { var e = new Error("public"); e.public = true; throw e; }
        return load();
      }).then(function () {
        store.set("privToken", token); store.set("privRepo", repo); connectMessage = "";
        toast("Connected to " + repo + ".");
        draw(); syncHidden();
      }, function (e) {
        P.token = null; ok.disabled = false;
        show(e && e.public ? repo + " is public, so everything in it can be read by anyone. Make it private on GitHub (Settings → Danger zone → Change visibility) or pick another repository." :
          e && e.status === 401 ? "GitHub doesn't accept this key. Copy it again, or create a new one." :
          e && (e.status === 403 || e.status === 404) ? "This key can't open " + repo + ". Check step 3 (only select repositories: your private one) and the name in step 1." :
          "Couldn't reach GitHub (" + (e && e.message || "error") + "). Check your connection and try again.");
      });
    });
    return form;
  }

  /* ---------- layout ---------- */
  var bar = null, content = null, statusEl = null, qIn = null, catSel = null;
  function setUi(k, v) { pui[k] = v; store.set("privUi", pui); drawContent(); }
  function toolbar() {
    qIn = el("input", { type: "search", placeholder: "Search your items", "aria-label": "Search your items", value: pui.q });
    qIn.addEventListener("input", function () { setUi("q", qIn.value); });
    catSel = el("select", { "aria-label": "Category" });
    catSel.addEventListener("change", function () { setUi("cat", catSel.value); });
    statusEl = el("span", { "class": "small pstatus" });
    bar = el("div", { "class": "panel ptoolbar" },
      el("div", { "class": "filters" }, qIn, catSel,
        el("button", { type: "button", "class": "pbtn primary", text: "+ Add purchase", onclick: function () { editItem(null); } }),
        el("button", { type: "button", "class": "btn-link", text: "Refresh", onclick: function () { load().then(draw, function () { toast("Couldn't load your data."); }); } })),
      statusEl);
    return bar;
  }
  function fillCats() {
    var cur = pui.cat;
    catSel.textContent = "";
    catSel.append(el("option", { value: "", text: "All categories" }));
    categories().forEach(function (c) { catSel.append(el("option", { value: c, text: c })); });
    catSel.value = cur;
    if (catSel.value !== cur) { pui.cat = ""; catSel.value = ""; }
  }
  function drawStatus() {
    if (!statusEl) return;
    statusEl.textContent = "";
    statusEl.append(P.saving ? "Saving…" : "Saved in your private repository " + P.repo + ". ",
      P.saving ? "" : el("button", { type: "button", "class": "btn-link", text: "Disconnect this device", onclick: function () {
        if (confirm("Forget the key on this device? Your data stays in " + P.repo + ".")) disconnect();
      } }));
  }
  function counts() {
    var cs = document.getElementById("count-stock"), cl = document.getElementById("count-listings"), cp = document.getElementById("count-pickup");
    if (!P.loaded) { cs.textContent = ""; cl.textContent = ""; cp.textContent = ""; return; }
    cp.textContent = String(stops(false).length || "");
    var stale = items().filter(function (it) { return listings(it).some(isStale); }).length;
    var todo = offlineTodo().length;
    cs.textContent = String(items().filter(function (it) { return statusOf(it) === "stock"; }).length) + (todo ? " · " + todo + " to take offline ⚠" : stale ? " · " + stale + " ⚠" : "");
    cs.title = todo ? "Sold, but the ad is still online elsewhere" : stale ? stale + " ads online for more than a week" : "";
    cl.textContent = todo ? todo + " to take offline ⚠" : stale ? String(stale) + " ⚠" : String(items().filter(function (it) { return listings(it).length; }).length);
    cl.title = todo ? "Sold, but the ad is still online elsewhere" : stale ? stale + " online for more than a week" : "";
  }
  function draw() {
    counts();
    if (!VIEWS[view]) return;
    if (!P.token) { box.textContent = ""; bar = content = null; box.append(connectCard()); return; }
    if (!P.loaded) {
      box.textContent = ""; bar = content = null;
      box.append(el("div", { "class": "panel pempty" }, P.error ? "Couldn't load your data from " + P.repo + " (" + P.error.message + "). " : "Loading your data…",
        P.error ? el("button", { type: "button", "class": "btn-link", text: "Try again", onclick: function () { P.error = null; draw(); } }) : null));
      if (!P.error) load().then(draw, draw);
      return;
    }
    if (!bar || !box.contains(bar)) {
      box.textContent = "";
      box.append(toolbar());
      content = el("div", { "class": "pcontent" });
      box.append(content);
    }
    fillCats();
    drawStatus();
    drawContent();
  }
  function drawContent() {
    if (!content) return;
    content.textContent = "";
    offlineBanner(content);
    if (view === "pickup") pickupView(content);
    else if (view === "stock") stockView(content);
    else if (view === "listings") { pui.stock = "stock"; stockView(content); }  /* Listings now lives under Stock > For sale */
    else moneyView(content);
  }
  function tiles(list) {
    var box = el("section", { "class": "kpis" });
    list.forEach(function (t) {
      box.append(el("div", { "class": "tile" + (t.primary ? " primary" : "") }, el("div", { "class": "label", text: t.label }),
        el("div", { "class": "value num", text: t.value }), t.note ? el("div", { "class": "note", text: t.note }) : null));
    });
    return box;
  }
  function subtabs(defs, key) {
    var row = el("div", { "class": "subtabs", role: "group" });
    defs.forEach(function (d) {
      row.append(el("button", { type: "button", "class": "subtab", "aria-pressed": pui[key] === d.id ? "true" : "false", onclick: function () { setUi(key, d.id); } },
        d.label, el("span", { "class": "count", text: String(d.count) })));
    });
    return row;
  }
  function thumb(it) {
    var ph = (it.photos || [])[0];
    if (!ph) return el("div", { "class": "thumb empty", "aria-hidden": "true", text: "▦" });
    var img = el("img", { "class": "thumb", alt: "" });
    blobUrl(ph.path).then(function (u) { img.src = u; }, function () { img.replaceWith(el("div", { "class": "thumb empty", "aria-hidden": "true", text: "▦" })); });
    return img;
  }
  function badge(l) {
    var d = daysSince(l.since);
    return el("span", { "class": "pbadge p-" + slug(l.platform) + (isStale(l) ? " stale" : ""), title: "Online since " + showDay(l.since) },
      platformLabel(l.platform) + (d != null ? " · " + d + "d" : ""));
  }
  function invoiceLink(it) {
    if (!it.invoiceFile || !it.invoiceFile.path) return it.invoice ? el("span", { "class": "small", text: "Invoice " + it.invoice }) : null;
    return el("button", { type: "button", "class": "btn-link small", text: "📄 " + (it.invoice || "Invoice"), onclick: function () { openFile(it.invoiceFile.path, "application/pdf"); } });
  }
  function openFile(path, type) {
    var w = window.open("", "_blank");  /* opened now, while the click still counts, so no pop-up blocker */
    blobUrl(path, type).then(function (u) { if (w) w.location = u; else location.href = u; },
      function () { if (w) w.close(); toast("Couldn't open the file."); });
  }

  /* ---------- Stock ---------- */
  function stockView(box) {
    var all = items().filter(matches);
    var forSale = all.filter(function (it) { return statusOf(it) === "stock"; });
    var unlisted = forSale.filter(function (it) { return !listings(it).length; });
    var oldest = forSale.reduce(function (m, it) { var d = daysSince(saleStart(it)); return d != null && d > m ? d : m; }, 0);
    var pieces = forSale.reduce(function (s, it) { return s + piecesLeft(it); }, 0);
    box.append(tiles([
      { label: "For sale", value: String(pieces), note: forSale.length + (forSale.length === 1 ? " item" : " items") + (pieces !== forSale.length ? " (lots count per piece)" : ""), primary: true },
      { label: "Money in stock", value: money(forSale.reduce(function (s, it) { return s + stockValue(it); }, 0)), note: "what you paid for what's still for sale" },
      { label: "Not listed yet", value: String(unlisted.length), note: unlisted.length ? "tick MP / 2de / VI / EB under For sale" : "everything is online" },
      { label: "Longest in stock", value: forSale.length ? oldest + " days" : "–", note: "since you bought it (or put it up for sale, for things you used yourself)" }
    ]));
    var defs = [
      { id: "overview", label: "For sale", count: pieces },  /* Overview and For sale are one tab since 17-11 (Diede) */
      { id: "kept", label: "Kept for myself", count: all.filter(function (it) { return statusOf(it) === "kept"; }).length },
      { id: "sold", label: "Sold", count: all.filter(function (it) { return statusOf(it) === "sold"; }).length },
      { id: "all", label: "All", count: all.length }
    ];
    var panel = el("section", { "class": "panel list" }, subtabs(defs, "stock"));
    if (pui.stock === "overview") { overviewPanel(panel, forSale.concat(all.filter(function (it) { return it.toShip && statusOf(it) === "sold"; }))); box.append(panel); return; }
    if (pui.stock === "stock") { pui.stock = "overview"; overviewPanel(panel, forSale); box.append(panel); return; }  /* old saved choice */
    var shown = all.filter(function (it) { return pui.stock === "all" || statusOf(it) === pui.stock; })
      .sort(function (a, b) { return byGroup(a, b) || String(b.bought || "").localeCompare(String(a.bought || "")); });
    panel.append(el("div", { "class": "prow head", "aria-hidden": "true" }, el("div"), el("div", { text: "Item" }), el("div", { text: "Bought" }),
      el("div", { text: "Paid" }), el("div", { text: pui.stock === "sold" ? "Sold for" : pui.stock === "kept" ? "" : "Online" }), el("div")));
    shown.forEach(function (it) { panel.append(stockRow(it)); });
    if (!shown.length) panel.append(el("p", { "class": "empty" }, items().length ? "Nothing here with these filters." : "No purchases yet. ",
      items().length ? null : el("button", { type: "button", "class": "btn-link", text: "Add your first purchase", onclick: function () { editItem(null); } })));
    box.append(panel);
  }
  function stockRow(it) {
    var st = statusOf(it), q = qtyOf(it), left = piecesLeft(it), ls = listings(it);
    return el("article", { "class": "prow" },
      el("div", { "class": "c-thumb" }, thumb(it)),
      el("div", { "class": "c-main" },
        el("button", { type: "button", "class": "title plain", text: it.name || "(no name)", onclick: function () { editItem(it); } }),
        el("div", { "class": "meta" }, it.category ? el("span", { "class": "tag", text: it.category }) : null,
          st !== "stock" ? el("span", { "class": "tag muted", text: STATUS[st] }) : null,
          q > 1 ? el("span", { text: (st === "stock" ? left + " of " : "") + q + " pieces" }) : null,
          q === 1 && it.pieces > 1 ? el("span", { text: "set of " + it.pieces + " pieces" }) : null,
          it.source ? el("span", { "class": "auction", text: it.source }) : null, invoiceLink(it),
          it.lotOf ? el("span", { "class": "small", text: "from lot “" + it.lotOf.name + "”" }) : null,
          pending(it) ? el("span", { "class": "tag", text: "🚚 pickup " + (it.pickup.date ? dayLabel(it.pickup.date) : "not planned") }) : null)),
      el("div", { "data-label": "Bought" }, el("div", { "class": "num", text: showDay(it.bought) }), el("div", { "class": "small", text: ago(it.bought) })),
      el("div", { "data-label": "Paid" }, el("div", { "class": "strong num", text: money2(it.paid) }),
        q > 1 ? el("div", { "class": "small", text: money2((it.paid || 0) / q) + " per piece" }) : null,
        sales(it).length && st !== "sold" ? el("div", { "class": "small", text: "sold for " + money2(revenue(it)) }) : null),
      st === "sold" ? soldCell(it) :
      el("div", { "data-label": "Online" }, st !== "stock" ? el("span", { "class": "small", text: "–" }) :
        ls.length ? el("div", { "class": "badges" }, ls.map(badge)) : el("span", { "class": "small soon", text: "Not listed" })),
      el("div", { "class": "c-actions" },
        canSplit(it) ? el("button", { type: "button", "class": "pbtn", text: "Split…", title: "Make each piece its own item, with its own ad", onclick: function () { splitItem(it); } }) : null,
        st === "stock" ? el("button", { type: "button", "class": "pbtn", text: "Sold…", onclick: function () { sellItem(it); } }) : null,
        st === "kept" ? el("button", { type: "button", "class": "pbtn", text: "Sell…", title: "Put it up for sale: write the ad and it moves to For sale", onclick: function () { editItem(it, "sell"); } }) : null,
        el("button", { type: "button", "class": "pbtn", text: "Edit", onclick: function () { editItem(it); } })));
  }

  /* Overview: what's for sale, grouped like Diede's own stock list (item.group / groupOrder / groupSize / groupNote).
     item.suitPlan = { trousers, sellFrom, sellTo }: listed as a full suit, the matching trousers are bought online once it sells. */
  /* items from Diede's stock list first, in its order (blue, black, grey suits, smokings, women's suits), then the rest */
  function byGroup(a, b) { return (a.groupOrder || 999) - (b.groupOrder || 999) || (a.sizeOrder || 0) - (b.sizeOrder || 0); }
  /* Diede 17-11: per colour (blue, grey, black, women's) the sub-headings "Volledig pak", "Colbert los", "Pantalon los".
     A suit whose trousers are bought on sale (suitPlan) shows twice: as a full suit and as a loose jacket, each with its own
     listings (listing.kind "colbert" = the loose-jacket ad, item.adColbert its text), so buyers see both options. */
  var KINDS = [["suit", "Volledig pak"], ["colbert", "Colbert los"], ["pantalon", "Pantalon los"], ["other", "Other"]];
  var COLOURS = { blauw: 1, grijs: 2, zwart: 3, dames: 4 };
  function kindsOf(it) {
    if (it.section) return [it.section];
    if (!COLOURS[String(it.group || "").toLowerCase()]) return ["other"];  /* everything that isn't HUGO clothing: no sub-headings */
    var n = String(it.name || "").toLowerCase();
    if (it.suitPlan && /\bpak\b/.test(n) && !/dames/.test(n)) return ["suit", "colbert"];
    if (/\bpak\b|smoking[^,]*\+/.test(n)) return ["suit"];
    if (/colbert|jacket/.test(n)) return ["colbert"];
    if (/pantalon|broek/.test(n)) return ["pantalon"];
    return [it.group ? "suit" : "other"];
  }
  function colourRank(it) { return COLOURS[String(it.group || "").toLowerCase()] || (it.group ? 50 + (it.groupOrder || 0) : 99); }
  function overviewPanel(panel, forSale) {
    if (!forSale.length) { panel.append(el("p", { "class": "empty", text: "Nothing for sale right now." })); return; }
    var sortRow = el("div", { "class": "subtabs", role: "group", "aria-label": "Sort" }, el("span", { "class": "small", text: "Sort:" }));
    [["group", "By colour and type"], ["online", "Longest online first"]].forEach(function (o) {
      sortRow.append(el("button", { type: "button", "class": "subtab", "aria-pressed": pui.saleSort === o[0] ? "true" : "false", onclick: function () { setUi("saleSort", o[0]); } }, o[1]));
    });
    panel.append(sortRow);
    if (pui.saleSort === "online") { onlinePanel(panel, forSale); return; }
    var groups = [], byName = {};
    forSale.slice().sort(function (a, b) {
      return colourRank(a) - colourRank(b) || (a.sizeOrder || 0) - (b.sizeOrder || 0) || String(a.name).localeCompare(String(b.name));
    }).forEach(function (it) {
      var g = it.group || "Other stock";
      if (!byName[g]) { byName[g] = { name: g, rows: {} }; groups.push(byName[g]); }
      kindsOf(it).forEach(function (k) { (byName[g].rows[k] = byName[g].rows[k] || []).push(it); });
    });
    groups.forEach(function (g) {
      var sec = el("div", { "class": "osection" }, el("h2", {}, g.name));
      KINDS.forEach(function (k) {
        var list = g.rows[k[0]]; if (!list) return;
        var n = list.reduce(function (t, x) { return t + piecesLeft(x); }, 0);
        var grp = el("div", { "class": "ogroup" }, k[0] === "other" ? null : el("h3", {}, k[1], el("span", { "class": "count", text: String(n) })));
        list.forEach(function (it) {
          grp.append(overviewRow(it, k[0]));
          if (openAds[it.id + k[0]] && statusOf(it) === "stock") grp.append(el("div", { "class": "oad" }, listingCard(viewAs(it, k[0]))));
        });
        sec.append(grp);
      });
      panel.append(sec);
    });
  }
  /* Diede 6-12: one list, longest online first (a suit sold as suit and as loose jacket = two rows, each with its own ads).
     Not online yet at the bottom, longest in stock first; sold-but-still-to-send rows on top. */
  function onlinePanel(panel, forSale) {
    var rows = [];
    forSale.forEach(function (it) {
      kindsOf(it).forEach(function (k) {
        var v = viewAs(it, k), on = currentOnline(v);
        rows.push({ it: it, kind: k, ship: !!(it.toShip && statusOf(it) === "sold"), on: on, start: saleStart(it) || "9999" });
      });
    });
    rows.sort(function (a, b) {
      return (b.ship - a.ship) || ((a.on ? 0 : 1) - (b.on ? 0 : 1)) || String(a.on || "").localeCompare(String(b.on || "")) ||
        a.start.localeCompare(b.start) || colourRank(a.it) - colourRank(b.it) || (a.it.sizeOrder || 0) - (b.it.sizeOrder || 0);
    });
    var grp = el("div", { "class": "ogroup" });
    rows.forEach(function (r) {
      var kindName = (KINDS.filter(function (k) { return k[0] === r.kind; })[0] || [])[1];
      grp.append(overviewRow(r.it, r.kind, [r.it.group, r.kind !== "other" ? kindName : null].filter(Boolean).join(" · ")));
      if (openAds[r.it.id + r.kind] && statusOf(r.it) === "stock") grp.append(el("div", { "class": "oad" }, listingCard(viewAs(r.it, r.kind))));
    });
    panel.append(el("div", { "class": "osection" }, grp));
  }
  function onlineText(it) {
    var on = currentOnline(it), first = firstOnline(it), d = daysSince(on);
    if (d == null) return "not online yet";
    var left = listings(it).some(function (l) { return handled(l) === on && l.leftUp === on; });
    var txt = left ? "left online on purpose " + (d === 0 ? "today" : showDay(on) + " (" + d + (d === 1 ? " day" : " days") + " ago)") :
      d === 0 ? "online since today" : "online " + (d === 1 ? "1 day" : d + " days") + " (since " + showDay(on) + ")";
    return first && first < on ? txt + " · first online " + showDay(first) : txt;
  }

  /* the loose-jacket side of a suit: its own ad text and only its own listings */
  function isColbertListing(l) { return l.kind === "colbert"; }
  function viewAs(it, kind) {
    if (!it.suitPlan || (kind !== "colbert" && kind !== "suit") || kindsOf(it).length < 2) return it;
    var v = Object.assign({}, it);
    v.listings = (it.listings || []).filter(function (l) { return kind === "colbert" ? isColbertListing(l) : !isColbertListing(l); });
    v._kind = kind;
    if (kind === "colbert") v.ad = it.adColbert || it.ad;
    return v;
  }


  function overviewRow(it0, kind, context) {
    var it = viewAs(it0, kind);
    if (it.toShip && statusOf(it) === "sold") {  /* sold, still to send: stays on the list until toShip is cleared */
      return el("article", { "class": "orow" }, el("div", { "class": "c-thumb" }, thumb(it)),
        el("div", { "class": "c-main" }, el("button", { type: "button", "class": "title plain", text: (it.groupSize || it.name) + " (" + (it.groupNote || "sold, still to send") + ")", title: it.name, onclick: function () { editItem(it); } })),
        el("div"), el("div"),
        el("div", { "class": "c-actions" }, el("button", { type: "button", "class": "pbtn", text: "Sent ✓", onclick: function () {
          change("Sent " + (it.name || it.id), function (data) { var x = find(data, it.id); if (!x) return false; delete x.toShip; delete x.groupNote; }).then(function () { toast("Marked as sent."); }, function () {});
        } })));
    }
    var left = piecesLeft(it), ls = listings(it), plan = it._kind === "colbert" ? null : it.suitPlan, per = (it.paid || 0) / qtyOf(it), planText = null;
    if (plan) {
      var cost = per + (plan.trousers || 0), lo = (plan.sellFrom || 0) - cost, hi = (plan.sellTo || plan.sellFrom || 0) - cost;
      planText = "Sold as a suit: buy the trousers for ~" + money(plan.trousers) + " → cost ~" + money(cost) + ", sell " + money(plan.sellFrom) +
        (plan.sellTo && plan.sellTo !== plan.sellFrom ? "–" + money(plan.sellTo) : "") + " = profit ~" + money(lo) + (hi !== lo ? "–" + money(hi) : "");
    }
    return el("article", { "class": "orow" },
      el("div", { "class": "c-thumb" }, thumb(it)),
      el("div", { "class": "c-main" },
        el("button", { type: "button", "class": "title plain", text: (it._kind === "colbert" ? String(it.groupSize || it.name).replace(/^Pak\b/, "Colbert") : (it.groupSize || it.name)) + (left > 1 ? "  ×" + left : "") + (it.groupNote ? " (" + it.groupNote + ")" : ""),
          title: it.name + (planText ? "\n" + planText : ""), onclick: function () { editItem(it); } }),
        el("div", { "class": "small" + (currentOnline(it) ? "" : " soon"), text: (context ? context + " · " : "") + onlineText(it) })),
      el("div", { "data-label": "Paid" }, el("div", { "class": "num", text: money2(per) }), el("div", { "class": "small", text: left > 1 ? "per piece" : "paid" })),
      el("div", { "data-label": "Online" }, siteChecks(it)),
      el("div", { "class": "c-actions" },
        el("button", { type: "button", "class": "pbtn", text: "Ad", "aria-expanded": String(!!openAds[it.id + kind]), title: "Ad text, photos and where it's online", onclick: function () {
          openAds[it.id + kind] = !openAds[it.id + kind]; drawContent(); } }),
        el("button", { type: "button", "class": "pbtn", text: "Sold…", onclick: function () { sellItem(it); } }),
        el("button", { type: "button", "class": "pbtn", text: "Edit", onclick: function () { editItem(it); } })));
  }
  var openAds = {};
  /* MP / 2de / VI / EB: ticked = the ad is online there (one listing per site); untick = taken offline */
  var SITE_SHORT = [["marktplaats", "MP"], ["2dehands", "2de"], ["vinted", "VI"], ["ebay", "EB"]];
  function siteChecks(it) {
    var ls = listings(it);
    return el("div", { "class": "osites", role: "group", "aria-label": "Online on" }, SITE_SHORT.map(function (p) {
      var on = ls.filter(function (l) { return l.platform === p[0]; }), stale = on.some(isStale), d = on.length ? daysSince(on[0].since) : null;
      var box = el("input", { type: "checkbox" });
      box.checked = !!on.length;
      box.addEventListener("change", function () {
        var add = box.checked;
        change((add ? "Online: " : "Ad offline: ") + (it.name || it.id) + (it._kind === "colbert" ? " (loose jacket)" : "") + " on " + platformLabel(p[0]), function (data) {
          var x = find(data, it.id); if (!x) return false;
          var mine = function (l) { return l.platform === p[0] && (!it._kind || (it._kind === "colbert") === isColbertListing(l)); };
          var rest = (x.listings || []).filter(function (l) { return !mine(l); });
          var ad = it._kind === "colbert" ? x.adColbert || x.ad : x.ad;
          if (add) rest.push(Object.assign({ id: newId(), platform: p[0], since: today(), price: ad && ad.price != null ? ad.price : null, url: null }, it._kind === "colbert" ? { kind: "colbert" } : {}));
          x.listings = rest;
        }).catch(function () {});
      });
      return el("label", { "class": "osite" + (on.length ? " on" : "") + (stale ? " stale" : ""),
        title: platformLabel(p[0]) + (on.length ? ": online since " + showDay(on[0].since) + (d != null ? " (" + d + " days)" : "") + (stale ? ". Place it again: it has probably sunk in the search results." : "") : ": not online") },
        box, " " + p[1]);
    }));
  }

  /* sold: what it brought in, when, and the profit on it */
  function soldCell(it) {
    var got = revenue(it), profit = got - costOfSold(it);
    var last = sales(it).map(function (s) { return s.date; }).filter(validDay).sort().pop();
    return el("div", { "data-label": "Sold for" },
      el("div", { "class": "strong num", text: sales(it).length ? money2(got) : "–" }),
      sales(it).length && it.personal ? el("div", { "class": "small", text: "own item, no profit", title: "Your own thing sold off: not counted as resale profit" }) :
      sales(it).length ? el("div", { "class": "small " + (profit >= 0 ? "good" : "bad"), text: (profit >= 0 ? "+" : "−") + money2(Math.abs(profit)) + " profit" }) : null,
      last ? el("div", { "class": "small", text: showDay(last) }) : null);
  }

  /* ---------- Listings ---------- */
  function listingsView(box, top) {
    var forSale = items().filter(function (it) { return statusOf(it) === "stock" && matches(it); });
    var online = forSale.filter(function (it) { return listings(it).length; });
    var stale = online.filter(function (it) { return listings(it).some(isStale); });
    var unlisted = forSale.filter(function (it) { return !listings(it).length; });
    var panel = el("section", { "class": "panel list" }, top || null, subtabs([
      { id: "online", label: "Online", count: online.length },
      { id: "stale", label: "Online > " + STALE_DAYS + " days", count: stale.length },
      { id: "unlisted", label: "Not listed yet", count: unlisted.length }
    ], "listings"));
    var help = { online: "Everything you have online, oldest ad first.",
      stale: "These ads have been online for a week or more and have probably sunk in the search results. Place them again (delete the old ad and post it anew), then tap “Placed again today”.",
      unlisted: "For sale but not online yet. Write the ad once here, with photos, so you can post it on every site in a minute." }[pui.listings];
    if (help) panel.append(el("p", { "class": "fav-note", text: help }));
    var list = pui.listings === "stale" ? stale : pui.listings === "unlisted" ? unlisted : online;
    var oldestAd = function (it) { return listings(it).reduce(function (m, l) { return l.since && l.since < m ? l.since : m; }, "9999"); };
    list.slice().sort(function (a, b) { return byGroup(a, b) || oldestAd(a).localeCompare(oldestAd(b)); }).forEach(function (it) { panel.append(listingCard(it)); });
    if (!list.length) panel.append(el("p", { "class": "empty", text: pui.listings === "stale" ? "No ads older than a week. 👍" :
      pui.listings === "unlisted" ? "Everything for sale is online." : "Nothing online yet. Add an ad from “Not listed yet”." }));
    box.append(panel);
  }
  function listingCard(it) {
    var card = el("article", { "class": "pcard" });
    var head = el("div", { "class": "pcard-head" }, thumb(it),
      el("div", { "class": "c-main" },
        el("button", { type: "button", "class": "title plain", text: it.name || "(no name)", onclick: function () { editItem(it); } }),
        el("div", { "class": "meta" }, it.category ? el("span", { "class": "tag", text: it.category }) : null,
          el("span", { text: "paid " + money2(it.paid) + (qtyOf(it) > 1 ? " for " + qtyOf(it) + " pieces" : "") }),
          el("span", { text: "in stock " + (daysSince(saleStart(it)) != null ? daysSince(saleStart(it)) + " days" : "–") }))),
      el("div", { "class": "c-actions" }, el("button", { type: "button", "class": "pbtn", text: "Sold…", onclick: function () { sellItem(it); } })));
    card.append(head);

    var rows = el("div", { "class": "plistings" });
    listings(it).forEach(function (l) {
      var url = safeUrl(l.url), d = daysSince(l.since);
      rows.append(el("div", { "class": "plisting" + (isStale(l) ? " stale" : "") },
        el("span", { "class": "pbadge p-" + slug(l.platform), text: platformLabel(l.platform) }),
        el("span", { "class": "num strong", text: l.price != null ? money2(l.price) : "–" }),
        el("span", { "class": isStale(l) ? "small soon" : "small", text: "online since " + showDay(l.since) + (d != null ? " (" + (d === 0 ? "today" : d + " days") + ")" : "") +
          (handled(l) !== l.since ? " · left online on purpose " + showDay(l.leftUp) : "") }),
        url ? el("a", { href: url, target: "_blank", rel: "noopener", text: "Open ad ↗" }) : null,
        el("span", { "class": "spacer" }),
        daysSince(handled(l)) ? el("button", { type: "button", "class": "pbtn", text: "Leave online", title: "Keep this ad up (for example because it has likes), but count it as handled today: it moves down the list and loses the red mark", onclick: function () {
          change("Left online " + (it.name || it.id) + " on " + platformLabel(l.platform), function (data) {
            var x = find(data, it.id), m = x && (x.listings || []).filter(function (y) { return y.id === l.id; })[0];
            if (!m) return false;
            m.leftUp = today();
          }).then(function () { toast("Left online, counted as handled today."); }, function () {});
        } }) : null,
        el("button", { type: "button", "class": "pbtn", text: "Placed again today", title: "You deleted the old ad and posted it again", onclick: function () {
          change("Relisted " + (it.name || it.id) + " on " + platformLabel(l.platform), function (data) {
            var x = find(data, it.id), m = x && (x.listings || []).filter(function (y) { return y.id === l.id; })[0];
            if (!m) return false;
            if (!validDay(m.firstSince)) m.firstSince = m.since;
            m.since = today(); m.relisted = (m.relisted || 0) + 1;
          }).then(function () { toast("Marked as placed again today."); }, function () {});
        } }),
        el("button", { type: "button", "class": "btn-link", text: "Remove", onclick: function () {
          change("Ad offline: " + (it.name || it.id) + " on " + platformLabel(l.platform), function (data) {
            var x = find(data, it.id); if (!x) return false;
            x.listings = (x.listings || []).filter(function (y) { return y.id !== l.id; });
          }).catch(function () {});
        } })));
    });
    rows.append(addListingForm(it));
    card.append(rows);
    card.append(adBlock(it));
    return card;
  }
  function addListingForm(it) {
    /* tick every site you placed the ad on: one listing per site, same price and day */
    var used = listings(it).map(function (l) { return l.platform; });
    var free = PLATFORMS.filter(function (p) { return used.indexOf(p.id) < 0; });
    var first = (free[0] || PLATFORMS[PLATFORMS.length - 1]).id;
    var boxes = PLATFORMS.map(function (p) {
      var box = el("input", { type: "checkbox", value: p.id });
      box.checked = p.id === first;
      return { id: p.id, box: box, label: el("label", { "class": "psite" + (used.indexOf(p.id) >= 0 ? " used" : ""),
        title: used.indexOf(p.id) >= 0 ? "Already online there" : "" }, box, " " + p.label) };
    });
    var sites = el("span", { "class": "psites", role: "group", "aria-label": "Sites" }, boxes.map(function (b) { return b.label; }));
    var price = el("input", { type: "text", inputmode: "decimal", placeholder: "Asking price €", "aria-label": "Asking price", value: it.ad && it.ad.price != null ? String(it.ad.price) : "" });
    var since = el("input", { type: "date", value: today(), "aria-label": "Online since" });
    var url = el("input", { type: "url", placeholder: "Link to the ad (optional)", "aria-label": "Link to the ad" });
    var add = el("button", { type: "submit", "class": "pbtn primary", text: "Add" });
    function picked() { return boxes.filter(function (b) { return b.box.checked; }).map(function (b) { return b.id; }); }
    function sync() {  /* one link belongs to one ad: with several sites ticked there's no link field */
      var n = picked().length;
      url.disabled = n > 1; url.placeholder = n > 1 ? "Links: one per site, so none here" : "Link to the ad (optional)";
      if (n > 1) url.value = "";
      add.disabled = !n; add.textContent = n > 1 ? "Add " + n + " ads" : "Add";
    }
    boxes.forEach(function (b) { b.box.addEventListener("change", sync); });
    sync();
    var form = el("form", { "class": "padd" }, el("span", { "class": "small strong", text: "Add an ad on:" }), sites, price, since, url, add);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var ids = picked(); if (!ids.length) return;
      var day = validDay(since.value) ? since.value : today(), cost = amount(price.value);
      var entries = ids.map(function (id) {
        return Object.assign({ id: newId(), platform: id, since: day, price: cost, url: ids.length === 1 ? safeUrl(url.value.trim()) || null : null }, it._kind === "colbert" ? { kind: "colbert" } : {});
      });
      change("Online: " + (it.name || it.id) + " on " + ids.map(platformLabel).join(", "), function (data) {
        var x = find(data, it.id); if (!x) return false;
        x.listings = (x.listings || []).concat(entries);
        if (cost != null) { var adKey = it._kind === "colbert" && x.adColbert ? "adColbert" : "ad"; x[adKey] = x[adKey] || {}; x[adKey].price = cost; }
      }).then(function () { toast(entries.length > 1 ? entries.length + " ads added." : "Ad added."); }, function () {});
    });
    return form;
  }
  function adBlock(it) {
    var ad = it.ad || {}, photos = it.photos || [];
    var block = el("div", { "class": "pad" });
    var text = [ad.title, ad.text].filter(Boolean).join("\n\n");
    block.append(el("div", { "class": "pad-head" }, el("strong", { text: "Your ad" }),
      ad.price != null ? el("span", { "class": "small", text: "asking " + money2(ad.price) }) : null,
      el("span", { "class": "spacer" }),
      ad.title ? copyBtn("Copy title", ad.title) : null,
      ad.text ? copyBtn("Copy text", ad.text) : null,
      ad.titleDe ? copyBtn("DE title", ad.titleDe) : null,
      ad.textDe ? copyBtn("DE text", ad.textDe) : null,
      photos.length ? el("button", { type: "button", "class": "pbtn", text: shareLabel(photos.length), onclick: function (e) { sharePhotos(it, e.currentTarget); } }) : null,
      photos.length && window.showDirectoryPicker ? el("button", { type: "button", "class": "pbtn", text: "Save to folder", title: "Saves the photos in a folder named after this ad, inside a folder you pick once (e.g. Pictures\\verkopen)", onclick: function (e) { savePhotosToFolder(it, e.shiftKey, e.currentTarget); } }) : null,
      it._kind === "colbert" ? el("span", { "class": "small", text: "loose-jacket ad (ask Claude to change it)" }) :
      el("button", { type: "button", "class": "btn-link", text: text || photos.length ? "Edit ad" : "Write the ad", onclick: function () { editItem(it, "ad"); } })));
    if (ad.title) block.append(el("div", { "class": "pad-title", text: ad.title }));
    if (ad.text) block.append(el("div", { "class": "pad-text", text: ad.text }));
    if (ad.textDe) block.append(el("details", { "class": "small" }, el("summary", { text: "German text (eBay.de / Vinted.de)" + (ad.floor != null ? " · lowest price " + money2(ad.floor) : "") }),
      ad.titleDe ? el("div", { "class": "pad-title", text: ad.titleDe }) : null,
      el("div", { "class": "pad-text", text: ad.textDe }),
      ad.textDeNl ? el("div", { "class": "pad-text small", text: "Dutch translation: " + ad.textDeNl }) : null));
    if (photos.length) {
      var strip = el("div", { "class": "pstrip" });
      photos.forEach(function (ph) {
        var img = el("img", { alt: "", "class": "pphoto" });
        blobUrl(ph.path, photoType(ph.path)).then(function (u) { img.src = u; }, function () { img.remove(); });
        strip.append(img);
      });
      block.append(strip);
      photoFiles(it);  /* have the photos ready, so a tap can share them straight away */
    }
    if (!text && !photos.length) block.append(el("p", { "class": "small", text: "No ad text or photos saved yet." }));
    return block;
  }
  function copyBtn(label, value) {
    var b = el("button", { type: "button", "class": "pbtn", text: label });
    b.addEventListener("click", function () {
      var done = function () { b.textContent = "Copied"; setTimeout(function () { b.textContent = label; }, 1500); };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(value).then(done, function () { toast("Couldn't copy."); });
    });
    return b;
  }
  /* on a phone: straight into the Marktplaats or Vinted app; on a laptop: saved to your downloads.
     A phone only opens the share sheet if share() is called right after the tap, so the photos are fetched
     beforehand (when the ad is shown) and shared in groups of at most 10 (Android's limit per share). */
  var SHARE_MAX = 10, fileCache = {}, shareNext = {};
  function photoType(path) { return /\.png$/i.test(path || "") ? "image/png" : /\.webp$/i.test(path || "") ? "image/webp" : "image/jpeg"; }
  function shareLabel(n) { return (navigator.canShare ? "Share" : "Save") + " " + n + " photo" + (n > 1 ? "s" : ""); }
  function photoFiles(it) {
    var photos = it.photos || [], key = it.id + "|" + photos.map(function (ph) { return ph.path; }).join(",");
    if (!fileCache[key]) {
      fileCache[key] = { files: null, p: Promise.all(photos.map(function (ph, i) {
        var type = photoType(ph.path);
        return blobUrl(ph.path, type).then(function (u) { return fetch(u).then(function (r) { return r.blob(); }); })
          .then(function (b) { return new File([b], slug(it.name) + "-" + (i + 1) + "." + type.split("/")[1].replace("jpeg", "jpg"), { type: type }); });
      })) };
      fileCache[key].p.then(function (f) { if (fileCache[key]) fileCache[key].files = f; }, function () { delete fileCache[key]; });
    }
    return fileCache[key];
  }
  function sharePhotos(it, btn) {
    var c = photoFiles(it), n = (it.photos || []).length;
    var label = function (t) { if (btn) btn.textContent = t; };
    if (!c.files) {  /* not downloaded yet: get them, then one more tap shares them */
      label("Loading photos…");
      c.p.then(function () { label(navigator.canShare ? "Tap again to share" : shareLabel(n)); },
        function () { label(shareLabel(n)); toast("Couldn't load the photos. Check your connection and try again."); });
      return;
    }
    var files = c.files;
    if (navigator.canShare && navigator.share) {
      var from = shareNext[it.id] || 0; if (from >= files.length) from = 0;
      var part = files.slice(from, from + SHARE_MAX);
      if (navigator.canShare({ files: part })) {
        var more = from + part.length < files.length;
        navigator.share({ files: part }).then(function () {
          shareNext[it.id] = more ? from + part.length : 0;
          label(more ? "Share photos " + (from + part.length + 1) + "–" + Math.min(files.length, from + part.length + SHARE_MAX) : shareLabel(n));
          if (more) toast("Shared " + part.length + " photos. Tap again for the rest.");
        }, function (e) {
          if (e && e.name === "AbortError") return;  /* you closed the share sheet */
          label(shareLabel(n));
          toast("Sharing didn't work" + (e && e.message ? " (" + e.message + ")" : "") + ". Saving the photos to your downloads instead.");
          downloadFiles(part);
        });
        return;
      }
    }
    downloadFiles(files);
  }
  function downloadFiles(files) {
    files.forEach(function (f, i) {
      setTimeout(function () {
        var a = el("a", { href: URL.createObjectURL(f), download: f.name });
        document.body.append(a); a.click(); a.remove();
      }, i * 300);  /* one at a time, otherwise the browser keeps only the first */
    });
    toast(files.length + " photo" + (files.length > 1 ? "s" : "") + " saved to your downloads.");
  }

  /* laptop (Chrome/Edge): photos go straight into <your folder>\<ad name>\. The folder you pick is remembered in this browser. */
  function dirStore(mode, fn) {
    return new Promise(function (ok, no) {
      var rq = indexedDB.open("auction-dashboard", 1);
      rq.onupgradeneeded = function () { rq.result.createObjectStore("kv"); };
      rq.onerror = function () { no(rq.error); };
      rq.onsuccess = function () {
        var tx, r;
        try { tx = rq.result.transaction("kv", mode); r = fn(tx.objectStore("kv")); }
        catch (e) { rq.result.close(); no(e); return; }  /* e.g. a folder that can't be stored: fail instead of hanging */
        tx.oncomplete = function () { rq.result.close(); ok(r && r.result); }; tx.onerror = function () { rq.result.close(); no(tx.error); };
      };
    });
  }
  /* a step that never answers (a hidden permission bubble, a stuck network request or file write) must not leave
     the button on "Saving…" for ever: give up after ms with a message that says which step got stuck */
  function within(ms, what, p) {
    return new Promise(function (ok, no) {
      var t = setTimeout(function () { var e = new Error(what + " took too long"); e.name = "TimeoutError"; no(e); }, ms);
      p.then(function (v) { clearTimeout(t); ok(v); }, function (e) { clearTimeout(t); no(e); });
    });
  }
  function photoFolder(pickNew, say) {
    var pick = function () {
      say("Pick a folder…");
      return window.showDirectoryPicker({ id: "verkopen", mode: "readwrite", startIn: "pictures" }).then(function (h) {
        return within(3000, "Remembering the folder", dirStore("readwrite", function (st) { return st.put(h, "photoDir"); })).catch(function () {}).then(function () { return h; });
      });
    };
    if (pickNew) return pick();
    return within(3000, "Opening the browser storage", dirStore("readonly", function (st) { return st.get("photoDir"); })).catch(function () { return null; }).then(function (h) {
      if (!h) return pick();
      /* ask only when needed: requestPermission shows a small bubble under the address bar that is easy to miss */
      var q = h.queryPermission ? h.queryPermission({ mode: "readwrite" }) : Promise.resolve("prompt");
      return q.then(function (p) {
        if (p === "granted") return h;
        say("Allow access in the bubble at the top…");
        return within(60000, "Waiting for permission to use " + h.name, h.requestPermission({ mode: "readwrite" }))
          .then(function (p2) { return p2 === "granted" ? h : pick(); });
      });
    });
  }
  function savePhotosToFolder(it, pickNew, btn) {
    var photos = it.photos || [], name = slug((it.ad && it.ad.title) || it.name) || it.id;
    var say = function (t) { if (btn) { btn.textContent = t; btn.title = t + " (Shift+click: pick another folder)"; } };
    if (btn && btn.dataset.busy) return;
    if (btn) btn.dataset.busy = "1";
    var done = function () { if (btn) delete btn.dataset.busy; };
    say("Saving…");
    photoFolder(pickNew, say).then(function (root) {
      return within(15000, "Making the folder " + name, root.getDirectoryHandle(name, { create: true })).then(function (dir) {
        return photos.reduce(function (chain, ph, i) {
          return chain.then(function () {
            say("Saving " + (i + 1) + "/" + photos.length + "…");
            var type = photoType(ph.path), file = name + "-" + (i + 1) + "." + type.split("/")[1].replace("jpeg", "jpg");
            return within(30000, "Downloading photo " + (i + 1), blobUrl(ph.path, type).then(function (u) { return fetch(u).then(function (r) { return r.blob(); }); })).then(function (b) {
              return within(30000, "Writing " + file, dir.getFileHandle(file, { create: true }).then(function (fh) {
                return fh.createWritable().then(function (w) { return w.write(b).then(function () { return w.close(); }); });
              }));
            });
          });
        }, Promise.resolve());
      }).then(function () {
        done();
        say("Saved ✓");
        setTimeout(function () { say("Save to folder"); }, 4000);
        toast(photos.length + " photos saved in " + root.name + "\\" + name + ".");
      });
    }).catch(function (e) {
      done();
      say("Save to folder");
      if (e && e.name === "AbortError") return;  /* picker cancelled */
      /* the remembered folder was moved, renamed or deleted: forget it and ask again */
      if (e && e.name === "NotFoundError" && !pickNew) {
        dirStore("readwrite", function (st) { return st.delete("photoDir"); }).catch(function () {});
        toast("Your photo folder can't be found any more (moved or renamed?). Pick it again.");
        return savePhotosToFolder(it, true, btn);
      }
      if (e && e.name === "SecurityError") { toast("Click Save to folder once more to pick your photo folder."); return; }
      if (e && e.name === "TimeoutError") {
        toast(e.message + ". Click Save to folder again, or Shift+click to pick the folder again. Saving to your downloads now.");
        var c = photoFiles(it);
        within(30000, "Downloading the photos", c.p).then(downloadFiles, function () { toast("Couldn't load the photos either. Check your connection."); });
        return;
      }
      toast("Couldn't save the photos" + (e && e.message ? ": " + e.message : "") + ".");
    });
  }

  /* ---------- Finance ---------- */
  function saleYear(r) {
    if (r.date) return r.date.slice(0, 4);
    return validDay(r.it.bought) ? r.it.bought.slice(0, 4) : null;
  }
  function moneyView(box) {
    var all = items().filter(matches);
    var R = realProfits(false), RA = realProfits(true);
    var rows = [];
    all.forEach(function (it) {
      if (it.personal) return;  /* bought for yourself and sold later to get rid of it: not resale profit */
      sales(it).forEach(function (s, i) {
        rows.push({ it: it, s: s, i: i, date: validDay(s.date) ? s.date : null, cost: saleCost(it, s), price: s.price || 0, unpaid: !!s.unpaid,
          real: s.unpaid ? null : R.real.get(s) || 0, realIfPaid: RA.real.get(s) || 0 });
      });
    });
    /* a sale the buyer hasn't paid yet counts once it's paid */
    var waiting = rows.filter(function (r) { return r.unpaid; }), all0 = rows;
    rows = rows.filter(function (r) { return !r.unpaid; });
    var rev = rows.reduce(function (t, r) { return t + r.price; }, 0);
    var cost = rows.reduce(function (t, r) { return t + r.cost; }, 0);
    var real = rows.reduce(function (t, r) { return t + r.real; }, 0);
    var soon = all0.reduce(function (t, r) { return t + r.realIfPaid; }, 0) - real;
    var withNew = all.filter(function (it) { return savedOf(it) != null; });
    var saved = withNew.reduce(function (t, it) { return t + savedOf(it); }, 0);
    var inStock = all.reduce(function (t, it) { return t + stockValue(it); }, 0);
    var goal = goalPanel();
    if (goal) box.append(goal);
    var cap = capitalPanel();
    if (cap) box.append(cap);
    box.append(platformPanel());
    /* Diede 15-12: profit this year and profit over all years as two tiles. A sale counts in the year it was sold;
       an old sale without a date counts in the year it was bought. */
    var year = String(new Date().getFullYear());
    var yr = rows.filter(function (r) { return saleYear(r) === year; });
    var yRev = yr.reduce(function (t, r) { return t + r.price; }, 0), yCost = yr.reduce(function (t, r) { return t + r.cost; }, 0);
    var yReal = yr.reduce(function (t, r) { return t + r.real; }, 0);
    var waitNote = waiting.length && Math.abs(soon) >= 0.5 ? " · " + money(soon) + " more once " + (waiting.length === 1 ? "1 buyer pays" : waiting.length + " buyers pay") : "";
    box.append(tiles([
      { label: "Profit " + year, value: money(yReal), note: "real profit from sales in " + year + " · per piece " + money(yRev - yCost) +
        " (" + pctOf(yRev - yCost, yCost) + " of what the sold pieces cost)" + waitNote, primary: true },
      { label: "Total profit", value: money(real), note: "real profit over all years: only what came in after a purchase had paid itself back" +
        " · per piece " + money(rev - cost) + " (" + pctOf(rev - cost, cost) + " of what the sold pieces cost)" },
      { label: "Saved", value: money(saved), note: "new price minus what you paid, on the " + withNew.length + " items you kept for yourself" },
      { label: "Money in stock", value: money(inStock), note: "paid for what's still for sale" }
    ]));

    var lotsBox = lotsPanel(R.lots);
    if (lotsBox) box.append(lotsBox);

    box.append(exportPanel());

    var chartPanel = el("section", { "class": "panel pchart" }, el("h2", { text: "Real profit over time" }));
    chartPanel.append(profitChart(rows));
    box.append(chartPanel);

    /* per category */
    var cats = {};
    rows.forEach(function (r) {
      var c = r.it.category || "Other", g = cats[c] = cats[c] || { n: 0, rev: 0, cost: 0, real: 0, days: [] };
      g.n += r.s.qty || 1; g.rev += r.price; g.cost += r.cost; g.real += r.real;
      var st = saleStart(r.it), d = r.date && validDay(st) ? Math.round((Date.parse(r.date) - Date.parse(st)) / 86400000) : null;
      if (d != null && d >= 0) g.days.push(d);
    });
    var catTable = el("table", { "class": "ptable" }, el("thead", null, el("tr", null,
      ["Category", "Sold", "Sold for", "Real profit", "Margin per piece", "Days to sell"].map(function (h, i) { return el("th", { "class": i ? "amt" : "", text: h }); }))));
    var tb = el("tbody");
    Object.keys(cats).sort(function (a, b) { return (cats[b].real - cats[a].real) || ((cats[b].rev - cats[b].cost) - (cats[a].rev - cats[a].cost)); }).forEach(function (c) {
      var g = cats[c], med = g.days.length ? g.days.slice().sort(function (a, b) { return a - b; })[Math.floor(g.days.length / 2)] : null;
      tb.append(el("tr", null, el("td", { text: c }), el("td", { "class": "amt", text: String(g.n) }), el("td", { "class": "amt", text: money(g.rev) }),
        el("td", { "class": "amt " + (g.real >= 0 ? "good" : "bad"), text: money(g.real) }), el("td", { "class": "amt", text: pctOf(g.rev - g.cost, g.cost) }),
        el("td", { "class": "amt", text: med != null ? med + " (median)" : "–" })));
    });
    catTable.append(tb);
    box.append(el("section", { "class": "panel ptablebox" }, el("h2", { text: "Per category" }),
      rows.length ? el("div", { "class": "scrollx" }, catTable) : el("p", { "class": "empty", text: "No sales yet. Tap “Sold…” on an item when it's sold." })));

    /* every sale */
    var saleTable = el("table", { "class": "ptable" }, el("thead", null, el("tr", null,
      ["Sold on", "Item", "Where", "Sold for", "Cost", "Profit per piece", "Margin", "Real profit"].map(function (h, i) { return el("th", { "class": i > 2 ? "amt" : "", text: h }); }))));
    var sb = el("tbody");
    all0.slice().sort(function (a, b) { return (b.unpaid - a.unpaid) || String(b.date || b.it.bought || "").localeCompare(String(a.date || a.it.bought || "")); }).forEach(function (r) {
      var p = r.price - r.cost;
      sb.append(el("tr", r.unpaid ? { "class": "unpaid" } : null,
        el("td", { text: r.date ? showDay(r.date) : "date unknown" }),
        el("td", null, el("button", { type: "button", "class": "btn-link", text: r.it.name, onclick: function () { editItem(r.it); } }),
          (r.s.qty || 1) > 1 ? el("span", { "class": "small", text: " × " + r.s.qty }) : null,
          r.s.note ? el("div", { "class": "small", text: r.s.note }) : null,
          r.unpaid ? el("div", { "class": "small" }, el("span", { "class": "tag muted", text: "⏳ not paid yet" }), " ",
            el("button", { type: "button", "class": "pbtn", text: "Paid ✓", onclick: function () { salePaid(r.it, r.i, true); } }), " ",
            el("button", { type: "button", "class": "btn-link", text: "Fell through", onclick: function () { salePaid(r.it, r.i, false); } })) : null),
        el("td", { text: r.s.platform ? platformLabel(r.s.platform) : "–" }),
        el("td", { "class": "amt", text: money2(r.price) }), el("td", { "class": "amt", text: money2(r.cost) }),
        el("td", { "class": "amt " + (p >= 0 ? "good" : "bad"), text: money2(p) }), el("td", { "class": "amt", text: pctOf(p, r.cost) }),
        el("td", { "class": "amt " + ((r.unpaid ? r.realIfPaid : r.real) >= 0 ? "good" : "bad"), title: "What this sale added once its purchase had paid itself back", text: r.unpaid ? "(" + money2(r.realIfPaid) + ")" : money2(r.real) })));
    });
    saleTable.append(sb);
    if (all0.length) box.append(el("section", { "class": "panel ptablebox" }, el("h2", { text: "Every sale" }), el("div", { "class": "scrollx" }, saleTable),
      el("p", { "class": "small", text: "Margin = profit per piece as a share of what the sold piece cost you, the same as the max bids on the Lots tab. For a lot of several pieces each piece costs its share of the price. Real profit = what the sale added once its whole purchase had paid itself back; until then it is € 0." })));
  }
  /* sold per platform this calendar year, EVERYTHING (also own stuff sold at € 0 cost, personal):
     platforms report sellers to the tax office from 30 sales or € 2.000 a year per platform (DAC7, Diede 9-11) */
  function platformPanel() {
    var year = today().slice(0, 4), per = {};
    items().forEach(function (it) {
      sales(it).forEach(function (s) {
        if (!validDay(s.date) || s.date.slice(0, 4) !== year || !s.platform) return;  /* no platform: not counted for DAC7 (Diede 22-11) */
        var k = s.platform, g = per[k] = per[k] || { n: 0, rev: 0, waiting: 0 };
        g.n += s.qty || 1;
        if (s.unpaid) g.waiting += s.price || 0; else g.rev += s.price || 0;
      });
    });
    var keys = Object.keys(per).sort(function (a, b) { return per[b].rev - per[a].rev; });
    var LIMIT = 2000, MAXN = 30;
    var tb = el("tbody");
    keys.forEach(function (k) {
      var g = per[k], warn = g.rev + g.waiting >= LIMIT * 0.75 || g.n >= MAXN * 0.75;
      tb.append(el("tr", null, el("td", { text: platformLabel(k) }),
        el("td", { "class": "amt" + (g.n >= MAXN ? " bad" : ""), text: g.n + " / " + MAXN }),
        el("td", { "class": "amt" + (g.rev >= LIMIT ? " bad" : ""), text: money(g.rev) + " / " + money(LIMIT) +
          (g.waiting ? " (+" + money(g.waiting) + " not paid yet)" : "") + (warn ? " ⚠" : "") })));
    });
    var tot = keys.reduce(function (t, k) { return t + per[k].rev; }, 0);
    var table = el("table", { "class": "ptable" }, el("thead", null, el("tr", null,
      ["Platform", "Sales", "Sold for"].map(function (h, i) { return el("th", { "class": i ? "amt" : "", text: h }); }))), tb);
    return el("section", { "class": "panel ptablebox" }, el("h2", { text: "Sold per platform in " + year }),
      keys.length ? el("div", { "class": "scrollx" }, table) : el("p", { "class": "empty", text: "No sales with a date in " + year + " yet." }),
      el("p", { "class": "small", text: "All sales with a platform, also your own things sold at € 0 cost. Total " + money(tot) + ". A platform passes your data to the tax office once you reach 30 sales or " +
        money(LIMIT) + " in a year on that platform (DAC7). ⚠ = 75% of either." }));
  }
  /* the monthly profit goal (watchlist.yml settings.monthly_goal): paid sales this calendar month against the goal,
     always over everything (not the search or category filter), the same sums as "Total profit" */
  function goalPanel() {
    var goal = AD.settings ? +(AD.settings().monthly_goal || 0) : 0;
    if (!(goal > 0)) return null;
    var now = today(), month = now.slice(0, 7);
    var done = 0, n = 0, waiting = 0, last90 = [], since = new Date(Date.parse(now) - 90 * 86400000).toISOString().slice(0, 10);
    var R = realProfits(false), RA = realProfits(true);
    items().forEach(function (it) {
      if (it.personal) return;
      sales(it).forEach(function (s) {
        if (!validDay(s.date)) return;
        if (s.unpaid) { if (s.date.slice(0, 7) === month) waiting += RA.real.get(s) || 0; return; }
        if (s.date.slice(0, 7) === month) { done += R.real.get(s) || 0; n++; }
        if (s.date >= since) last90.push((s.price || 0) - saleCost(it, s));
      });
    });
    /* still to sell before the purchases with stock left have paid themselves back: no profit until then */
    var toRecover = R.lots.reduce(function (t, l) { return t + (l.open ? Math.max(0, l.cost - l.back) : 0); }, 0);
    var y = +month.slice(0, 4), m = +month.slice(5, 7), days = new Date(Date.UTC(y, m, 0)).getUTCDate(), day = +now.slice(8, 10);
    var left = days - day, togo = Math.max(0, goal - done);
    var avg = last90.length ? last90.reduce(function (t, p) { return t + p; }, 0) / last90.length : null;
    var bar = el("div", { "class": "goalbar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(goal), "aria-valuenow": String(Math.round(Math.max(0, done))) },
      el("div", { "class": "fill" + (done >= goal ? " done" : ""), style: "width:" + Math.max(0, Math.min(100, done / goal * 100)).toFixed(1) + "%" }),
      el("div", { "class": "pace", title: "Where you'd be on a steady pace today", style: "left:" + Math.min(100, day / days * 100).toFixed(1) + "%" }));
    var lines = [];
    if (done >= goal) lines.push("Goal reached this month 🎉");
    else {
      var pace = goal * day / days;
      lines.push(money(togo) + " to go in " + left + (left === 1 ? " day" : " days") + " · " +
        (done >= pace ? "ahead of" : "behind") + " a steady pace (" + money(pace) + " by today)");
      if (toRecover >= 1) lines.push("First " + money(toRecover) + " more in sales to pay back what you bought (see “Purchases paid back”); only what comes in after that is profit.");
      if (avg != null && avg > 0) {
        var need = Math.ceil(togo / avg);
        lines.push("Your sales of the last 90 days made " + money(avg) + " profit per piece (" + last90.length + (last90.length === 1 ? " sale" : " sales") +
          "): about " + need + " more " + (need === 1 ? "sale" : "sales") + (toRecover >= 1 ? " after that" : "") + " this month" + (left > 6 ? ", " + Math.ceil(need / Math.max(1, left / 7)) + " a week" : "") + ".");
      } else lines.push("No paid sales in the last 90 days yet, so no estimate of how many sales that takes.");
    }
    if (Math.abs(waiting) >= 0.5) lines.push(money(waiting) + " more once buyers of this month pay.");
    return el("section", { "class": "panel pgoal" }, el("h2", { text: "Goal this month" }),
      el("div", { "class": "goalnum num" }, money(done), el("span", { "class": "of", text: " of " + money(goal) + " real profit · " + n + (n === 1 ? " sale" : " sales") })),
      bar, lines.map(function (t) { return el("p", { "class": "small", text: t }); }),
      el("p", { "class": "small", text: "Change the goal in watchlist.yml (settings → monthly_goal)." }));
  }
  /* per purchase: what has come back from paid sales against what it cost; the ones still being paid back first */
  function lotsPanel(lots) {
    var show = lots.filter(function (l) { return l.back > 0 || l.open; });
    if (!show.length) return null;
    show.sort(function (a, b) {
      var pa = a.back >= a.cost, pb = b.back >= b.cost;
      return (b.open - a.open) || (pa - pb) || (b.cost - a.cost);
    });
    var list = el("div", { "class": "plots" });
    show.forEach(function (l) {
      var paid = l.back >= l.cost, pct = l.cost > 0 ? Math.min(100, l.back / l.cost * 100) : 100;
      var bits = [paid ? (l.open ? "Paid back ✓ · " + money(l.profit) + " real profit so far" : (l.profit >= 0 ? "Paid back ✓ · " + money(l.profit) + " profit" : "Sold out · " + money(l.profit) + " loss"))
        : money(l.cost - l.back) + " to go before it makes profit" + (l.open ? "" : " · sold out: " + money(l.profit) + " loss")];
      if (l.keptCost >= 0.5) bits.push(money(l.keptCost) + " for pieces you kept is not counted (that's under Saved)");
      list.append(el("div", { "class": "plot" },
        el("div", { "class": "plot-head" }, el("strong", { text: l.name }), el("span", { "class": "num", text: money(l.back) + " of " + money(l.cost) + " back" })),
        el("div", { "class": "goalbar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(Math.round(l.cost)), "aria-valuenow": String(Math.round(l.back)) },
          el("div", { "class": "fill" + (paid ? " done" : ""), style: "width:" + pct.toFixed(1) + "%" })),
        el("p", { "class": "small", text: bits.join(" · ") })));
    });
    return el("section", { "class": "panel pgoal" }, el("h2", { text: "Purchases paid back" }), list,
      el("p", { "class": "small", text: "One purchase = one invoice (or one lot you split into pieces). Sales only count as profit once the purchase has paid itself back." }));
  }
  /* working capital towards watchlist.yml settings.capital_goal (Diede, 2026-11-12: build up to € 5000 to buy lots,
     then the monthly profit goes to the stock market). Diede 2026-12-06: capital = what you paid for what's still for
     sale + REAL profit only (a purchase counts as profit once it has paid itself back), so money that is still repaying
     an open purchase does not count yet. Without items bought for yourself (personal) or kept. Same as finance_summary.py */
  function capitalPanel() {
    var goal = AD.settings ? +(AD.settings().capital_goal || 0) : 0;
    if (!(goal > 0)) return null;
    var stock = 0, profit = 0;
    items().forEach(function (it) { if (!it.personal) stock += stockValue(it); });
    realProfits(false).real.forEach(function (v) { profit += v; });
    var have = stock + profit, reached = have >= goal;
    var bar = el("div", { "class": "goalbar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(goal), "aria-valuenow": String(Math.round(Math.max(0, have))) },
      el("div", { "class": "fill" + (reached ? " done" : ""), style: "width:" + Math.max(0, Math.min(100, have / goal * 100)).toFixed(1) + "%" }));
    var monthly = AD.settings ? +(AD.settings().monthly_goal || 0) : 0, togo = Math.max(0, goal - have);
    var lines = [money(stock) + " in stock (what you paid for what's still for sale) + " + money(profit) + " real profit (only purchases that have paid themselves back)."];
    if (reached) lines.push("Reached 🎉 From now on, put the profit of each month into the stock market and keep this amount for buying lots.");
    else {
      lines.push(money(togo) + " to go" + (monthly > 0 ? ": about " + Math.ceil(togo / monthly) + " months at " + money(monthly) + " profit a month" : "") + ".");
      lines.push("Once you have " + money(goal) + ", the profit of each month goes to the stock market.");
    }
    return el("section", { "class": "panel pgoal" }, el("h2", { text: "Working capital" }),
      el("div", { "class": "goalnum num" }, money(have), el("span", { "class": "of", text: " of " + money(goal) })),
      bar, lines.map(function (t) { return el("p", { "class": "small", text: t }); }),
      el("p", { "class": "small", text: "Change the goal in watchlist.yml (settings → capital_goal)." }));
  }
  /* one year of purchases and sales as a spreadsheet (for your tax return): opens in Excel with Dutch number format */
  function exportPanel() {
    var years = {};
    items().forEach(function (it) {
      if (validDay(it.bought)) years[it.bought.slice(0, 4)] = 1;
      sales(it).forEach(function (x) { if (validDay(x.date)) years[x.date.slice(0, 4)] = 1; });
    });
    var list = Object.keys(years).sort().reverse();
    var sel = el("select", { "aria-label": "Year" });
    list.forEach(function (y) { sel.append(el("option", { value: y, text: y })); });
    return el("section", { "class": "panel ptablebox" }, el("h2", { text: "Overview per year" }),
      el("p", { "class": "small", text: "Everything you bought and sold in one year, with invoice numbers, as a spreadsheet: handy for your tax return. The invoices themselves are under each item (Edit)." }),
      el("div", { "class": "padd" }, sel, el("button", { type: "button", "class": "pbtn primary", text: "Download (Excel, .csv)", onclick: function () { downloadYear(sel.value); } })));
  }
  function downloadYear(year) {
    var num = function (v) { return v == null || !isFinite(v) ? "" : (Math.round(v * 100) / 100).toFixed(2).replace(".", ","); };
    var cell = function (v) { v = v == null ? "" : String(v); return /[";\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
    var rows = [["Type", "Date", "Item", "Category", "Pieces", "Paid, all in (€)", "Invoice", "Where from", "Sold for (€)", "Platform", "Cost of what was sold (€)", "Profit (€)", "Paid by buyer", "Status now"]];
    items().forEach(function (it) {
      if (String(it.bought || "").slice(0, 4) === year) {
        rows.push(["Purchase", it.bought, it.name, it.category, qtyOf(it), num(it.paid), it.invoice, it.source, "", "", "", "", "", STATUS[statusOf(it)]]);
      }
      sales(it).forEach(function (x) {
        if (String(x.date || "").slice(0, 4) !== year) return;
        var c = saleCost(it, x);
        rows.push(["Sale", x.date, it.name, it.category, x.qty || 1, "", it.invoice, it.source, num(x.price), x.platform ? platformLabel(x.platform) : "", num(c), num((x.price || 0) - c), x.unpaid ? "not yet" : "yes", STATUS[statusOf(it)]]);
      });
    });
    var undated = items().reduce(function (n, it) { return n + sales(it).filter(function (x) { return !validDay(x.date); }).length; }, 0);
    var text = "\ufeffsep=;\r\n" + rows.map(function (r) { return r.map(cell).join(";"); }).join("\r\n") + "\r\n";
    var url = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
    var a = el("a", { href: url, download: "auction-overview-" + year + ".csv" });
    document.body.append(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 60000);
    toast((rows.length - 1) + " rows for " + year + "." + (undated ? " " + undated + " older sales have no date and aren't in any year." : ""));
  }

  /* paid: the money is in. Not paid (fell through): the sale goes and the item is for sale again */
  function salePaid(it, i, paid) {
    var s0 = sales(it)[i];
    if (!s0) return;
    if (!paid && !confirm("Remove this sale of “" + (it.name || "item") + "” and put it back up for sale?")) return;
    change((paid ? "Paid: " : "Sale fell through: ") + (it.name || it.id), function (data) {
      var x = find(data, it.id); if (!x) return false;
      var k = (x.sales || []).findIndex(function (s) { return s.date === s0.date && s.price === s0.price && !!s.unpaid; });
      if (k < 0) return false;
      if (paid) { delete x.sales[k].unpaid; x.sales[k].paidOn = today(); return; }
      x.sales.splice(k, 1);
      if (soldQty(x) < qtyOf(x)) x.status = "stock";
    }).then(function () { toast(paid ? "Marked as paid." : "Sale removed. It's for sale again."); }, function () {});
  }
  function svg(tag, attrs) {
    var e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs || {}).forEach(function (k) { if (k === "text") e.textContent = attrs[k]; else e.setAttribute(k, attrs[k]); });
    return e;
  }
  /* cumulative profit, one step per sale; sales without a date count from before the first dated one */
  function profitChart(rows) {
    var undated = rows.filter(function (r) { return !r.date; });
    var dated = rows.filter(function (r) { return r.date; }).sort(function (a, b) { return a.date.localeCompare(b.date); });
    var start = undated.reduce(function (t, r) { return t + r.real; }, 0);
    if (!dated.length) {
      return el("p", { "class": "small", text: rows.length ? "Total profit so far: " + money(start) + ". Sales you record from now on (with their date) build the line here." :
        "Your profit builds up here as you record sales." });
    }
    var pts = [{ t: Date.parse(dated[0].date) - 86400000 * 7, v: start }], run = start;
    dated.forEach(function (r) { run += r.real; pts.push({ t: Date.parse(r.date), v: run, r: r }); });
    pts.push({ t: Math.max(Date.parse(today()), pts[pts.length - 1].t), v: run });
    var W = 760, H = 220, L = 56, R = 12, T = 12, B = 28;
    var t0 = pts[0].t, t1 = pts[pts.length - 1].t || t0 + 1;
    var vs = pts.map(function (p) { return p.v; }), lo = Math.min(0, Math.min.apply(null, vs)), hi = Math.max(1, Math.max.apply(null, vs));
    var x = function (t) { return L + (t - t0) / Math.max(1, t1 - t0) * (W - L - R); };
    var y = function (v) { return T + (hi - v) / (hi - lo) * (H - T - B); };
    var s = svg("svg", { viewBox: "0 0 " + W + " " + H, "class": "pline", role: "img", "aria-label": "Cumulative real profit, now " + money(run) });
    [lo, (lo + hi) / 2, hi].forEach(function (v) {
      s.append(svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), "class": "grid" }));
      s.append(svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end", text: money(v) }));
    });
    if (lo < 0) s.append(svg("line", { x1: L, x2: W - R, y1: y(0), y2: y(0), "class": "base" }));
    var d = "M" + x(pts[0].t) + "," + y(pts[0].v);
    for (var i = 1; i < pts.length; i++) d += "H" + x(pts[i].t) + "V" + y(pts[i].v);
    s.append(svg("path", { d: d, "class": "line" }));
    pts.forEach(function (p) {
      if (!p.r) return;
      var c = svg("circle", { cx: x(p.t), cy: y(p.v), r: 3.5, "class": "dot" });
      c.append(svg("title", { text: showDay(p.r.date) + ": " + p.r.it.name + " " + money2(p.r.real) + " real profit · total " + money(p.v) }));
      s.append(c);
    });
    s.append(svg("text", { x: L, y: H - 8, text: showDay(new Date(t0).toISOString().slice(0, 10)) }));
    s.append(svg("text", { x: W - R, y: H - 8, "text-anchor": "end", text: showDay(new Date(t1).toISOString().slice(0, 10)) }));
    return el("div", { "class": "pchart-box" }, s);
  }

  /* ---------- Pickups ---------- */
  var MONTHS = { jan: 0, feb: 1, mar: 2, mrt: 2, apr: 3, may: 4, mei: 4, jun: 5, jul: 6, aug: 7, sep: 8, oct: 9, okt: 9, nov: 10, dec: 11 };
  var WON_DAYS = 2;  /* favorites that closed in the last two days: did you win them? After that they leave the list (Diede, 5 Nov) */
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  /* the pickup text of the scan, "Fri 6 Nov, 08:45–12:00" (or Dutch "vr 6 nov 08:45-12:00"), as { date, from, to }.
     The year is the first one that puts the day on or after the closing day. */
  function parseWhen(text, after) {
    var s = String(text || ""), out = {};
    var m = s.match(/(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?/);
    if (m && MONTHS[m[2].toLowerCase()] != null) {
      var base = validDay(after) ? after : today(), y = +base.slice(0, 4);
      var md = "-" + pad(MONTHS[m[2].toLowerCase()] + 1) + "-" + pad(+m[1]);
      out.date = y + md < base ? (y + 1) + md : y + md;
    }
    var t = s.match(/(\d{1,2})[:.](\d{2})\s*[–-]\s*(\d{1,2})[:.](\d{2})/);
    if (t) { out.from = pad(+t[1]) + ":" + t[2]; out.to = pad(+t[3]) + ":" + t[4]; }
    return out;
  }
  var weekdayFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", weekday: "short", day: "numeric", month: "short" });
  function dayLabel(iso) {
    var d = -daysSince(iso);
    return d === 0 ? "today" : d === 1 ? "tomorrow" : weekdayFmt.format(new Date(Date.parse(iso)));
  }
  /* a pickup without day or address yet (todo) still shows, so you fill it in */
  function hasPickup(p) { return !!(p && (p.date || p.address || p.todo)); }
  function pending(it) { return hasPickup(it.pickup) && !it.pickup.done; }
  function hours(p) { return p.from ? p.from + (p.to ? "–" + p.to : "") : "time not set"; }
  /* items to collect, as stops: one address on one day, earliest time first */
  function stops(done, filtered) {
    var by = {}, list = [];
    items().forEach(function (it) {
      if (filtered && !matches(it)) return;
      var p = it.pickup;
      if (!hasPickup(p) || !!p.done !== done) return;
      var k = (p.date || "") + "|" + String(p.address || "").trim().toLowerCase();
      if (!by[k]) { by[k] = { key: k, date: p.date || null, address: p.address || "", from: p.from, to: p.to, items: [] }; list.push(by[k]); }
      var s = by[k];
      if (p.from && (!s.from || p.from < s.from)) s.from = p.from;
      if (p.to && (!s.to || p.to > s.to)) s.to = p.to;
      s.items.push(it);
    });
    return list.sort(function (a, b) {
      return String(a.date || "9999").localeCompare(String(b.date || "9999")) || String(a.from || "99").localeCompare(String(b.from || "99"));
    });
  }
  /* distance and driving time from the scan, when one of its lots is at this address */
  function tripTo(address) {
    var a = String(address || "").trim().toLowerCase(), hit = null;
    if (a) (AD.lots ? AD.lots() : []).some(function (l) { if (l.trip && String(l.pickup || "").trim().toLowerCase() === a) { hit = l.trip; return true; } return false; });
    return hit;
  }
  function mapsUrl(address) { return "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(address); }
  function routeUrl(list) {  /* from where you are, past every stop of the day in time order */
    var addr = list.map(function (s) { return s.address; }).filter(Boolean);
    var q = { api: "1", destination: addr[addr.length - 1], travelmode: "driving" };
    if (addr.length > 1) q.waypoints = addr.slice(0, -1).join("|");
    return "https://www.google.com/maps/dir/?" + new URLSearchParams(q).toString();
  }

  /* calendar: Dutch times as UTC, so every calendar app reads them the same */
  var amsFmt = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Amsterdam", year: "numeric", month: "2-digit", day: "2-digit",
                                                  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
  function amsLocal(t) { var p = {}; amsFmt.formatToParts(new Date(t)).forEach(function (x) { p[x.type] = x.value; }); return Date.parse(p.year + "-" + p.month + "-" + p.day + "T" + p.hour + ":" + p.minute + ":" + p.second + "Z"); }
  function utcStamp(day, hm) {
    var want = Date.parse(day + "T" + hm + ":00Z"), t = want - 3600000;
    for (var i = 0; i < 3; i++) t += want - amsLocal(t);
    return new Date(t).toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
  }
  function nextDay(iso) { return new Date(Date.parse(iso) + 86400000).toISOString().slice(0, 10); }
  function stopEvent(s) {
    var names = s.items.map(function (it) { return it.name || "item"; });
    var trip = tripTo(s.address);
    var details = s.items.map(function (it) {
      return "• " + (it.name || "item") + (qtyOf(it) > 1 ? " (" + qtyOf(it) + " pieces)" : "") + (it.invoice ? ", invoice " + it.invoice : "") + (it.url ? "\n  " + it.url : "");
    }).join("\n") + "\nPickup window: " + hours(s) + (trip ? "\nDriving: about " + Math.round(trip.km) + " km, " + Math.round(trip.min) + " min" : "");
    var timed = !!(s.date && s.from);
    return {
      title: "Pickup: " + (names.length > 2 ? names.slice(0, 2).join(", ") + " +" + (names.length - 2) : names.join(", ")),
      location: s.address, details: details, timed: timed,
      start: timed ? utcStamp(s.date, s.from) : s.date.replace(/-/g, ""),
      end: timed ? utcStamp(s.date, s.to && s.to > s.from ? s.to : s.from) : nextDay(s.date).replace(/-/g, ""),
      lead: trip ? Math.round(trip.min) + 15 : 45, uid: s.key.replace(/[^a-z0-9]+/gi, "-") + "@auction-deals"
    };
  }
  function icsText(events) {
    var esc = function (v) { return String(v || "").replace(/\\/g, "\\\\").replace(/;/g, "\;").replace(/,/g, "\\,").replace(/\r?\n/g, "\\n"); };
    var fold = function (line) { var out = []; while (line.length > 74) { out.push(line.slice(0, 74)); line = " " + line.slice(74); } out.push(line); return out.join("\r\n"); };
    var now = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
    var lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//auction-deals//pickups//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH"];
    events.forEach(function (e) {
      lines.push("BEGIN:VEVENT", "UID:" + e.uid, "DTSTAMP:" + now,
        e.timed ? "DTSTART:" + e.start : "DTSTART;VALUE=DATE:" + e.start, e.timed ? "DTEND:" + e.end : "DTEND;VALUE=DATE:" + e.end,
        "SUMMARY:" + esc(e.title), "LOCATION:" + esc(e.location), "DESCRIPTION:" + esc(e.details));
      if (e.timed) lines.push("BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:" + esc("Time to leave: " + e.title), "TRIGGER:-PT" + e.lead + "M", "END:VALARM");
      lines.push("END:VEVENT");
    });
    lines.push("END:VCALENDAR");
    return lines.map(fold).join("\r\n") + "\r\n";
  }
  function downloadIcs(list, name) {
    var url = URL.createObjectURL(new Blob([icsText(list.map(stopEvent))], { type: "text/calendar" }));
    var a = el("a", { href: url, download: name });
    document.body.append(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 60000);
  }
  function googleCalUrl(s) {
    var e = stopEvent(s);
    return "https://calendar.google.com/calendar/render?" + new URLSearchParams({ action: "TEMPLATE", text: e.title,
      dates: e.start + "/" + e.end, location: e.location || "", details: e.details }).toString();
  }

  /* favorites that closed lately and aren't in your stock yet: one click turns a win into a purchase with its pickup */
  function wonToCheck() {
    var now = Date.now(), linked = {}, notWon = {};
    items().forEach(function (it) { if (it.lotKey) linked[it.lotKey] = 1; });
    ((P.data && P.data.wonChecked) || []).forEach(function (k) { notWon[k] = 1; });
    return (AD.favorites ? AD.favorites() : []).filter(function (f) {
      var t = Date.parse(f.closes);
      return f.key && !linked[f.key] && !notWon[f.key] && isFinite(t) && t < now && now - t < WON_DAYS * 86400000;
    }).sort(function (a, b) { return Date.parse(b.closes) - Date.parse(a.closes); });
  }
  function closedDay(f) { var t = Date.parse(f.closes); return isFinite(t) ? dayFmt.format(new Date(t)) : today(); }
  function wonDraft(f) {
    var lot = (AD.lots ? AD.lots() : []).filter(function (l) { return l.key === f.key; })[0] || {};
    var when = parseWhen(f.pickupWhen || lot.pickupWhen, closedDay(f));
    var address = f.pickup || lot.pickup || lot.location || null;
    return {
      name: f.title || "", category: (AD.categories || []).indexOf(f.item) >= 0 ? f.item : "", bought: closedDay(f), status: "stock", url: f.url, lotKey: f.key,
      source: [f.siteName, f.auction].filter(Boolean).join(" · "),
      pickup: { date: when.date || null, from: when.from || null, to: when.to || null, address: address, done: false, todo: true },
      _hint: "Fill in what you paid, all in (it's on your invoice)." + (f.bid ? " The last bid the scan saw was " + money2(f.bid) + "." : "") +
        (when.date && address ? "" : " The pickup " + (address ? "day wasn't" : when.date ? "address wasn't" : "day and address weren't") + " in the lot info: check the auction page or your invoice.")
    };
  }
  function hideWon(list) {  /* not won, or already in your stock: don't ask again (on any device) */
    var keys = list.map(function (f) { return f.key; });
    change(list.length === 1 ? "Checked: " + (list[0].title || list[0].key) : "Checked " + list.length + " closed favorites", function (data) {
      data.wonChecked = (data.wonChecked || []).filter(function (k) { return keys.indexOf(k) < 0; }).concat(keys).slice(-500);
    }).then(function () { toast(list.length === 1 ? "Hidden here. It stays in your favorites." : "List cleared. They stay in your favorites."); }, function () {});
  }
  function collect(s, on) {
    var ids = s.items.map(function (it) { return it.id; });
    change((on ? "Collected at " : "Not collected yet at ") + (s.address || s.date), function (data) {
      data.items.forEach(function (x) {
        if (ids.indexOf(x.id) < 0 || !x.pickup) return;
        x.pickup.done = on;
        if (on) x.pickup.doneOn = today(); else delete x.pickup.doneOn;
      });
    }).then(function () {
      toast(on ? "Collected. It's in your stock, ready for an ad." : "Back on your pickup list.");
    }, function () {});
  }

  function pickupView(box) {
    var todo = stops(false, true), done = stops(true, true), won = wonToCheck(), t = today();
    var planned = todo.filter(function (s) { return s.date; });
    var next = planned.filter(function (s) { return s.date >= t; })[0];
    var late = planned.filter(function (s) { return s.date < t; });
    var wk = weekNoOf(t);
    box.append(tiles([
      { label: "To collect", value: String(todo.reduce(function (n, s) { return n + s.items.length; }, 0)), note: todo.length + (todo.length === 1 ? " address" : " addresses"), primary: true },
      { label: "Next pickup", value: next ? cap(dayLabel(next.date)) : "–", note: next ? (next.from ? hours(next) + " · " : "") + (next.address || "address not set") : "nothing planned" },
      { label: "This week", value: String(planned.filter(function (s) { return s.date >= t && weekNoOf(s.date) === wk; }).length), note: "pickups until Sunday" },
      { label: "Won? Check", value: String(won.length), note: "favorites that closed in the last " + WON_DAYS + " days" }
    ]));

    if (won.length) {
      var wp = el("section", { "class": "panel pday" }, el("div", { "class": "ppanel-head pday-head" }, el("h2", { text: "Did you win these favorites?" }),
        el("span", { "class": "spacer" }),
        won.length > 1 ? el("button", { type: "button", "class": "btn-link small", text: "Hide all " + won.length, onclick: function () { hideWon(won); } }) : null,
        el("p", { "class": "small", style: "flex-basis:100%", text: "They closed lately. “I won it” adds the lot to your stock with the pickup address and time filled in; you add what you paid. “Hide” if you didn't win it or it's already in your stock." })));
      won.forEach(function (f) {
        var u = safeUrl(f.url);
        wp.append(el("div", { "class": "pwon" },
          el("div", null,
            u ? el("a", { "class": "title", href: u, target: "_blank", rel: "noopener", text: f.title || f.key }) : el("span", { "class": "title", text: f.title || f.key }),
            el("div", { "class": "meta small" }, f.siteName ? el("span", { text: f.siteName }) : null,
              el("span", { text: "closed " + showDay(closedDay(f)) }),
              f.bid ? el("span", { text: "last bid seen " + money2(f.bid) }) : null,
              f.maxBid != null ? el("span", { text: "your max " + money2(f.maxBid) }) : null,
              f.pickup ? el("span", { text: "📍 " + f.pickup }) : null)),
          el("div", { "class": "c-actions" },
            el("button", { type: "button", "class": "pbtn primary", text: "I won it", onclick: function () { editItem(null, null, wonDraft(f)); } }),
            el("button", { type: "button", "class": "pbtn", text: "Hide", title: "Not won, or already in your stock", onclick: function () { hideWon([f]); } }))));
      });
      box.append(wp);
    }

    box.append(el("section", { "class": "panel list pday" }, subtabs([
      { id: "todo", label: "To collect", count: todo.length },
      { id: "done", label: "Collected", count: done.length }
    ], "pickup")));
    var showDone = pui.pickup === "done";
    var list = showDone ? done.slice().reverse() : todo;
    if (!list.length) {
      box.lastChild.append(el("p", { "class": "empty" }, showDone ? "Nothing collected yet." :
        "Nothing to collect. When you win a lot, add it with “+ Add purchase” (or “I won it” above) and fill in the pickup day and address."));
      return;
    }
    var days = [], byDay = {};
    list.forEach(function (s) { var k = s.date || ""; if (!byDay[k]) { byDay[k] = []; days.push(k); } byDay[k].push(s); });
    if (!showDone && late.length) {
      box.append(el("p", { "class": "small", style: "margin:12px 2px 0", text: late.length + (late.length === 1 ? " pickup is" : " pickups are") + " in the past. Collected? Tick it off, or change the day." }));
    }
    days.forEach(function (d) { box.append(dayPanel(d, byDay[d], showDone)); });
  }
  function weekNoOf(iso) { return Math.floor((Date.parse(iso) / 86400000 + 3) / 7); }
  function cap(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
  function dayPanel(d, list, done) {
    var head = el("div", { "class": "pday-head" },
      el("h2", { text: !d ? "No day set yet" : /^to/.test(dayLabel(d)) ? cap(dayLabel(d)) + " · " + weekdayFmt.format(new Date(Date.parse(d))) : dayLabel(d) }),
      d && !done && d < today() ? el("span", { "class": "late", text: ago(d) }) : d && !done && -daysSince(d) > 1 ? el("span", { "class": "small", text: "in " + -daysSince(d) + " days" }) : null,
      el("span", { "class": "spacer" }),
      !done && d && list.some(function (s) { return s.address; }) ? el("a", { "class": "btn-link small", href: routeUrl(list), target: "_blank", rel: "noopener", text: list.length > 1 ? "Route past all " + list.length + " ↗" : "Route ↗" }) : null,
      !done && d ? el("button", { type: "button", "class": "btn-link small", text: list.length > 1 ? "📅 Add the day to your calendar (.ics)" : "📅 Add to calendar (.ics)", onclick: function () { downloadIcs(list, "pickups-" + d + ".ics"); } }) : null);
    var panel = el("section", { "class": "panel pday" }, head);
    list.forEach(function (s) { panel.append(stopRow(s, done)); });
    return panel;
  }
  function stopRow(s, done) {
    var trip = tripTo(s.address);
    return el("article", { "class": "pstop" + (done ? " done" : "") },
      el("div", null, el("div", { "class": "ptime", text: s.date ? hours(s) : "–" }),
        trip ? el("div", { "class": "small", text: "🚗 " + Math.round(trip.km) + " km · " + Math.round(trip.min) + " min" }) : null),
      el("div", null,
        s.address ? el("a", { "class": "paddr", href: mapsUrl(s.address), target: "_blank", rel: "noopener", text: "📍 " + s.address }) : el("span", { "class": "small soon", text: "Address not set" }),
        el("ul", null, s.items.map(function (it) {
          var u = it.url ? safeUrl(it.url) : null;
          return el("li", null,
            el("button", { type: "button", "class": "title plain", text: it.name || "(no name)", onclick: function () { editItem(it); } }),
            qtyOf(it) > 1 ? el("span", { "class": "small", text: qtyOf(it) + " pieces" }) : null,
            it.paid ? el("span", { "class": "small", text: money2(it.paid) }) : el("span", { "class": "small soon", text: "price paid not filled in" }),
            invoiceLink(it), u ? el("a", { "class": "small", href: u, target: "_blank", rel: "noopener", text: "lot ↗" }) : null,
            done && it.pickup.doneOn ? el("span", { "class": "small", text: "collected " + showDay(it.pickup.doneOn) }) : null);
        }))),
      el("div", { "class": "c-actions" },
        done ? el("button", { type: "button", "class": "pbtn", text: "Undo", onclick: function () { collect(s, false); } }) :
          el("button", { type: "button", "class": "pbtn primary", text: "✓ Collected", onclick: function () { collect(s, true); } }),
        !done && s.date ? el("a", { "class": "pbtn", href: googleCalUrl(s), target: "_blank", rel: "noopener", text: "Google Calendar" }) : null));
  }

  /* ---------- dialogs ---------- */
  /* one invoice can cover several purchases: its file stays while another item still uses it */
  function sharedFile(path, exceptId) {
    /* an invoice or photo another item also uses (a lot's invoice, photos copied to a second item) is never deleted */
    return items().some(function (x) {
      return x.id !== exceptId && ((x.invoiceFile && x.invoiceFile.path === path) || (x.photos || []).some(function (p) { return p && p.path === path; }));
    });
  }
  function find(data, id) { return data.items.filter(function (x) { return x.id === id; })[0] || null; }
  var dlg = el("dialog", { "class": "pdlg" });
  document.body.append(dlg);
  function openDlg(form) {
    dlg.textContent = ""; dlg.append(form);
    if (dlg.showModal) { if (!dlg.open) dlg.showModal(); } else dlg.setAttribute("open", "");
  }
  function closeDlg() { if (dlg.close) dlg.close(); else dlg.removeAttribute("open"); }
  function field(label, input, hint) {
    var id = "pf-" + Math.random().toString(36).slice(2, 8);
    input.id = id;
    return el("div", { "class": "pfield" }, el("label", { "for": id, text: label }), input, hint ? el("div", { "class": "small", text: hint }) : null);
  }

  /* focus "sell": something you kept goes up for sale. Only the ad part is shown; saving sets it to For sale. */
  function editItem(it, focus, draft) {
    var isNew = !it, sell = !isNew && focus === "sell";
    it = it ? JSON.parse(JSON.stringify(it)) : Object.assign({ id: newId(), bought: today(), qty: 1, status: "stock", photos: [], listings: [], sales: [] }, draft || {});
    var pk = it.pickup || {};
    var inp = {
      name: el("input", { type: "text", required: true, value: it.name || "", placeholder: "e.g. HUGO colbert Arti, size 52" }),
      category: el("input", { type: "text", value: it.category || "", list: "pcats", placeholder: "e.g. Suit / formalwear" }),
      bought: el("input", { type: "date", value: validDay(it.bought) ? it.bought : "" }),
      paid: el("input", { type: "text", inputmode: "decimal", value: it.paid != null ? String(it.paid).replace(".", ",") : "", placeholder: "0,00" }),
      qty: el("input", { type: "number", min: "1", step: "1", value: String(qtyOf(it)) }),
      source: el("input", { type: "text", value: it.source || "", placeholder: "e.g. Troostwijk, lot A1-50645-45" }),
      invoice: el("input", { type: "text", value: it.invoice || "", placeholder: "e.g. INV1A0001554278" }),
      invoiceFile: el("input", { type: "file", accept: "application/pdf,image/*" }),
      newPrice: el("input", { type: "text", inputmode: "decimal", value: it.newPrice != null ? String(it.newPrice).replace(".", ",") : "", placeholder: "optional" }),
      status: el("select"),
      notes: el("textarea", { rows: "2" }),
      adTitle: el("input", { type: "text", value: (it.ad && it.ad.title) || "", placeholder: "Title of your ad" }),
      adPrice: el("input", { type: "text", inputmode: "decimal", value: it.ad && it.ad.price != null ? String(it.ad.price).replace(".", ",") : "", placeholder: "Asking price €" }),
      adText: el("textarea", { rows: "6", placeholder: "Description: brand, model, size, condition, pickup or shipping…" }),
      photos: el("input", { type: "file", accept: "image/*", multiple: true }),
      pDate: el("input", { type: "date", value: validDay(pk.date) ? pk.date : "" }),
      pFrom: el("input", { type: "time", value: pk.from || "" }),
      pTo: el("input", { type: "time", value: pk.to || "" }),
      pAddr: el("input", { type: "text", value: pk.address || "", placeholder: "Street and number, town" }),
      pDone: el("input", { type: "checkbox" })
    };
    inp.pDone.checked = !!pk.done;
    inp.notes.value = it.notes || "";
    inp.adText.value = (it.ad && it.ad.text) || "";
    Object.keys(STATUS).forEach(function (k) { inp.status.append(el("option", { value: k, text: STATUS[k] })); });
    inp.status.value = sell ? "stock" : statusOf(it);
    if (sell && !inp.adTitle.value) inp.adTitle.value = it.name || "";
    /* Marktplaats allows 60 characters in a title */
    var titleCount = el("span", { "class": "small" });
    function countTitle() { var n = inp.adTitle.value.length; titleCount.textContent = n + " / 60 characters" + (n > 60 ? ": too long for Marktplaats" : ""); titleCount.className = "small" + (n > 60 ? " bad" : ""); }
    inp.adTitle.addEventListener("input", countTitle); countTitle();
    var dl = el("datalist", { id: "pcats" });
    categories().forEach(function (c) { dl.append(el("option", { value: c })); });

    var removed = [], keep = (it.photos || []).slice();
    var strip = el("div", { "class": "pstrip edit" });
    function drawStrip() {
      strip.textContent = "";
      keep.forEach(function (ph) {
        var img = el("img", { alt: "", "class": "pphoto" });
        blobUrl(ph.path).then(function (u) { img.src = u; }, function () {});
        strip.append(el("div", { "class": "pph" }, img, el("button", { type: "button", "class": "pph-x", "aria-label": "Remove photo", text: "✕", onclick: function () {
          keep = keep.filter(function (x) { return x !== ph; }); removed.push(ph); drawStrip();
        } })));
      });
    }
    drawStrip();
    var dropInvoice = false;
    var invNow = it.invoiceFile && it.invoiceFile.path ? el("div", { "class": "small" },
      el("button", { type: "button", "class": "btn-link", text: "📄 Open saved invoice", onclick: function () { openFile(it.invoiceFile.path, "application/pdf"); } }), " · ",
      el("button", { type: "button", "class": "btn-link", text: "Remove", onclick: function (e) { dropInvoice = true; e.target.parentNode.textContent = "Invoice will be removed when you save."; } })) : null;

    var err = el("p", { "class": "error", hidden: true });
    var saveLabel = isNew ? "Add" : sell ? "Put up for sale" : "Save";
    var save = el("button", { type: "submit", "class": "primary", text: saveLabel });
    var adPart = [
      el("div", { "class": "pgrid" }, el("div", null, field("Title", inp.adTitle), titleCount), field("Asking price (€)", inp.adPrice)),
      field("Text", inp.adText),
      el("div", { "class": "pfield" }, el("label", { text: "Photos" }), strip, inp.photos, el("div", { "class": "small", text: "Photos are made smaller (1600 px) before they're saved." }))];
    var form = sell ? el("form", { method: "dialog" },
      el("h2", { text: "Sell: " + (it.name || "item") }),
      el("p", { "class": "small", text: "It moves from “Kept for myself” to “For sale”. Write the ad now or later; the asking price is enough to start. " +
        "Paid " + money2(it.paid) + (it.bought ? ", bought " + showDay(it.bought) : "") + "." }),
      adPart, dl, err,
      el("div", { "class": "buttons" }, el("span", { "class": "spacer" }), el("button", { type: "button", text: "Cancel", onclick: closeDlg }), save)) :
    el("form", { method: "dialog" },
      el("h2", { text: isNew ? (it.lotKey ? "You won: add it to your stock" : "Add a purchase") : "Edit " + (it.name || "item") }),
      it._hint ? el("p", { "class": "small", text: it._hint }) : null,
      el("div", { "class": "pgrid" },
        field("What is it?", inp.name), field("Category", inp.category),
        field("Bought on", inp.bought), field("Paid, all in (€)", inp.paid, "Bid + buyer's premium + VAT + costs"),
        field("Pieces", inp.qty, "For a lot: the price is split over the pieces"), field("Status", inp.status),
        field("Where from", inp.source), field("Invoice number", inp.invoice),
        el("div", { "class": "pfield" }, el("label", { text: "Invoice (PDF)" }), invNow, inp.invoiceFile),
        field("New price (€)", inp.newPrice, "For “saved” in Finance")),
      field("Notes", inp.notes),
      el("h3", { text: "Pickup" }),
      el("div", { "class": "pgrid" }, field("Pickup day", inp.pDate), field("Address", inp.pAddr), field("From", inp.pFrom), field("Until", inp.pTo)),
      el("label", { "class": "check" }, inp.pDone, "Collected"),
      el("h3", { text: "Ad" }),
      !isNew && canSplit(it) ? el("p", { "class": "small psplit" }, "This is a lot of " + qtyOf(it) + " pieces, so this is one ad for all of them. For an ad per piece: ",
        el("button", { type: "button", "class": "btn-link", text: "split it into separate items", onclick: function () { closeDlg(); splitItem(find(P.data, it.id) || it); } }), ".") : null,
      adPart,
      dl, err,
      el("div", { "class": "buttons" },
        isNew ? null : el("button", { type: "button", "class": "danger", text: "Delete", onclick: function () {
          if (!confirm("Delete “" + (it.name || "this item") + "” with its photos and invoice? This can't be undone.")) return;
          closeDlg();
          var files = (it.photos || []).concat(it.invoiceFile ? [it.invoiceFile] : []).filter(function (f) { return f && !sharedFile(f.path, it.id); });
          change("Delete " + (it.name || it.id), function (data) { data.items = data.items.filter(function (x) { return x.id !== it.id; }); })
            .then(function () { return Promise.all(files.map(function (f) { return removeFile(f, "Delete file of " + (it.name || it.id)); })); })
            .then(function () { toast("Deleted."); }, function () {});
        } }),
        el("span", { "class": "spacer" }),
        el("button", { type: "button", text: "Cancel", onclick: closeDlg }), save));
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var name = inp.name.value.trim();
      if (!name) { err.textContent = "Give it a name."; err.hidden = false; return; }
      var paid = amount(inp.paid.value);
      if (inp.paid.value.trim() && paid == null) { err.textContent = "The price paid isn't a number."; err.hidden = false; return; }
      if (sell && amount(inp.adPrice.value) == null) { err.textContent = "Fill in an asking price."; err.hidden = false; return; }
      save.disabled = true; err.hidden = true; save.textContent = "Saving…";
      var stamp = Date.now().toString(36);
      var newPhotos = Array.prototype.slice.call(inp.photos.files || []);
      var invFile = (inp.invoiceFile.files || [])[0];
      var uploads = newPhotos.map(function (f, i) {
        return photoB64(f).then(function (b64) { return putFile("photos/" + it.id + "/" + stamp + "-" + (i + 1) + ".jpg", b64, "Photo of " + name); });
      });
      var invUp = invFile ? fileB64(invFile).then(function (b64) {
        var ext = /pdf$/i.test(invFile.type) || /\.pdf$/i.test(invFile.name) ? ".pdf" : "." + (invFile.name.split(".").pop() || "bin");
        return putFile("invoices/" + it.id + "-" + slug(inp.invoice.value || invFile.name.replace(/\.[^.]+$/, "")) + "-" + stamp + ext, b64, "Invoice of " + name);
      }) : Promise.resolve(null);
      Promise.all([Promise.all(uploads), invUp]).then(function (res) {
        var added = res[0], inv = res[1], oldInv = it.invoiceFile;
        var values = {
          name: name, category: inp.category.value.trim(), bought: validDay(inp.bought.value) ? inp.bought.value : null,
          paid: paid == null ? 0 : paid, qty: Math.max(1, parseInt(inp.qty.value, 10) || 1), source: inp.source.value.trim(),
          invoice: inp.invoice.value.trim(), newPrice: amount(inp.newPrice.value), status: inp.status.value, notes: inp.notes.value.trim(),
          ad: { title: inp.adTitle.value.trim(), text: inp.adText.value.trim(), price: amount(inp.adPrice.value) }
        };
        var pick = { date: validDay(inp.pDate.value) ? inp.pDate.value : null, from: inp.pFrom.value || null, to: inp.pTo.value || null,
                     address: inp.pAddr.value.trim() || null, done: inp.pDone.checked };
        if (pick.done && !pk.done) pick.doneOn = today(); else if (pk.doneOn && pick.done) pick.doneOn = pk.doneOn;
        if (pk.todo && !pick.date && !pick.address) pick.todo = true;  /* won, pickup still to plan */
        values.pickup = pick.date || pick.address || pick.from || pick.to || pick.todo ? pick : null;
        if (it.url) values.url = it.url;
        if (it.lotKey) values.lotKey = it.lotKey;
        closeDlg();
        return change((isNew ? "Add " : "Edit ") + name, function (data) {
          var x = find(data, it.id);
          if (!x) { if (!isNew) return false; x = { id: it.id, photos: [], listings: [], sales: [], added: new Date().toISOString() }; data.items.push(x); }
          Object.keys(values).forEach(function (k) { x[k] = values[k]; });
          if (sell) { x.ownUse = true; x.personal = true; if (!validDay(x.forSaleSince)) x.forSaleSince = today(); }  /* kept for yourself, sold later: not resale profit (Diede, 8-11) */
          var gone = removed.map(function (p) { return p.path; });
          x.photos = (x.photos || []).filter(function (p) { return gone.indexOf(p.path) < 0; }).concat(added);
          if (inv || dropInvoice) x.invoiceFile = inv || null;
        }).then(function () {
          var old = removed.filter(function (f) { return !sharedFile(f.path, it.id); }).concat((inv || dropInvoice) && oldInv && !sharedFile(oldInv.path, it.id) ? [oldInv] : []);
          toast(isNew ? (values.pickup && !values.pickup.done ? "Added to your stock and your pickups." : "Added to your stock.") :
            sell ? "Now for sale. Add where it's online under Stock › For sale." : "Saved.");
          if (sell) setUi("stock", "stock");
          return Promise.all(old.map(function (f) { return removeFile(f, "Remove old file of " + name); }));
        });
      }).catch(function (e2) {
        if (dlg.open) { save.disabled = false; save.textContent = saveLabel; err.textContent = "Couldn't save: " + (e2 && e2.message || "error"); err.hidden = false; }
      });
    });
    openDlg(form);
    setTimeout(function () { (sell ? inp.adPrice : focus === "ad" ? inp.adTitle : inp.name).focus(); }, 0);
  }

  /* Sold on one site, still online on the others: a to-do per ad until it's taken offline,
     so the same thing can't be sold twice (happened with the Ralph Lauren polo on eBay.de + 2dehands). */
  function offlineTodo() {
    var out = [];
    items().forEach(function (it) { (Array.isArray(it.takeOffline) ? it.takeOffline : []).forEach(function (t) { out.push({ it: it, t: t }); }); });
    return out;
  }
  function markOffline(it, t) {
    return change("Ad offline: " + (it.name || it.id) + " on " + platformLabel(t.platform), function (data) {
      var x = find(data, it.id); if (!x || !Array.isArray(x.takeOffline)) return false;
      x.takeOffline = x.takeOffline.filter(function (y) { return y.id !== t.id; });
      if (!x.takeOffline.length) delete x.takeOffline;
    });
  }
  function offlineRow(it, t, after) {
    var url = safeUrl(t.url);
    return el("div", { "class": "plisting" },
      el("span", { "class": "pbadge p-" + slug(t.platform), text: platformLabel(t.platform) }),
      el("span", { "class": "strong", text: it.name || it.id }),
      el("span", { "class": "small", text: t.kept ? "kept for yourself" + (t.keptOn ? " " + showDay(t.keptOn) : "") : "sold" + (t.soldVia ? " on " + platformLabel(t.soldVia) : "") + (t.soldOn ? " " + showDay(t.soldOn) : "") }),
      url ? el("a", { href: url, target: "_blank", rel: "noopener", text: "Open ad ↗" }) : null,
      el("span", { "class": "spacer" }),
      el("button", { type: "button", "class": "pbtn", text: "Taken offline ✓", onclick: function () {
        markOffline(it, t).then(function () { toast("Done: off " + platformLabel(t.platform) + "."); if (after) after(); }, function () {});
      } }));
  }
  function offlineBanner(box) {
    var todo = offlineTodo();
    if (!todo.length) return;
    var panel = el("section", { "class": "panel list offline-todo" },
      el("p", { "class": "fav-note", text: "⚠ Sold or kept, but still online here. Take these ads offline now, or someone else can buy it." }));
    todo.forEach(function (r) { panel.append(offlineRow(r.it, r.t)); });
    box.append(panel);
  }
  function takeOfflineDialog(it) {
    var rows = el("div");
    function fill() {
      var x = find(P.data, it.id), todo = x && Array.isArray(x.takeOffline) ? x.takeOffline : [];
      if (!todo.length) { closeDlg(); return; }
      rows.textContent = "";
      todo.forEach(function (t) { rows.append(offlineRow(x, t, fill)); });
    }
    var form = el("form", { method: "dialog" },
      el("h2", { text: "Take the other ads offline" }),
      el("p", { text: (it.name || "This item") + " is sold. It's still online on the sites below: delete or pause those ads now, then tick them off." }),
      rows,
      el("div", { "class": "buttons" }, el("span", { "class": "spacer" }),
        el("button", { type: "button", text: "Later (stays on top of the dashboard)", onclick: closeDlg })));
    fill();
    openDlg(form);
  }

  function sellItem(it) {
    var left = piecesLeft(it), lots = qtyOf(it) > 1;
    var date = el("input", { type: "date", value: today() });
    var price = el("input", { type: "text", inputmode: "decimal", required: true, placeholder: "0,00" });
    var qty = el("input", { type: "number", min: "1", max: String(Math.max(1, left)), step: "1", value: "1" });
    var where = el("select");
    PLATFORMS.forEach(function (p) { where.append(el("option", { value: p.id, text: p.label })); });
    var ls = listings(it);
    if (ls.length) where.value = ls[0].platform;
    var note = el("input", { type: "text", placeholder: "optional, e.g. which size" });
    var unpaid = el("input", { type: "checkbox" });
    var err = el("p", { "class": "error", hidden: true });
    var form = el("form", { method: "dialog" },
      el("h2", { text: "Sold: " + (it.name || "item") }),
      el("div", { "class": "pgrid" }, field("Sold on", date), field("Sold for (€)", price, "What you received"),
        lots ? field("Pieces", qty, left + " of " + qtyOf(it) + " still for sale") : null, field("Where", where), field("Note", note)),
      el("label", { "class": "check" }, unpaid, "Not paid yet (it counts in Finance once you tick it off as paid)"),
      ls.length > 1 ? el("p", { "class": "small soon", text: "Also online on " + ls.map(function (l) { return platformLabel(l.platform); }).join(", ") + ". After saving you get a list of the other ads to take offline right away, so nobody else buys it." }) : null,
      err,
      el("div", { "class": "buttons" }, el("span", { "class": "spacer" }), el("button", { type: "button", text: "Cancel", onclick: closeDlg }),
        el("button", { type: "submit", "class": "primary", text: "Save sale" })));
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var p = amount(price.value);
      if (p == null) { err.textContent = "Fill in what you sold it for."; err.hidden = false; return; }
      var n = lots ? Math.max(1, Math.min(left || 1, parseInt(qty.value, 10) || 1)) : 1;
      var sale = { date: validDay(date.value) ? date.value : today(), price: p, qty: n, platform: where.value, note: note.value.trim() || undefined };
      if (unpaid.checked) sale.unpaid = true;
      closeDlg();
      change("Sold " + (it.name || it.id) + " for " + p, function (data) {
        var x = find(data, it.id); if (!x) return false;
        x.sales = (x.sales || []).concat([sale]);
        if (soldQty(x) >= qtyOf(x)) {
          x.status = "sold";
          var rest = (x.listings || []).slice(), i = rest.map(function (l) { return l.platform; }).indexOf(sale.platform);
          if (i >= 0) rest.splice(i, 1);
          if (rest.length) x.takeOffline = (x.takeOffline || []).concat(rest.map(function (l) {
            return { id: l.id, platform: l.platform, url: l.url || null, soldOn: sale.date, soldVia: sale.platform };
          }));
          x.listings = [];
        }
      }).then(function () {
        var cost = qtyOf(it) > 1 && it.soldCost == null ? (it.paid || 0) * n / qtyOf(it) : (it.paid || 0);
        toast("Sale saved: " + money2(p - cost) + " profit.");
        var x = find(P.data, it.id);
        if (x && (x.takeOffline || []).length) takeOfflineDialog(x);
      }, function () {});
    });
    openDlg(form);
    setTimeout(function () { price.focus(); }, 0);
  }

  /* a lot of several pieces becomes one item per piece (or per set), each with its own ad, photos and sale.
     The price paid is split over them; they keep the invoice, pickup and where it came from. */
  function canSplit(it) { return qtyOf(it) > 1 && !sales(it).length && statusOf(it) !== "sold"; }
  function splitItem(it) {
    var n = qtyOf(it), names = Array.isArray(it.pieceNames) && it.pieceNames.length ? it.pieceNames : null;
    var rows = [], list = el("div", { "class": "psplit-rows" }), total = el("p", { "class": "small" });
    /* pieceNames: a name per row, or { name, qty } for a set such as a suit (jacket + trousers) */
    var pieces = names ? names.reduce(function (a, x) { return a + ((x && x.qty) || 1); }, 0) : n;
    var each = Math.round((it.paid || 0) / pieces * 100) / 100;
    function addRow(name, pieces, cost) {
      var r = {
        name: el("input", { type: "text", value: name, "aria-label": "Name", required: true }),
        pieces: el("input", { type: "number", min: "1", step: "1", value: String(pieces || 1), "aria-label": "Pieces", title: "Pieces in this item, e.g. 2 for jacket + trousers" }),
        cost: el("input", { type: "text", inputmode: "decimal", value: (cost || 0).toFixed(2).replace(".", ","), "aria-label": "Cost share (€)" })
      };
      r.row = el("div", { "class": "psplit-row" }, r.name, r.pieces, r.cost,
        el("button", { type: "button", "class": "pph-x", "aria-label": "Remove row", text: "✕", onclick: function () { rows = rows.filter(function (x) { return x !== r; }); r.row.remove(); sum(); } }));
      r.cost.addEventListener("input", sum);
      rows.push(r); list.append(r.row);
    }
    function sum() {
      var t = rows.reduce(function (a, r) { return a + (amount(r.cost.value) || 0); }, 0);
      total.textContent = rows.length + (rows.length === 1 ? " item" : " items") + ", costs together " + money2(t) + " of " + money2(it.paid || 0) +
        (Math.abs(t - (it.paid || 0)) > 0.01 ? ": they'll be scaled to add up to what you paid." : ".");
    }
    (names || Array.apply(null, Array(n)).map(function (_, i) { return (it.name || "Piece") + " (" + (i + 1) + "/" + n + ")"; }))
      .forEach(function (nm) { var q = (nm && nm.qty) || 1; addRow(typeof nm === "string" ? nm : nm.name, q, each * q); });
    sum();
    var err = el("p", { "class": "error", hidden: true });
    var form = el("form", { method: "dialog" },
      el("h2", { text: "Split: " + (it.name || "lot") }),
      el("p", { "class": "small", text: "Each row becomes its own item, with its own ad, photos and sale. They keep the invoice" + (it.pickup ? ", pickup" : "") +
        " and where it came from. Selling a suit as one? Make it one row with 2 pieces and delete the other row." +
        (names ? " The names come from the invoice; check the labels." + (names.some(function (x) { return x && x.qty > 1; }) ? " Rows with 2 pieces are already set up as a suit." : "") : "") }),
      el("div", { "class": "psplit-row head", "aria-hidden": "true" }, el("span", { text: "Name" }), el("span", { text: "Pieces" }), el("span", { text: "Cost €" }), el("span")),
      list,
      el("button", { type: "button", "class": "btn-link", text: "+ Add a row", onclick: function () { addRow((it.name || "Piece") + " (" + (rows.length + 1) + ")", 1, 0); sum(); } }),
      total, err,
      el("div", { "class": "buttons" }, el("span", { "class": "spacer" }), el("button", { type: "button", text: "Cancel", onclick: closeDlg }),
        el("button", { type: "submit", "class": "primary", text: "Split" })));
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var parts = rows.map(function (r) { return { name: r.name.value.trim(), qty: Math.max(1, parseInt(r.pieces.value, 10) || 1), cost: amount(r.cost.value) || 0 }; });
      if (parts.length < 2) { err.textContent = "Keep at least two rows, or close this and leave it as one lot."; err.hidden = false; return; }
      if (parts.some(function (x) { return !x.name; })) { err.textContent = "Every row needs a name."; err.hidden = false; return; }
      var t = parts.reduce(function (a, x) { return a + x.cost; }, 0), paid = it.paid || 0;
      parts.forEach(function (x) { x.cost = t > 0 ? x.cost * paid / t : paid / parts.length; });
      var cents = parts.map(function (x) { return Math.round(x.cost * 100); });  /* round to cents and keep the exact total */
      cents[cents.length - 1] += Math.round(paid * 100) - cents.reduce(function (a, c) { return a + c; }, 0);
      closeDlg();
      change("Split " + (it.name || it.id) + " into " + parts.length + " items", function (data) {
        var x = find(data, it.id); if (!x || !canSplit(x)) return false;
        var at = data.items.indexOf(x), stamp = Date.now().toString(36);
        var made = parts.map(function (part, i) {
          var y = JSON.parse(JSON.stringify(x));
          ["pieceNames", "soldCost", "listings", "sales"].forEach(function (k) { delete y[k]; });
          /* a row is one thing you sell: a suit of 2 pieces is qty 1 (so one sale costs all of it), pieces 2 */
          y.id = "s" + stamp + "-" + i; y.name = part.name; y.qty = 1; y.paid = cents[i] / 100;
          if (part.qty > 1) y.pieces = part.qty; else delete y.pieces;
          y.newPrice = x.newPrice != null && paid > 0 ? Math.round(x.newPrice * cents[i] / Math.round(paid * 100) * 100) / 100 : x.newPrice;
          y.lotOf = { id: x.id, name: x.name };
          y.photos = i === 0 ? (x.photos || []) : [];
          y.listings = []; y.sales = [];
          y.ad = { title: part.name, text: (x.ad && x.ad.text) || "", price: null };
          y.added = new Date().toISOString();
          return y;
        });
        data.items.splice.apply(data.items, [at, 1].concat(made));
      }).then(function () { toast("Split into " + parts.length + " items. Each has its own ad now."); }, function () {});
    });
    openDlg(form);
  }

  /* ---------- hidden lots, the same on all your devices: data/hidden.json in your private repository ---------- */
  var HIDDEN_PATH = "data/hidden.json";
  var H = { sha: null, chain: Promise.resolve(), timer: null, at: 0, ok: 0, failed: false };
  /* says next to "Show hidden" whether hiding here reaches your other devices */
  function hiddenStatus() {
    var s = document.getElementById("hiddenSync");
    if (!s) return;
    var t = function (ms) { return new Intl.DateTimeFormat("nl-NL", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Amsterdam" }).format(new Date(ms)); };
    s.textContent = !P.token ? "Hidden lots: only on this device (connect your private repository under Pickups to share them)"
      : H.failed ? "Hidden lots: couldn't sync with " + P.repo + " just now; trying again"
      : H.ok ? "Hidden lots: in sync with your other devices (" + t(H.ok) + ")" : "Hidden lots: syncing…";
  }
  function syncHidden() {
    clearTimeout(H.timer); H.timer = null;
    if (!P.token || !AD.mergeHidden) { hiddenStatus(); return Promise.resolve(); }
    var p = H.chain.then(function () { return syncHiddenOnce(0); });
    H.chain = p.then(function () { H.ok = Date.now(); H.failed = false; hiddenStatus(); },
                     function () { H.failed = true; hiddenStatus(); });
    return p;
  }
  /* leaving the page right after hiding a lot: send it now, with a request that outlives the page. When another
     device saved in between, GitHub refuses it and nothing is lost: this device sends it at its next visit. */
  function flushHidden() {
    if (!H.timer || !P.token || !H.sha || !AD.mergeHidden) return;
    clearTimeout(H.timer); H.timer = null;
    var body = { message: "Hidden lots", sha: H.sha, content: toB64(JSON.stringify({ version: 1, items: AD.mergeHidden({}) }) + "\n") };
    gh(filePath(HIDDEN_PATH), { method: "PUT", body: body, keepalive: true }).then(function (r) { H.sha = r.content.sha; }, function () {});
  }
  function syncHiddenOnce(tries) {
    return gh(filePath(HIDDEN_PATH)).then(function (f) {
      return { sha: f.sha, items: (JSON.parse(fromB64(f.content || "") || "{}") || {}).items || {} };
    }, function (e) {
      if (e.status === 404) return { sha: null, items: {} };
      throw e;
    }).then(function (remote) {
      H.sha = remote.sha; H.at = Date.now();
      var merged = AD.mergeHidden(remote.items);
      if (JSON.stringify(merged) === JSON.stringify(remote.items)) return null;
      var body = { message: "Hidden lots", content: toB64(JSON.stringify({ version: 1, items: merged }) + "\n") };
      if (H.sha) body.sha = H.sha;
      return gh(filePath(HIDDEN_PATH), { method: "PUT", body: body }).then(function (r) { H.sha = r.content.sha; }, function (e) {
        if ((e.status === 409 || e.status === 422) && tries < 2) return syncHiddenOnce(tries + 1);  /* another device saved */
        throw e;
      });
    });
  }

  /* ---------- wiring ---------- */
  window.__ADP = {
    render: function (v) { view = v; draw(); },
    hiddenChanged: function () { clearTimeout(H.timer); H.timer = setTimeout(syncHidden, 1500); }
  };
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") flushHidden();
    else if (P.token && Date.now() - H.at > 30000) syncHidden();
  });
  window.addEventListener("pagehide", flushHidden);
  /* while the page stays open (a phone keeps tabs open for days): pick up what your other devices hid */
  setInterval(function () { if (document.visibilityState === "visible" && P.token && !H.timer && Date.now() - H.at > 120000) syncHidden(); }, 30000);
  syncHidden();
  /* another device may have saved: read again when you come back to this tab after a while */
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible" && P.token && P.loaded && VIEWS[view] && Date.now() - P.loadedAt > 60000 && !P.saving && !dlg.open) {
      load().then(draw, function () {});
    }
  });
  /* Troostwijk lots: saved by the bot in your private repository, because Troostwijk's terms don't allow
     showing them on a public page. Only devices connected to that repository see them. */
  function loadPrivateLots() {
    if (!P.token || !AD.addLots) return;
    // Troostwijk lots (the Marktplaats bargains tab was removed on 2 Dec 2026, Diede doesn't use it)
    ["data/troostwijk-lots.json"].forEach(loadLotsFile);
  }
  function loadLotsFile(path) {
    gh(filePath(path)).then(function (f) {
      if (f.content) return fromB64(f.content);
      return gh("/repos/" + P.repo + "/git/blobs/" + f.sha).then(function (b) { return fromB64(b.content); });
    }).then(function (text) {
      var d = JSON.parse(text || "{}");
      AD.addLots(d.lots || []);
    }, function () { /* not there yet: the bot saves it once it has the PRIVATE_REPO_TOKEN secret */ });
  }
  loadPrivateLots();
  /* Claude's daily advice per lot (scanner/advice.py): which Marktplaats listings really compare, and a buy advice */
  function loadAdvice() {
    if (!P.token || !AD.setAdvice) return;
    gh(filePath("data/claude-advice.json")).then(function (f) {
      if (f.content) return fromB64(f.content);
      return gh("/repos/" + P.repo + "/git/blobs/" + f.sha).then(function (b) { return fromB64(b.content); });
    }).then(function (text) { var d = JSON.parse(text || "{}") || {}; AD.setAdvice(d.lots || {}, !!d.daily); }, function () { /* no advice yet */ });
  }
  loadAdvice();
  /* lots outside the watchlist that Claude picked (scanner/outside.py) */
  function loadOutside() {
    if (!P.token || !AD.setOutside) return;
    gh(filePath("data/outside-lots.json")).then(function (f) {
      if (f.content) return fromB64(f.content);
      return gh("/repos/" + P.repo + "/git/blobs/" + f.sha).then(function (b) { return fromB64(b.content); });
    }).then(function (text) { var d = JSON.parse(text || "{}") || {}; AD.setOutside(d.lots || []); }, function () { /* none yet */ });
  }
  loadOutside();
  /* rough estimates for lots without a price (scanner/rough_price.py) */
  function loadRough() {
    if (!P.token || !AD.setRough) return;
    gh(filePath("data/rough-prices.json")).then(function (f) {
      if (f.content) return fromB64(f.content);
      return gh("/repos/" + P.repo + "/git/blobs/" + f.sha).then(function (b) { return fromB64(b.content); });
    }).then(function (text) { var d = JSON.parse(text || "{}") || {}; AD.setRough(d.lots || {}, d.confidence); }, function () { /* none yet */ });
  }
  loadRough();
  if (P.token) load().then(function () { counts(); if (VIEWS[view]) draw(); }, function () { counts(); });
  if (VIEWS[AD.view()]) { view = AD.view(); draw(); }
})();
