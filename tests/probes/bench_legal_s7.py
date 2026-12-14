import chess,re
from pathlib import Path; src=(Path(__file__).resolve().parents[2]/"gm.cpp").read_text()
b=src[src.index('BENCH[]'):src.index('};',src.index('BENCH[]'))]
fens=re.findall(r'"([^"]+)"',b)
for i,f in enumerate(fens):
 c=chess.Board(f); print(i,len(list(c.legal_moves)),c.status())
