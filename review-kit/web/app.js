// Nornir review site: lists by volume / project / section, one question per page, and the "next" queue.
// Question types plug in as modules in /static/types/<type>.js exporting view(q, ctx) and optionally card(q, ctx);
// a type without a module is drawn by genericView below. The ctx API is documented in review-kit/README.md.
import { colourBlind, setColourBlind } from "./palette.js";
import { roleLabel } from "./tint.js";

export function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) e.append(kid);
  return e;
}

export function loadImage(src) {
  return new Promise((resolve, reject) => {
    const im = new Image();
    im.onload = () => resolve(im);
    im.onerror = () => reject(new Error("could not load " + src));
    im.src = src;
  });
}

// Text with the inline Markdown agents write (**bold**, *italic*, `code`, [text](url)) and bare URLs turned into
// links; keeps line breaks (CSS .text). James (2026-12-05, q000900): descriptions showed **What users see** with the
// asterisks. Built from DOM nodes, never innerHTML, so question text cannot inject markup.
export function richText(text, cls, tag) {
  const p = el(tag || "div", { class: cls || "text" });
  appendInline(p, String(text || ""));
  return p;
}

const INLINE = new RegExp([
  "(`[^`\\n]+`)",                                     // 1 code
  "(\\*\\*(?=\\S)[^\\n]+?(?<=\\S)\\*\\*)",            // 2 bold
  "(\\*(?=[^\\s*])[^*\\n]+?(?<=[^\\s*])\\*)",          // 3 italic
  "(\\[([^\\]\\n]+)\\]\\((https?:\\/\\/[^\\s)]+)\\))",  // 4 link: 5 text, 6 url
  "(https?:\\/\\/[^\\s<>\"]*[^\\s<>\".,;:!?)'])",      // 7 bare URL, without trailing punctuation
].join("|"), "g");

function appendInline(parent, s) {
  let last = 0;
  for (const m of s.matchAll(INLINE)) {
    if (m.index > last) parent.append(s.slice(last, m.index));
    const t = m[0];
    if (m[1]) parent.append(el("code", { text: t.slice(1, -1) }));
    else if (m[2] || m[3]) {
      const n = m[2] ? 2 : 1;
      const node = el(m[2] ? "b" : "em");
      appendInline(node, t.slice(n, -n));
      parent.append(node);
    } else if (m[4]) parent.append(el("a", { href: m[6], target: "_blank", rel: "noopener", text: m[5] }));
    else parent.append(el("a", { href: t, target: "_blank", rel: "noopener", text: t }));
    last = m.index + t.length;
  }
  if (last < s.length) parent.append(s.slice(last));
}

async function api(path, body) {
  const r = await fetch(path, body === undefined ? { cache: "no-store" } :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const text = await r.text();
  let data = null;
  try { data = JSON.parse(text); } catch (e) { /* not JSON */ }
  if (!r.ok) throw new Error((data && data.error) || `${r.status} ${text.slice(0, 120)}`);
  return data;
}

let TYPES = {};
let OVERVIEW = null;
const modules = {};
const main = document.getElementById("main");

async function typeModule(name) {
  if (!(name in modules)) {
    modules[name] = TYPES[name] && TYPES[name].has_view ? import(`/static/types/${name}.js`).catch(() => null) : Promise.resolve(null);
  }
  return modules[name];
}

// ---- navigation pane (James, 2026-12-01) ------------------------------------------------------------------------
// Two views of every question: "By type" (default; a type's link reviews its open questions one after another) and
// "By volume" (volume, then the session that asked, then its questions). Marks: ✓ answered, ? answered with a
// note (kicked back to the session), ○ open, ⏸ held.
let currentQuestion = null;
const navEl = document.getElementById("nav");
const store = {
  get(k, d) { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* storage blocked: not remembered */ } },
};

function questionMark(q) {
  if (q.latest && q.latest.note) return ["?", "mark kick", "answered with a note: back to the session"];
  if (q.status === "answered") return ["✓", "mark done", "answered"];
  if (q.held) return ["⏸", "mark held", "held: " + ((q.blocked_by || {}).text || "")];
  return ["○", "mark open", "open"];
}

