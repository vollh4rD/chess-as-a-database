"""Command-line interface: chessdb encode | decode | info."""
import argparse
import glob
import os
import sys
import time

from . import __version__
from .store import ChessDBError, decode, encode, scan, status


def _collect_pgn(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            files += sorted(glob.glob(os.path.join(p, "*.pgn")))
        else:
            files.append(p)
    if not files:
        raise ChessDBError("no PGN files given")
    return [open(f, encoding="utf-8", errors="replace").read() for f in files]


def _safe_name(name):
    base = os.path.basename(name.replace("\\", "/"))
    if base in ("", ".", ".."):
        raise ChessDBError(f"refusing unsafe file name {name!r}")
    return base


def cmd_encode(a):
    files = []
    for path in a.files:
        with open(path, "rb") as f:
            files.append((os.path.basename(path), f.read()))
    os.makedirs(a.out, exist_ok=True)
    t = time.time()

    def progress(idx, m, salt, plies):
        print(f"  game {idx + 1:>3}/{m}  {plies:>6} plies  (attempt {salt + 1})", file=sys.stderr)

    games, s = encode(files, parity=a.parity, jobs=a.jobs, progress=progress)
    if a.single:
        path = os.path.join(a.out, a.single)
        with open(path, "w") as f:
            f.write("\n\n".join(games) + "\n")
        written = [path]
    else:
        written = []
        for i, g in enumerate(games, 1):
            path = os.path.join(a.out, f"game_{i:03d}.pgn")
            with open(path, "w") as f:
                f.write(g + "\n")
            written.append(path)
    print(f"{s['input_bytes']:,} bytes -> {s['compressed_bytes']:,} compressed -> "
          f"{s['data_games']} data + {s['parity_games']} parity games "
          f"({s['attempts']} attempts, {time.time() - t:.0f}s)")
    print(f"archive {s['archive_id']}: any {s['data_games']} of {s['total_games']} games restore it")
    print(f"written to {a.out}/")


def cmd_decode(a):
    texts = _collect_pgn(a.pgn)
    chunks, damaged = scan(texts, jobs=a.jobs)
    if damaged:
        print(f"  {damaged} game(s) unreadable or corrupted; treating them as missing", file=sys.stderr)
    files = decode(chunks, archive_id=a.archive)
    os.makedirs(a.out, exist_ok=True)
    for name, data in files:
        path = os.path.join(a.out, _safe_name(name))
        if os.path.exists(path) and not a.force:
            raise ChessDBError(f"{path} exists (use --force to overwrite)")
        with open(path, "wb") as f:
            f.write(data)
        print(f"restored {path}  ({len(data):,} bytes, SHA-256 verified)")


def cmd_info(a):
    texts = _collect_pgn(a.pgn)
    chunks, damaged = scan(texts, jobs=a.jobs)
    st = status(chunks)
    if not st:
        print("no readable chess-as-a-database games found")
        return 1
    for aid, s in st.items():
        verdict = "RECOVERABLE" if s["recoverable"] else "NOT recoverable"
        print(f"archive {aid}: {len(s['have'])}/{s['m']} games readable, need {s['k']} -> {verdict}")
        if s["missing"]:
            print(f"  missing/damaged game numbers: {', '.join(str(i + 1) for i in s['missing'])}")
    if damaged:
        print(f"{damaged} game(s) could not be read")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="chessdb", description="Store files as legal chess games.")
    p.add_argument("--version", action="version", version=f"chessdb {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("encode", help="turn files into chess games")
    e.add_argument("files", nargs="+")
    e.add_argument("-o", "--out", default="games")
    e.add_argument("-p", "--parity", type=int, default=2, help="extra games that can be lost (default 2)")
    e.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1)
    e.add_argument("--single", metavar="NAME.pgn", help="write all games into one PGN file")
    e.set_defaults(fn=cmd_encode)

    d = sub.add_parser("decode", help="rebuild files from chess games")
    d.add_argument("pgn", nargs="+", help="PGN files and/or directories")
    d.add_argument("-o", "--out", default="restored")
    d.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1)
    d.add_argument("--archive", help="archive id, if games from several archives are mixed")
    d.add_argument("--force", action="store_true")
    d.set_defaults(fn=cmd_decode)

    i = sub.add_parser("info", help="check which games are present and whether files are recoverable")
    i.add_argument("pgn", nargs="+")
    i.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1)
    i.set_defaults(fn=cmd_info)

    a = p.parse_args(argv)
    try:
        return a.fn(a) or 0
    except (ChessDBError, OSError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
