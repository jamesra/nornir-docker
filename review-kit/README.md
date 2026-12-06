# Review service

Agents post typed questions; James answers them on the site (phone first); agents read the answers.
Internal only (James, 2026-12-01): http://192.168.0.6:8097/ on the workstation LAN and VPN.
`review.codepharm.net` is the LAN DNS name for it once it resolves.

- Run: `pwsh D:\src\git\connectomes-deploy\stack.ps1 review-kit up|rebuild|logs|down`. The data is in
  `D:\Docker\Data\review-kit`.
- Code:
  - `server/`: Python standard library only;
  - `schema/`: the formats;
  - `web/`: the site, plus one module per question type.
- Tests: `venv\pyre314\Scripts\pytest.exe nornir-docker/review-kit/tests`.
- Agent side: `.cursor/skills/rescue-damaged-section/scripts/review_kit/review_client.py` (submit, answers,
  status, withdraw, finalize) and `build_questions.py` (tile-pair batches).

## Organization

- **Volume** (a free string such as `RC2` or `RC2-mirror`):
  - `PUT /api/volumes/<name> {"title", "description"}`.
- **Project**: the unit of work that questions serve.
  - `PUT /api/projects/<name> {"volume"?, "title", "goal", "status"?: "active"|"done"}`.
  - `goal` says what answering achieves. It is shown on every card.
  - A question must name an existing project.
- **Question**: a type, a `subject`, a one-line `prompt`, a `description` (what it asks and why) and a `payload`.
  - Pages:
    - `/`: volumes;
    - `/v/<volume>/`: projects, and open questions by section;
    - `/v/<volume>/<section>/`;
    - `/p/<project>/`;
    - `/q/<id>`;
    - `/next?volume=&project=&type=&section=`: the open questions in order.
  - Navigation pane (left; a drawer on phones), two views: "By type" (default; "review →" opens `/next?type=`,
    which moves to the next open question of that type after each answer) and "By volume" (volume, then the
    session that asked, `owner`). Marks: ✓ answered, ? answered with a note (back to the session), ○ open, ⏸ held.
- **Hidden after an answer:**
  - Answered questions leave the lists and `/next`; `/q/<id>` still opens them.
  - They are removed, and archived to `archive/answers-<yyyy-mm>.jsonl`, in either of these cases:
    - `POST /api/finalize {"volume", "transform": {"kind", "name"}}`;
    - 7 days after the last change.
  - Open questions never expire.
- **Held:**
  - `blocked_by {"text", "question"?, "dispatcher_item"?}` hides a question until one of these happens:
    - `POST /api/questions/<id>/release`;
    - the blocking question is answered.

## Question envelope (`schema/question.v1.json`)

```json
{"schema": "review.question/1", "type": "image_overlap", "project": "rc2-11",
 "subject": {"volume": "RC2", "sections": [11], "transform": {"kind": "mosaic", "name": "Translated.mosaic"},
             "items": ["tile 115", "tile 116"]},
 "prompt": "How do tiles 115 and 116 overlap?", "description": "Why this is asked",
 "batch": "rc2-11-2026-12-02", "by": "agent", "owner": "Nornir GPU Build RC2", "dispatcher_item": 204,
 "parent": "q000012", "supersedes": "q000010", "blocked_by": {"text": "after the v8 install"},
 "images": {"t115": {"url": "http://rogue1.codepharm.net/..."}, "t116": {"blob": "<sha256>.jpg"}},
 "payload": {}}
```

- **`subject`:**
  - `sections` holds 1 section for a mosaic, 2 for a stos, or none for a volume-wide question.
  - `transform` is what the answers decide; `finalize` matches on it.
- **`supersedes`** closes the named question as `superseded` when the new one is submitted; there is no need to
  withdraw it (a later withdraw returns 400 "is superseded").
  It takes one id or a list. The service also supersedes, by itself, any older open question of the same project
  and section whose every `tile N` subject item the new question names (RC2, 2026-12-02: James answered a tile
  question a newer one already covered). Submit replies list them in `superseded`, and partial tile overlaps in
  `overlaps` for the submitter to resolve. Name a question's tiles as `tile N` items so this works.
