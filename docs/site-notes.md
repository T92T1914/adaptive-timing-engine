# Site notes

These notes hold the build and provenance details that the [project page](https://t92t1914.github.io/adaptive-timing-engine/) leaves out of its reader text.

## Fonts

The page and its figures use Inter from the installed local faces, with a system fallback. No font files are downloaded when the page loads. Each figure edition has Inter rendered into it, and the rendering record for each one is saved beside its source.

## Records behind the figures

- The worker figure is recorded in [`adaptive-timing-figure.json`](adaptive-timing-figure.json), and the original figure is [`adaptive-timing-example.svg`](adaptive-timing-example.svg).
- The three revision lifecycle figure is recorded in [`revised-lifecycle-figure.json`](revised-lifecycle-figure.json).
- The counters on the page come from [`visual-example-data.json`](visual-example-data.json), which names the source revision they were taken at.

## The trace explorer

The explorer is a new presentation of the saved report. It runs no further experiment, and the site build writes its presentation record as `presentation.json` next to `explorer.html`. The causal page has its own record, `causal-presentation.json`.

## Build

`python tools/build_site.py` copies an explicit list of public files into `_site` and renders the explorer and the causal page. It stops if the share preview, the worker figure or the lifecycle figure no longer matches its saved record.