function navItem(q) {
  const [m, cls, tip] = questionMark(q);
  const secs = (q.subject.sections || []).join("–");
  // Items that only repeat the sections ("section 361") add nothing next to "§360–361".
  const what = [q.subject.volume, ...(q.subject.items || []).filter(i => !/^section \d+$/.test(i))].join(" ");
  return el("li", {},
    el("a", { href: `/q/${q.id}`, class: q.id === currentQuestion ? "current" : null, title: `${q.prompt}\n(${tip})` },
      el("span", { class: cls, text: m }), " ",
      el("span", { class: "qid", text: q.id.replace(/^q0*/, "#") }), " ",
      what, secs ? el("span", { class: "sec", text: " §" + secs }) : null));
}

function navGroup(key, title, extra, questions, children) {
  const open = store.get("nav-open:" + key, "1") === "1";
  const d = el("details", { open });
  d.addEventListener("toggle", () => store.set("nav-open:" + key, d.open ? "1" : "0"));
  const openCount = questions.filter(q => q.status === "open" && !q.held).length;
  d.append(el("summary", {}, el("span", { class: "gtitle", text: title }),
    el("span", { class: "gcount", text: ` ${openCount} open / ${questions.length}` }), extra),
    children || el("ul", {}, questions.map(navItem)));
  return d;
}

async function renderNav() {
  const hideAnswered = store.get("nav-hide-answered", "0") === "1";
  const all = (await api("/api/questions")).questions.filter(q => q.status !== "withdrawn" && q.status !== "superseded" &&
    !(hideAnswered && q.status === "answered"));
  const view = store.get("nav-view", "type");
  const tabs = el("div", { class: "navtabs" },
    ...[["type", "By type"], ["volume", "By volume"]].map(([v, label]) =>
      el("button", { type: "button", class: v === view ? "toggled" : null, text: label,
        onclick: () => { store.set("nav-view", v); renderNav(); } })));
  const groups = new Map();
  const add = (k, q) => { if (!groups.has(k)) groups.set(k, []); groups.get(k).push(q); };
  let tree;
  if (view === "type") {
    // image_overlap splits by what the answer changes (James, 2026-12-01): mosaic tile pairs and .stos section
    // pairs are different work.
    const OVERLAP_KINDS = { mosaic: "Tile overlap (mosaic)", stos: "Section overlap (.stos)" };
    const kindOf = q => (q.type === "image_overlap" ? ((q.subject.transform || {}).kind || "other") : null);
    all.forEach(q => add(kindOf(q) ? `${q.type}|${kindOf(q)}` : q.type, q));
    tree = [...groups].map(([key, qs]) => {
      const [t, kind] = key.split("|");
      const title = kind ? (OVERLAP_KINDS[kind] || `${(TYPES[t] || {}).title || t} (${kind})`) : (TYPES[t] || {}).title || t;
      const n = qs.filter(q => q.status === "open" && !q.held).length;
      const href = `/next?type=${encodeURIComponent(t)}` +
        (kind && kind !== "other" ? `&transform_kind=${encodeURIComponent(kind)}` : "");
      const review = n ? el("a", { class: "review", href, text: "review →",
        title: `Answer the ${n} open ${title} questions one after another` }) : null;
      return navGroup("t:" + key, title, review, qs);
    });
  } else {
    all.forEach(q => add(q.subject.volume, q));
    tree = [...groups].map(([v, qs]) => {
      const bySession = new Map();
      qs.forEach(q => { const s = q.owner || "(no session)"; if (!bySession.has(s)) bySession.set(s, []); bySession.get(s).push(q); });
      const sessions = [...bySession].map(([s, sq]) => navGroup(`v:${v}:${s}`, s, null, sq));
      return navGroup("v:" + v, v, null, qs, el("div", { class: "sub" }, sessions));
    });
  }
  const hideBox = el("input", { type: "checkbox", checked: hideAnswered });
  hideBox.addEventListener("change", () => { store.set("nav-hide-answered", hideBox.checked ? "1" : "0"); renderNav(); });
  const hideLabel = el("label", { class: "navhide" }, hideBox, " Hide answered");
  navEl.replaceChildren(tabs, hideLabel, all.length ? el("div", { class: "tree" }, tree) : el("p", { class: "muted", text: "No questions." }));
  const cur = navEl.querySelector("a.current");
  if (cur) cur.scrollIntoView({ block: "nearest" });
}

// New questions show up without a reload (James, 2026-12-01): the nav refreshes each minute and on return to the tab.
// Only the nav: the main pane may hold a placement in progress.
async function refreshNav() {
  if (document.hidden) return;
  const top = navEl.scrollTop;
  try { await renderNav(); navEl.scrollTop = top; } catch (e) { /* keep the old list; retry next time */ }
}
setInterval(refreshNav, 60000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshNav(); });

