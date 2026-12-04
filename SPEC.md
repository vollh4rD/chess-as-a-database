# chess-as-a-database format, version 1

This document is the contract between encoder and decoder. An archive written today must
decode years from now, so every rule below is frozen. Changing any of them requires a new
`FORMAT_VERSION`. The file `tests/vectors/v1_vector.pgn` must keep decoding to
`tests/vectors/v1_vector.txt` forever; that test is the tripwire for accidental drift.

## 1. Archive pipeline

```
files ─► container ─► Brotli (quality 11) ─► length-prefixed blob ─► k shards ─► zfec (k of m)
      ─► one chunk per shard ─► one game per chunk ─► PGN
```

### 1.1 Container

```
"CDB1" | count:u16 | count × ( name_len:u16 | name:utf-8 (basename only) | size:u64 | sha256:32B | data )
```
All integers are big-endian. The decoder verifies every file's SHA-256.

### 1.2 Blob and shards

`blob = len(compressed):u32 | compressed`, then:

- `k = max(1, ceil(len(blob) / 5632))`, `m = k + parity`, `m ≤ 256`
- `shard_len = ceil(len(blob) / k)`; the blob is zero-padded to `k × shard_len`
- shards are produced by `zfec.Encoder(k, m).encode(...)`; any `k` of the `m` shards rebuild the blob
- `archive_id = sha256(padded blob)[:4]`

### 1.3 Chunk (one per game)

```
header (9 bytes, plain):  version:u8 | archive_id:4B | idx:u8 | k:u8 | m:u8 | salt:u8
body (masked):            shard | crc32(header ‖ shard):u32
mask:                     body XOR keystream, keystream = SHA-256(archive_id ‖ idx ‖ salt ‖ counter:u32) blocks
chunk = header ‖ masked body
```

The encoder tries `salt = 0, 1, 2, …` until the chunk fits in one game. Masking the whole
body (not prepending the salt) is essential: digits are consumed least-significant first, so
only a full re-mask changes the game from the first move.

## 2. Game codec

### 2.1 Number

`x = int.from_bytes(0x01 ‖ chunk, "big")`. The `0x01` sentinel preserves leading zero bytes.

### 2.2 Encoding loop

```
board ← START_FEN; reps ← {position: 1}
while x > 0:
    C ← candidates(board, reps)        # §3
    if C is empty: fail (try next salt)
    x, i ← divmod(x, |C|)
    play C[i]
```

Decoding replays the moves, records `(index, |C|)` per ply, and rebuilds `x` in reverse.
A move that is not in `C` marks the game as damaged.

### 2.3 Start position

```
rnbqkbnr/1p1p1p1p/1p1p1p1p/8/8/P1P1P1P1/P1P1P1P1/RNBQKBNR w KQkq - 0 1
```

## 3. Candidate rules

Definitions: a **reset** is any pawn move or capture. A move is **terminal** if, after it,
the game would end: halfmove clock ≥ 100 (for a non-reset), insufficient material, no legal
moves (mate or stalemate), or the position occurring a third time since the last reset.
Repetition is tracked by python-chess's transposition key, and the history is cleared after
every reset.

1. `legal` = legal moves, excluding promotions to anything but a queen (unless that leaves nothing).
2. If halfmove clock < 99:
   1. `pool` = non-reset moves; drop checking moves unless that empties `pool`; drop terminal moves.
   2. If halfmove clock = 98: keep only moves after which the opponent has some reset move (unless none).
   3. If `pool` is empty: `pool` = all non-terminal moves in `legal`.
3. If halfmove clock ≥ 99:
   1. `pool` = non-terminal reset moves.
   2. Keep those with the minimum key `(fuel_cost, is_capture)`, where fuel_cost =
      steps left of a captured pawn (7 − rank for White, rank for Black, 0-indexed)
      + 1 if a pawn captures + 1 for a double pawn push.
   3. Drop checking moves unless that empties `pool`.
4. Sort `pool` by UCI string. That order is the candidate list.

## 4. Pinned dependencies

| Package | Version |
|---|---|
| chess (python-chess) | 1.11.2 |
| brotli | 1.2.1 |
| zfec | 1.6.0.0 |

Brotli and zfec are standard formats and interchangeable across versions. python-chess is
pinned because candidate generation relies on its legal-move generator, `gives_check`, and
`_transposition_key`. Any reimplementation must reproduce §3 exactly and pass the test vector.
