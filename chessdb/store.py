"""
Archive layer: files <-> a set of independent chess games.

files -> container (names + SHA-256) -> Brotli 11 -> k equal shards -> zfec (k of m)
      -> per game: header (plain) | salt-masked [shard + CRC32] -> moves -> PGN
"""
import hashlib
import io
import math
import os
import struct
import zlib
from concurrent.futures import ProcessPoolExecutor

import brotli
import chess
import chess.pgn
import zfec

from . import FORMAT_VERSION
from .engine import START_FEN, decode_game, encode_game

MAX_SHARD = 5632          # 5.5 KB: ~1.5 encode attempts per game on average (see README)
HDR = struct.Struct(">B4sBBBB")  # format version, archive id, shard index, k, m, salt
MAX_GAMES = 256           # zfec limit per archive


class ChessDBError(Exception):
    pass


# ---------------- container ----------------
def pack(files):
    """files: list of (name, bytes). Stores basename, size and SHA-256 of each file."""
    out = [b"CDB1", struct.pack(">H", len(files))]
    for name, data in files:
        n = os.path.basename(name).encode("utf-8")
        out += [struct.pack(">H", len(n)), n, struct.pack(">Q", len(data)),
                hashlib.sha256(data).digest(), data]
    return b"".join(out)


def unpack(buf):
    if buf[:4] != b"CDB1":
        raise ChessDBError("not a chess-as-a-database container")
    (count,), p, files = struct.unpack_from(">H", buf, 4), 6, []
    for _ in range(count):
        (nl,) = struct.unpack_from(">H", buf, p); p += 2
        name = buf[p:p + nl].decode("utf-8"); p += nl
        (size,) = struct.unpack_from(">Q", buf, p); p += 8
        digest = buf[p:p + 32]; p += 32
        data = buf[p:p + size]; p += size
        if hashlib.sha256(data).digest() != digest:
            raise ChessDBError(f"hash mismatch for {name}")
        files.append((name, data))
    return files


# ---------------- masking ----------------
def _keystream(archive_id, idx, salt, n):
    out, ctr = bytearray(), 0
    while len(out) < n:
        out += hashlib.sha256(archive_id + bytes([idx, salt]) + ctr.to_bytes(4, "big")).digest()
        ctr += 1
    return bytes(out[:n])


def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


# ---------------- per-game work (top level so it can run in worker processes) ----------------
def _encode_shard(args):
    archive_id, idx, k, m, shard = args
    for salt in range(256):
        hdr = HDR.pack(FORMAT_VERSION, archive_id, idx, k, m, salt)
        body = shard + struct.pack(">I", zlib.crc32(hdr + shard))
        moves = encode_game(hdr + _xor(body, _keystream(archive_id, idx, salt, len(body))))
        if moves is not None:
            return idx, salt, [mv.uci() for mv in moves]
    raise ChessDBError(f"shard {idx} did not fit in any of 256 salts")


def _decode_moves(ucis):
    """Returns ((archive_id, idx, k, m), shard) or None if the game is damaged."""
    try:
        data = decode_game([chess.Move.from_uci(u) for u in ucis])
        ver, archive_id, idx, k, m, salt = HDR.unpack(data[:HDR.size])
        if ver != FORMAT_VERSION:
            return None
        body = _xor(data[HDR.size:], _keystream(archive_id, idx, salt, len(data) - HDR.size))
        shard, crc = body[:-4], struct.unpack(">I", body[-4:])[0]
        if zlib.crc32(data[:HDR.size] + shard) != crc:
            return None
        return (archive_id, idx, k, m), shard
    except Exception:
        return None


def _pool(jobs):
    return ProcessPoolExecutor(max_workers=jobs) if jobs and jobs > 1 else None


def _map(fn, items, jobs):
    pool = _pool(jobs)
    if pool is None:
        for it in items:
            yield fn(it)
    else:
        with pool:
            yield from pool.map(fn, items)


# ---------------- public API ----------------
def to_pgn(ucis, label):
    g = chess.pgn.Game.from_board(chess.Board(START_FEN))
    g.headers["Event"] = "chess-as-a-database"
    g.headers["Round"] = label
    node = g
    for u in ucis:
        node = node.add_variation(chess.Move.from_uci(u))
    return str(g)


