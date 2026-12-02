"""
Gatinho em pixel art varrendo, com poeira subindo — mostrado nas telas de
espera (Processando e Carteira).

A arte é uma grade de caracteres (1 caractere = 1 pixel), montada em código:
corpo fixo + vassoura que vai e volta + rabo balançando + poeira subindo +
piscada de vez em quando. Cada quadro vira um tk.PhotoImage ampliado (zoom)
— sem arquivo de imagem nem biblioteca nova (nada extra no .exe).

Três gatinhos em rodízio (ruivo, azul-russo, tigrado): cada processamento
usa o próximo; o primeiro da sessão é sorteado.
"""

import random
import tkinter as tk

W, H = 40, 24          # tamanho da grade (pixels "reais" da arte)
ESCALA = 4             # cada pixel vira 4x4 na tela -> 160 x 96
INTERVALO_MS = 170     # ~6 quadros por segundo

# Corpo do gato (cabeça + corpo + pés), 16 de largura, desenhado em x=GATO_X.
#   K contorno  O pelo  D listra  o barriga/focinho  P rosa  E olho  W brilho
GATO = [
    "....K......K....",
    "...KOK....KOK...",
    "..KOPOK..KOPOK..",
    ".KOOOOOOOOOOOOK.",
    ".KOOODOOOODOOOK.",
    "KOOOOOOOOOOOOOOK",
    "KOOOOOOOOOOOOOOK",
    "KOOWEOOOOOOWEOOK",
    "KOOEEOOOOOOEEOOK",
    "KOOOOOOPPOOOOOOK",
    "KPOOOOKOOKOOOOPK",
    ".KOOOOOKKOOOOOK.",
    "..KKOOOOOOOOKK..",
    "...KOOOOOOOOK...",
    "..KOOooooooOOK..",
    "..KOooooooooOK..",
    "..KOooooooooOK..",
    "..KOOooooooOOK..",
    "..KOOOOOOOOOOK..",
    "...KOOOOOOOOK...",
    "...KOOK..KOOK...",
    "...KKKK..KKKK...",
]
GATO_X = 5

# Listras extras do tigrado (relativas ao GATO): "M" na testa, bochechas, corpo.
LISTRAS = [
    (5, 3), (7, 3), (8, 3), (10, 3), (6, 4), (9, 4), (7, 5), (8, 5),
    (1, 8), (2, 9), (14, 8), (13, 9),
    (3, 14), (3, 16), (12, 14), (12, 16), (4, 18), (11, 18),
]

_VASSOURA_E_POEIRA = {
    "B": "#9A6234", "b": "#6E4220", "Y": "#EAC45C", "y": "#C99A2E", "R": "#D9534F",
    "G": "#B3A592", "g": "#D2C8B8", "s": "#E4E8E5",
}
PALETAS = {
    "ruivo": {"K": "#5A2E14", "O": "#F2933A", "D": "#D8701F", "o": "#FFD9A8", "P": "#F7A1B4",
              "E": "#2A1A12", "W": "#FFFFFF", "L": "#5A2E14", **_VASSOURA_E_POEIRA},
    "azul": {"K": "#2E3A41", "O": "#8D9DA7", "D": "#768791", "o": "#D3DCE1", "P": "#F2A5B5",  # olhos no verde da marca
             "E": "#2F7A5F", "W": "#FFFFFF", "L": "#2E3A41", **_VASSOURA_E_POEIRA},
    "tigrado": {"K": "#33302C", "O": "#C2C3BC", "D": "#5E5A52", "o": "#EEEDE8", "P": "#F2A5B5",
                "E": "#C98A1C", "W": "#FFFFFF", "L": "#33302C", **_VASSOURA_E_POEIRA},
}
COM_LISTRAS = {"tigrado"}
GATOS_DO_RODIZIO = ("ruivo", "azul", "tigrado")

# Vai-e-volta da vassoura (deslocamento da ponta, em pixels) — 8 quadros
BALANCO = [0, 2, 4, 2, 0, -2, -4, -2]
RABO = [  # nasce na lateral do corpo e balança
    [(6, 18), (5, 17), (4, 16), (4, 15), (4, 14), (5, 13)],
    [(6, 18), (5, 18), (4, 17), (3, 16), (3, 15), (3, 14)],
]
_NUVEM = [  # poeirinha: nasce densa, cresce, se abre e some
    [(0, 0), (1, 0), (0, -1), (1, -1)],
    [(0, 0), (1, 0), (2, 0), (0, -1), (1, -1), (2, -1), (1, -2)],
    [(0, 0), (2, 0), (1, -1), (3, -1), (2, -2)],
    [(1, 0), (3, -1)],
]


