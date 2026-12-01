// task: hand work James does elsewhere (e.g. Pyre). Instructions, links, a checklist of items (done / skip / saved),
// "Save progress" (keeps the task open) and "All done".

export function view(q, ctx) {
  const { el } = ctx;
  const p = q.payload;
  const prior = (ctx.latest && ctx.latest.data && ctx.latest.data.items) || {};
  const selects = {};
  const items = (p.items || []).map(it => {
    const s = el("select", {}, ["", "done", "skip", "saved"].map(v => el("option", { value: v, text: v || "—" })));
    s.value = prior[it.id] || "";
    selects[it.id] = s;
    return el("label", {}, el("span", { text: it.label }), s);
  });
  const state = () => Object.fromEntries(Object.entries(selects).map(([k, s]) => [k, s.value]));
  const count = el("span", { class: "readout" });
  const recount = () => {
    const v = Object.values(state());
    count.textContent = v.length ? `${v.filter(Boolean).length} of ${v.length} marked` : "";
  };
  Object.values(selects).forEach(s => s.addEventListener("change", recount));
  recount();
  return el("div", {},
    el("h3", { text: "Instructions" }), ctx.richText(p.instructions),
    (p.links || []).length ? el("ul", {}, p.links.map(l => el("li", {},
      /^https?:/.test(l.url) ? el("a", { href: l.url, target: "_blank", rel: "noopener", text: l.label }) : `${l.label}: ${l.url}`))) : null,
    items.length ? el("div", { class: "items" }, items) : null,
    el("div", { class: "bar" },
      el("button", { type: "button", "data-choice": "progress", text: "Save progress", onclick: () => ctx.answer("progress", { items: state() }) }),
      el("button", { type: "button", class: "primary", "data-choice": "done", text: "All done", onclick: () => ctx.answer("done", { items: state() }) }),
      count));
}

export function card(q, ctx) {
  const n = (q.payload.items || []).length;
  return ctx.el("div", { class: "muted", text: `Hand work${n ? `, ${n} items` : ""}: ${q.payload.instructions.split("\n")[0].slice(0, 160)}` });
}