def encode(files, parity=2, jobs=1, progress=None):
    """files: list of (name, bytes). Returns (list of PGN strings, stats dict)."""
    if parity < 0:
        raise ChessDBError("parity must be >= 0")
    comp = brotli.compress(pack(files), quality=11)
    blob = struct.pack(">I", len(comp)) + comp
    k = max(1, math.ceil(len(blob) / MAX_SHARD))
    m = k + parity
    if m > MAX_GAMES:
        raise ChessDBError(f"needs {m} games; max is {MAX_GAMES} per archive "
                           f"(~{(MAX_GAMES - parity) * MAX_SHARD // 1024} KB compressed). Split the input.")
    shard_len = math.ceil(len(blob) / k)            # balanced shards: less padding, fewer retries
    blob += b"\x00" * (k * shard_len - len(blob))
    primary = tuple(blob[i * shard_len:(i + 1) * shard_len] for i in range(k))
    shards = [bytes(s) for s in zfec.Encoder(k, m).encode(primary)]
    archive_id = hashlib.sha256(blob).digest()[:4]
    games, tries = [None] * m, 0
    work = [(archive_id, i, k, m, s) for i, s in enumerate(shards)]
    for idx, salt, ucis in _map(_encode_shard, work, jobs):
        tries += salt + 1
        games[idx] = to_pgn(ucis, f"{idx + 1}/{m}")
        if progress:
            progress(idx, m, salt, len(ucis))
    stats = dict(input_bytes=sum(len(d) for _, d in files), compressed_bytes=len(comp),
                 data_games=k, parity_games=parity, total_games=m, attempts=tries,
                 archive_id=archive_id.hex())
    return games, stats


def read_pgn_games(texts):
    """Yield the UCI move list of every game in the given PGN texts (None if unparseable)."""
    for text in texts:
        f = io.StringIO(text)
        while True:
            try:
                g = chess.pgn.read_game(f)
            except Exception:
                yield None
                break
            if g is None:
                break
            yield None if g.errors else [m.uci() for m in g.mainline_moves()]


def scan(texts, jobs=1):
    """Decode every game. Returns (chunks, damaged_count)."""
    games = list(read_pgn_games(texts))
    good = [g for g in games if g]
    chunks = [c for c in _map(_decode_moves, good, jobs) if c]
    return chunks, len(games) - len(chunks)


def status(chunks):
    """Group chunks by archive. Returns {archive_id_hex: dict(k, m, have, missing)}."""
    out = {}
    for (aid, idx, k, m), _ in chunks:
        a = out.setdefault(aid.hex(), dict(k=k, m=m, have=set()))
        a["have"].add(idx)
    for a in out.values():
        a["missing"] = sorted(set(range(a["m"])) - a["have"])
        a["have"] = sorted(a["have"])
        a["recoverable"] = len(a["have"]) >= a["k"]
    return out


def decode(chunks, archive_id=None):
    """Rebuild files from decoded chunks. Returns list of (name, bytes)."""
    groups = {}
    for (aid, idx, k, m), shard in chunks:
        groups.setdefault(aid, {})[idx] = (k, m, shard)
    if not groups:
        raise ChessDBError("no readable games found")
    if archive_id is None:
        if len(groups) > 1:
            raise ChessDBError("games from several archives found; pass --archive "
                               + " / ".join(a.hex() for a in groups))
        aid = next(iter(groups))
    else:
        aid = bytes.fromhex(archive_id)
        if aid not in groups:
            raise ChessDBError(f"archive {archive_id} not found")
    have = groups[aid]
    k, m, _ = next(iter(have.values()))
    if len(have) < k:
        raise ChessDBError(f"only {len(have)} of {k} required games readable "
                           f"(archive has {m} games)")
    nums = sorted(have)[:k]
    primary = zfec.Decoder(k, m).decode(tuple(have[i][2] for i in nums), tuple(nums))
    blob = b"".join(bytes(p) for p in primary)
    (n,) = struct.unpack(">I", blob[:4])
    return unpack(brotli.decompress(blob[4:4 + n]))