document.getElementById("navtoggle").addEventListener("click", e => {
  const shown = document.body.classList.toggle("navshown");
  e.currentTarget.setAttribute("aria-expanded", String(shown));
});
navEl.addEventListener("click", e => { if (e.target.closest("a")) document.body.classList.remove("navshown"); });

function crumbs(...links) {
  const c = document.getElementById("crumbs");
  c.replaceChildren(...links.flatMap((l, i) => [i ? " › " : "", l.href ? el("a", { href: l.href, text: l.text }) : l.text]));
  setHeaderHeight();  // the crumbs can wrap the header onto more lines
}

function counts(c) {
  const parts = [];
  if (c.open) parts.push(`${c.open} open`);
  if (c.held) parts.push(`${c.held} held`);
  if (c.answered) parts.push(`${c.answered} answered`);
  return parts.join(" · ") || "no questions";
}

function projectOf(name) { return (OVERVIEW.projects || []).find(p => p.name === name); }
function volumeOf(name) { return (OVERVIEW.volumes || []).find(v => v.name === name); }

function goalBox(project) {
  if (!project) return null;
  return el("div", { class: "goal" }, el("b", { text: project.title }), richText(project.goal));
}

function subjectLine(q) {
  const s = q.subject || {};
  const bits = [q.id, (TYPES[q.type] || {}).title || q.type];
  if (q.dispatcher_item != null) bits.push(`#${q.dispatcher_item}`);
  bits.push(s.volume + (s.sections && s.sections.length ? " " + s.sections.join("–") : ""));
  if (s.items && s.items.length) bits.push(s.items.join(", "));
  if (q.owner) bits.push("for " + q.owner);
  return bits.join(" · ");
}

// Which file the answer changes (Docs RC review, finding 16): subject.transform's name and kind beside the prompt,
// e.g. "Changes: Grid.mosaic (mosaic)". Only what the question carries; nothing when it has no transform.
function changesLine(q) {
  const t = (q.subject || {}).transform;
  if (!t || !t.name) return null;
  return el("div", { class: "meta changes", title: "The transform file this question is about (subject.transform)" },
    "Changes: ", el("b", { text: t.name }), t.kind ? ` (${t.kind})` : "");
}

function describeAnswer(a) {
  if (!a) return "";
  let text = a.answer;
  if (a.data && a.data.label) text += " " + a.data.label;
  if (a.data && a.data.transform) {
    const t = a.data.transform;
    text += ` (dy ${Math.round(t.translate[0])}, dx ${Math.round(t.translate[1])}${t.rotate ? `, ${(+t.rotate).toFixed(2)}°` : ""})`;
  }
  if (a.data && a.data.frames) text += ` (${a.data.frames.map(roleLabel).join(" and ")})`;
  if (a.data && a.data.stos) text += ` (.stos from ${a.data.via === "drop" ? "a dropped file" : "Pyre"})`;
  if (a.data && a.data.point) text += ` at y ${Math.round(a.data.point[0])}, x ${Math.round(a.data.point[1])} in ${a.data.frame}`;
  // what went with it, so he sees that the marks, removals and groups were saved
  const n = (k, one, many) => { const c = a.data && Array.isArray(a.data[k]) ? a.data[k].length : 0; return c ? `, ${c} ${c === 1 ? one : many}` : ""; };
  text += n("marks", "mark", "marks") + n("removed", "removed", "removed") + n("groups", "group", "groups");
  return `${text} · ${a.at}${a.note ? " · note: " + a.note : ""}`;
}

// ---- summary cards in lists ------------------------------------------------------------------------------------
async function summary(q) {
  const mod = await typeModule(q.type);
  const c = el("a", { class: "card" + (q.held ? " held" : "") + (q.status === "answered" ? " answered" : ""), href: `/q/${q.id}` },
    el("div", { class: "meta", text: subjectLine(q) }),
    el("h2", { text: q.prompt }), changesLine(q));
  if (mod && mod.card) c.append(mod.card(q, ctxFor(q, null)));
  else c.append(el("div", { class: "muted", text: (q.description || "").split("\n")[0].slice(0, 240) }));
  if (q.held) c.append(el("div", { class: "meta", text: "held: " + q.blocked_by.text }));
  if (q.status !== "open") c.append(el("div", { class: "meta ok", text: `${q.status}: ${describeAnswer(q.latest)}` }));
  return c;
}

