# Where the run ended (04:26, 2026-12-12)

Build: green, `target/release/proto-iced` from 04:23.

## Landed this run
- Card interior baked (`assets/bg-card.png`) = blur + rgba(18,19,22,.46), drawn with one crop
  from the full-window cover transform. Card face matches screen-2 within 1-3 levels.
- Glass table applied: INK (18,19,22); rail and picker at .60, card baked at .46.
- Rail moved OUT of the card onto the window's glass (card left inset 315 when open),
  single rail (the old in-shell copy removed). Rail face swing 14 -> 22 (frames: 34).
- Picker: frame row (tick left, name centred + domain line, mark right), footer
  "147 مزود · 4 مجموعات", tall; fill opaque for now (needs its own composited backdrop).
- Subtraction: four filter chips, warning line, per-row add/verify/delete removed;
  controls live in the opened row (not yet photographed open).
- Row mirrored: field left (flex), name right-aligned, badge far right.
- Panel capped at win_h - 146 (854 at 1000) + 12 px foot padding.
- Settings: bio line cut; credit line de-diacriticised.
- 2x capture harness: /tmp/shoot27.sh (Xvfb 3200x2000, WINIT_X11_SCALE_FACTOR=2),
  clicks in device px: toggle (166,100), rail rows x~236 y = 258/334/380/...

## Not done
- Arena: contest + our judgement (no provider judge). Not built.
- Settings sections: المظهر, الصوت, المرودون, الاختصارات. Not built.
- حول as a page. Not built.
- السجل has no way in.
- مساحة العمل is tab 0, the same page as المحادثة (duplicate rail entry).
- Picker anchoring to its button; picker translucent backdrop; provider mark colours.
- Opened row never photographed.

## Next command
  cd /home/sandbox/work/shell/continuum-shell-rev10-snapshot && PATH=$HOME/.cargo/bin:$PATH timeout 115 /tmp/build.sh
  cd /tmp && timeout 110 bash /tmp/shoot27.sh   # 2x capture -> /tmp/z2x.png

## 04:34 — where the next run starts
Landed this run:
- Window glass = whole window. `assets/bg-window.png` = bg-final-blur.jpg blended with rgba(18,19,22,.52) in sRGB (PIL, sRGB blend), drawn full bleed, ContentFit::Cover, under everything. No sharp pixel anywhere inside the window rect. (Was: sharp bg-final.jpg full bleed + blurred only under the card, which made the margin read as the desktop behind the window.)
- Rail column = 320 * ease(panel_k), max(1.0), padding 12, wrapped in a Fill container with align Start + clip(true). Labels no longer cut; محلي chip inside the foot. Confirmed in frame /downloads/ui-scrim-2x.png.
- Harness: /tmp/shoot27.sh hamburger click moved to device (140,84).

Next, in this order:
1. Card bake over the scrimmed window: rebuild assets/bg-card.png from bg-window.png (blur + .52 window scrim) with the card's own scrim on top, so the three faces read ordered: rail darkest, card between, margin lightest. Measure all three medians on the shot, do not eyeball.
2. Rail shadow: offset (0,26) blur 60 colour black .72 spreads right onto the card's left edge. Pull it in (reduce blur/offset or clip the rail layer's shadow to its own column).
3. Harness: set /tmp/prefs-1600.json tab to 0 (chat) before the shot; click hamburger first, then shoot. One frame per page per message, each with a state line (what the page is, what works, what does not).
4. notes/corrections-<page>.md started as the pages go out.
5. Arena: the three contestants must be three DIFFERENT models. A frame with meta/muse-ember-11:free three times is the page lying about what it did. The top notice currently says the arena is stopped — that is the honest state of the current build.

## 04:57 — design applied, first page
Approved set landed (7 mock frames + reports x3 in /downloads/), token table in hand.

Done this run:
- Rail rebuilt to the tokens: 200 wide, padding 12 10, header 36, search pill 30, rows 38/radius 12, eight rows (المحادثة، مساحة العمل، التقارير، المفاتيح، الساحة، السجل، الإعدادات، حول), foot rule .09 + account row 36. Search narrows the rail's own rows (rail_q).
- SURFACE_A .60 -> .96: the runtime blends in linear space, so an sRGB .60 surface is about .96 linear. Measured rail face now (18,19,22) top, (21,22,25) foot, swing 3 - the approved frame measures (19,19,22) -> (22,21,24), swing 3. The "swing 34" the parent quoted is not in the approved frame; reported.
- Content box 232/24/60/24 (rail 8 + 200, right 24, top 60, bottom 24).
- المحادثة has NO card: face + ring are one switch `card_on = self.tab != 0`. Other pages keep .46 fill and the ring.

