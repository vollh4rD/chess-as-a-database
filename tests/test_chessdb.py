import os
import random
import subprocess
import sys

import pytest

from chessdb.store import ChessDBError, decode, encode, read_pgn_games, scan, status
from chessdb.engine import candidates, new_game, advance
from chessdb.store import to_pgn
import chess

HERE = os.path.dirname(__file__)


@pytest.fixture(scope="module")
def archive():
    rng = random.Random(42)
    files = [("notes.md", b"# notes\n" + b"chess is a database. " * 300),
             ("blob.bin", rng.randbytes(6000))]
    games, stats = encode(files, parity=2, jobs=1)
    chunks, damaged = scan(games)
    return files, games, chunks, stats


def test_roundtrip(archive):
    files, games, chunks, stats = archive
    assert stats["parity_games"] == 2 and len(games) == stats["total_games"]
    assert decode(chunks) == files


def test_any_k_of_m(archive):
    files, games, chunks, stats = archive
    k = stats["data_games"]
    survivors = list(reversed(chunks))[:k]          # drop the first games, shuffle order
    assert decode(survivors) == files


def test_too_many_lost(archive):
    files, games, chunks, stats = archive
    with pytest.raises(ChessDBError, match="required games readable"):
        decode(chunks[: stats["data_games"] - 1])


def test_corrupted_game_is_rejected(archive):
    files, games, chunks, stats = archive
    ucis = next(read_pgn_games([games[0]]))
    b, reps = new_game()
    out = []
    for i, u in enumerate(ucis):
        c = candidates(b, reps)
        m = chess.Move.from_uci(u)
        if i == len(ucis) // 2:
            m = next(x for x in c if x != m)    # one different but legal move
        if m not in c:
            m = c[0]
        out.append(m.uci())
        advance(b, reps, m)
    bad_chunks, damaged = scan([to_pgn(out, "x")])
    assert bad_chunks == [] and damaged == 1
    # corrupted game + one deletion is still recoverable with 2 parity games
    assert decode(chunks[2:]) == files


def test_status(archive):
    files, games, chunks, stats = archive
    s = status(chunks[1:])
    (info,) = s.values()
    assert info["missing"] == [0] and info["recoverable"]


def test_parallel_matches_serial():
    files = [("x.bin", random.Random(1).randbytes(3000))]
    g1, _ = encode(files, parity=1, jobs=1)
    g2, _ = encode(files, parity=1, jobs=2)
    assert g1 == g2


def test_format_vector_still_decodes():
    """Guards against rule or dependency drift: archives made by v1 must decode forever."""
    text = open(os.path.join(HERE, "vectors", "v1_vector.pgn")).read()
    expected = open(os.path.join(HERE, "vectors", "v1_vector.txt"), "rb").read()
    chunks, _ = scan([text])
    assert decode(chunks) == [("vector.txt", expected)]


def test_cli(tmp_path):
    src = tmp_path / "hello.txt"
    src.write_bytes(b"hello chess\n")
    run = lambda *a: subprocess.run([sys.executable, "-m", "chessdb", *a], capture_output=True, text=True)
    assert run("encode", str(src), "-o", str(tmp_path / "g"), "-j", "1").returncode == 0
    assert run("info", str(tmp_path / "g"), "-j", "1").returncode == 0
    r = run("decode", str(tmp_path / "g"), "-o", str(tmp_path / "r"), "-j", "1")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "r" / "hello.txt").read_bytes() == b"hello chess\n"