async function questionList(params, title) {
  const qs = new URLSearchParams(params);
  const box = el("section", { class: "list" });
  const open = (await api(`/api/questions?status=open&held=0&${qs}`)).questions;
  const held = (await api(`/api/questions?status=open&held=1&${qs}`)).questions;
  const answered = (await api(`/api/questions?status=answered&${qs}`)).questions;
  box.append(el("h2", { text: `${title}: ${open.length} open` }));
  for (const q of open) box.append(await summary(q));
  if (!open.length) box.append(el("p", { class: "muted", text: "Nothing open here." }));
  for (const [label, list] of [["held", held], ["answered", answered]]) {
    if (!list.length) continue;
    const d = el("details", {}, el("summary", { text: `${list.length} ${label} (show)` }));
    for (const q of list) d.append(await summary(q));
    box.append(d);
  }
  return box;
}

// ---- one question ----------------------------------------------------------------------------------------------
function ctxFor(q, shell) {
  const imageUrl = key => {
    const ref = (q.images || {})[key];
    if (!ref) return null;
    return ref.url || `/blobs/${ref.blob}`;
  };
  return {
    el, loadImage, richText, imageUrl,
    type: TYPES[q.type] || {},
    latest: q.latest,
    // Post an answer with the note box text; resolves to the server reply. data is the type's answer data.
    answer: (value, data) => shell ? shell.answer(value, data) : Promise.reject(new Error("read-only")),
    note: () => shell ? shell.noteBox.value.trim() : "",
    // the note box and status line: a full-screen view borrows them so they stay visible
    footer: shell ? [shell.noteBox, shell.status] : null,
  };
}

function allowedAnswers(q) {
  const t = TYPES[q.type] || {};
  const out = [];
  const field = t.answers_from_payload;
  for (const o of (field && q.payload[field]) || []) out.push({ value: o.value, label: o.label, detail: o.detail });
  for (const a of t.answers || []) if (!out.some(o => o.value === a.value)) out.push(a);
  return out;
}

export function answerButtons(q, ctx, list) {
  return (list || allowedAnswers(q)).map(a => el("button", {
    type: "button", "data-choice": a.value, class: ctx.latest && ctx.latest.answer === a.value ? "chosen" : null,
    text: a.label + (a.requires_note ? "…" : ""), onclick: () => ctx.answer(a.value),
  }));
}

function genericView(q, ctx) {
  const box = el("div");
  const images = Object.keys(q.images || {});
  if (images.length) {
    box.append(el("div", { class: "thumbs" }, images.map(k => el("figure", {},
      el("a", { href: ctx.imageUrl(k), target: "_blank", rel: "noopener" }, el("img", { src: ctx.imageUrl(k), alt: k, loading: "lazy" })),
      el("figcaption", { text: k })))));
  }
  const simple = allowedAnswers(q).filter(a => !(a.data && (a.data.required || []).length));
  box.append(el("div", { class: "options" }, answerButtons(q, ctx, simple)));
  return box;
}

