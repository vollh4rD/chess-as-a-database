# CLAUDE.md

Context for Claude Code working in this repo.

## What this is
`chessdb` stores files as legal chess games (PGN). Data is encoded in which legal move is
played each ply (mixed radix over a canonical candidate list). Archives are Brotli-compressed,
split into shards, protected with zfec erasure coding (any k of m games restore), and each
shard becomes one independent game with a header, CRC-32 and a salt that is retried until
the shard fits. Files are SHA-256 verified on restore. Full format: SPEC.md.

## Rules
- `chessdb/engine.py` and the chunk layout in `chessdb/store.py` ARE the on-disk format.
  Do not change candidate rules, sort order, start FEN, header layout, masking or shard sizing
  without bumping `FORMAT_VERSION` and keeping a v1 decode path.
- `tests/vectors/v1_vector.pgn` must always decode to `v1_vector.txt`. Never regenerate it.
- Dependencies are pinned exactly (chess==1.11.2, brotli==1.2.1, zfec==1.6.0.0). Don't bump
  python-chess without proving the vector still decodes.
- Run `pytest -q` (~30 s) after any change.

## Key numbers (from research/sim.py)
~5.6 KB per game (3.9–6.7 KB), ~9,900 plies, 4.66 bits/ply, ~6 s per game per core,
PGN ~12.5× input, max 256 games per archive (~1.4 MB compressed).

## Open next steps
1. Push to GitHub as `chess-as-a-database` (`gh repo create chess-as-a-database --public --source=. --push`).
2. Optional built-in encryption (e.g. `--password`, ChaCha20-Poly1305 + Argon2id) applied after
   compression, before sharding. Would require FORMAT_VERSION 2 or a container flag.
3. Multi-stripe archives to lift the 256-game cap.
4. CI (GitHub Actions) running pytest on Python 3.9–3.13.
5. Timing-channel experiment (encoding data in move timing) needs real platform data; out of scope for the CLI.