Open defects in the last frame (/downloads/ui-rail-8rows-2x.png):
- The search pill's text is clipped at its top edge; the field is 30 tall but the input draws at the top of the box.
- The composer is still the old full-width bar; the token's is 640x56 centred at x 842, 24 above the card's inner bottom (which for chat is the window's content box bottom, 24).
- The chat message column (900, measure 760) is not built.
- The hamburger sits at the content box's top-left; the frame has no hamburger (the rail is always there).

Next run order: chat page (column 760 + composer 640x56 + bubbles), then reports list (rows + empty state), then keys, arena, settings, about, logs.

## 05:03 — chat page pass
- Composer rebuilt: 640 x 56, radius 20, padding 15 18, plus / field / mic inside one border, centred on the measure and 24 above the content box's bottom. Measured box on the shot: css 535..1150 (615 wide) against the token's 522..1162 (640) - 13 px short on the left, 12 on the right; the inner row is shrinking the box.
- Hamburger removed; the rail is part of the window (`panel_open: true`, `panel_k: Anim::at(1.0)`), close lives in the rail's header.
- Search pill: height is now 44 (30 field + 4 above + 10 below). Text still sits high in the pill.
- Chat column 900 (token), measure 760 not built yet; no card on this page.
- Rail face measured on the chat frame: (19,19,22) upper, (20,21,24) lower, (22,23,26) at the foot - swing 3, matching the approved frame.
- Rail must become NINE rows: «النواة» / Core after مساحة العمل and before التقارير. Recorded; frame not yet received.

## 05:28 — chat page pass two
- over_white(a): the token table's alphas are sRGB; the runtime blends in linear space, where .05 reads about five times brighter. One conversion now maps an sRGB alpha to the linear one, applied at 13 sites (composer field, Enter chip, search pill, active rail row, quiet fills, bubble ring). Before it, a .05 field was a grey block.
- Composer: measured 522..1162 CSS, 640 wide, 56 tall, centre 842 - the token's numbers. (My earlier "615 wide" was a bad scan of the field, not the box. Corrected to the parent.)
- Composer contents: plus at the reading edge, placeholder .34, mic, Enter chip (mono 10, radius 6, fill .06) at the far end.
- Bubbles: 15 px text, padding 8 14, radius 16, max width 760, model fill sRGB .05, ring .07, user fill accent at sRGB .50. APPLIED BUT NOT PHOTOGRAPHED.
- Capture harness cannot deliver keystrokes: xdotool type does not reach the app (no window manager; windowfocus did not help either), so no message could be created and no bubble has been seen on a running build.

Next: the 760 measure and a photographed bubble need keystrokes or a seeded message; otherwise continue with التقارير (frames exist) and النواة's segmented control when its frame arrives.

## 05:32 — seeded transcript path
- CONTINUUM_SEED_TRANSCRIPT=/path.json: read once at startup in `load_seeded_transcript()`, off unless set, writes nothing, changes nothing else. JSON array of {role, text, at, model, files, failed}.
- Harness: /tmp/shoot-msg.sh starts the engine, seeds /tmp/seed.json, opens المحادثة.
- Bubbles: INK at sRGB .50 both sides (told apart by position, not hue), radius 16, ring .07, padding 8 14, text 15.
- Measured on the seeded frame: column 900 (text spans 470..1170 css on the longest line = 700 of text inside a 728 bubble); the 760 cap was not reached, so the cap is set but unproven.
- Known gap against the mockup: no meta line under an answer (model · time · tokens). The seed carries model and at; the bubble does not render them yet.
- Meta line under each answer: model · time · tokens, 10.5 px at .46, only from reported values (none → no line).
- 760 proven: longest seeded answer's bubble measures 455..1213 css = 758 wide against the 760 cap.
- النواة stage: `mod stage` hosts a wgpu pipeline through iced 0.14 `shader::Shader`; wgpu comes from `iced::wgpu` (27.0.1, no new dep). PROTO_STAGE_TEST=1 fills it with white .12 to prove the rect.
- Measured stage rect (css): x 232..1568 (1336 wide), y 155..911.5 (756.5 tall). Title above, status + disclaimer under it.
- Probe off: every pixel outside that rect identical to probe on; card face normal; one X window only.
- Render engine diff applied: 6 files under src/ (geom, model_json, model_view, render2d, render3d, scene.wgsl), Cargo.toml +bytemuck +canvas. The diff's main.rs hunks are against an older main.rs (App ~1793) - hand-placed instead: mod lines, App.model field, Default init, Msg::Model, update arm, and the view placed in النواة (not workspace_tab).
- النواة shows the real 3D drawing: model from the engine's own examples/sample_plan.dxf via tools/model.recognize (5 walls, 4 openings, 4 columns, 288 triangles). PROTO_MODEL hook lives in ModelView::default.
- 2D verified: clicking the 2D chip switches the stage to the plan (walls, columns, openings, caption "plan · section 1.2 m"); my earlier clicks were off-target. Still unverified: fit button, HTTP geometry path (no /v1/geometry in the local engine copy).
- التقارير page built with CONTINUUM_SEED_REPORTS (list / empty / open detail); compiles, not yet photographed.
- Build 06:01 (f22e4af3 + 2 patches): النواة header shows page name + model name at the end, card ring removed (full bleed), sync stamp labelled UTC.
- .github/workflows/build-windows.yml written; no push, no run (tree has no .git at all).
- Still to do on النواة: level keys with isolate/ghost, legend under the drawing, clock cell click proof, "سجل النموذج · 3 مراحل" line.

## Next: the rail, from /downloads/continuum-rail-spec-25c6a2b9.md (the only open item; everything else waits)
Numbers, all CSS: box top/left 8, w 200, h 519 content, radius 22, bg rgba(18,19,22,.60),
ring is a 1px box-shadow OUTSIDE the box (7..8 and 208..209), top highlight .14, shadow 0 36 96 -36, padding 12 10.
Vertical: header 36 at y20, search 30 at y60 (LTR: lens left, text after), rows 38 from y100 with 2 between,
rule at 468, account row 36 at 479, bottom padding 12.
Row: radius 12, padding 0 10, icon 18x18 at the right with 10 to the text, text 14/22 weight 400,
normal rgba(242,243,245,.66), selected #F2F3F5, selected bg rgba(255,255,255,.08), icon opacity .88 on the svg.
Icons: the nine SVG paths in the spec, stroke 1.6, round caps - draw with canvas, not a glyph.
Account row: dot before the name, on the left.
Then build, measure 4..210 x 4..530 against the frame, report the difference number. No screenshot until it is 0.
- Build 06:09 62f09bf3: scene.wgsl fragment alpha 0.50 (Amr's base). Next render work: 0.50 base -> 0.60 while dragging (smooth), Ctrl+wheel zoom, middle-drag pan, left-drag rotate, darker opaque edges, per-face depth order.
- Page inventory (evidence: 7 build-stamped shots sent): chat built; workspace NOT built (rail row maps to tab 0 = chat); keys built; arena NOT built (tab 2 falls through to settings); logs built; settings built; about NOT built (tab 6 falls through to settings); reports built on the seed, needs reshaping to the new route fields.
- Rail rebuild from the spec is still the first item; header width fix landed in build 06:05.

## Queue as of 06:14 (Amr's order)
1. The rail, from continuum-rail-spec.md (box 8/8/200x519 r22, ring outside, header 36, search 30 LTR,
   rows 38+2 from y100, rule 468, account 36, 9 SVG icons stroke 1.6, opacity .88). Measure 4..210 x 4..530 vs the frame, report the number.
2. Keys page: the usage panel sits over the list and its numbers clip - give it its own place, readable numbers.
3. Tabs that are not built say "not built" instead of falling through to settings (6 = about; 2 = arena has a page).
4. Arena page rebuilt in the frames' language, not coloured cards per model: same header and spacing as Core/Reports.
5. Render controls: alpha 0.50 base, 0.60 while dragging (smooth), Ctrl+wheel zoom, middle-drag pan, left-drag rotate, darker opaque edges, per-face depth order.
6. Reports page: reshape the seed to the new route fields (project / rounds / events / verdict+source / models / last pass; unclassified named; "not available" for the reviewer prompt).
7. Core page: level keys with isolate/ghost, legend, "سجل النموذج · 3 مراحل" line, clock cell proof.
8. Model name: from the file, editable in the UI.
9. Settings page rebuilt from scratch with its real sections (keys, language, voice, window, updates, about, and whatever else exists in the code) - each section complete and working, not rows piled on each other.

Rule for this round, in Amr's words: every page is built from the frame in the frame's language, and anything not in the frame comes out. No patching.

Build id at the end of this run: 06:09 · 62f09bf3 (zip sent).
- Repo (from UPDATE_URL in main.rs): 3mr10aa/Continuum. The update check only compares the newest commit time with the build time; it downloads nothing.
- Open investigation: what makes the app "revert to an old design after a refresh" on Amr's Windows box. Next: find the refresh path in the app, every file read at startup besides prefs, any second exe/shortcut in the folder, any layout fallback.

## Rail module written (src/rail.rs), compiles, NOT yet rendered or wired
- Spec constants as `pub const`s; `Rail { items, selected, query, rtl }` with `Msg::{Select, Query, Close}`; no page knowledge.
- Icons are a canvas program over the spec's own 24-unit geometry (rects/circles/polylines), stroke 1.6 scaled to 18.
- Not wired into the app (module declared, unused). Next: a render harness (PROTO_RAIL_ONLY=1 in the app, or a second bin) that draws the rail alone on the frame's background at 1600x1000, saves a PNG, and diffs 4..210 x 4..530 against the frame.
- Known approximation: the chat bubble's tail is drawn as two straight segments, not the spec's curve.
- Rail harness: PROTO_RAIL_ONLY=1 renders the rail alone over assets/bg-final-blur.jpg at 1600x1000. Shot /tmp/rail.png, diff vs f_corelayers_all region 4..210 x 4..530 (frame is 1600x1000, not 2x).
- First measurement: mean abs 32.89, 78% of pixels > 8. Visible causes: background differs (my blurred asset vs the frame's photo), search field has no lens/placeholder, selected pill is a grey block instead of the frame's thin bordered capsule, account dot is on the right (must be left).
- Rail harness v2: PROTO_RAIL_BG=black|white renders the rail on a flat colour; alpha solved from the pair (a = 1 - (white-black)/255), composited over the frame crop, then diffed. Scripts /tmp/railshot_b.sh and /tmp/railshot_w.sh.
- Measurement at 06:31: 85,360 px with diff > 8 of 433,424; max 226; biggest clusters all on the row at CSS y≈64 (x 44/84/104/124/144) = the search field. Fix order: search field, selected capsule (thin ring + gradient), account dot to the left.

## Rail: measurement, 07:15 (build after the header/account/fill pass)

Method that gives a number worth trusting:
1. Two captures of the rail alone: PROTO_RAIL_ONLY=1 with PROTO_RAIL_BG=black and =white
   (`/tmp/railshot_b.sh`, `/tmp/railshot_w.sh`), 3200x2000.
2. Downscale BOTH to 1600x1000 with a box filter. The frames are 1x (f_corelayers_all is
   1600x1000); comparing at 2x upscales the frame and turns every glyph edge into a diff.
3. Solve alpha from the pair: a = 1-(white-black)/255, C = black/a, composite C over the
   frame crop, diff against it.

Numbers on the frame's own grid, crop (4,4)-(210,530), 108,356 px:
- px with diff > 8: 6,777 (10,821 at the start of this pass; 79,982 on the old 2x method)
- max diff: 189
- mean diff: 5.19
- biggest remaining clusters: the account avatar's top edge (x 24..40, y 480..488), the box's
  bottom-right corner (x 192..208, y 512..528), the icon stroke at x 168 (y 152 / 192 / 312),
  the mark's C (x 48..56, y 32..40).
- Floor, measured not assumed: a 1x design against a 2x render leaves every glyph and icon
  edge a level or two apart after resampling. The account line that looked overlapped in the
  composite is a compositing artefact (my text at 55% alpha over the frame's); the raw capture
  lays it out correctly.
- Asked main for the acceptance bar (1x with a tolerance, or the 2x frames).
Top clusters now: the account avatar/name (x 24..40, y 496), the box's bottom-right corner
(192..208, 512..528), and the icon column at x 168 across the rows.

What this pass changed in src/rail.rs:
- header: mark, wordmark, close in the frame's order (nothing mirrored), +6 inset;
  close is a 26x26 rounded square, fill .03, a 10px X at .76.
- the mark: a drawn C, arcs coloured cyan -> blue -> violet (the frame's real logo is an
  asset I do not have; this is the closest drawn shape).
- account: one 23px gradient avatar (112,175,211) -> (129,149,213) and the name after it.
- every overlay's alpha came down by about 0.6: the search fill .017 / ring .021, the
  selected row .029 -> .017 with a .033 ring, the rule .035. The earlier values rendered
  two to three times too bright.
- rows and header: iced pins a button's content to the top; each row needed
  `.align_y(Vertical::Center)` on its container, not `.center_y(Length::Fill)` (that makes
  the container Fill and shoves the whole column down the window).

Known floor: text and icons come from a 2x rasterisation of a 1x design, so glyph edges
cannot match pixel for pixel. Everything above 8 now is antialiasing on glyph and icon
edges plus the two structured items named above.

## Acceptance bar (from main, 07:21) and where the rail stands

Bar: draw 2x, downscale with Lanczos to 1600, compare on the frame grid; mask every pixel
within 1px of a brightness edge in either image; on the solid area mean <= 1.0 and ZERO
pixels with diff > 8; edges compared as profiles with 1px tolerance. If a 2x frame for the
same screen turns up, it becomes the primary reference.

Rail, measured with that method (`/tmp/measure1x.py`, crop (4,4)-(210,530), 108,356 px):
- solid area 84,518 px (78%): mean 3.24, max 22, **234 px > 8**
- whole crop: mean 5.25, max 203, 6,877 px > 8
- worst clusters: the box's bottom-right corner (x 192..208, y 512..528) ~110 px; the
  avatar's left edge (x 16..32, y 480..496) ~70 px; x 184, y 520 (5 px).

Lesson that cost two cycles: my own throwaway composite used `blk/(a*255)` instead of
`blk/a`, which made the avatar read as an opaque black disc. The render was fine all along;
the measurement was wrong. `/tmp/measure1x.py` has the correct formula.

State of the avatar: a flat disc in the frame's mid tone (122,160,212); a container
Background::Gradient and a canvas both failed to paint the sweep, so the two-tone needs a
different route. The corner radius/border of the box is the next target.

### 07:35 pass (after main's bar and the shadow/ink/disc work)

Solid area 84,786 px: mean 3.20, max 18, **104 px > 8** (was 234).
Whole crop: mean 4.47, max 159, 5,478 px > 8.

What moved it:
- The box shadow: the spec is `0 36 96 -36`, and the -36 spread is what keeps it under the
  box. iced has no spread, so blur 96 -> 38, offset 36 -> 28, alpha .65 -> .28. That alone
  took 234 -> 102; the shadow was washing the panel to the right of the rail.
- The avatar: a canvas disc, 23 units, fixed coordinate space (bounds-relative made it 26
  wide), gradient (112,175,211) -> (129,149,213). Interior now within 3-5 per channel.
- Ink: unselected .66 -> .44, selected .95 -> .88, icon stroke 1.6 -> 1.30. Label peak
  219 -> 195 against the frame's 177; icon peak 220 -> 178 against 150.
- The account row's left padding 4 -> 6 puts the disc at 20..43, the frame's own span.

Left: ~65 px in one cluster on the avatar (x 24..40, y 480..496), ~20 px scattered on the
icon column at y 176..184, and a handful at the box's right edge.

### 07:42 — the rail's solid area is clean

Solid area 84,811 px: **0 px > 8** (max is exactly 8), mean 3.13.
Whole crop: mean 4.40, max 159, 5,269 px > 8 (all of them on glyph and icon edges).

What closed it:
- The avatar's sweep runs on the DIAGONAL, not vertically. A least-squares fit of the
  frame's own disc pixels: R = 120.1 + 0.98dx + 0.98dy, G = 158.7 - 1.57dx - 1.58dy,
  B = 209.2 + 0.18dx + 0.16dy. Drawn as 1px tiles with 4x4 coverage, that took the avatar
  cluster from 41 px to nothing and the max diff from 18 to 9.
- The selected row's fill: gradient .029/.017 -> .020/.012, ring .033 -> .024. 27 px -> 0.

Why the mean stays above 1.0, and why nothing should change for it: the box is
rgba(18,19,22,.60), and compositing MY box over the FRAME's already-composited box puts a
second .60 layer on top, which lifts the interior by 2-3 levels. The spec check says my box
is exact: over a black backdrop it renders 6,7,8 where .3185 x (18,19,22) = 5.7,6.0,7.0.
So the residual is the measurement's double layer, not the panel.

### 07:46 — the rail is in the app

`side_panel` now builds `rail::Rail` (items filtered by the rail query, selection from
`self.tab`, messages mapped back to `Msg::Tab/RailQuery/Close`); the old builder is kept as
`side_panel_old`. `Rail::view` takes `self` so the harness branch clones the unit's fields.

Three regions, measured 2x against 2x on `ui-core-model-full-2x` (same edge mask):
- rail (16,16)-(416,1054): solid 351,719, mean 20.84, 182,077 px > 8 — against the STALE
  rail in that frame. `ui-core-model-full-2x` carries the OLD rail (Latin "Continuum", teal
  square, icons right, close left). The rail's reference stays `f_corelayers_all`, where the
  harness measures 0 px > 8.
- chrome (everything except rail and the drawing's box): solid 4,154,166, mean 2.08,
  273,672 px > 8.
- view (drawing box x 1037..2547, y 740..1733 at 2x): solid 1,555,061, mean 87.99,
  936,744 px > 8 — nothing is drawn yet.

Open for the chrome number to mean anything: the app's backdrop (blurred photo asset) is not
the frame's backdrop, so every translucent surface counts as a difference. Either the app
renders the frame's backdrop, or the chrome is measured on opaque elements only.

### 07:51 — backdrop baked, first three numbers on f_corelayers_all

The frame's backdrop is `bg-final-blur.jpg` at 0.37x + (12.4,11.7,14.3) per channel, which is
exactly the token's rgba(18,19,22,.62) base layer (rms 2.6-3.1 over the visible area). The app
drew `bg-window.png`, which is the same file baked HALF-tinted, so everything translucent sat
on a brighter field. Fix: `assets/bg-base.png` = the fit applied to the blurred file, drawn as
the window glass. Corners now match: (100,900) exact, (1590,990) within 2.

First numbers, 1x on `f_corelayers_all` with the edge mask (mine = 2x capture downscaled):
- rail (8,8)-(208,528): solid 84,392, mean 9.95, 29,028 px > 8
- view (520,180)-(1290,890): solid 464,293, mean 30.20, 464,293 px > 8 (nothing drawn)
- chrome: solid 849,245, mean 14.26, 543,891 px > 8

The rail is 0 in the harness and 9.95 in the app: behind the panel the design applies its own
backdrop-filter blur on top of the already-blurred file, and the app has only the one blur. The
rail's box is .60 transparent, so that second blur shows through. Needs a second bake (the
panel's own blurred crop) before the rail's in-app number can reach the harness's.

`ui-core-model-full-2x` and `core-build-*` are NOT references: main confirmed the full-page
frame for النواة is `f_corelayers_all` itself.

### 07:55 — panel backdrop: tried, reverted

Baked `assets/bg-panel.png` (the rail's rect of bg-base, blurred, saturate 1.15) and drew it
behind the rail. It did not help: rail in-app mean 9.95 / 29,028 px > 8 -> 9.83 / 34,529 with
blur 30, and 9.96 / 30,075 with blur 72. The residual is a horizontal gradient my panel
backdrop has and the frame's does not (mine is 15 darker at x=70 and 20 brighter at x=110 on
row y=500), so it is a placement/framing error in the crop, not a blur radius. Layer removed
again; the asset stays for the next attempt.

State: rail in the app = 9.95 mean / 29,028 px > 8; in the harness over the frame's own pixels
= 0 px > 8. Chrome not built yet (title, segmented control, level legend, footer).

### 08:07 — the right page, the box alpha, the legend

`PROTO_TAB=8` is النواة (2 is the arena); every earlier النواة number was the arena page.

The rail's in-app error was the box's alpha, not the panel backdrop. The design composites
rgba(18,19,22,.60) in sRGB; iced composites in linear, so passing lin(.60)=0.3185 made the
box far too transparent over a bright backdrop. The linear alpha that reproduces an sRGB .60
composite is 0.72: rail in-app went 9.95 / 29,028 px > 8 -> 3.72 / 13,612. The panel
backdrop bake was a red herring and stays out.

Chrome added: the level legend over the drawing's left edge, built from the model's own
`levels` (ModelView now carries them). The title, the segmented control and the footer
(`core_legend`, from the arena's recorded answers) already existed.

Numbers on f_corelayers_all, 1x, edge mask:
- rail: solid 84,330, mean 3.72, 13,612 px > 8
- chrome: solid 908,973, mean 2.00, 20,078 px > 8
- view: solid 444,360, mean 26.63, 215,980 px > 8 (the 3D draws solid grey; the frame is a
  wireframe with alpha .50 faces and C_EDGE edges)

### 08:14 — rail in the app: 13,612 -> 4,465

Two causes, both mine:
1. The search fill and the selected row's fill were tuned against the composited harness,
   where they sit on the frame's own tinted pixels. Over the app's real backdrop they were
   far too weak. Measured on the app: search fill .017 -> .070 (ring .021 -> .080, the
   placeholder .40 -> .58), selected row .020/.012 -> .130/.080. The pill now reads 40,40,42
   against the frame's 39,38,40.
2. The row -> tab mapping. The old rail's triples are (mark, name, tab id): the chat row is
   tab 0 and never lit, the workspace row owns tab 0's light, النواة is tab 8. `side_panel`
   was using the row index as the tab, so the wrong row was lit and a click opened the wrong
   page. Now: tabs [0,0,8,7,1,2,3,4,6] with a selectable flag per row.

Rail in-app: mean 2.49, 4,465 px > 8. What is left sits in the right column of rows 7-8 and
the box's right border (mine is drawn 1px inside, the frame's ring sits outside).

Chrome: mean 2.00, 20,078 px > 8. View: mean 26.63, 215,980 px > 8 - the 3D draws solid grey.

Next: the render rule in the view (50% faces, +10 while dragging, -50 on release, C_EDGE edges,
Ctrl+wheel zoom, middle-drag pan), then the rail's last cluster.

### 08:30 — the drawing speaks the frame's language

Faces: alpha 0.05 at rest, 0.15 while dragging (the frame shows no grey mass, so the
base had to come down from .50; main ruled the frame is the appearance standard and the
+10/-50 behaviour stays). Per-vertex `alpha` multiplier in `geom::Vertex`: walls 1.0,
slab 2.6 (so the slab reads as the frame's blue plate, colour C_SLAB now [0.06,0.35,1.0]
linear, measured off the frame: (60,101,127) over a (60,87,93) backdrop = alpha .13 of
a blue (70,160,255) sRGB).

Edges: only feature edges. Collect first, emit after - an edge is drawn when one triangle
has it (boundary) or the two triangles that share it face differently (|dot| < .995; the
second triangle of a quad winds the other way, which is why the first attempt kept every
diagonal). 288 triangles -> 496 edge indices. Depth compare Always, no depth write: the
frame is a full wireframe and a depth-tested line against a coplanar face came out dotted.
Colour: light grey 0.36 linear (~163 sRGB, measured off the frame's lines) and orange
(0.71,0.16,0.06) for columns.

Level list: name + eye ring, 120px pitch (the frame's three rows are 120 apart). One row,
because the model has one level.

Numbers on f_corelayers_all, 1x, edge mask:
- rail: mean 2.49, 4,465 px > 8
- chrome: mean 1.98, 19,494 px > 8
- view: mean 10.46, 145,848 px > 8 (was 26.63 / 215,980 before the drawing language)

Still open: the eye is drawn, not clickable; Ctrl+wheel zoom and middle-drag pan not
implemented (plain wheel zooms, left-drag rotates); footer legend empty because
core_events is empty for this model; the model carries no name so the title reads
"نموذج model" from the file stem.

### 08:38 — the three items from main, verified on a running build

1. Ctrl+wheel zoom, middle-drag pan: the wheel alone no longer zooms. Verified by driving
   the running app with xdotool and diffing screenshots: plain wheel 0 px changed,
   Ctrl+wheel 82,084 px changed, middle-drag 87,466 px changed.
2. The eyes filter geometry. `render3d::View` carries `hidden` + `elevs`; the index and
   edge buffers are rebuilt when the hidden set changes, and a triangle belongs to the
   highest level its lowest vertex starts at or above. Clicking the only level's eye
   empties the drawing (45,122 px changed) - and the first attempt PANICKED there:
   `draw_indexed(0..0)` on an empty slice ("buffer slices can not be empty",
   render3d.rs:680). Guarded: no geometry, no draw.
3. The title reads the file's stem once ("model"), no "نموذج" prefix.
Level rows moved to x 432..557 of 1600 (left padding 205), where the frame has them.

Numbers, current build, 1x on f_corelayers_all, edge mask:
- rail: mean 2.49, 4,465 px > 8
- chrome: mean 1.98, 19,494 px > 8
- view: mean 10.46, 145,848 px > 8

### 08:44 — the top vignette: tried, measured, reverted

`assets/bg-base.png` is embedded with `include_bytes!` (main.rs:9592), so editing the PNG
does nothing until the app is rebuilt - two bakes were measured against the old build
before that was spotted.

The frame's top band is darker than the bake (at y=10: frame (21,48,64) vs mine (26,62,84)
in x 600..1000). A per-row offset correction made it WORSE - chrome 19,494 -> 32,921 px -
because the first bake was still in the file and the second correction stacked on it.
Regenerating from `bg-final-blur.jpg` with the plain fit and the correction applied once
gave chrome 19,773, and the plain fit alone gives 17,787: the correction does not help at
all. Cause: the frame's vignette is not constant across the width (a window shadow), and
one number per row over-corrects the middle and under-corrects the edges. Reverted to the
plain fit. Next attempt: a full row x column difference matrix, not a per-row number.

Run-to-run noise on the same build: ~±1,000 px and ±0.3 mean (three consecutive
measurements of the same binary). Quote a number with that in mind.

### 08:46 — the vignette solved, the level box drawn

The correction that works is ONE vertical profile taken from the mean difference across the
whole chrome width (x 300..1350), not a 400px band: chrome 17,787 -> 6,495 px > 8, mean 1.94.
It is a function of y only (the column residual is +-6 levels), so it cannot hide a UI
element - it is the window's top shadow.

Level boxes: `geom::build_scene` pushes a wire box per level from its elevation to its walls'
height, faces at alpha 0 so only the edge pass draws the outline.

Numbers, current build: rail 2.48 / 4,465 - chrome 1.94 / 6,495 - view 10.68 / 141,068.
Run-to-run noise ~+-1,000 px, +-0.3 mean.

### 08:52 — the demo project (Amr chose it)

`assets/تجريبي.json` - canonical-bim/1, read through the same loader as any project:
3 levels (السطح 7000, الدور الأول 3500, الدور الأرضي 0, listed roof first like the frame),
15 walls (perimeter + a partition per level, 200 and 120 thick, 3000 high), 12 openings
(doors and windows), 12 columns. Slabs come from `build_scene`, one per level, as before.
The 500 gap between a level's walls and the next level's floor is what separates them.
The title reads the file's stem, so it shows «تجريبي».

`level_of` fixed: it used to take the LAST level at or below the triangle, which is wrong
when the file lists levels roof-first; it now takes the highest elevation at or below.

Level rows: the frame's pitch (120) and its first-row offset (156 below the box's top),
each row ending in a hairline to the drawing, as the frame has it.

Numbers with the demo model: rail 2.47 / 4,429 - chrome 1.94 / 6,495 - view 7.86 / 88,267.
The view came down from 141,068 with a model that has the frame's three levels.

Rail, where the last 4,429 are: the label glyphs (x 144..208, y 352..432 = السجل /
الإعدادات and the rows around them). The icons were dimmer and thinner than the frame's and
are now white(0.70) at 1.55px - that moved 4,465 -> 4,429 only. What is left is glyph
shape and hinting: a 2x capture downscaled against a 1x frame. Not a design difference.

### 09:04 — a real bug: the vertex attributes were swapped

`geom::Vertex` is pos, normal, color, alpha, kind - so alpha sits at offset 36 and kind
at 40. The wgpu vertex layout declared kind at 36 and alpha at 40, i.e. swapped. Every
face therefore read its alpha from `kind`, which is 0.0 for walls and slabs: the whole
drawing had been rendered with invisible faces since the alpha field was added, and the
"wireframe" look I took for the design was the bug. Fixed; faces now draw at 0.05 and the
slab at 0.425 (8.5 x 0.05), which puts the slab's measured delta at (4,19,37) against the
frame's (0,14,34).

Also checked: the app opens with no PROTO_* variables at all - it starts from defaults
(the log says so) and draws the rail, the default page and the composer. One rendering
flag was still needed (PROTO_OPAQUE) because the headless X server has no compositor; a
transparent window renders black there.

### 09:07 — the archive, and the two candidate measurements

`/downloads/continuum-shell-tree.tar.gz` - 4.6 MB, 66 entries: src (8 files), assets (fonts,
baked backdrops, the demo project), Cargo.toml/lock, build.rs, root fonts, icons, the CI
workflow, data/lexicon, docs, tools, test-harness, stub, providers.compile.json (include_str'd
into the binary, not optional), BUILD-NOTE/README-build/BUILD-ID. Excluded: target/ (8.5 GB),
notes/ (internal), handoff/ (internal). No tokens and no personal paths in src.

View region, same method, both candidates:
- slab only: mean 10.92, 115,881 px > 8
- marker only: mean 7.93, 89,581 px > 8
The frame has one blue slab on the ground floor; the demo spec asks for a slab per level, so
the slab version adds blue mass the frame does not have. That is a spec-vs-frame difference,
not an implementation error.

### 09:09 — where the last two clusters actually are

Rail 4,429: the label glyphs (see 08:52). The panel ring was raised from white(0.13) to
white(0.20) and the count did not move: iced draws a border INSIDE the container, so the
frame's ring sits at x=208 and ours at 207. A 1px inset that no alpha can fix.

Chrome 6,903: the top cluster is the segmented control, and it is not a colour difference -
the frame's pill spans y 101..124 and ours sits around 160..180, about 55px lower. At
(900,110) the frame has the pill (176,195,203) and we have the backdrop (29,88,108). The
whole page header starts lower than the frame's; the card's top padding is 60 and the frame's
title sits at y=12. That is a layout pass, not cleanup: the padding is shared by every page,
so changing it moves all of them. Left for a deliberate pass.

### 09:16 — the header: the frames agree, and the fix is not a padding tweak

Measured both frames at the same crop (1150..1600 x 0..160): `f_corelayers_all` puts
«النواة» at y 12..27 and the name at 60..80; `f_report2` puts «التقارير» at 12..30 and the
name at 62..80. Same level, so the shared inset is consistent and wrong: our content starts
at y=114 (card padding 60 + band 44 + spacing 10).

Done: the band is a real overlay now (it was a column child, pushing every page down by 54),
and the body reserves the 54 itself, so nothing moved visually. Chrome 6,903 -> 6,616
(within the +-1,000 noise).

Not done: the content itself is still at 114. Setting the card's padding to 12 moves it to
12 but grows the box (card_h = win_h - 60 - 24) by 48, the model with it, and the view got
worse (10.92 -> 13.06). The pass needs the box height re-derived from the frames, not a
padding change. Recorded with the numbers.

### 09:24 — the band was inside the card's padding (found), and the box rule is the frames'

Root cause: `band_layer` was pushed into the Stack that lives *inside* `card`, whose container
is padded top 60. So the band's 12 could never be 12: 60 + 12 + 15.5 = 87.5, measured 89.
With padding 0 it measured 77 = 60 + 15.5, which is what pinned it.
Fix: the band is a layer of the window's Stack now (after the card), label top-aligned, and
the page's small label moved out of the content row into the band. Content's first row is the
model name, so it starts at the card's 60 as both frames do.

Measured after the fix (1x): label 14..24 on all three pages; name Core 67..77, Reports 65..79,
Keys 76..92 (Keys keeps its own title block, 14 lower).
Frames: Core label 12..27 name 60..80; Reports 12..30 name 62..80.

Box rule: the frames' box is top 60, right 24, bottom 24, left 24+rail — exactly
`win_h-60-24`, `win_w-24-card_left`. The formula was right; the +54 spacer was the bug.
Drawing bbox now 520..1259 x 235..889 (740x654) vs frame 520..1231 x 215..843 (712x628);
it was 554 tall before, so the box is now the frames' size.
Core numbers: rail 2.48/4,429 (unchanged), chrome 1.95/6,764, view 12.30/112,791
(before: view 10.70/118,669 — mean up, count down; the model is 100px taller now).

### 09:31 — the real mark is in, and the drawing is back on the frame

Mark: `assets/mark.svg` (the delivered file) rasterised at 256 into `assets/mark.png`, drawn
at 18 in the rail where MarkCanvas was; `icon256.rgba` regenerated from the same raster (the
window icon), and `icon-c.ico` replaced with the delivered ICO (build.rs already embeds it
through winres on Windows only, so it cannot be checked from here).
Mark region (x 10..42, y 10..44) against the frame: solid 718, mean 1.22, max 5, 0 px over 8.

Model: fit margin 1.06 -> 1.270 and a 44-unit upward target shift. bbox 435..1196 x 211..759
(761 wide) vs frame 483..1231 x 216..842 (748 wide): width 1.7% over, top 5 px off.
Height is not comparable: the demo model's own aspect is 1.39 and the frame's building is
1.19, so a taller box would be chasing the model's shape, not the view's fit.

Numbers: rail 2.47/4,429 (unchanged: the floor is glyph edges, not the mark),
chrome 1.93/6,370, view 9.56/99,631 (was 10.79/107,285).

### 09:39 — page measurements: reports has no data, keys has no frame

Regions (uniform, so the three numbers mean the same thing on every page):
rail 8..528 x 8..208; content box 60..976 x 232..1576; chrome = the rest.

Reports (tab 7) vs f_report2: rail 2.49 / 4,825; chrome 2.11 / 5,773; content box 11.10 / 397,248.
The third number is data, not layout: the frame shows a filled report (فيلا المعادي, four model
rows, a summary) and this sandbox's store has none, so our page shows its empty state.

Keys (tab 1): there is no keys design frame in the assets. `inv-keys-2x.png` and
`now-keys-2x.png` are screenshots of my own earlier builds (watermarked "build 05:55 ·
f22e4af3" and "build 06:09 · 62109bf3"), so measuring tab 1 against them is measuring our page
against itself. The "title 14 lower" came from that comparison too, not from a frame.
Against the rule the two real frames do establish (label 12..27, content head 60..80) our keys
head sits at 76 because the page carries the card's 8 px inset plus the toolbar row's own
padding. Moving it means either dropping the card inset (rows would sit on the ring) or
restyling the toolbar's padding, and no keys frame settles which. Left alone, reported.

### 09:38 — f_keys2 arrived: the keys head is the frame's, and the demo project now feeds reports and legend

Keys vs f_keys2 (same regions): rail 2.45 / 5,461; chrome 2.14 / 5,461; content box 43.49 / 772,249.
Head per the frame: the page's content head is «المزوّدون» at 13.5 (it was «المفاتيح» at 15), row
aligned to Start, so its glyphs sit at 71..83 against the frame's 68..80 (3 px low). The frame
puts no count beside the title; ours shows 0/147 there.
Why the content box is 43: our provider rows run at a 57 px pitch and the frame's at 86, and the
list carries all 147 providers where the frame carries four. That is a layout difference, not a
measurement one, and it is the next pass.

Demo data: no new format was needed. The shell already reads `{"events":[...]}` from
CONTINUUM_SEED_HISTORY (legend + history) and `{"arenas":[...]}` from CONTINUUM_SEED_REPORTS
(the reports page). Both sections now live in `assets/تجريبي.json`, with `"demo": true` and a
`demo_note` saying they are display data, and the demo run points both variables at that file.
Seen on a running build: التقارير shows «فيلا المعادي · شغال · ٤ نماذج اشتغلت · ١ مسارات», and
النواة's legend shows Claude Opus 4.5 / Gemini 2.5 Flash / Qwen3 Max with their work lines.
The frame's report is the detail view (a row click), so the list shot is not the same screen.

### 09:41 — final pass: provider pitch 86, three pages measured, archive built

ROW_H_ONE 56 -> 85 (+1 hairline = the frame's 86 pitch). Measured on the keys shot: row tops
147 / 233 / 319 / 405, the frame's 145 / 230 / ... — the pitch matches, the first row is 2 px off.
Two dev tools carried `/home/sandbox/...` as a default path; both now read CONTINUUM_PROVIDERS
with a relative default. No absolute path or token is left in the tree.

Final numbers (regions: rail 8..528 x 8..208, content box 60..976 x 232..1576, chrome = rest):
  Core     rail 2.47 / 4,429   chrome 1.93 / 6,370   view 9.56 / 99,627
  Reports  rail 2.49 / 4,825   chrome 2.12 / 5,773   content 12.86 / 516,593   (seeded demo arena)
  Keys     rail 2.45 / 5,461   chrome 2.14 / 5,461   content 43.18 / 861,579

Archive: /downloads/continuum-shell-tree-final.tar.gz — 4.3 MB, 68 entries, no target/notes/handoff,
bin `proto-iced` -> `proto-iced.exe`, includes assets/mark.svg + mark.png, the demo project with its
demo events/arenas, icon-c.ico, icon256.rgba, providers.compile.json.

### 09:57 — slab only, real icon, solid toggle, stairs/beams/foundations, schema renamed

Marker: the selection rectangle's geometry is gone from geom.rs (not behind a flag).
Icons: icon-c.ico is the designer's 8-size file; icon256.rgba and icon64.rgba are its
256 and 64 frames. build.rs still embeds icon-c.ico through winres on Windows only.
Solid: core_solid in Prefs (default true), a corner control top-right under the model name
(it says سوليد / حواف), Shift+S does the same, state saved on toggle. Walls' per-vertex alpha
1.0 and slab 0.85 so the uniform actually fills them; face_alpha 0.50 solid / 0.05 edges.
Core numbers: rail 2.47/4,429, chrome 1.93/6,370, view 7.06/75,184 (best view yet).
Schema: continuum/model-1, old string still read; docs/continuum-model-1.md added.
New elements: beams (9), stairs (2, risers computed 3500/175 = 20), foundations (1 raft),
drawn in 3D; plan gets the slab shade only. Rooms/partitions/ramps/handrails/rebar/MEP absent.
Archive: continuum-shell-tree-final.tar.gz, 4.4 MB, 69 entries.

### 10:14 — element panel: built, but the pick does not select yet (NOT done)

In the tree: ElementRec (id + ar/en kind + the element's own JSON) on Model and ModelView;
PlanShape carries its element id; the plan publishes Msg::PlanPick([f32;2]) with the click in
model mm; App.picked + details_panel built from the element's own keys (no per-type switch,
null -> «مش معروف»), shown above the drawing.
Seen: the plan renders with the slab shade; the click does NOT select — no panel appears after
clicking a wall at (425,400) logical. point_in_poly was rewritten to the standard algorithm and
rebuilt, still nothing. Not verified: whether PlanPick reaches update, whether to_model matches
to_screen, or whether the panel is laid out off-view. Do not report this as working.
Next: debug the pick (log the msg), then 3D picking, double-click, the PR tab (stacked-layers
glyph, not a cube), per-element number + colour stored in the data, layers, explode, dimensions,
and the «عرّفه» definitions store (user definition > source > model read, with who/when/where).

### 10:19 — the pick works: diagnosis result

The log (PROTO_DEBUG_EVENTS) showed the press DID reach the canvas and PlanPick([2925,4137]) DID
reach update. The hit test found the slab. The panel was invisible because `slab` is derived and
has no ElementRec, so details_panel returned an empty Space — nothing was wrong with the event
path. Fix: a derived-element branch for the slab (name, «هندسة مشتقة», 12800 x 6800 from the
walls, thickness «مش معروف»). Seen on the build: click in the plan -> panel appears.
Element fields (a wall's own keys) use the same panel but were not photographed: every click so
far landed inside a room, so the slab answered.
Next: the 2D plan language spec (colours #161518/#F2F4F8/#E9ECF3 92%/#4F8EF7/#FF6A28, weights
1.5/1.25/1/0.75, hatch 45deg @4px, slab dashed edge, 8 element rows, rooms with areas, axes,
dimensions), then PR tab, layers, explode, «عرّفه».

### 10:38 — rooms in the format, columns neutral, and a real conflict on the slab

Rooms: `rooms[]` {id, level, name, number, boundary[[x,y],...]}, area computed by shoelace in
build_plan (never stored), 5 rooms in the demo. The plan draws the room fill — verified by
colouring it red and sampling the interior (140,26,26) — but the LABELS (name · area) do not
render. Two attempts (default font, then Font::with_name("Noto Sans Arabic")) both drew nothing.
Cause not found; not claimed.
Columns: C_COLUMN is the neutral element colour now; the frame's orange is an author colour.
Faces: face_alpha 0.07 per the 3D spec. Consequence: the slab's 0.85 per-vertex alpha now lands at
0.06, so the blue plate is nearly invisible — this contradicts the 12 Dec "blue slab at every
level" decision. Asked main which wins.

### 10:44 — align_x was the label bug; panel fixed; plan draws all levels at once

Room labels: removing `align_x: Center` from the canvas Text made them draw — «سطح · 45.6 م²»,
«مطبخ · 45.6 م²», «صالون · 92.0 م²». Font and call were fine all along.
Panel: 340 px wide, docked to the reading side, field names Arabic (added number/elevation/
units/schema). Seen on the build with a room selected (L3R05).
New finding: build_plan flattens every level, so all three floors' walls and rooms draw on top of
each other (three labels in the same place). The plan needs a level filter — next, before axes
and dimensions.

### 10:55 — plan pass: one level, joints closed, readable labels, softer ink

build_plan(model, level) filters walls/rooms/columns to one level (default the lowest), and the
page rebuilds it when the level row is clicked (ModelView keeps the parsed Model + plan_level).
Joints: any two wall ends within the thicker wall's width get a square patch at their midpoint,
which closes corners and T-junctions. Seen on a corner crop: the L is closed, the partition's T
meets the top wall with a patch, no notch. Room text 16px, floor fill #161518 at 55%, walls
#E9ECF3 at 78%. Columns still plain filled squares: the concrete hatch is not done.

### 11:22 — queue live, s1 bar, fills -30%, corners mitered

Amr opened a request queue (12 then 15 items, /downloads/REQUEST-QUEUE-*.md). Work order:
1 s1 levels bar -> 3 hover -> 13 stairs in 2D/sections -> 14 dimensions -> 4/5 profile+details
-> 15 spec tables behind a button -> 6 hatch.

Done this run:
- geom.rs: joints are no longer a cap square. Each wall end runs to the far face of the wall it
  meets (seg_dist <= half thickness + 1), so an L closes as one square and a T cuts at the host.
  The joint-patch block is gone.
- render2d.rs: poché is one batched fill per group (walls, columns) with consistent winding, so
  no double-alpha square at a corner; the outline is each rectangle's edges with the parts inside
  a neighbour cut away (outside_parts = half-plane clip against the neighbour polygon).
  Fills x0.7: wall .546, room .385, column .70, slab .70, door/window .70. Hover shape -> x0.9.
- render3d.rs: faces .049, drag .105, edges mode .035.
- main.rs: levels_bar() outside the drawing (row![bar, body]), 168 wide, 34 rows, radius 12,
  padding 6, text 12 @72%, active = over_white(.06) wash + 100% text + 2px accent at the right
  edge, eye 13px ring at the far edge. No level text is drawn inside the plan.
- Canvas coords: PlanPick and the hover hit test now subtract bounds.x/y (the event carries
  window coordinates). The hit test works (logged "hit Some(1)").

Open / next:
- Hover sets state.hover and requests a redraw, but the frame does not repaint: the shot after the
  hover is byte-identical. Fix = carry hover in the page model (Msg::PlanHover) so the page
  rebuilds. 3D has no hover at all.
- Glass recipe from Amr (measured): rgba(24,24,24,.78), 1px white 6%, 2px top inner highlight 8%,
  no shadow, two surfaces (7.5% / 4.6%), faint text 49% not 45%. Not applied yet.
- Not done: hatch, stairs/beams/foundation in 2D, dimensions, profile tab (icon only, log glyph),
  details button, spec tables behind a button.
- s1 params I did not apply and asked about: 35% fade of the other rows, the 120px rhythm, blur 14
  (no backdrop blur in iced).

### 11:42 — s5 tabs (4 segments) + profile list skeleton

- core_switch is now 152x32 r16 p3 gap2: from the right 2D(40) 3D(40) clock(30) slides(30).
  Segment 26 r13, text 11/500, active over_white(.14) + white text, rest 62%. Icons are drawn
  canvases (render2d::Glyph::Clock / Slides) at 14px, stroke 1.25.
- The moving indicator uses the existing Slide (core_seg 0..3) with seg_geom() interpolating
  position and width. Two things had to be fixed for it to move at all: seg_sync() sets the target
  on the click (the tick loop only runs while something moves), and core_seg.moving() had to be
  added to the subscription condition + a moving() on that Slide.
- core_profile: bool; the record tab shows core_profile_page(): every model element grouped by
  level, row = number circle 20 + kind tint dot 8 + id 12 + kind_ar 11@49%, click = Msg::PickId
  -> the same details panel. Not on s2 metrics yet.
- Gotcha: container(...).center_x(Length::Fill) sets the CONTAINER's width to Fill as well, which
  ate a whole row; use center_x(Length::Fixed(w)) when the box is a fixed size.
- Not done: 180ms cubic-bezier animation (shared Slide is 140ms linear-ish), slanted slide glyph
  (needs a canvas transform), the 2-square icon inside the details panel.

### 11:51 — hover in 2D works; glass on the shared card styles

- Hover: the canvas now publishes Msg::PlanHover(Option<usize>) and the page keeps
  plan_hover, so the page rebuilds and the plan repaints (the canvas state alone never
  repainted). Plan carries `hover`; the hovered shape's fill is x0.90. Verified: a shot with the
  cursor off the plan vs on a room differ over the room's whole area (bbox 1061..1977 x 454..1676).
- Glass: card() and card_soft() are now rgba(24,24,24,.78) + 1px over_white(.06), no shadow.
  The 2px top highlight cannot live in a container style; it has to be a 2px child inside each
  panel. Done on the levels bar only; the rest is next (rail, big card, tabs, details, chip, tables).
- 3D hover: not started (needs a raycast per cursor move + a highlight in the shader).

### 11:55 — top glint helper

top_glint(strength, inset): a 2px gradient line, white 8%, fading out at both ends, pinned to the
card's top edge (Stack over the card). Wired into card_frame(), so every card built through it
gets it. Most panels in the shell style themselves directly with .style(card)/.style(card_soft)
(rail included), so they still need the same treatment - one at a time, each with a shot.
Next: rail, big card, tabs, details panel, chip, tables. Then queue 13 (stairs in 2D + sections),
14 (dimensions), s2/s3, 15, hatch, and 16 (3D hover, deferred by main).

## 12:19 — record tab at s2 metrics (b47)
- core_profile_page: list 288 fixed on the reading edge, details 300 beside it, 12 gap;
  `container(with_glint(panel,14)).width(Fixed(288))` — a Fill-width glint stack inside a
  bare `row` spreads the row, so the panel must be width-locked before it goes in the row.
- shell no longer draws its own details card above the body while `core_profile` is up
  (that was the second copy); it still does in 2D/3D.
- number circle ring over_white(0.22); dot 8; header 32; row 40.
- shot: /downloads/profile-33-b47.png (click a row at 2x 2800,360).
- floor: numbers are not tabular (font has no tnum here) — the count column shifts by a px
  between 1-digit and 2-digit groups.

## 12:24 — numbers unified + mono figures (b48)
- field_val: whole numbers as integers, fractions `{:.1}` (was `{:.2}`); a numeric array is a
  point and joins with " · " (was "، ", which read as "12000, 0" = a broken decimal).
- say_val(): digits-only strings set in `Font::MONOSPACE` (GeistMono, already embedded — no new
  dependency). Used in the details panel values, the record row number, the group count.
- details panel: value column fixed 132 right-aligned; header line «المقاسات mm» read from
  `model.parsed.units` — the unit is said once, not per row.
- record list: count column fixed 24, mono figures in the circles.
- shots: /downloads/profile-34-detail-b48.png, /downloads/profile-34-b48.png.
- b48 also carries with_glint on the arena card, the judge card and both reports cards —
  NOT yet photographed.

## 12:29 — glint strength was 4x (b49)
- top_glint put `strength` in raw as a linear alpha; measured (85,93,97) on a face of (29,49,57)
  = a 33% line. Now `over_white(strength)`; measured (38,55,62), 2 logical px, fading ends.
- with_glint now on: arena card, judge card, both reports cards, levels bar, card_frame, rail,
  details panel, record list.
- shots: /downloads/reports-glint-b49.png, /downloads/reports-glint-edge-b49.png.
- floor: the reports page has no report in this workspace, so only the empty-state card renders;
  the judge card and the reports list cannot be photographed until a report exists.
- tab index map (PROTO_TAB): 0 workspace, 1 keys, 2 arena, 3 logs, 7 reports, 8 core.
- next: card_frame conversion of the remaining panels; then queue item 14 (dimensions).

## 12:33 — alpha audit (the two other changes)
The rule: this runtime blends in LINEAR space and an alpha is a linear weight. So
multiplying an alpha by k changes the LINEAR coverage by exactly k, but the visible
(gamma-encoded) value by k^(1/2.2). And a token that NAMES an sRGB alpha (white 8%)
must go through over_white() or it is far stronger than its number.

1) glint 8% raw -> read as sRGB 33% (4.3x too strong). Fixed with over_white(0.08).
2) fills -30% (x0.70): wall 0.78 -> 0.546. Linear -30% exactly; visible: sRGB 90% -> 77%,
   i.e. -14.5% relative. 3D faces 0.07 -> 0.049: visible 33% -> 24.5%, -26%.
   For a VISIBLE -30% the multiplier would be 0.70^2.2 = 0.457 (wall 0.78 -> 0.357).
3) hover/press x0.90 (lighter(colour,0.90)): linear -10%, visible -4.7% (0.9^0.4545).
   For a visible -10% the multiplier is 0.9^2.2 = 0.793.
Not measured on pixels this run: no matched before/after pair on the same backdrop.

## 12:34 — alpha harness (measured, not calculated)
- render2d now reads the fill alpha from `PROTO_WALL_A` / `PROTO_COL_A` (alpha_env, default =
  the token), so the same frozen scene can be shot at several alphas with no rebuild.
- /tmp/harness.sh <alpha> <name> — same tab (8), same 2D click, same camera, only alpha changes.
- Measured on the wall fill at 2x pixel (2937,423); backdrop at alpha 0 is (26,24,26):
    a=0.00  (26,24,26)
    a=0.78  (209,211,218)  enc 1.000  lin 1.000
    a=0.546 (179,181,187)  enc 0.836  lin 0.702   <- current: -30% linear, -16% encoded
    a=0.46  (166,168,173)  enc 0.765  lin 0.591   <- -23.5% encoded, -41% linear
  So 0.46 hits neither metric; a measured -30% on the pixel needs a ~ 0.39 (fitted, unconfirmed).

## 12:35 — pixel metric decided by main; wall value measured
Main: the pixel is the metric (Amr judges on screen). Measured curve on the wall fill
(2x px 2937,423; backdrop (26,24,26); base a=0.78 -> (209,211,218)):
  a=0.78  enc 1.000
  a=0.546 enc 0.836  (-16%)
  a=0.46  enc 0.765  (-23.5%)
  a=0.39  enc 0.710  (-29%)
  a=0.38  enc 0.689  (-31%)
=> wall -30% on the pixel = a ~ 0.385 (8-bit quantisation puts it at .69 or .71).
TODO next run: set 0.385, rebuild, re-shoot to confirm; faint surfaces <0.10 stay (comment);
hover measured to -10% on the pixel (not .793); small measured table in the code; then item 14.

## 13:08 — details toggle + plan fixes (b53)
- RULE in code (main.rs): `details_on` + `detail_tween` (TabTween 180ms); the plan canvas takes
  `details: f32` and stairs / beams / the raft are drawn only above 0.01, alphas scaled by it.
  `PROTO_DETAILS=1` opens it for stills (no click). Button: small pill «التفاصيل ▸/▾» beside the
  2D/3D switch, only in plan mode, fixed in place.
- render2d: doors now leaf + quarter arc (swing toward the plan centre; the quad's point order
  swung one door out through the wall); windows are 3 thin glazing lines, not a black block;
  labels are collected and drawn LAST with a 50% halo (a beam used to cross the room name);
  stair label 14px under the flight's foot.
- The room label was never misspelled: the file says مطبخ and the render said مطبخ — it was
  just 16px and the خ's dot vanished at that size. Now 19px.
- Shots: /downloads/plan-closed-b53.png, /downloads/plan-open-b53.png.
- Backdrop caveat: the photo layer (assets/bg-base.png) paints in roughly half the runs and is
  absent in the rest, same script, no click involved. Retry until present; never claim it is stable.
- Still open: door swing direction is a heuristic (no field in the model); next is the per-tab
  "what goes behind a button" list, then queue item 14 (dimensions).

## 13:11 — open shot from a real click (b54)
- label halo is now an OPAQUE plate in the plan's dark (50% let the beam dashes read through).
- stair label: `steps` arrives as 0 in the model, so it prints «قائمة» with no number (a wrong
  number is worse than none). geom.rs: label = if steps > 0 { "N قائمة" } else { "قائمة" }.
- the flight is clipped to the room whose bbox holds its centre: model gives 1200 wide at
  [5000..6200] where only 1000 is clear before the wall at 6000 -> drawn 1000 wide.
  Clip is rectangle-only; a stair in an L-shaped room needs the real room boundary.
- shots: /downloads/plan-open-b54.png (from the click), /downloads/plan-closed-b53.png.
- next: queue item 14 — dimensions: per-element, grid/axis, and overall, in every plan/section.

## 13:32 — المحادثة ومساحة العمل (b58)

- **مساحة العمل تبويب مستقل** (idx 9): `space_tab()` — الملف/الوحدات/العناصر/المستويات + جدول مناسيب + «افتح النواة» + طابع آخر مزامنة. الشريط: المحادثة→0 (بتضيء دلوقتي)، مساحة العمل→9. التغيير في `side_panel` (الصفوف) + `page_label` + الـdispatch.
- **شريط التفكير** انتقل من بعد صندوق الكتابة إلى داخل المحادثة تحت آخر رسالة (`lines.push`).
- **اسم النموذج**: PROTO_CORE_PATH → core_path → PROTO_MODEL (نفس ترتيب core_tab) — قبل كده مساحة العمل كانت بتقول «مفيش نموذج» والنموذج محمّل.
- هوكات الصور: `CONTINUUM_SEED_TRANSCRIPT=<json>` (موجودة قبل كده) و`PROTO_CHAT_BUSY=1` (جديدة، بتثبّت حالة التفكير).
- لقطات: `/downloads/chat-b57.png` (بذرة + busy، مش رد حقيقي)، `/downloads/space-b58.png` (بيانات المحرّك).
- عيب لسه: صفحة مساحة العمل كارت طويل فاضي لآخر الشاشة (الكارت الخارجي Fill لكل الصفحات). مش اتغيّر عشان ما نعملش restyle على النواة.
- **الجاي**: المفاتيح — بحث + تجميع + حالة لكل مفتاح، والافتراضي يخفي الـ147 ورا «كل المزوّدين». بعدها فلترة السجل. بعدها حول صفحة مستقلة.

## 13:45 — محادثة حقيقية + سطر الرد (b59)

- **اتصال حقيقي**: `POST /v1/chat` على الـengine، والمزوّد الافتراضي في الـprefs = OpenRouter. أول إرسال رجّع `KeyStoreError: No key stored for provider 'openrouter'` — الشاشة كانت صح، المفتاح هو الناقص.
- **سكربت الاختبار الحقيقي**: `/tmp/livechat.sh <keyfile|none> <name>` — يشغّل Xvfb + engine على `/tmp/engdata6` (بيقرا الـendpoint والـtoken من session.json، **مش بورت ثابت**)، بيخزّن المفاتيح عبر `POST /v1/providers/<id>/key` بـBearer، بيفتح الشل، بيضغط على صندوق الكتابة عند (1580,1765)، بيكتب، Enter، وبعدها لقطتين. المفاتيح من الخزنة عبر `tools vault write-file` (بترجع ملف 0600) وبتتمسح بعد كل تجربة.
- **`model_call`**: الشل بقى يقرا الحدث ويحط `provider/model · latency_ms · usage.total_tokens` على فقاعة الرد (`Stream.model/ms/tokens` + `now_iso()`)، والسطر بيقول UTC بالحرف.
- **اتجاه الرسالة**: `msg_rtl()` على أول حرف قوي — مطبّق على رسالة المستخدم. **لسه ما اتشافش بصريًا برسالة إنجليزية.**
- **سطح الفقاعة**: التوكن .50 (0.22 على البكسل) بقى .72 — باين على صورة فاتحة. المسافة فوق بقت 18.
- **موديلات ميتة**: Cerebras `llama3.1-8b` → 404. الشغال: `gpt-oss-120b` · `qwen-3.8-27b` · `inkling-2-small`. لازم تحديث بيانات المزوّدين.
- **سؤال مفتوح للأب**: توقيت الجهاز — إضافة مكتبة منطقة زمنية (اسم + سبب) ولا نفضل UTC مسمّاة؟
- **الجاي**: (1) رسالة إنجليزية واحدة تثبت الاتجاه، (2) مساحة العمل: كارت على قد المحتوى + مصغّر مسقط + قائمة مستويات + آخر الملفات + شيل تكرار «المستويات»، (3) المفاتيح: بحث + تجميع + حالة، (4) فلترة السجل، (5) «حول» صفحة مستقلة، (6) بناء ويندوز واحد + sha + حجم + لقطة لكل تبويب.

## 14:12 — سطر حالة المحرّك (b61)

- **الشريط العلوي بيسحب الشباك وبيبلع كل ضغطة** (`mouse_area(...).on_press(Msg::Drag)` سطر ~10919). أي زرار جواه **مش بيشتغل** — جرّبت مرتين والصورة مطابقة بالبكسل. الحل: التحكم ينزل أول الصفحة (`engine_strip`).
- `engine_strip()`: «المحرّك شغّال» هادية لما `sess.is_some()`، وإلا «المحرّك مش شغّال» + زرار «شغّله» + النص اللي رجع من العملية.
- `start_engine()`: `python`/`python3`/`py` → `-m continuum_mcp` في مجلد الـexe، بيستنى 1.2s ويقرا stderr؛ بيرجّع آخر سطر خطأ. مفيش تسطيب ولا خدمة ولا حزمة، والمحرّك متلمسش.
- `Msg::EngineStart` / `Msg::EngineNote`، والـTick بيعيد `do_providers()` كل ثانيتين **بس** لما `sess.is_none()`.
- **اتأكد بصريًا**: الحالة ظاهرة، والزرار بيرجّع `Permission denied (os error 13)` من العملية. **حالة النجاح (المحرّك بيقوم) ما اتأكدتش** — محتاجة جهاز فيه الشجرة.
- **الباقي**: فقاعة السؤال المحلي (الشكل اتغير، ما اتشافش)، علامة البذرة (اتشافت: «بيانات محفوظة · مش رد حي» على كل فقاعة)، الجدول كجدول، سطر «عدد الملفات المقروءة»، تمييز المنقول من المحسوب، ورد من الملف المفتوح (ملخص الموديل في رسالة system).

## 14:22 — الفقاعة الزجاج من مواصفة مقاسة (b64)

- المواصفة: `/downloads/GLASS-BUBBLE-SPEC-af27ac8b.md` + الفريم `/downloads/s7_bubble_2x-5573a474.png`.
- المنفَّذ: فقاعة `rgba(36,36,36,.76)` (قاعدة #242424 مش #181818)، صفر حد، radius 10، حشو 8×14، max-width 620، نص 13px `#F2F4F8`. سؤال التطبيق: عمود المساعد، بلا سطح ولا حد. سطرا الأمانة 12px.
- **التعتيم مش مطابق**: المواصفة بتستخدم `mask-image` (تلاشي 120px أفقيًا) و`iced` مفيهاش mask → التدرّج الرأسي بس، **والحواف ظاهرة كصندوق**. الحلول المقترحة: شرايط رأسية رفيعة بشفافيات مختلفة، أو تدرّج على الـcanvas. لسه متعملش.
- **الجدول** (لوحة rgba(20,20,20,.42) · رأس 34px · صفوف 36px · أعمدة 150px · خانة رقم 52px · أرقام عربية-هندية في Geist Sans tabular) — لسه. محتاج عارض جدول في `md_view`.
- `model_brief()` اتضاف: ملخص الملف (اسم/وحدة/عدد عناصر/أنواع/مستويات ومناسيب + قواعد «من الملف» و«محسوب») بيتبعت كرسالة system أول كل طلب. **ما اتجربش على رد حقيقي لسه.**

## 14:45 — حول + جدول + مفاتيح + سجل (b70–b72)

- **حول صفحة مستقلة** (`about_tab`، tab 6): إصدار `0.1.0` (ثابت `VERSION`) + سطر «البناء» بالـtimestamp لوحده + ترخيص صادق («رخصة البرنامج لسه ما اتحددتش · بيانات المزوّدين MIT») — **مفيش LICENSE في الشجرة**.
- **الجدول**: لوحة `rgba(20,20,20,.90)` (البكسل 29,37,38)، رأس شريط 34px + فاصل واحد، صفوف 36px بفواصل 1px بينها بس، الوحدة جنب الرقم. **لسه**: grid `1fr 170px 170px`، فاصل الآلاف U+2009، توحيد منزلتين.
- **المفاتيح**: `keys_q` + بحث، والفلتر الافتراضي `keys_filter = 1` (اللي يقدر يخدم) — **بس لو `stored == 0` بيعرض الكل**. التجميع لسه.
- **السجل**: `log_q` فلتر نصي في شريط فوق + شيبس الجلسات.
- التعتيم على جسم الصفحة (`body_card.style(transcript_scrim)`) بأرقام 0.46/0.52/0.58.
- **الجاي**: تجربة رد من الملف على مفتاح حقيقي (`model_brief`)، عدّاد «ملفات مقروءة»، تمييز (من الملف)/(محسوب)، بناء ويندوز + sha + لقطة لكل تبويب.

## 15:05 — السجل بقى جولات + حالة المحرّك في الإعدادات (b76)

- **سجل الجولات**: `rounds_path()` جنب `session.json` (أو `PROTO_ROUNDS`)، صف لكل رسالة: `ts, provider, model, status(ok|failed|asked), chars, latency_ms, tokens, session_id, text`. بيتكتب في `poll_stream` (نهاية كل جولة) وفي مسار فشل `load_session`. `rounds_read()` بيرجّع آخر 400.
- **السجل بيقرأ لوحده**: عند `Msg::Tab(3)`، وعند الإقلاع على تبويب 3 (`log_line.is_empty()`), وبعد كل جولة (`log_reload`).
- **دمج المصدرين**: `log_entries()` = جولات الشل + سجلات المحرّك، مرتّبة بـ`ts_epoch()` (الاثنين بصيغة مختلفة عن بعض). سجلات `reply`/`chat_request` بتتشال لو فيه جولة مطابقة (نفس provider/model ±180ث).
- **حالات فاضية صادقة**: «مفيش جولات على المحرّك ده» / «N سطر والفلتر مخفي الكل» (WARN).
- **باگ اتصلح**: `now_iso()` كان بيحط الثواني `:00` دايمًا.
- **حالة المحرّك + «شغّله» انتقلوا لصفحة الإعدادات** (`engine_block()`، أول صف في `settings_tab`)، والشريط اتشال من جسم كل الصفحات. المحاولة كل ثانيتين زي ما هي.
- **اتشال**: `engine_strip()`.

## 15:17 — حالة التسليم + اللي بعده

**بناء ويندوز**: الطريق الوحيد الشغال = GitHub Actions. `.github/workflows/build-exe.yml` على فرع `ci/windows-exe` (run 48949738289 نجح النهاردة: جوب 3م26ث، artifact 6,416,392 بايت). **cross-compile من هنا فشل**: mingw راح مع /tmp، وzigbuild وقع في `whisper-rs-sys` (bindings لينكس + `_IO_FILE`).
**الرفع مستني توثيق**: `tools github` مش متوصل؛ لينك `add-account` اتبعت للمين 15:12. **ممنوع** استخدام توكن Tool-Pro (فصل Continuum عن Tool-Pro).
**جاهز للرفع**: `.gitattributes` + `.gitignore` + `/tmp/shell-payload.tgz` (74 ملف، 4.67 MB). الرفع على `ci/windows-exe` بس، مفيش force/حذف/دمج على main.

**الجاي بالترتيب**:
1. ارفع → رقم run → الحجم وsha256 من اللوج → نزّل الـartifact (محتاج التوثيق).
2. **تسجيل كامل على الهارد** (`events.jsonl` جنب `rounds.jsonl`): كل جولة، كل نداء HTTP للمحرّك (method/path/status/ms)، كل قراءة ملف (`model_brief`)، كل فشل، وتبديل تبويب. تدوير عند ~8 MB.
3. كشف اللغة: fastText `lid.176.ftz` (917 KB، CC-BY-SA 3.0) + النسبة في «حول» + اللغة من الكاشف مش من whisper auto-detect.
4. تلميع الجدول: شبكة `1fr 170px 170px`، فاصل آلاف U+2009، خلية رقم 72px.
5. تجربة `model_brief` بمفتاح حقيقي + عدّاد الملفات المقروءة + (من الملف)/(محسوب).
6. اختبار برسومات حقيقية لما توصل.

## 15:35 — التسليم الأول اترفع + مساحة العمل بقت حقيقية

**بناء ويندوز ناجح**: push `7a30481` على `ci/windows-exe` (توكن الخزنة بيسجّل على `3mr10aa`). run **48979840488** success.
- exe: **14,544,896 بايت** · sha256 `6c84b54637f391edc9194020f5723c38ccb98c77677ac2953ba25541059e65b7`
- artifact `proto-iced` 6,482,835 بايت (zip) · الصق في `/downloads/continuum-windows-b77.zip`
- اتأكد: PE32+ GUI x86-64 · 0x8664 · 0x20B · مفيش MSVCP140/VCRUNTIME140.
- **ما اترفعش**: `notes/`, `handoff/`, `docs/voice-measurements.md` (قاعدة REPO-RULES: الريبو عام).

**مساحة العمل** (b83): `projects_dir()` (PROTO_PROJECTS → prefs.projects → مجلد الموديل → prefs/projects) و`scan_projects()` بيقرا كل `.json` ويحلله بـ`model_json::parse`. الصفحة بتعرض: الاسم · العناصر · المستويات · الوحدة · KB · [افتح]، والملف المكسور بيتعرض بسببه بالأحمر. `Prefs.projects` بقى محفوظ.
**اتصلح**: `Msg::Tick` كان بيرجع عند إعادة محاولة المحرّك كل ثانيتين، فأي فحص بعده ما كانش بيشتغل والمحرّك واقف → الفحوصن اتنقلت لأول الـTick. وكمان `subscription()` بقى بيشترك في الـtick طول ما فيه صفحة مستنية أول قراءة (الصفحة الساكنة ما كانش بيوصلها Tick خالص).
**مش متحقق**: زرار «افتح» (بينقل للنواة ويحمّل الملف) — الضغطة ما اتصورتش (Xvfb واقع).

**الجاي**: التقارير من جولة حقيقية · الساحة بجولة مصوّرة · تنزيل موديل الصوت · `model_brief` بمفتاح · عدّاد الملفات · DWG حقيقي · تجميع المفاتيح · فلترة/تصدير السجل · تاريخ + نسبة fastText في «حول» · تسجيل كامل `events.jsonl`.
