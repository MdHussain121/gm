import chess, sys, time
sys.setrecursionlimit(100000)
def ordered_moves(board):
    ms=list(board.legal_moves)
    def key(m):
        s=0
        if board.is_capture(m): s-=10
        board.push(m)
        if board.is_check(): s-=5
        if board.is_checkmate(): s-=20
        board.pop()
        return s
    ms.sort(key=key)
    return ms
def forced(board, atk, atk_left):
    if board.is_checkmate(): return board.turn != atk
    if board.is_stalemate() or board.is_insufficient_material(): return False
    if atk_left <= 0: return False
    if board.turn == atk:
        for m in ordered_moves(board):
            board.push(m)
            ok = board.is_checkmate() or forced(board, atk, atk_left-1)
            board.pop()
            if ok: return True
        return False
    else:
        moves=ordered_moves(board)
        if not moves: return board.is_checkmate()
        for m in moves:
            board.push(m)
            ok = forced(board, atk, atk_left)
            board.pop()
            if not ok: return False
        return True
def mate_distance(fen, max_n):
    b=chess.Board(fen); st=b.status()
    print(f"status={st} valid={st==chess.STATUS_VALID}",flush=True)
    if st!=chess.STATUS_VALID: return
    atk=b.turn
    for n in range(1,max_n+1):
        t=time.time(); r=forced(b,atk,n); print(f" mate<={n}: {r} ({time.time()-t:.1f}s)",flush=True)
        if r:
            wins=[]
            for m in ordered_moves(b):
                b.push(m)
                if b.is_checkmate() or forced(b,atk,n-1): wins.append(m.uci())
                b.pop()
            print(f" winning first moves (mate-in-{n}): {wins}")
            return n,wins
    print(" no mate")
candidates=[
 ("philidor smothered mate2 Qxg8 Rxg8 Nf7","5rk1/6pp/4Q2N/8/8/8/8/K7 w - - 0 1",3),
 ("philidor v2 queen e6 knight h6","5rk1/6pp/4Q2N/8/8/8/8/K7 w - - 0 1",2),
 ("triple deflect v3 Nb7","2rr2k1/1n3ppp/Q7/8/8/3Q4/8/3R2K1 w - - 0 1",3),
]
# FEN philidor: rank8 rooks f8 g8? need Kh8: "5rrk" = f8 r,g8 r,h8 k ; rank7 pawns g7h7 "6pp"; rank6 Qe6 Nh6 "4Q2N"
candidates[0]=("philidor smothered mate2 Qxg8 Rxg8 Nf7","5rrk/6pp/4Q2N/8/8/8/8/K7 w - - 0 1",2)
candidates[1]=("philidor v2 (same, max3)","5rrk/6pp/4Q2N/8/8/8/8/K7 w - - 0 1",3)
for label,fen,mx in candidates:
    print(f"=== {label}: {fen}",flush=True)
    mate_distance(fen,mx)
