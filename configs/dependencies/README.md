# Dependency sources

Each file here is one answer to "who relies on whom" (ADR-0012). The workspace offers them under **Links from**, and an
experiment uses the same thing under `components.dependency`. A file is one of three things:

- **rules**: which kind of asset relies on which, and how far to look (`rules:`, as in `knowledge/dependency_rules.yaml`);
- **links**: a table of who relies on whom, one line per link (`.csv`, `.parquet`, or YAML with `links:`);
- **a definition**: any installed model with its parameters (`model:`, as in `approved.yaml`).

A CSV file needs two columns, `dependent` and `supporter`. The others are optional: `mechanism`, `p`, `group`, `backup_h`,
`backup_cv`, `rule`, `note` (`packages/resilink/src/resilink/dependencies/links.py` explains them).

Files here are public: they are in git. To use a file on this computer only:

    uv run resilink dependencies import my_links.csv --release bdr-2027.02.0 --title "Links from my model" --tier internal

It is checked against the release first, then copied to `data/imports/dependencies/`, which git ignores. Without
`--tier`, a file is `restricted`: neither the workspace nor an external AI sees it. Anything from an operator stays so.
