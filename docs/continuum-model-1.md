# continuum/model-1 — the engine's model format

Version 1. Replaces the string `canonical-bim/1` on this file. `canonical-bim/1`
is the store contract's name (`docs/canonical-bim-1.md`), not this file's: two
shapes had one name, so this one was renamed. The reader still accepts the old
string so an existing project opens, and never writes it back.

Units are millimetres, Z is up, X and Y are plan axes. Every element carries an
`id`, a `level` (an `id` from `levels[]`) where it sits on a level, and a
`source` object (`{handles, layer, rule}`) that says where it came from.

The type names below are the standard engineering terms. They are waiting on
Amr's confirmation against the lexicon source table; until then they are not
claimed to come from a source.

| Type | Arabic | Kind in the file |
|---|---|---|
| Level | مستوى | `levels[]` |
| Wall | حيطة | `walls[]` |
| Column | عمود | `columns[]` |
| Opening | فتحة | `openings[]` (hosts a wall) |
| Slab | بلاطة | drawn per level from the walls' extents |
| Beam | كمرة | `beams[]` |
| Stair | سلم | `stairs[]` |
| Foundation | أساس | `foundations[]` |

## beams[]

| field | unit | required | meaning |
|---|---|---|---|
| `id`, `level` | — | yes | |
| `start`, `end` | mm | yes | the beam's axis |
| `width` | mm | yes | the horizontal section |
| `depth` | mm | yes | the vertical section, under the slab |
| `top_offset` | mm | no | the top above the level's elevation (0) |

`width`/`depth` are not `thickness`/`height`: a wall's thickness and height are
architectural, a beam's depth is structural under the slab.

## stairs[]

| field | unit | required | meaning |
|---|---|---|---|
| `id`, `level`, `to_level` | — | `level` yes | the stair runs from `level` to `to_level` |
| `boundary` | mm `[x0,y0,x1,y1]` | yes | the plan footprint |
| `kind` | — | yes | `straight`, `dog-leg`, `l-shaped`, `u-shaped`, `spiral` |
| `width` | mm | yes | the clear flight width |
| `riser`, `tread` | mm | no | the numbers a drawing gives; 175 / 280 when absent |
| `steps` | integer | no | risers; computed when absent |
| `rise` | mm | no | total rise; the levels' difference when absent |
| `direction` | — | no | `up:+y`, `up:+x`, … |

The run is computed, never written: `rise` is the difference between the two
levels' elevations, `steps = round(rise / riser)`, and every tread is drawn at
`elevation + step_rise * (i + 1)`.

## foundations[]

| field | unit | required | meaning |
|---|---|---|---|
| `id`, `level`, `kind` | — | yes | `footing`, `strip`, `raft`, `pile-cap` |
| `boundary` | mm `[x0,y0,x1,y1]` | for footings and rafts | the plan footprint |
| `thickness` | mm | yes | |
| `top_elevation` | mm | no | absolute; the level's elevation when absent |

## Not in this version

Ramps, rooms, partitions, handrails, reinforcement, pipes and ducts. They are
named in the lexicon work and will land in a later version; the plan's shape and
the store's quantities are the store's job, not the engine's.
