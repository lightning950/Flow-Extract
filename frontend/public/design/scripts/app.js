(() => {
  "use strict";

  /* ---------- State ---------- */
  const invoices = JSON.parse(JSON.stringify(window.INVOICES));
  const state = {
    filter: "review", query: "", selectedId: invoices[0].id,
    zoom: 1, marks: true, tab: "review", view: "data",
    checked: new Set(), activity: new Map()
  };

  /* ---------- Helpers ---------- */
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const inr = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const money = n => (n < 0 ? "−₹" : "₹") + inr.format(Math.abs(n));
  const num = n => (n < 0 ? "−" : "") + inr.format(Math.abs(n));
  const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const fmtDate = iso => { const [y, m, d] = iso.split("-"); return `${+d} ${MONTHS[m - 1]} ${y}`; };
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const r2 = n => Math.round(n * 100) / 100;
  const initials = name => name.replace(/[^A-Za-z ]/g, "").split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0]).join("").toUpperCase();
  const hue = name => [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);
  const mark = (name, cls = "") => `<span class="vendor-mark ${cls}" style="--h:${hue(name)}" aria-hidden="true">${esc(initials(name))}</span>`;

  const subtotal = inv => r2(inv.lines.reduce((s, l) => s + (+l.qty || 0) * (+l.rate || 0), 0));
  const calculated = inv => r2(subtotal(inv) + (+inv.tax || 0) + (+inv.adjustments || 0));
  const diff = inv => r2(inv.printedTotal - calculated(inv));
  const isResolved = (inv, i) => inv.issues[i].kind === "math" ? Math.abs(diff(inv)) < .01 : state.checked.has(`${inv.id}:${i}`);
  const openIssues = inv => inv.issues.map((x, i) => ({ ...x, i })).filter(x => !isResolved(inv, x.i));
  const current = () => invoices.find(i => i.id === state.selectedId);

  const I = {
    warn: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.2l6 10.6H2z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M8 6.5v3" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><circle cx="8" cy="11.3" r=".85" fill="currentColor"/></svg>',
    check: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    plus: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3.5v9M3.5 8h9" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
    trash: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>',
    mail: '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="2" y="3.5" width="12" height="9" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M2.5 4.5L8 8.5l5.5-4" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>',
    spark: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2l1.4 4.1L13.5 8l-4.1 1.4L8 13.5 6.6 9.4 2.5 8l4.1-1.9z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>',
    pen: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10.5 2.5l3 3-8 8H2.5v-3z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>'
  };

  /* ---------- Activity log ---------- */
  function activityFor(inv) {
    if (!state.activity.has(inv.id)) {
      const day = fmtDate(inv.date);
      const ev = [
        { icon: "mail", text: `Received <b>${esc(inv.file)}</b> by email`, time: `${day}, 22:46` },
        { icon: "spark", text: `Extracted by <b>${esc(inv.model || "gemini-3.5-flash-lite")}</b> in 2.4 s`, time: `${day}, 22:46` }
      ];
      if (inv.issues.length) inv.issues.forEach(x => ev.push({ icon: "warn", tone: "warn", text: `Flagged: ${esc(x.title.toLowerCase())}`, time: `${day}, 22:46` }));
      else ev.push({ icon: "check", tone: "ok", text: "Passed all checks", time: `${day}, 22:46` });
      if (inv.status === "approved") ev.push({ icon: "check", tone: "ok", text: "<b>Priya S.</b> approved", time: `${day}, 23:10` });
      state.activity.set(inv.id, ev);
    }
    return state.activity.get(inv.id);
  }
  const log = (inv, e) => activityFor(inv).push({ time: "Just now", ...e });

  /* ---------- Inbox ---------- */
  function visible() {
    const q = state.query.trim().toLowerCase();
    return invoices.filter(inv => inv.status === state.filter &&
      (!q || [inv.vendor, inv.id, inv.printedTotal, inv.file].join(" ").toLowerCase().includes(q)));
  }

  function badgeFor(inv) {
    if (inv.status === "approved") return `<span class="badge ok">Approved</span>`;
    if (inv.status === "verified") return `<span class="badge neutral">Passed checks</span>`;
    const open = openIssues(inv);
    if (!open.length) return `<span class="badge ok">Ready to approve</span>`;
    const tone = open.some(x => x.kind === "math") ? "err" : "warn";
    return `<span class="badge ${tone}">${esc(open[0].title)}${open.length > 1 ? ` +${open.length - 1}` : ""}</span>`;
  }

  function renderInbox() {
    for (const s of ["review", "verified", "approved"]) $(`#c-${s}`).textContent = invoices.filter(i => i.status === s).length;
    const reviewCount = invoices.filter(i => i.status === "review").length;
    $("#nav-count").textContent = reviewCount;
    $("#nav-count").hidden = !reviewCount;
    $$(".seg button").forEach(b => b.setAttribute("aria-selected", String(b.dataset.filter === state.filter)));

    const list = visible();
    if (!list.length) {
      $("#list").innerHTML = `<li class="empty">${state.query
        ? `<strong>No results for “${esc(state.query)}”</strong>Search by vendor, invoice number or amount.`
        : state.filter === "review"
          ? "<strong>You're all caught up</strong>Documents that need a person will show up here."
          : "<strong>Nothing here yet</strong>Documents move here once they're processed."}</li>`;
      return;
    }
    $("#list").innerHTML = list.map(inv => `
      <li class="row" role="option" tabindex="0" data-id="${esc(inv.id)}" aria-selected="${inv.id === state.selectedId}">
        ${mark(inv.vendor)}
        <span class="row-vendor">${esc(inv.vendor)}</span>
        <span class="row-amt">${money(inv.printedTotal)}</span>
        <span class="row-ref">${esc(inv.id)}</span>
        <span class="row-date">${fmtDate(inv.date)}</span>
        <span class="row-meta">${badgeFor(inv)}</span>
      </li>`).join("");
  }

  /* ---------- Header ---------- */
  function renderHeader(inv) {
    const list = visible();
    const idx = list.findIndex(i => i.id === inv.id);
    $("#crumb-id").textContent = inv.id;
    $("#pager-label").textContent = idx > -1 ? `${idx + 1} of ${list.length}` : "";
    $("#title-main").innerHTML = `
      ${mark(inv.vendor, "lg")}
      <div class="title-text">
        <h2><span class="name">${esc(inv.vendor)}</span>${badgeFor(inv)}</h2>
        <div class="title-sub">${esc(inv.kind)} for ${money(inv.printedTotal)}, dated ${fmtDate(inv.date)}</div>
      </div>`;
    const btn = $("#approve-btn"), hint = $("#action-hint"), open = openIssues(inv);
    if (inv.status === "approved") {
      btn.innerHTML = `${I.check} Approved`; btn.setAttribute("aria-disabled", "true");
      hint.className = "action-hint"; hint.textContent = "Will be included in the next Tally export";
      $("#reject-btn").hidden = true;
      return;
    }
    $("#reject-btn").hidden = false;
    btn.innerHTML = `Approve <kbd class="kbd-inverse">A</kbd>`;
    if (open.length) {
      btn.setAttribute("aria-disabled", "true");
      hint.className = "action-hint warn";
      hint.textContent = `Resolve ${open.length} ${open.length === 1 ? "issue" : "issues"} to approve`;
    } else {
      btn.removeAttribute("aria-disabled");
      hint.className = "action-hint"; hint.textContent = "";
    }
  }

  /* ---------- Document ---------- */
  function renderDoc(inv) {
    $("#file-name").textContent = inv.file;
    $("#file-pages").textContent = `${inv.pages} ${inv.pages === 1 ? "page" : "pages"}`;
    $("#page-label").textContent = `1 / ${inv.pages}`;
    const mathOpen = inv.issues.some(x => x.kind === "math") && Math.abs(diff(inv)) >= .01;
    const party = inv.payee
      ? `<dl><dt>Name</dt><dd>${esc(inv.payee.name)}</dd><dt>Phone</dt><dd>${esc(inv.payee.phone)}</dd><dt>Email</dt><dd>${esc(inv.payee.email)}</dd></dl>`
      : `<dl><dt>Company</dt><dd>Seamless Labs Pvt Ltd</dd><dt>GSTIN</dt><dd>${inv.buyerGstin ? `<span data-src="buyerGstin">${esc(inv.buyerGstin)}</span>` : "—"}</dd><dt>Place</dt><dd>Mapusa, Goa</dd></dl>`;
    const unit = inv.unit
      ? `<div><h4>Property</h4><dl><dt>Unit</dt><dd>${esc(inv.unit.name)}</dd><dt>Rent</dt><dd>₹${inr.format(inv.unit.rent)} / month</dd><dt>Address</dt><dd>${esc(inv.unit.address)}</dd></dl></div>` : "";
    const adj = inv.docAdjust, adjTaken = adj && inv.adjustments === adj.amount;

    $("#page-wrap").innerHTML = `
      <article class="doc">
        <div class="head">
          <div>
            <h3><span data-src="vendor">${esc(inv.vendor)}</span></h3>
            <div class="sub">${inv.vendorGstin ? `GSTIN <span data-src="vendorGstin">${esc(inv.vendorGstin)}</span>` : "Not GST registered"}</div>
          </div>
          <div class="kind">
            <div>${esc(inv.kind)}</div>
            <div>No. <span data-src="number">${esc(inv.id)}</span></div>
            <div>Dated <span data-src="date">${fmtDate(inv.date)}</span></div>
          </div>
        </div>
        <div class="meta"><div><h4>${inv.payee ? "Received from" : "Billed to"}</h4>${party}</div>${unit}</div>
        <table>
          <thead><tr><th>Particulars</th><th class="num">Qty</th><th class="num">Rate</th><th class="num">Amount</th></tr></thead>
          <tbody>${inv.lines.map((l, i) => `<tr>
            <td><span data-src="line-${i}" class="${l.conf < .8 ? "is-err" : ""}">${esc(l.desc || "—")}</span></td>
            <td class="num">${esc(l.qty)}</td><td class="num">${inr.format(l.rate)}</td><td class="num">${inr.format(l.qty * l.rate)}</td></tr>`).join("")}</tbody>
        </table>
        <div class="totals">
          <div><span>Sub-total</span><span>${inr.format(subtotal(inv))}</span></div>
          <div><span>Tax</span><span data-src="tax">${inr.format(inv.tax)}</span></div>
          ${adj ? `<div><span${adjTaken ? ' data-src="adjustment"' : ""}>${esc(adj.label)}</span><span>${num(adj.amount)}</span></div>` : ""}
          ${!adj && inv.adjustments ? `<div><span>Adjustments</span><span data-src="adjustment">${num(inv.adjustments)}</span></div>` : ""}
          <div class="grand"><span>Total payable</span><span data-src="total" class="${mathOpen ? "is-err" : ""}">₹${inr.format(inv.printedTotal)}</span></div>
        </div>
        <p class="foot">This is a computer generated document and does not require a signature.</p>
      </article>`;
    applyZoom();
  }

  function applyZoom() {
    $("#page-wrap").style.zoom = state.zoom;
    $("#zoom-label").textContent = `${Math.round(state.zoom * 100)}%`;
  }

  function highlight(key, scroll) {
    $$(".doc .is-active").forEach(el => el.classList.remove("is-active"));
    if (!key) return;
    const el = $(`.doc [data-src="${key}"]`);
    if (!el) return;
    el.classList.add("is-active");
    if (scroll) {
      const c = $("#canvas"), r = el.getBoundingClientRect(), cr = c.getBoundingClientRect();
      if (r.top < cr.top + 40 || r.bottom > cr.bottom - 100)
        c.scrollBy({ top: r.top - cr.top - cr.height / 3, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }
  }

  /* ---------- Panel: Review ---------- */
  function prop(key, label, value, conf, placeholder = "") {
    const low = conf != null && conf < .9;
    return `<div class="prop" data-link="${key}">
      <label for="p-${key}">${label}</label>
      <div class="prop-val">
        <input class="edit" id="p-${key}" data-field="${key}" value="${esc(value)}" placeholder="${esc(placeholder)}" autocomplete="off">
        ${low ? `<span class="badge warn" title="Extraction confidence. Compare with the document.">${Math.round(conf * 100)}%</span>` : ""}
      </div>
    </div>`;
  }

  function issueAlert(inv, x, i) {
    if (isResolved(inv, i)) {
      return `<div class="alert done"><div class="alert-head"><span class="alert-icon">${I.check}</span><div>
        <div class="alert-title">${x.kind === "math" ? "Totals reconcile" : esc(x.title)}</div>
        <div class="alert-body">${x.kind === "math" ? "Line items, tax and adjustments now add up to the printed total." : `Marked as checked. <button class="link" data-act="uncheck" data-i="${i}">Undo</button>`}</div>
      </div></div></div>`;
    }
    const d = diff(inv);
    const recon = x.kind === "math" ? `<div class="recon">
        <div><span>Line items</span><b>${num(subtotal(inv))}</b></div>
        <div><span>Tax</span><b>${num(inv.tax)}</b></div>
        <div><span>Adjustments</span><b>${num(inv.adjustments)}</b></div>
        <div class="sum"><span>Calculated total</span><b>${num(calculated(inv))}</b></div>
        <div class="printed" data-link="total"><span>Printed on document</span><b>${num(inv.printedTotal)}</b></div>
        <div class="diff"><span>Difference</span><b>${num(d)}</b></div>
      </div>` : "";
    const actions = x.kind === "math"
      ? `${inv.docAdjust ? `<button class="btn btn-soft btn-sm" data-act="add-adjust">${I.plus}Add “${esc(inv.docAdjust.label.replace(/^Less:\s*/i, ""))}”</button>` : ""}
         <button class="link" data-act="adjust-diff">Record ${num(d)} as adjustment</button>`
      : `<button class="btn btn-soft btn-sm" data-act="check" data-i="${i}">${I.check}Mark as checked</button>`;
    return `<div class="alert" role="group" aria-label="Issue">
      <div class="alert-head"><span class="alert-icon">${I.warn}</span><div>
        <div class="alert-title">${esc(x.title)}</div><div class="alert-body">${esc(x.body)}</div></div></div>
      ${recon}<div class="alert-actions">${actions}</div></div>`;
  }

  function renderReview(inv) {
    const d = diff(inv);
    const avg = inv.lines.length ? inv.lines.reduce((s, l) => s + l.conf, 0) / inv.lines.length : 1;
    return `
      ${inv.issues.map((x, i) => issueAlert(inv, x, i)).join("")}
      <section>
        <div class="sec-head"><h3>Details</h3><span>Hover a field to find it on the document</span></div>
        <div class="props">
          ${prop("vendor", "Vendor", inv.vendor, inv.fields.vendor)}
          ${prop("number", "Invoice number", inv.id, inv.fields.number)}
          ${prop("date", "Invoice date", fmtDate(inv.date), inv.fields.date)}
          ${prop("vendorGstin", "Vendor GSTIN", inv.vendorGstin, inv.fields.vendorGstin, "Add GSTIN")}
          ${prop("buyerGstin", "Your GSTIN", inv.buyerGstin, inv.fields.buyerGstin, "Add GSTIN")}
        </div>
      </section>
      <section>
        <div class="sec-head"><h3>Line items</h3><span>${Math.round(avg * 100)}% average confidence</span></div>
        <table class="items">
          <thead><tr><th>Description</th><th class="num" style="width:38px">Qty</th><th class="num" style="width:82px">Rate</th><th class="num" style="width:86px">Amount</th><th class="rm"><span class="sr" hidden>Remove</span></th></tr></thead>
          <tbody>${inv.lines.map((l, i) => `<tr data-link="line-${i}" class="${l.conf < .8 ? "low" : ""}">
            <td><div class="desc-wrap"><input class="cell" data-line="${i}" data-key="desc" value="${esc(l.desc)}" placeholder="Description" aria-label="Description, line ${i + 1}">${l.conf < .8 ? `<span class="conf-tag" title="Extraction confidence">${Math.round(l.conf * 100)}%</span>` : ""}</div></td>
            <td><input class="cell num" data-line="${i}" data-key="qty" value="${esc(l.qty)}" inputmode="decimal" aria-label="Quantity, line ${i + 1}"></td>
            <td><input class="cell num" data-line="${i}" data-key="rate" value="${inr.format(l.rate)}" inputmode="decimal" aria-label="Rate, line ${i + 1}"></td>
            <td class="amt">${num(l.qty * l.rate)}</td>
            <td class="rm"><button class="icon-btn" data-act="remove" data-i="${i}" aria-label="Remove line ${i + 1}">${I.trash}</button></td>
          </tr>`).join("")}</tbody>
        </table>
        <button class="link add-row" data-act="add-line">Add line item</button>
        <div class="summary">
          <div><span>Line items</span><b>${num(subtotal(inv))}</b></div>
          <div data-link="tax"><span>Tax</span><b>${num(inv.tax)}</b></div>
          <div data-link="adjustment"><span>Adjustments</span><b>${num(inv.adjustments)}</b></div>
          <div class="total" data-link="total"><span>Total</span><span><b>${money(calculated(inv))}</b>${Math.abs(d) >= .01 ? `<small>Document says ${money(inv.printedTotal)}</small>` : ""}</span></div>
        </div>
      </section>`;
  }

  function renderActivity(inv) {
    return `<div class="timeline">${activityFor(inv).map(e => `
        <div class="ev ${e.tone || ""}"><span class="ev-icon">${I[e.icon]}</span>
          <div class="ev-text">${e.text}<span class="ev-time">${esc(e.time)}</span></div></div>`).join("")}
      </div>
      <form class="comment" id="comment-form">
        <label for="comment" class="sec-head"><h3>Add a note</h3></label>
        <textarea id="comment" placeholder="Visible to everyone in Accounts payable"></textarea>
        <div><button class="btn btn-secondary btn-sm" type="submit">Post note</button></div>
      </form>`;
  }

  function renderPanel() {
    const inv = current(), p = $("#panel"), top = p.scrollTop;
    $$(".panel-tabs button").forEach(b => b.setAttribute("aria-selected", String(b.dataset.tab === state.tab)));
    p.innerHTML = state.tab === "review" ? renderReview(inv) : renderActivity(inv);
    p.scrollTop = top;
  }

  /* ---------- Flow ---------- */
  function renderAll() { const inv = current(); renderInbox(); renderHeader(inv); renderDoc(inv); renderPanel(); }

  function select(id) {
    state.selectedId = id; state.tab = "review";
    renderAll();
    $("#panel").scrollTop = 0; $("#canvas").scrollTop = 0;
    $(`.row[data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "nearest" });
  }

  function edited(inv, ev) { if (ev) log(inv, ev); renderAll(); }

  let tt;
  function toast(msg) {
    const t = $("#toast"); t.innerHTML = `${I.check}<span>${esc(msg)}</span>`; t.classList.add("show");
    clearTimeout(tt); tt = setTimeout(() => t.classList.remove("show"), 2600);
  }

  function approve() {
    const inv = current();
    if (inv.status === "approved" || openIssues(inv).length) return;
    const list = visible(), idx = list.findIndex(i => i.id === inv.id);
    inv.status = "approved";
    log(inv, { icon: "check", tone: "ok", text: "<b>You</b> approved" });
    toast(`Approved ${inv.vendor}, ${money(inv.printedTotal)}`);
    const rest = visible();
    if (rest.length) select(rest[Math.min(idx, rest.length - 1)].id); else renderAll();
  }

  function move(dir) {
    const list = visible(); if (!list.length) return;
    let i = list.findIndex(x => x.id === state.selectedId);
    i = i < 0 ? 0 : Math.max(0, Math.min(list.length - 1, i + dir));
    select(list[i].id);
  }

  /* ---------- Events ---------- */
  $("#list").addEventListener("click", e => { const r = e.target.closest(".row"); if (r) select(r.dataset.id); });
  $("#list").addEventListener("keydown", e => { const r = e.target.closest(".row"); if (r && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); select(r.dataset.id); } });
  $$(".seg button").forEach(b => b.addEventListener("click", () => {
    state.filter = b.dataset.filter;
    const list = visible();
    if (list.length && !list.some(i => i.id === state.selectedId)) select(list[0].id); else renderInbox();
  }));
  $("#search").addEventListener("input", e => { state.query = e.target.value; renderInbox(); });
  $("#prev-doc").addEventListener("click", () => move(-1));
  $("#next-doc").addEventListener("click", () => move(1));
  $("#approve-btn").addEventListener("click", approve);
  $("#reject-btn").addEventListener("click", () => toast("Reject flow not included in this prototype"));

  $$(".panel-tabs button").forEach(b => b.addEventListener("click", () => { state.tab = b.dataset.tab; renderPanel(); }));
  $$(".view-switch button").forEach(b => b.addEventListener("click", () => {
    state.view = b.dataset.view; $("#detail-body").dataset.view = state.view;
    $$(".view-switch button").forEach(x => x.setAttribute("aria-selected", String(x === b)));
  }));

  const panel = $("#panel");
  panel.addEventListener("mouseover", e => highlight(e.target.closest("[data-link]")?.dataset.link, false));
  panel.addEventListener("mouseleave", () => highlight(null));
  panel.addEventListener("focusin", e => {
    $$(".prop.is-active").forEach(p => p.classList.remove("is-active"));
    const l = e.target.closest("[data-link]");
    if (l) { highlight(l.dataset.link, true); if (l.classList.contains("prop")) l.classList.add("is-active"); }
  });
  panel.addEventListener("click", e => {
    if (e.target.closest(".recon .printed")) highlight("total", true);
    const b = e.target.closest("[data-act]"); if (!b) return;
    const inv = current(), i = +b.dataset.i;
    switch (b.dataset.act) {
      case "add-adjust":
        inv.adjustments = r2(+inv.adjustments + inv.docAdjust.amount);
        edited(inv, { icon: "pen", text: `<b>You</b> added an adjustment of ${num(inv.docAdjust.amount)}` });
        highlight("adjustment", true);
        toast("Adjustment added. Totals reconcile.");
        break;
      case "adjust-diff": {
        const d = diff(inv); inv.adjustments = r2(+inv.adjustments + d);
        edited(inv, { icon: "pen", text: `<b>You</b> recorded ${num(d)} as an adjustment` }); break;
      }
      case "check": state.checked.add(`${inv.id}:${i}`); edited(inv, { icon: "check", tone: "ok", text: `<b>You</b> checked: ${esc(inv.issues[i].title.toLowerCase())}` }); break;
      case "uncheck": state.checked.delete(`${inv.id}:${i}`); edited(inv); break;
      case "remove": inv.lines.splice(i, 1); edited(inv, { icon: "pen", text: "<b>You</b> removed a line item" }); break;
      case "add-line": inv.lines.push({ desc: "", qty: 1, rate: 0, conf: 1 }); edited(inv); $$(".items .cell[data-key='desc']").at(-1)?.focus(); break;
    }
  });
  panel.addEventListener("change", e => {
    const inv = current(), t = e.target;
    if (t.dataset.line !== undefined) {
      const l = inv.lines[+t.dataset.line], k = t.dataset.key;
      l[k] = k === "desc" ? t.value : (+String(t.value).replace(/[^0-9.\-]/g, "") || 0);
      l.conf = 1;
      edited(inv, { icon: "pen", text: `<b>You</b> edited line ${+t.dataset.line + 1}` });
    } else if (t.dataset.field) {
      const f = t.dataset.field, v = t.value.trim();
      if (f === "vendor") inv.vendor = v;
      if (f === "vendorGstin") inv.vendorGstin = v.toUpperCase();
      if (f === "buyerGstin") {
        inv.buyerGstin = v.toUpperCase();
        const gi = inv.issues.findIndex(x => x.kind === "gst");
        if (gi > -1 && inv.buyerGstin.length === 15) state.checked.add(`${inv.id}:${gi}`);
      }
      inv.fields[f] = 1;
      edited(inv, { icon: "pen", text: `<b>You</b> corrected ${esc(t.closest(".prop").querySelector("label").textContent.toLowerCase())}` });
    }
  });
  panel.addEventListener("submit", e => {
    e.preventDefault();
    const v = $("#comment").value.trim(); if (!v) return;
    log(current(), { icon: "pen", text: `<b>You</b>: ${esc(v)}` }); renderPanel();
  });

  $("#marks-btn").addEventListener("click", () => {
    state.marks = !state.marks;
    $("#marks-btn").setAttribute("aria-pressed", String(state.marks));
    $("#canvas").classList.toggle("marks-on", state.marks);
  });
  $("#zoom-in").addEventListener("click", () => { state.zoom = Math.min(2, r2(state.zoom + .1)); applyZoom(); });
  $("#zoom-out").addEventListener("click", () => { state.zoom = Math.max(.5, r2(state.zoom - .1)); applyZoom(); });
  $("#theme-toggle").addEventListener("click", () => {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
  });

  document.addEventListener("keydown", e => {
    if (e.target.matches("input, textarea")) { if (e.key === "Escape") e.target.blur(); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("#search").focus(); return; }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === "j") move(1);
    else if (k === "k") move(-1);
    else if (k === "a") approve();
    else if (k === "f") $("#marks-btn").click();
    else if (e.key === "/") { e.preventDefault(); $("#search").focus(); }
  });

  select(state.selectedId);
})();