def _linha(x0, y0, x1, y1):
    """Pixels de uma reta (Bresenham)."""
    pts, dx, dy = [], abs(x1 - x0), -abs(y1 - y0)
    sx, sy, err = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1), abs(x1 - x0) - abs(y1 - y0)
    while True:
        pts.append((x0, y0))
        if (x0, y0) == (x1, y1):
            return pts
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def montar_quadro(i: int, piscando: bool = False, listras: bool = False) -> list[list[str]]:
    g = [["." for _ in range(W)] for _ in range(H)]

    def p(x, y, c):
        if 0 <= x < W and 0 <= y < H:
            g[y][x] = c

    for x in range(GATO_X + 2, GATO_X + 14):  # sombra no chão
        p(x, 22, "s")
    for n, (x, y) in enumerate(RABO[(i // 2) % 2]):  # rabo (com anéis se for tigrado)
        p(x, y, "D" if listras and n % 2 else "O")
        p(x - 1, y, "K")
    for y, linha in enumerate(GATO):
        for x, c in enumerate(linha):
            if c != ".":
                p(GATO_X + x, y, c)
    if listras:
        for x, y in LISTRAS:
            if GATO[y][x] in "Oo":
                p(GATO_X + x, y, "D")
    if piscando:  # olhos fechados: ^^
        for ex in (3, 11):
            for dx in (0, 1):
                p(GATO_X + ex + dx, 7, "O")
                p(GATO_X + ex + dx, 8, "L")

    # vassoura ao lado do gato, quase em pé: topo fixo, ponta balança
    off = BALANCO[i % len(BALANCO)]
    topo = (GATO_X + 16, 6)
    ponta = (GATO_X + 19 + off, 17)
    cabo = _linha(*topo, *ponta)
    for x, y in cabo:
        p(x, y, "B")
        p(x + 1, y, "b")
    bx, by = ponta
    for x in range(bx - 1, bx + 3):  # amarração vermelha
        p(x, by + 1, "R")
    for dy, meia in enumerate((2, 3, 4, 4)):  # cerdas em trapézio, com fios escuros
        for x in range(bx + 1 - meia, bx + 1 + meia):
            p(x, by + 2 + dy, "y" if (x + dy) % 3 == 0 else "Y")
    # bracinhos curtos: da lateral do corpo até uma patinha redonda no cabo
    for fy in (13, 16):
        cx = next(x for x, y in cabo if y == fy)
        for x in range(GATO_X + 14, cx):
            p(x, fy, "O")
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            p(cx + dx, fy + dy - 1, "O")
        for dx, dy in ((-1, -1), (0, -2), (1, -2), (2, -1), (2, 0), (1, 1), (0, 1)):
            p(cx + dx, fy + dy, "K")
    # poeira: um montinho nasce na frente das cerdas a cada 2 quadros e sobe
    for idade in range(4):
        po = BALANCO[(i - idade * 2) % len(BALANCO)]
        x0, y0 = GATO_X + 19 + po + 5 + idade, 21 - 3 * idade
        for dx, dy in _NUVEM[idade]:
            p(x0 + dx, y0 + dy, "G" if idade < 2 else "g")
    return g


def _para_photo(grade, paleta: dict, fundo: str) -> tk.PhotoImage:
    img = tk.PhotoImage(width=W, height=H)
    linhas = ["{" + " ".join(paleta.get(c) or fundo for c in linha) + "}" for linha in grade]
    img.put(" ".join(linhas), to=(0, 0))
    return img.zoom(ESCALA)


class Rodizio:
    """Próximo gatinho a cada processamento; o primeiro da sessão é sorteado."""

    def __init__(self, cores=GATOS_DO_RODIZIO):
        self._cores = list(cores)
        self._i = random.randrange(len(self._cores))

    def proximo(self) -> str:
        cor = self._cores[self._i % len(self._cores)]
        self._i += 1
        return cor


class GatoVarrendo(tk.Label):
    """
    Label animado. ativo() diz se a animação deve continuar (a tela ainda é a
    visível) — quando deixa de ser, o laço para sozinho. Os quadros de todas
    as cores são gerados uma vez; usar(cor) só troca qual roda.
    """

    def __init__(self, parent, fundo: str, ativo=lambda: True, cores=GATOS_DO_RODIZIO):
        super().__init__(parent, bg=fundo, bd=0)
        n = len(BALANCO)
        self._sprites = {}
        for cor in cores:
            pal, lis = PALETAS[cor], cor in COM_LISTRAS
            self._sprites[cor] = (
                [_para_photo(montar_quadro(i, listras=lis), pal, fundo) for i in range(n)],
                [_para_photo(montar_quadro(i, piscando=True, listras=lis), pal, fundo) for i in range(n)],
            )
        self._i, self._job, self._ativo = 0, None, ativo
        self.usar(cores[0])

    def usar(self, cor: str):
        self._quadros, self._piscando = self._sprites[cor]
        self._i = 0
        self.config(image=self._quadros[0])

    def iniciar(self):
        if self._job is None:
            self._passo()

    def parar(self):
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None

    def _passo(self):
        if not self._ativo():
            self._job = None
            return
        n = len(self._quadros)
        pisca = (self._i // n) % 5 == 4 and self._i % n in (2, 3)  # pisca a cada ~5 ciclos
        self.config(image=(self._piscando if pisca else self._quadros)[self._i % n])
        self._i += 1
        self._job = self.after(INTERVALO_MS, self._passo)