async function questionPage(q, opts) {
  currentQuestion = q.id;
  const project = projectOf(q.project);
  const t = TYPES[q.type] || { title: q.type };
  const card = el("article", { class: "card" + (q.status === "answered" ? " answered" : "") });
  const status = el("p", { class: "status" });
  const noteBox = el("textarea", { placeholder: "Note (kept word for word; a condition, a new instruction, anything)" });
  if (q.latest && q.latest.note) noteBox.value = q.latest.note;
  let saving = false;  // one answer at a time: a double tap must not post twice
  const shell = {
    noteBox, status,
    async answer(value, data) {
      if (saving) return null;
      const def = allowedAnswers(q).find(a => a.value === value) || {};
      const body = { answer: value };
      if (data) body.data = data;
      if (noteBox.value.trim()) body.note = noteBox.value.trim();
      if (def.requires_note && !body.note) {
        status.className = "status err";
        status.textContent = `"${def.label || value}" needs a note: write it in the note box, then press again.`;
        noteBox.focus();
        return null;
      }
      status.className = "status"; status.textContent = "saving…";
      saving = true;
      card.classList.add("saving");
      try {
        const r = await api(`/api/questions/${q.id}/answer`, body);
        status.className = "status ok";
        status.textContent = `saved: ${describeAnswer({ ...body, at: new Date().toLocaleTimeString() })}`;
        card.classList.toggle("answered", r.status === "answered");
        // Buttons sharing an answer value (one per version) also carry data-label: only the pressed one is chosen.
        card.querySelectorAll("button[data-choice]").forEach(b => b.classList.toggle("chosen",
          b.dataset.choice === value && (b.dataset.label === undefined || (data && data.label) === b.dataset.label)));
        renderNav().catch(() => { /* the nav refreshes on the next page */ });
        if (opts.onAnswered) opts.onAnswered(r);
        return r;
      } catch (e) {
        status.className = "status err"; status.textContent = "NOT saved: " + e.message;
        throw e;
      } finally {
        saving = false;
        card.classList.remove("saving");
      }
    },
  };
  const ctx = ctxFor(q, shell);
  const mod = await typeModule(q.type);
  let view;
  try { view = mod && mod.view ? await mod.view(q, ctx) : genericView(q, ctx); }
  catch (e) { view = el("div", {}, el("p", { class: "err", text: "This question's view failed: " + e.message }), genericView(q, ctx)); }

  card.append(...[
    el("div", { class: "meta q-about", text: subjectLine(q) }),
    el("h1", { text: q.prompt }),
    changesLine(q),
    richText(q.description, "text q-about q-desc"),
    el("details", { class: "q-about" }, el("summary", { text: `How to answer: ${t.title}` }), richText(t.description || "")),
    q.pyre ? pyreBox(q, { status }) : null, view, noteBox, status].filter(Boolean));
  if (q.held) card.append(el("p", { class: "err", text: "Held: " + ((q.blocked_by && q.blocked_by.text) || "until the agent releases it") }));
  if (q.status === "withdrawn" || q.status === "superseded") card.append(el("p", { class: "err", text: `The agent ${q.status} this question.` }));
  if (q.latest) { status.className = "status ok"; status.textContent = `${q.status}: ${describeAnswer(q.latest)}`; }
  if (q.parent) card.append(el("p", { class: "meta" }, "Follow-up to ", el("a", { href: `/q/${q.parent}`, text: q.parent })));
  if (q.children && q.children.length) {
    card.append(el("p", { class: "meta" }, "Follow-ups: ", ...q.children.flatMap((c, i) => [i ? ", " : "", el("a", { href: `/q/${c}`, text: c })])));
  }
  if (q.answers && q.answers.length > 1) {
    card.append(el("details", {}, el("summary", { text: `${q.answers.length} answers (history)` }),
      el("ul", {}, q.answers.map(a => el("li", { text: describeAnswer(a) })))));
  }
  card.append(el("details", {}, el("summary", { text: "Question data" }), el("pre", { text: JSON.stringify(q.payload, null, 1) })));
  return [goalBox(project), card];
}

// Register in Pyre (question.pyre): open the linked .stos in Pyre's review mode; its Submit to Review answers the
// question. A .stos saved locally in Pyre can be dropped here instead.
function pyreBox(q, shell) {
  const s = q.pyre.stos;
  const stosUrl = s.url || `${location.origin}/blobs/${s.blob}${s.name ? "/" + encodeURIComponent(s.name) : ""}`;
  const submitUrl = `${location.origin}/api/questions/${q.id}/stos`;
  const link = `pyre://review?stos=${encodeURIComponent(stosUrl)}&submit=${encodeURIComponent(submitUrl)}`;
  const drop = el("label", { class: "dropzone", text: "…or drop a .stos you saved in Pyre here (or tap to pick one)" });
  const input = el("input", { type: "file", accept: ".stos" });
  drop.append(input);
  const send = async file => {
    if (!file) return;
    shell.status.className = "status"; shell.status.textContent = `sending ${file.name}…`;
    try {
      const r = await fetch(`/api/questions/${q.id}/stos?via=drop`, { method: "POST", body: await file.text(),
        headers: { "Content-Type": "application/x-stos" } });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.error || r.status);
      shell.status.className = "status ok"; shell.status.textContent = `saved: registered (.stos ${file.name})`;
      renderNav().catch(() => { /* the nav refreshes on its own */ });
    } catch (e) { shell.status.className = "status err"; shell.status.textContent = "NOT saved: " + e.message; }
  };
  input.addEventListener("change", () => send(input.files[0]));
  drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); send(e.dataTransfer.files[0]); });
  return el("div", { class: "pyrebox" },
    el("a", { class: "button", href: link, text: "Open in Pyre (review mode)",
      title: "Pyre downloads the .stos, images and masks; File > Submit to Review answers this question" }),
    el("a", { href: stosUrl, text: " .stos", download: "" }), drop);
}