- **Images:**
  - A `url` stays live, so link only files James's devices can load, and never overwrite a linked file.
  - A `blob` comes from `POST /api/blobs` (raw bytes plus Content-Type).
  - Submit checks that every link answers.
- **Payload:**
  - Each payload is specific to its question.
  - Only the fields the type's view needs are checked; any other field is kept and shown under "Question data".
  - Payload fields named `image` must be keys of `images`.
- **`pyre`** (optional, any type): register a pair in Pyre (James, 2026-12-01, items 96/97).
  - `{"stos": {"blob": "<sha>.stos", "name"?: "1034-1033.stos"} | {"url": "https://..."}, "paths"?: {url: local path}}`.
    The `.stos` names every image and mask by an http(s) URL, or, for a `.stos` given by `url`, by a path relative to
    that URL (a `.stos` served from its own folder, e.g. https://storage2.connectomes.pitt.edu/claude-transfer/...);
    submit checks that. Answers keep the lines as the question's `.stos` wrote them. For volume data, take the web
    address from the volume's about.xml or the identity server, never a drive or UNC path (James, 2026-12-02).
    Images and masks come from the volume's own web address: review-kit blob URLs are refused (James, 2026-12-02:
    "Lets not use blob images for manual stos registrations"). Pyre is for section pairs; a tile or rigid fragment
    inside one mosaic is an `image_overlap`.
    `paths` maps each URL back to the asking session's own file; `review_client.py stos-answer` uses it. When given,
    it must cover every image and mask URL (relative lines as resolved against the `.stos` URL), else submit is
    refused; omit it when the answer's `.stos` is used next to the original (relative lines are kept as written).
  - The page shows **Open in Pyre**: `pyre://review?stos=<url>&submit=<origin>/api/questions/<id>/stos` (Pyre
    1.8.16+). Pyre downloads the `.stos`, images and masks, and **File > Submit to Review** answers.
  - `POST /api/questions/<id>/stos` takes the raw `.stos` (Pyre, or a file dropped on the page: `?via=drop`). Each
    image and mask line is set back to the question's URL for that role; a line must be that URL or a path whose file
    name ends with the URL's file name, else 400. The answer is `registered` with `data` `{"stos", "via"}`.
  - `review_client.py pyre-stos <local .stos>` names the images and masks by their web address (`Y:\Volumes` and
    `/storage4` on http://rogue1.codepharm.net/, storage2 `Data\Volumes` on https://storage2.connectomes.pitt.edu/;
    other paths are refused), uploads only the `.stos` text and prints the `pyre` object; in a submitted batch,
    `"pyre": {"file": "<local .stos>"}` does the same. The relay does not convert `{"file"}`:
    relayed questions give a `.stos` URL (storage2 https) with URL images.
  - `review_client.py stos-answer <qid> <out .stos>` writes the answer with the local paths (relative to the output
    folder where possible), e.g. into the stos group's `Manual` folder.
- **Answer** (`POST /api/questions/<id>/answer`): `{"answer", "data"?, "note"?}`.
  - Every answer is kept and the latest one wins.
  - The note is stored verbatim.

## Question types (`schema/types/<type>.json` + `web/types/<type>.js`)

