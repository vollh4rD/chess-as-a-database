# chess-as-a-database ♟️💾

Store any file as a set of **legal chess games**, and get it back byte for byte.

```text
$ chessdb encode photo.jpg -o games/
11,255 bytes -> 10,702 compressed -> 2 data + 2 parity games (4 attempts, 18s)
archive 780267b6: any 2 of 4 games restore it

$ rm games/game_002.pgn games/game_004.pgn      # lose half the games

$ chessdb decode games/ -o restored/
restored restored/photo.jpg  (11,255 bytes, SHA-256 verified)
```

Every game is ordinary PGN that any chess software can open. The data lives entirely in
*which* legal move is played at each turn: no comments, no annotations, no hidden fields.

## Install

```bash
git clone https://github.com/<your-username>/chess-as-a-database.git
cd chess-as-a-database
pip install .            # installs the `chessdb` command
```

Python 3.9+. Dependencies are pinned on purpose (see [Caveats](#caveats)).

## Usage

```bash
# Encode one or more files (default: 2 parity games, all CPU cores)
chessdb encode report.pdf notes.md -o games/

# More protection: survive the loss of any 5 games
chessdb encode photo.avif -o games/ --parity 5

# Everything in a single PGN file instead of one file per game
chessdb encode notes.md -o games/ --single archive.pgn

# Check what's there and whether it can still be restored
chessdb info games/

# Restore (accepts PGN files and/or directories, in any order)
chessdb decode games/ -o restored/
```

From Python:

```python
from chessdb.store import encode, scan, decode

games, stats = encode([("hello.txt", b"hello chess")], parity=2)   # list of PGN strings
chunks, damaged = scan(games)
files = decode(chunks)                                             # [("hello.txt", b"hello chess")]
```

## How it works

**A move is a digit.** If a position has *N* candidate moves, picking one carries log₂ *N* bits.
The file is turned into one large number and written out in a mixed-radix system: at each
ply, `index = x mod N`, play that move, `x = x div N`. Decoding replays the game and rebuilds
the number.

**The 50-move rule is a fuel tank.** A game is drawn after 100 plies without a pawn move or a
capture, and there are only about 117 such resets in a game, which caps a game at roughly
11,800 plies. The encoder rations that fuel. For 99 plies it only allows quiet piece moves;
on the 100th it allows only the cheapest reset. It also avoids checks, repetitions, stalemate
and dead positions, and starts from a custom position where no pawn faces an enemy pawn, so
every pawn step is usable fuel.

**Every game stands alone.** The compressed archive is split into shards, protected with
Reed–Solomon erasure coding (`zfec`), and each shard becomes one game with its own header
and checksum. Any *k* of the *m* games rebuild everything, and a damaged game is detected and
treated as missing, never trusted. Because a game's capacity depends on the data, a shard that
doesn't fit is re-scrambled with a new salt, which sends the game down a different path.

The full format is in [SPEC.md](SPEC.md). The story behind it, with charts, is in
[docs/chess_drive.pdf](docs/chess_drive.pdf).

## Numbers

Measured over 105 simulated games:

| | |
|---|---|
| Capacity per game | ~5.6 KB on average (range 3.9–6.7 KB) |
| Game length | ~9,900 plies on average, 84% of the theoretical ceiling |
| Density | 4.66 bits per ply |
| PGN size vs. input | ~12.5× larger |
| Speed | ~6 s per full game to encode or decode, per CPU core |
| Max archive | 256 games ≈ 1.4 MB compressed |

Roughly how many games things take:

| Input | Games (before parity) |
|---|---|
| 5 KB note or key file | 1 |
| 50 KB thumbnail | ~9 |
| 500 KB of text (Brotli → ~150 KB) | ~27 |
| 3 MB phone photo re-encoded as AVIF (~180 KB) | ~32 |
| 3 MB phone photo as-is | too large for one archive; ~545 games |

## Caveats

**It is not encryption.** Anyone with this tool can decode your games. If the PGNs will be
public, encrypt first (for example `age -p secret.txt > secret.txt.age`) and encode the
encrypted file.

**It is not steganography.** The games are obviously machine-made: strange starting position,
roughly 10,000 plies, no pawn move or capture for 99 plies at a time. Anyone looking will know.

**The format depends on exact library behavior.** Decoding has to regenerate exactly the same
candidate moves the encoder saw, and that relies on python-chess's move generator. That's why
`chess==1.11.2` is pinned. Upgrading it, or porting the code, can silently make old archives
unreadable. `tests/test_chessdb.py::test_format_vector_still_decodes` exists to catch that;
run the tests before trusting a new environment.

**It is slow and bulky.** About 6 seconds per game per core, and the PGN is about 12.5× the size
of the input. It suits small, valuable things (notes, keys, configs, small images), not media
libraries. Compress media first: AVIF or WebP for images, Opus for audio.

**Archives are capped at 256 games** (about 1.4 MB after compression). Split bigger inputs or
shrink them first.

**Already-compressed files don't shrink.** JPEG, PNG, MP3, ZIP, DOCX and PDF gain little from
Brotli, so they cost close to their full size in games.

**Only file contents and names are kept.** No folders, permissions or timestamps. Names are
reduced to their basename on restore, and existing files aren't overwritten without `--force`.

**Games have to survive intact.** Headers can change freely, but the moves can't. Any tool or
site that edits, truncates or "cleans up" a game makes it unreadable, which counts as a lost
game. Parity absorbs a few of those; it can't absorb all of them. Very long games may also
be slow or rejected in some chess software.

**About playing these on chess.com or similar sites.** This tool only writes PGN files; it
doesn't play or upload games. Chess.com has no public API for making moves, and automating
play there breaks its fair-play rules, which can get an account closed and its games removed.
Treat any copy on a third-party site as a mirror, never as the only copy.

**Detection, not perfection.** Each game carries a CRC-32 and every file a SHA-256, so
corruption is caught with overwhelming probability. A restored file is always hash-verified
before it is written.

## Development

```bash
pip install -e ".[dev]"
pytest -q            # ~30 s: round trip, erasure recovery, corruption, CLI, format vector
```

```
chessdb/engine.py    candidate-move rules and the per-game codec (frozen by SPEC.md)
chessdb/store.py     container, compression, sharding, erasure coding, salts
chessdb/cli.py       the `chessdb` command
research/sim.py      the capacity simulator used to design the encoder
tests/               tests and the v1 format test vector
docs/                write-up with charts
```

## License

MIT, see [LICENSE](LICENSE).