// ---- pages -----------------------------------------------------------------------------------------------------
async function homePage() {
  crumbs();
  const out = [el("h1", { text: "Questions for review" })];
  const n = OVERVIEW.volumes.reduce((s, v) => s + (v.counts.open || 0), 0);
  out.push(el("div", { class: "bar" }, el("a", { href: "/next" }, el("button", { class: "primary", type: "button", text: `Answer next (${n} open)` }))));
  // Volumes with nothing open are hidden (James, 2026-12-03: "On the review landing page, hide volumes with no open
  // questions"); a fold at the end still reaches them, e.g. to change an old answer.
  const card = v => el("a", { class: "card", href: `/v/${encodeURIComponent(v.name)}/`, style: "display:block;color:inherit;text-decoration:none" },
    el("h2", { text: v.title === v.name ? v.name : `${v.name}: ${v.title}` }),
    v.description ? richText(v.description) : null,
    el("div", { class: "counts", text: counts(v.counts) }));
  const idle = OVERVIEW.volumes.filter(v => !v.counts.open);
  for (const v of OVERVIEW.volumes) if (v.counts.open) out.push(card(v));
  if (idle.length) {
    out.push(el("details", {}, el("summary", { class: "muted", text: `${idle.length} volume${idle.length > 1 ? "s" : ""} with no open questions: ${idle.map(v => v.name).join(", ")}` }),
      ...idle.map(card)));
  }
  for (const e of OVERVIEW.relay_errors || []) out.push(el("p", { class: "err", text: `Relay batch ${e.batch} was refused: ${e.error}` }));
  return out;
}

async function volumePage(name, section) {
  const v = volumeOf(name) || { name, title: name, description: "", counts: {}, sections: {} };
  const base = `/v/${encodeURIComponent(name)}/`;
  if (section) {
    crumbs({ text: name, href: base }, { text: section === "volume-wide" ? "volume-wide" : `section ${section}` });
    let list;
    if (section === "volume-wide") {
      const all = (await api(`/api/questions?status=open&held=0&volume=${encodeURIComponent(name)}`)).questions;
      list = el("section", { class: "list" }, el("h2", { text: "Volume-wide questions" }));
      for (const q of all.filter(q => !(q.subject.sections || []).length)) list.append(await summary(q));
    } else {
      list = await questionList({ volume: name, section }, `${name} section ${section}`);
    }
    return [el("a", { href: `/next?volume=${encodeURIComponent(name)}${section !== "volume-wide" ? "&section=" + section : ""}` },
      el("button", { class: "primary", type: "button", text: "Answer these in order" })), list];
  }
  crumbs({ text: name });
  const projects = OVERVIEW.projects.filter(p => p.volume === name || (!p.volume && p.counts && Object.keys(p.counts).length));
  const sections = Object.entries(v.sections || {}).sort((a, b) => (+a[0] || 1e9) - (+b[0] || 1e9));
  return [
    el("h1", { text: v.title === name ? name : `${name}: ${v.title}` }),
    v.description ? richText(v.description) : el("p", { class: "muted", text: "No description yet (PUT /api/volumes/" + name + ")." }),
    el("div", { class: "counts", text: counts(v.counts) }),
    el("a", { href: `/next?volume=${encodeURIComponent(name)}` }, el("button", { class: "primary", type: "button", text: "Answer next in " + name })),
    el("h2", { text: "Projects" }),
    el("div", { class: "list" }, projects.map(p => el("a", { class: "card", href: `/p/${encodeURIComponent(p.name)}/` },
      el("h3", { text: p.title + (p.status === "done" ? " (done)" : "") }), richText(p.goal), el("div", { class: "counts", text: counts(p.counts || {}) })))),
    el("h2", { text: "Open questions by section" }),
    el("div", { class: "chips" }, sections.length ? sections.map(([s, n]) =>
      el("a", { class: "chip", href: `${base}${s}/`, text: `${s === "volume-wide" ? "volume-wide" : s} (${n})` })) : el("span", { class: "muted", text: "none" })),
  ];
}

async function projectPage(name) {
  const p = projectOf(name);
  if (!p) return [el("p", { class: "err", text: "No project " + name })];
  crumbs(...(p.volume ? [{ text: p.volume, href: `/v/${encodeURIComponent(p.volume)}/` }] : []), { text: p.title });
  return [goalBox(p), el("div", { class: "counts", text: counts(p.counts || {}) }),
    el("a", { href: `/next?project=${encodeURIComponent(name)}` }, el("button", { class: "primary", type: "button", text: "Answer these in order" })),
    await questionList({ project: name }, p.title)];
}

