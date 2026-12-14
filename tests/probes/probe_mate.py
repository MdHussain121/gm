import chess
from functools import lru_cache

# mate-in-N solver: attacker = side to move at root. returns min N (attacker moves) or None, within horizon.
# defender tries to avoid mate / extend. Standard DFS with memo on (fen, moves_left, turn_is_attacker)
import sys
sys.setrecursionlimit(10000)

def attacker_moves(board):
    return list(board.legal_moves)

def can_force_mate(board, attacker_color, n_moves_left):
    """True if attacker (to move or not per board.turn) forces mate within n_moves_left attacker moves."""
    # terminal
    if board.is_checkmate():
        # side to move is mated
        return board.turn != attacker_color
    if board.is_stalemate() or board.is_insufficient_material() or board.can_claim_draw():
        return False
    if n_moves_left < 0:
        return False
    if board.turn == attacker_color:
        if n_moves_left == 0:
            return False
        for m in board.legal_moves:
            board.push(m)
            if board.is_checkmate():
                board.pop(); return True
            # after attacker move, defender to move; mate must occur within n-1 more attacker moves
            # defender node handled below via recursion with same n? use needs: defender move doesn't consume
            r = can_force_mate(board, attacker_color, n_moves_left-1) if False else None
            board.pop()
            # placeholder replaced below
            break
        return None
    return None

# Cleaner formulation with explicit ply horizon in attacker moves:
def forced(board, atk, atk_moves_left):
    """board.turn may be atk or defender. atk_moves_left = attacker moves remaining including upcoming attacker move.
    Returns True if atk can force mate within that many atk moves."""
    if board.is_checkmate():
        return board.turn != atk
    if board.is_stalemate() or board.is_insufficient_material():
        return False
    if atk_moves_left <= 0:
        return False
    if board.turn == atk:
        for m in board.legal_moves:
            board.push(m)
            ok = board.is_checkmate() or forced(board, atk, atk_moves_left-1)
            board.pop()
            if ok:
                return True
        return False
    else:
        # defender: ALL moves must still lead to mate within atk_moves_left (defender move is free)
        moves = list(board.legal_moves)
        if not moves:
            return board.is_checkmate()
        for m in moves:
            board.push(m)
            ok = forced(board, atk, atk_moves_left)
            board.pop()
            if not ok:
                return False
        return True

def mate_distance(fen, max_n=4):
    b = chess.Board(fen)
    st = b.status()
    if st != chess.STATUS_VALID:
        print(f"  INVALID status={st} fen={fen}")
        return None
    atk = b.turn
    for n in range(1, max_n+1):
        if forced(b, atk, n):
            # find all first moves achieving mate in n
            wins=[]
            for m in b.legal_moves:
                b.push(m)
                if b.is_checkmate() or forced(b, atk, n-1):
                    wins.append(b.peek().uci() if False else m.uci())
                b.pop()
            print(f"  mate-in-{n} winning first moves: {wins}")
            return n, wins
    print(f"  no forced mate <= {max_n}")
    return None

candidates = [
 ("backrank mate1", "6k1/5ppp/8/8/8/8/8/4Q1K1 w - - 0 1"),
 ("scholar mate1", "r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4"),
 ("smothered mate1", "6rk/6pp/7N/8/8/8/8/K7 w - - 0 1"),
 ("fool mate1 black", "rnbqkbnr/pppp1ppp/8/4p3/6P1/5P2/PPPPP2P/RNBQKBNR b KQkq - 0 2"),
 ("backrank deflect v1 (rook sac)", "5rk1/5ppp/8/8/8/3Q4/8/3R1K2 w - - 0 1"),
 ("backrank deflect mate2 v2 (Rxd8 Rxd8 Qd8)", "3r2k1/5ppp/8/8/8/3Q4/8/3R2K1 w - - 0 1"),
 ("opera mate?", "2rr1kb1/p2n1ppp/4q3/4p1B1/2B1P1Q1/PPP3P1/2N2P2/R3K2R w - - 0 1"),
 ("double deflect mate3 v2", "2rr2k1/5ppp/8/8/8/3Q4/8/3RR1K1 w - - 0 1"),
 ("ladder mate?", "7k/8/7K/8/8/8/8/R7 w - - 0 1"),
 ("anastasia cand1", "7k/6pp/8/8/8/8/8/3R2NK w - - 0 1"),
 ("anastasia cand2 rook h-file knight f7", "6k1/5p1p/8/8/8/7R/8/5N1K w - - 0 1"),
 ("smothered mate2 philidor-ish", "6rk/6pp/8/8/8/8/8/6QK w - - 0 1"),
 ("queen sac mate2", "r1b1kb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4"),
 ("mate2 two rooks backrank", "3r2k1/5ppp/8/8/8/8/8/3R1RK1 w - - 0 1"),
 ("mate3 Anastasia textbook?", "7k/5Qpp/8/8/8/8/8/6K1 w - - 0 1"),
 ("ep mate? crafted", "8/8/8/8/k2Pp2Q/8/8/4K3 b - d3 0 1"),
 ("promotion mate1", "8/P6k/8/8/8/8/8/4K2R w - - 0 1"),
 ("promotion mate1b", "7k/P7/8/8/8/8/8/4K3 w - - 0 1"),
 ("promotion mate1c a8=Q", "6k1/P4ppp/8/8/8/8/8/4K3 w - - 0 1"),
]
for label, fen in candidates:
    print(f"=== {label}: {fen}", flush=True)
    try:
        mate_distance(fen, max_n=3)
    except Exception as e:
        print(f"  EXC {e!r}")
