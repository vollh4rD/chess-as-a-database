"""
Move-selection engine.

Everything in this module is part of the on-disk format (see SPEC.md): the decoder must
compute exactly the same candidate list as the encoder at every ply. Changing any rule
here makes existing archives unreadable, so bump FORMAT_VERSION if you do.
"""
from collections import Counter

import chess

# Alternating-file start: no pawn shares a file with an enemy pawn.
START_FEN = "rnbqkbnr/1p1p1p1p/1p1p1p1p/8/8/P1P1P1P1/P1P1P1P1/RNBQKBNR w KQkq - 0 1"


def is_reset(b: chess.Board, m: chess.Move) -> bool:
    """Pawn moves and captures reset the 50-move counter."""
    return b.is_capture(m) or b.piece_type_at(m.from_square) == chess.PAWN


def terminal_after(b: chess.Board, m: chess.Move, reps: Counter) -> bool:
    """True if m would end the game under automatic draw rules or by mate/stalemate."""
    reset = is_reset(b, m)
    b.push(m)
    try:
        if not reset and b.halfmove_clock >= 100:
            return True  # 50-move rule
        if b.is_insufficient_material():
            return True
        if not any(True for _ in b.generate_legal_moves()):
            return True  # checkmate or stalemate
        if not reset and reps.get(b._transposition_key(), 0) >= 2:
            return True  # third repetition
        return False
    finally:
        b.pop()


def opp_has_reset(b: chess.Board, m: chess.Move) -> bool:
    b.push(m)
    try:
        return any(is_reset(b, x) for x in b.generate_legal_moves())
    finally:
        b.pop()


def _steps_left(sq: int, color: bool) -> int:
    r = chess.square_rank(sq)
    return (7 - r) if color == chess.WHITE else r


def fuel_cost(b: chess.Board, m: chess.Move) -> int:
    """How many future 50-move resets playing reset move m destroys."""
    cost = 0
    pawn = b.piece_type_at(m.from_square) == chess.PAWN
    if b.is_capture(m):
        vsq = m.to_square
        if b.is_en_passant(m):
            vsq = m.to_square + (-8 if b.turn == chess.WHITE else 8)
        victim = b.piece_at(vsq)
        if victim.piece_type == chess.PAWN:
            cost += _steps_left(vsq, victim.color)
        if pawn:
            cost += 1  # pawn move and capture merged into one reset
    elif pawn and abs(m.to_square - m.from_square) == 16:
        cost += 1  # double push spends two steps for one reset
    return cost


def candidates(b: chess.Board, reps: Counter) -> list:
    """The canonical candidate list for this position, sorted by UCI string."""
    all_moves = list(b.generate_legal_moves())
    legal = [m for m in all_moves if m.promotion in (None, chess.QUEEN)] or all_moves
    if b.halfmove_clock < 99:
        pool = [m for m in legal if not is_reset(b, m)]
        pool = [m for m in pool if not b.gives_check(m)] or pool
        pool = [m for m in pool if not terminal_after(b, m, reps)]
        if b.halfmove_clock == 98 and pool:
            pool = [m for m in pool if opp_has_reset(b, m)] or pool
        if not pool:
            pool = [m for m in legal if not terminal_after(b, m, reps)]
    else:
        pool = [m for m in legal if is_reset(b, m) and not terminal_after(b, m, reps)]
        if pool:
            key = lambda m: (fuel_cost(b, m), b.is_capture(m))
            best = min(key(m) for m in pool)
            pool = [m for m in pool if key(m) == best]
            pool = [m for m in pool if not b.gives_check(m)] or pool
    return sorted(pool, key=lambda m: m.uci())


def new_game():
    b = chess.Board(START_FEN)
    return b, Counter({b._transposition_key(): 1})


def advance(b: chess.Board, reps: Counter, m: chess.Move) -> None:
    reset = is_reset(b, m)
    b.push(m)
    if reset:
        reps.clear()  # positions before an irreversible move can never repeat
    reps[b._transposition_key()] += 1


def encode_game(data: bytes):
    """Mixed-radix encode bytes into one game. Returns the moves, or None if the game ends first."""
    x = int.from_bytes(b"\x01" + data, "big")  # 0x01 sentinel preserves leading zero bytes
    b, reps = new_game()
    moves = []
    while x > 0:
        c = candidates(b, reps)
        if not c:
            return None
        x, i = divmod(x, len(c))
        moves.append(c[i])
        advance(b, reps, c[i])
    return moves


def decode_game(moves) -> bytes:
    """Inverse of encode_game. Raises ValueError on any move that isn't a valid candidate."""
    b, reps = new_game()
    digits = []
    for m in moves:
        c = candidates(b, reps)
        digits.append((c.index(m), len(c)))
        advance(b, reps, m)
    x = 0
    for i, n in reversed(digits):
        x = x * n + i
    raw = x.to_bytes((x.bit_length() + 7) // 8, "big")
    if not raw or raw[0] != 1:
        raise ValueError("bad sentinel")
    return raw[1:]