async function singlePage(id) {
  const q = await api(`/api/questions/${id}`);
  crumbs({ text: q.subject.volume, href: `/v/${encodeURIComponent(q.subject.volume)}/` },
    { text: (projectOf(q.project) || { title: q.project }).title, href: `/p/${encodeURIComponent(q.project)}/` }, { text: id });
  // Answering a question opened from a list or the navigation pane moves on to the next open question of the same
  // category (type, and transform kind for image_overlap), as /next does.
  return questionPage(q, {
    onAnswered: async r => {
      rememberAnswered(q.id);
      if (r.status === "open") return;
      const p = new URLSearchParams({ type: q.type });
      if (q.type === "image_overlap" && q.subject.transform && q.subject.transform.kind) p.set("transform_kind", q.subject.transform.kind);
      const open = (await api(`/api/questions?status=open&held=0&${p}`)).questions.filter(x => x.id !== q.id);
      const next = open.find(x => x.id > q.id) || open[0];
      if (next) p.set("at", next.id);
      setTimeout(() => { location.href = `/next?${p}`; }, 700);
    },
  });
}

// /next?volume=&project=&type=&section=&at=<id>: the open questions in order, one at a time.
async function nextPage() {
  const params = new URLSearchParams(location.search);
  const at = params.get("at");
  params.delete("at");
  const filters = params.toString();
  const list = (await api(`/api/questions?status=open&held=0${filters ? "&" + filters : ""}`)).questions;
  crumbs({ text: "Next" + (filters ? ` (${[...params.values()].join(", ")})` : "") });
  // The last question answered in this browser, so a wrong answer can be changed after the auto-advance, also
  // after the set ran out and he started another (James, q000351).
  const last = lastAnswered();
  const go = id => { const p = new URLSearchParams(params); p.set("at", id); location.search = p.toString(); };
  const changeLast = last && last !== at
    ? el("button", { type: "button", text: `↶ Change last answer (${last})`, onclick: () => go(last) }) : null;
  if (!list.length && !at) {
    return [el("h1", { text: "Nothing open" }), changeLast, el("p", {}, el("a", { href: "/", text: "Back to the overview" }))];
  }
  // at= may name an answered question (browser Back, or "Change last answer"): show it anyway so it can be changed.
  const idx = at ? list.findIndex(x => x.id === at) : 0;
  const q = await api(`/api/questions/${idx >= 0 ? list[idx].id : at}`);
  const before = list.filter(x => x.id < q.id), after = list.filter(x => x.id > q.id);
  const pager = el("div", { class: "pager" },
    el("button", { type: "button", text: "← Prev", disabled: !before.length, onclick: () => go(before[before.length - 1].id) }),
    el("span", { class: "pos", text: idx >= 0 ? `${idx + 1} of ${list.length} open` : `${q.status}; ${list.length} open` }),
    el("button", { type: "button", text: idx >= 0 ? "Skip →" : "Next open →", disabled: !after.length && !(idx < 0 && before.length),
      onclick: () => go((after[0] || before[0]).id) }),
    changeLast);
  const parts = await questionPage(q, {
    onAnswered: r => {
      rememberAnswered(q.id);
      if (r.status === "open") return;
      const next = after[0] || before[0];
      if (next) setTimeout(() => go(next.id), 700);
      else setTimeout(() => { const p = new URLSearchParams(params); location.search = p.toString(); }, 700);
    },
  });
  return [pager, ...parts];
}

// The last question answered in this browser (localStorage, so it survives a new tab and the end of a set).
// James, q000351: "The previous answer button is missing when I answer the last question in a set and start a new
// set. I have a section number I got wrong in the last question and can't find it to fix it now."
function rememberAnswered(id) {
  try { localStorage.setItem("review-last-answered", id); } catch { /* storage blocked */ }
  showLastLink();
}
function lastAnswered() {
  try { return localStorage.getItem("review-last-answered"); } catch { return null; }
}
// Header: "↶ Last answer (q…)" on every page, and Recent answers.
function showLastLink() {
  const slot = document.getElementById("lastlink");
  if (!slot) return;
  const last = lastAnswered();
  slot.replaceChildren(...(last ? [el("a", { href: `/q/${last}`, text: `↶ Last answer (${last})`, title: "Open the question you answered last, to change the answer" })] : []),
    el("a", { href: "/recent", text: "Recent answers" }));
}