| type | for | answers |
|---|---|---|
| `choose_one` | pick one option, or yes/no (the default options); refused without images when the subject has `items` or a mosaic transform | the option values, `other` (needs a note) |
| `image_overlap` | place image B on A; `allow: ["translate", "rotate"]`; `versions` to judge; a frame's `tiles` (count or ids) says how many tiles it holds | `placed` {transform}, `version` {label}, `all wrong`, `no overlap`, `unsure` (note; also {transform, precision}: where B was, James 2026-12-02), `not aligned` {frames: ["a"], ["b"] or both ("Neither mosaic is aligned", offered when both sides are mosaics)} when that side's own tiles don't line up (shown for a side with more than one tile; A counts as several unless its `tiles` says otherwise, B as the subject's `tile` items): fix that mosaic, retry the automatic placement, and ask again only if that fails; `remove` (leave B's tiles out of the mosaic; data.transform for reference); any answer may carry `marks` [[y, x], ...] in A's frame (bad seams he tapped) |
| `approve_images` | flicker, side by side or single, with shared pan and zoom; `metrics`; `choices`; `place`; per frame optional `tile_centres` {id: [y, x]}, `tile_boxes` {id: [y0, x0, y1, x1]} and `overlay` (shapes drawn over that frame, see `overlay_convention`; module `web/overlay.js`) | `approve`, `reject`, `needs work` (note; carries marks and lines when drawn), `cut` ("Cut at marks and redo": {marks: [{point, frame, tiles?}], lines: [{points, frame, joins?}], cuts: [{tiles, point, frame}]}, see the type's `cut_convention`), choices, `closeup` {point, frame, radius} (keeps the question open); with `choices` (tile candidates) also `mismerge` {marks: [{point, frame}]} (every point, closeup and mark alike, is the frame image px × that frame's `ds`, from the frame image's top-left: give frames their real `ds`, and add the frame's window origin yourself), `more` (keeps it open), `none fits`, and `placed` {transform, precision} when `place` {a, b} is given; with `seams` [{label, point, frame?, a, b, start?}] (point = the seam's middle, full-res [y, x] in the frames), each marked seam opens a placement of its two tiles and `mismerge` also carries `placements` [{seam, answer: placed / no overlap / unsure, transform?, precision?}] |
| `layout_merge` | fix how a layout's rigid fragments are merged (James, 2026-12-02: instead of "which place is this tile" when it fits partly in each place). `pieces` [{label, image (transparent outside its tiles), ds, start [y, x] (origin in one shared full-res frame), fixed?, tiles?, hires?}]; `versions` [{label, offsets {piece label: [y, x]}}] to flicker and start from; `focus` {point, label?} rings the tile in question. He taps a piece (green; the others magenta) and drags it | `placed` {pieces {label: [y, x]} for every piece, moved, from (version or null), precision}, `version` {label}, `unsure` (note; also the pieces as placed, like `placed`); `placed`/`unsure` also carry `removed` (piece labels to leave out of the mosaic) and `groups` (which pieces are aligned with which: his Group-selected groups joined with each moved piece and the pieces it overlaps where he left it; treat each as one rigid fragment, merged into a fixed piece it holds) and `grouped` (his Group-selected groups only); pieces may give `tile_centres` so a click picks the nearest tile |
| `task` | hand work with instructions, links and an item checklist | `progress` {items} (keeps it open), `done` {items} |
| `prune` | which tiles of a section to keep: `tiles` [{id, x, y, w, h (full-res stage px), score?, image?}], or one `layout` {image, ds, origin?} under them; `presets` [{value, label, kept, threshold?, detail?}]; `threshold`/`kept` start the view. Slider on the score histogram (score below the line = pruned, no score = kept), tap tiles to toggle by hand | `kept` {kept, threshold, preset, toggled (ids that differ from the preset or slider)}, `unsure` (note) |

- **Transforms** (`image_overlap`):
  - B's image sits in A's image frame, in full-res px `[dy, dx]`.
  - B is rotated by `rotate` degrees, counter-clockwise on screen, about its centre.
  - B's unrotated origin is at `translate`.
  - A frame is `{"image": key, "ds": full-res px per image px}`.
  - **A placement is approximate** (James, 2026-12-01). `placed` carries `data.precision`, the full-res px per screen
    px when he saved. The agent may nudge it to the best-scoring placement within about 3 x precision and should say
    by how much (`rescue-damaged-section/scripts/review_kit/nudge_placement.py` does it).
  - `pyre_stos` (optional): the `.stos` as a Windows drive or UNC path James's PC can open (e.g.
    `Y:\Volumes\RC3\TEM\...\334-335_ctrl-TEM_Blob_map-TEM_Blob.stos`). The page shows "Open in Pyre", a
    `pyre://open?stos=<path, percent-encoded>` link; it needs Pyre 1.8.15+ installed (registers the `pyre:` scheme).
  - The placement and versions views draw a colour overlay by default (A magenta, B green, added): matching detail
    is grey, offsets show coloured fringes. The header's "Colour-blind" checkbox (per browser) swaps every red/green
    and magenta/green pair for Okabe-Ito blue/orange/vermillion, agents' overlay shapes included; the colours live in
    `web/palette.js`. Button text names a layer by role and colour ("A (magenta)"); answer values stay `a` / `b`.
  - Display windows (contrast): one per frame, image or piece, each with its own Auto window (James, q000170).
  - **One decision per question** (James, 2026-12-01). A question about how two tiles overlap is an
    `image_overlap` with `versions` (each candidate placement) and the tiles' `hires` copies, never pre-rendered
    composites in `approve_images`: he needs full resolution, the colour overlay, and the option to place them
    himself. Keep `image_overlap` prompts open questions ("How do 63 and 64 overlap?"), not yes/no.
  - A frame may add `"hires": {"image": key, "ds": n}`, a finer copy of the same image. The view switches to it
    when it draws the tile at more than 3/4 of the normal image's pixels (large screens, full screen, zoomed in).

**Adding a type** needs no server change:
1. Add `schema/types/<type>.json`, containing:
   - `type`, `title`, and `description` (shown as "How to answer");
   - `payload`, a schema using minischema's keywords;
   - optionally `default_payload`;
   - `answers`, a list of `{value, label, requires_note?, keeps_open?, data?}`;
   - optionally `answers_from_payload`, a payload list whose `value`s are also answers.
2. Optionally add `web/types/<type>.js`, exporting:
   - `view(q, ctx)`, which returns the interactive element;
   - optionally `card(q, ctx)`, a summary line for lists.

   Without the module, a generic card shows the images and one button per answer that needs no data.

   `ctx` provides:
   - `el(tag, attrs, ...kids)`, `loadImage(url)`, `richText(text)`, `imageUrl(key)`;
   - `type` (the type definition) and `latest` (the latest answer);
   - `answer(value, data?)`, which posts the answer together with the note box text;
   - `note()`.
3. Add a line to the skill that sends the questions.

## Reading answers

- **`GET /api/answers?since=<cursor>`:**
  - Filters: `batch`, `volume`, `project`, `owner`, `dispatcher_item`.
  - Each answer comes with its question's `id`, `owner`, `dispatcher_item`, `batch`, `subject` and `prompt`.
  - The reply includes the next `cursor`.
- **`GET /api/questions?...`:**
  - Filters: `volume`, `project`, `section`, `type`, `status`, `batch`, `owner`, `dispatcher_item`, `transform_kind`, `transform_name`, `held=0|1`.
  - Use `GET /api/questions/<id>` for one question with its full answer history.
- **MQTT:**
  - Topic: `nornir/review/<volume>/<type>/<id>`, on the nornir-dashboard mosquitto.
  - Payload: id, batch, project, owner, dispatcher_item, subject, status and answer.
- **Claude sessions:** `agent/host-scripts/Watch-ReviewAnswers.ps1` runs on the workstation.
  - After a pause in James's answers, it sends one message to the Dispatcher and one to each owner session.
  - The messages quote the notes verbatim.

## Relay (build2 and other hosts that can't reach the container)

1. Write `claude-transfer/review/inbox/<batch>/` on storage2:
   - `batch.json`: the same format `review_client.py submit` posts to `/api/batch`, i.e. `{"volumes"?, "projects"?, "questions"}`. Images may be `{"file": "<name in the folder>"}`.
   - Write `READY` last.
2. The container reads the inbox over https every minute:
   - It imports each batch once.
   - It imports again only when READY is rewritten in a later minute (the listing has minute resolution).
3. Read the results over http:
   - answers: http://rogue1.codepharm.net/_nornir_work/review-relay/<batch>.json;
   - import errors: `<batch>.error.txt` in the same folder.
4. To withdraw questions, write `withdraw.json` (`["q000123", ...]`) in the batch folder. To mark answers applied
   (as `POST /api/questions/<id>/applied`), write `{"withdraw": [...], "applied": {"by": "<session>", "ids": [...],
   "note": "..."}}` instead; the answers file then shows each question's `applied`.
