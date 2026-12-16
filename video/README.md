# 2S Collection demo video

A 55-second, 1080p walkthrough of the shop, built with [Remotion](https://www.remotion.dev) (React to MP4).
It uses The Second Story Collective design system (Kamo Sitole and Thabang Kganana): linen and
charcoal grounds, clay as the one accent, Poppins, Cormorant Garamond italic and IBM Plex Mono, pills
and discs, hairlines and no shadows. **Prototype, sample data:** every screen and number comes from the
shop running on synthetic data.

## Scenes (`src/Demo.tsx`)

Cover, the trust problem, the shop, the assistant, checkout and delivery, the ledger, security and
privacy, where this stands, end card. Slide and fade transitions alternate. Scene lengths are in the
`scenes` list at the bottom of the file; copy changes go in each scene.

## Two cuts

| Composition | File | Look |
|---|---|---|
| `Demo` | `src/Demo.tsx` | Brand system on linen: labelled "Prototype · sample data", browser frames, slides and fades. For partners and reviewers. |
| `Film` | `src/Film.tsx` | Product-film cut on a dark ground: one idea per frame, centred type, drawn laptop and phone, cross-fades. No browser address or demo banner on screen. |

The `Film` cut leaves out the "sample data" label, so it must never claim live sales or customers. Its
phase scene keeps saying "Built and tested. Not yet proven with real shoppers." Keep that line while it
is true. Its screens (`public/film_*.png`) are the same shop with the demo banner hidden at capture.

## Run it (Git Bash on Windows)

```bash
cd video
npm install
npm run studio     # live preview in the browser, scrub the timeline
npm run render     # writes out/2s-collection-demo.mp4
npm run render:film   # writes out/2s-collection-film.mp4
```

The first render downloads Remotion's own headless Chrome. Fonts load from Google Fonts.
Rendered files go to `out/`, which git ignores.

## Rules kept

- Words follow the brand: plain sentences, no dashes or emoji, "Prototype · sample data" on screen.
- Claims match the repository: the assistant lines are its real answers (shortened), 352 is the test
  count on `main` at 16 Dec 2026. Update them when those change.
- No music yet: add only a track we have the rights to.
- The wordmark files are copies of `static/img/wordmark-stacked*.svg`; never recolour or redraw them.

## Licence

Remotion is free for companies of up to 3 people (checked 16 Dec 2026; their licence says it changes
slightly in Remotion 5.0). Recheck if the Collective grows past 3.