// /recent: the newest answers, newest first, each linking to its question so it can be changed.
async function recentPage() {
  crumbs({ text: "Recent answers" });
  const { answers } = await api("/api/answers?latest=1&limit=100");
  const rows = answers.map(a => el("tr", {},
    el("td", {}, el("a", { href: `/q/${a.id}`, text: a.id })),
    el("td", { text: (a.at || "").replace("T", " ").replace("Z", "") }),
    el("td", { text: (a.subject.sections || []).join("-") ? `${a.subject.volume} ${(a.subject.sections || []).join("-")}` : a.subject.volume }),
    el("td", { text: a.prompt }),
    el("td", { text: a.answer }),
    el("td", { class: "note", text: a.note || "" })));
  return [el("h1", { text: "Recent answers" }),
    el("p", { class: "muted", text: "The newest 100 answers. Open one to change it; the latest answer to a question wins." }),
    el("table", { class: "recent" }, el("tr", {}, ["Question", "When (UTC)", "Subject", "Asked", "Answer", "Note"].map(h => el("th", { text: h }))), rows)];
}

// Image views are one screen high below the header (--view-h in app.css); the header wraps on narrow screens.
function setHeaderHeight() {
  const header = document.querySelector("header.top");
  if (header) document.documentElement.style.setProperty("--header-h", header.getBoundingClientRect().height + "px");
}
setHeaderHeight();
addEventListener("resize", setHeaderHeight);

// Scroll so the question's image view is whole on screen under the header (each view is at most one screen high).
function showViewWhole() {
  const view = main.querySelector(".stage, canvas.view");
  if (!view) return;
  const r = view.getBoundingClientRect();
  if (r.top >= 0 && r.bottom <= innerHeight) return;
  const header = document.querySelector("header.top");
  scrollTo({ top: r.top + scrollY - (header ? header.getBoundingClientRect().height : 0) - 6 });
}

async function route() {
  [OVERVIEW, TYPES] = await Promise.all([api("/api/overview"), api("/api/types").then(t => t.types)]);
  const path = decodeURIComponent(location.pathname);
  let m;
  let parts;
  if (path === "/") parts = await homePage();
  else if (path === "/next") parts = await nextPage();
  else if (path === "/recent") parts = await recentPage();
  else if ((m = path.match(/^\/v\/([^/]+)\/?(?:([^/]+)\/?)?$/))) parts = await volumePage(m[1], m[2]);
  else if ((m = path.match(/^\/p\/([^/]+)\/?$/))) parts = await projectPage(m[1]);
  else if ((m = path.match(/^\/q\/(q[0-9]+)\/?$/))) parts = await singlePage(m[1]);
  else parts = [el("p", { class: "err", text: "Unknown page" })];
  // Workspace (James, 2026-12-02: "I'd like image to take the full axis of the shorter axis, and controls fit in on
  // the longer axis. That would eliminate all page scrolling"): a question with an image view puts that view in a
  // square on the short axis and everything else in a side panel that scrolls on its own; the page never scrolls.
  const holder = el("div", {}, ...parts.filter(Boolean));
  const viewer = /^\/(next|q\/)/.test(path) ? holder.querySelector("[data-viewer]") : null;
  document.body.classList.toggle("workspace", !!viewer);
  if (viewer) {
    const view = el("div", { class: "ws-view" }), side = el("div", { class: "ws-side" });
    view.append(viewer);
    side.append(...holder.childNodes);
    // the prompt and the controls first; the goal, subject, description and help fold into "About" under the note
    const card = side.querySelector(".card"), goal = side.querySelector(".goal");
    const desc = card && card.querySelector(".q-desc");
    if (card) {
      const first = desc ? desc.textContent.split(/(?<=[.!?])\s/)[0].slice(0, 140) : "";
      const about = el("details", { class: "about", open: "" }, el("summary", { text: "About: " + first }));
      about.append(...[goal, ...card.querySelectorAll(".q-about")].filter(Boolean));
      const status = card.querySelector(".status");
      status.after(about);
    }
    main.replaceChildren(view, side);
    requestAnimationFrame(() => { setHeaderHeight(); if (viewer.refit) viewer.refit(); dispatchEvent(new Event("resize")); });
  } else {
    main.replaceChildren(...holder.childNodes);
    requestAnimationFrame(showViewWhole);
  }
  await renderNav().catch(e => navEl.replaceChildren(el("p", { class: "err", text: "Questions list failed: " + e.message })));
}

showLastLink();
const cbBox = document.getElementById("cbmode");
if (cbBox) {
  cbBox.checked = colourBlind;
  cbBox.addEventListener("change", () => setColourBlind(cbBox.checked));
}
route().catch(e => main.replaceChildren(el("p", { class: "err", text: "Could not load: " + e.message })));
