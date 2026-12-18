# Design engineering field notes

Use the relevant entries during design and review. Each entry links to its original example and ends with observable checks.

| Batch | Sources | Topics |
| --- | ---: | --- |
| [001](batches/001.md) | 4 | Command menu scrolling, surface morphs, hover paths, keyboard resizing |
| [002](batches/002.md) | 12 | Data summaries, alignment, dense views, technical SVG, toasts, motion references, sidebars, spacing, feature demos, typography, color and layout |
| [003](batches/003.md) | 10 | Scroll resistance, invoices, blending, sidebar, shaders, onboarding, workspaces, globe, accordion and tactile lettering |
| [004](batches/004.md) | 10 | Cloud Lab, dark controls, signing, shared elements, charts, alpha, Monocode, optical alignment, agent status and changelogs |
| [005](batches/005.md) | 10 | Footers, Monocode, maps, tab counts, tooltips, Undo, token audits, grass, agent composer and interrupt-ui |
| [006](batches/006.md) | 10 | Patterns, shadow layers, viewport units, icon swaps, nav gaps, split accordion, portraits, agent controls, filenames and panels |
| [007](batches/007.md) | 10 | Underlines, dashboards, pinned tools, grid performance, docking, tab labels, design critique, platform conventions, icon alignment and themes |
| [008](batches/008.md) | 10 | Layout shift, uploads, dashboards, themes, sidebar variants, pill geometry, agent traces, signing and settings |
| [009](batches/009.md) | 10 | Landing pages, sidebar rails, gradients, glass, icon balance, agent approvals, group previews, QClay, sharing and plan selection |
| [010](batches/010.md) | 10 | Permission previews, productivity, footer art, optical weight, status pickers, isometric drawing, motion, fonts, ASCII and component consistency |
| [011](batches/011.md) | 13 | Particles, spatial scenes, maps, design systems, Swarm Cursors, payments, forms, network visuals, type and footers |
| [012](batches/012.md) | 10 | Texture, drawings, stable hover labels, transforms, file review, materials, logos, migrations, status bars and date scrubbing |
| [013](batches/013.md) | 10 | Squircles, scroll depth, numeric fields, overdrag, task views, generation, blue orb, diagrams, plans and media |

## Updating the collection

Put the submitted X link in the first paragraph under each numbered heading. Put related posts in later paragraphs so the checker counts only submissions.

For each new batch, normally ten posts, keep its order and use the next three-digit filename. Deduplicate by X status ID across batches. Record the canonical author link, the observed difference, where it applies, implementation guidance, exceptions and an interaction test. Inspect the media through the full interaction, including reversal or dismissal. Mark inaccessible media pending and ask only for the missing examples. Distinguish contributor observations from additional engineering advice.

Keep alternative solutions when their contexts differ. When two sources disagree, prioritize the user's latest explicit direction and test the alternatives against the same interaction. Add a short routing rule to the main skill only when it changes a recurring decision. Update this index, verify links and dependency coverage, and synchronize the project and personal copies. Do not refresh pinned dependencies just because a batch arrived.

Run `python3 scripts/check-notes.py` from the skill directory after each update to verify the index, counts and unique source IDs.
