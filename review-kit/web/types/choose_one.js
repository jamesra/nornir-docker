// choose_one: one big button per option (label, one-line detail, optional image), "Other" with the note, and an
// optional strip of images. Yes / No are the default options. A condition goes in the note ("b, if ...").

function thumbs(q, ctx) {
  // payload.images orders and labels the strip; without it, show every image the question carries that no option
  // shows (q000219 sent two images and no list, and the page showed neither).
  const onOptions = new Set((q.payload.options || []).map(o => o.image).filter(Boolean));
  const list = q.payload.images ||
    Object.keys(q.images || {}).filter(k => !onOptions.has(k)).map(k => ({ image: k, label: k }));
  if (!list.length) return null;
  return ctx.el("div", { class: "thumbs" }, list.map(im => ctx.el("figure", {},
    ctx.el("a", { href: ctx.imageUrl(im.image), target: "_blank", rel: "noopener" },
      ctx.el("img", { src: ctx.imageUrl(im.image), alt: im.label || im.image, loading: "lazy" })),
    ctx.el("figcaption", { text: im.label || im.image }))));
}

export function view(q, ctx) {
  const { el } = ctx;
  const chosen = ctx.latest && ctx.latest.answer;
  const buttons = q.payload.options.map(o => el("button", {
    type: "button", "data-choice": o.value, class: chosen === o.value ? "chosen" : null, onclick: () => ctx.answer(o.value),
  }, el("b", { text: o.label }), o.detail ? ctx.richText(o.detail, "text", "small") : null,
  o.image ? el("img", { src: ctx.imageUrl(o.image), alt: o.label, loading: "lazy" }) : null));
  buttons.push(el("button", { type: "button", "data-choice": "other", class: chosen === "other" ? "chosen" : null,
    onclick: () => ctx.answer("other") }, el("b", { text: "Other…" }), el("small", { text: "Answer in your own words in the note" })));
  return el("div", {}, thumbs(q, ctx), el("div", { class: "options" }, buttons));
}

export function card(q, ctx) {
  return ctx.el("div", { class: "muted", text: q.payload.options.map(o => o.label).join(" / ") });
}
