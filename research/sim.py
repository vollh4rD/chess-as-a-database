# Research simulator used to design the encoder (capacity per game under chess.com draw rules).
# Usage: python research/sim.py sched_queen 20 0 _alt_cost2   -> res_*.jsonl
"""
Chess-as-storage capacity simulator (chess.com rules).
Automatic terminations modelled: checkmate, stalemate, insufficient material,
threefold repetition, 50-move rule (halfmove clock reaching 100).
Every ply, the encoder may only choose from a candidate set that both encoder and
decoder can compute; payload bits per ply = log2(len(candidates)).
Random choice inside the candidate set = encrypted/compressed payload.
"""
import chess, math, random, sys, time, json
from collections import Counter

def is_reset(b, m):
    return b.is_capture(m) or b.piece_type_at(m.from_square) == chess.PAWN

def terminal_after(b, m, reps):
    """True if playing m ends the game under chess.com auto rules."""
    reset = is_reset(b, m)
    b.push(m)
    try:
        if not reset and b.halfmove_clock >= 100:
            return True
        if b.is_insufficient_material():
            return True
        if not any(True for _ in b.generate_legal_moves()):
            return True  # mate or stalemate
        if not reset and reps.get(b._transposition_key(), 0) >= 2:
            return True  # would be third occurrence
        return False
    finally:
        b.pop()

def opp_has_reset(b, m):
    b.push(m)
    try:
        return any(is_reset(b, x) for x in b.generate_legal_moves())
    finally:
        b.pop()

def promo_ok(m, policy):
    if m.promotion is None or policy == "any":
        return True
    if policy == "queen":
        return m.promotion == chess.QUEEN
    if policy == "noqueen":
        return m.promotion in (chess.ROOK, chess.BISHOP, chess.KNIGHT)
    if policy == "rook":
        return m.promotion == chess.ROOK

def steps_left(sq, color):
    r = chess.square_rank(sq)
    return (7 - r) if color == chess.WHITE else r

def fuel_cost(b, m):
    """Resets destroyed by playing reset m (0 = free)."""
    cost = 0
    pawn = b.piece_type_at(m.from_square) == chess.PAWN
    if b.is_capture(m):
        vsq = m.to_square
        if b.is_en_passant(m):
            vsq = m.to_square + (-8 if b.turn == chess.WHITE else 8)
        v = b.piece_at(vsq)
        if v.piece_type == chess.PAWN:
            cost += steps_left(vsq, v.color)
        if pawn:
            cost += 1  # pawn move and capture merged into one reset
    elif pawn and abs(m.to_square - m.from_square) == 16:
        cost += 1
    return cost

def reset_tier_old(b, m):
    # prefer cheap resets: single pawn push < piece capture < pawn capture < double push
    pawn = b.piece_type_at(m.from_square) == chess.PAWN
    cap = b.is_capture(m)
    if pawn and not cap:
        return 0 if abs(chess.square_rank(m.to_square) - chess.square_rank(m.from_square)) == 1 else 3
    return 1 if not pawn else 2

def play(config, seed, max_plies=13000):
    rng = random.Random(seed)
    b = chess.Board(FEN)
    reps = Counter({b._transposition_key(): 1})
    bits = 0.0
    plies = 0
    checks_excluded_ply = 0
    st=Counter()
    while plies < max_plies:
        legal = [m for m in b.generate_legal_moves()]
        if config == "baseline":
            cands = [m for m in legal if not terminal_after(b, m, reps)]
        else:
            policy = "queen" if config == "sched_queen" else ("rook" if config == "sched_rook" else "noqueen")
            legal = [m for m in legal if promo_ok(m, policy)] or legal
            clock = b.halfmove_clock
            if clock < 99:
                pool = [m for m in legal if not is_reset(b, m)]
                nochk = [m for m in pool if not b.gives_check(m)]
                if nochk and len(nochk) < len(pool):
                    checks_excluded_ply += 1
                pool = nochk or pool
                pool = [m for m in pool if not terminal_after(b, m, reps)]
                if clock == 98 and pool:
                    ok = [m for m in pool if opp_has_reset(b, m)]
                    pool = ok or pool
                if not pool:  # fall back to early reset
                    pool = [m for m in legal if not terminal_after(b, m, reps)]
                cands = pool
            else:
                rs = [m for m in legal if is_reset(b, m) and not terminal_after(b, m, reps)]
                if rs:
                    key = (lambda b, m: (fuel_cost(b, m), b.is_capture(m))) if COST else reset_tier_old
                    best = min(key(b, m) for m in rs)
                    rs = [m for m in rs if key(b, m) == best]
                    nochk = [m for m in rs if not b.gives_check(m)]
                    rs = nochk or rs
                cands = rs
        if not cands:
            cause = "fuel_out" if b.halfmove_clock >= 99 else "forced_terminal"
            break
        bits += math.log2(len(cands))
        m = rng.choice(cands)
        r = is_reset(b, m)
        if r:
            st['resets']+=1
            if b.halfmove_clock<99: st['early_resets']+=1
            if b.piece_type_at(m.from_square)==chess.PAWN and b.is_capture(m): st['pawn_captures']+=1
            if b.piece_type_at(m.from_square)==chess.PAWN and not b.is_capture(m) and abs(m.to_square-m.from_square)==16: st['double_push']+=1
        b.push(m)
        if r:
            reps = Counter()
        reps[b._transposition_key()] += 1
        plies += 1
    else:
        cause = "cap"
    pieces = len(b.piece_map())
    return dict(config=config, seed=seed, plies=plies, bits=bits,
                bpp=bits / max(plies, 1), cause=cause, pieces_left=pieces,
                **st, pawns_left=len(b.pieces(chess.PAWN, 1)) + len(b.pieces(chess.PAWN, 0)))

STD = chess.STARTING_FEN
ALT = "rnbqkbnr/1p1p1p1p/1p1p1p1p/8/8/P1P1P1P1/P1P1P1P1/RNBQKBNR w KQkq - 0 1"
FEN, COST = STD, False
if __name__ == "__main__":
    config, n, start = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    tag = sys.argv[4] if len(sys.argv) > 4 else ""
    COST = "cost" in tag
    FEN = ALT if "alt" in tag else STD
    with open(f"/home/claude/res_{config}{tag}.jsonl", "a") as f:
        for s in range(start, start + n):
            t = time.time()
            r = play(config, s)
            r["secs"] = round(time.time() - t, 1); r["config"] = config + tag
            f.write(json.dumps(r) + "\n"); f.flush()
