"""
Identidade visual e peças de interface reaproveitadas pelas telas do app:
paleta, fontes, estilos ttk, cabeçalho com etapas em "pílulas", cartões de
número, faixas coloridas, cartões de seção, tabelas com listras, campo de
busca e a vassourinha em pixel art.

Nada aqui conhece auditoria nem limpeza — só aparência. O comportamento das
telas (threads, fila, exceções, navegação) fica no app.py.
"""

import tkinter as tk
from tkinter import ttk

# ============================================================
# PALETA E TIPOGRAFIA
# ============================================================
# Centralizadas aqui — trocar a cor de marca é mudar uma linha, não caçar
# valores espalhados nas telas.
FONT_FAMILY = "Segoe UI"

COR_BG = "#F6F7F5"           # fundo padrão das telas
COR_HEADER = "#22463C"       # verde-teal profundo — cor de marca
COR_HEADER_ERRO = "#5C2620"  # variação usada só na tela de Erro
COR_TEXTO = "#1F2A24"
COR_TEXTO_MUTED = "#66746D"
COR_ACCENT = "#2F6F5E"
COR_ACCENT_ATIVO = "#24594B"
COR_BORDA = "#D7DDDA"
COR_HOVER = "#EAF2EF"
COR_AVISO = "#8A5A00"
COR_ERRO = "#8C2F26"
COR_BRANCO = "#FFFFFF"
COR_CARTAO = COR_BRANCO
COR_LISTRA = "#F3F6F4"       # linha alternada das listas
COR_ETAPA_OFF = "#8FB0A4"    # etapas não atuais no cabeçalho
COR_SUBTITULO = "#B9D0C7"

FAIXAS = {  # (fundo, texto) das faixas de destaque
    "ok": ("#E3F1EA", "#1F5A45"),
    "atencao": ("#FFF3D6", "#7A4E00"),
    "erro": ("#FBE7E4", "#8C2F26"),
}

FONTE_TITULO = (FONT_FAMILY, 15, "bold")
FONTE_CORPO = (FONT_FAMILY, 10)
FONTE_MUTED = (FONT_FAMILY, 9)
FONTE_BOTAO = (FONT_FAMILY, 10, "bold")
FONTE_SECAO = (FONT_FAMILY, 10, "bold")
FONTE_NUMERO = (FONT_FAMILY, 20, "bold")
FONTE_ROTULO = (FONT_FAMILY, 9)

# As 4 etapas do fluxo linear (Erro e Carteira ficam fora — são desvios).
ETAPAS = ["Área", "Modelo", "Processando", "Resultado"]


def configurar_estilo(root: tk.Tk) -> None:
    """
    Configura o tema ttk uma vez, no início do app.

    Usa 'clam' como tema base em vez do tema nativo do Windows
    ('vista'/'winnative'): o tema nativo ignora boa parte das cores
    customizadas em ttk.Button e ttk.Progressbar, então sem essa troca a
    paleta simplesmente não aparece no Windows.
    """
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure("TFrame", background=COR_BG)

    s.configure("Primary.TButton", background=COR_ACCENT, foreground=COR_BRANCO,
                font=FONTE_BOTAO, borderwidth=0, padding=(14, 8))
    s.map("Primary.TButton", background=[("active", COR_ACCENT_ATIVO), ("disabled", COR_BORDA)],
          foreground=[("disabled", COR_TEXTO_MUTED)])
    s.configure("Secondary.TButton", background=COR_BG, foreground=COR_ACCENT,
                font=FONTE_BOTAO, borderwidth=1, padding=(14, 8))
    s.map("Secondary.TButton", background=[("active", COR_BORDA)])
    # Botão com cara de link (ações secundárias dentro de cartões: "abrir log", "remover")
    s.configure("Link.TButton", font=(FONT_FAMILY, 9, "underline"), padding=(4, 0), borderwidth=0,
                background=COR_BG, foreground=COR_ACCENT)
    s.map("Link.TButton", background=[("active", COR_BG)], foreground=[("active", COR_ACCENT_ATIVO)])
    s.configure("LinkCartao.TButton", font=(FONT_FAMILY, 9, "underline"), padding=(4, 0), borderwidth=0,
                background=COR_CARTAO, foreground=COR_ACCENT)
    s.map("LinkCartao.TButton", background=[("active", COR_CARTAO)], foreground=[("active", COR_ACCENT_ATIVO)])

    s.configure("Accent.Horizontal.TProgressbar", troughcolor=COR_BORDA, background=COR_ACCENT, thickness=6)

    # Listas (Treeview) sem moldura 3D, linhas altas, seleção na cor de marca
    s.configure("Lista.Treeview", background=COR_CARTAO, fieldbackground=COR_CARTAO, foreground=COR_TEXTO,
                font=FONTE_CORPO, rowheight=30, borderwidth=0)
    s.configure("Lista.Treeview.Heading", background=COR_BG, foreground=COR_TEXTO_MUTED,
                font=(FONT_FAMILY, 9, "bold"), relief="flat", padding=(8, 6))
    s.map("Lista.Treeview", background=[("selected", COR_ACCENT)], foreground=[("selected", COR_BRANCO)])
    s.map("Lista.Treeview.Heading", background=[("active", COR_BG)])
    s.layout("Lista.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    s.configure("Busca.TEntry", padding=(8, 6))
    # Barra de rolagem fina, sem setas, na cor da borda (a padrão do 'clam' é cinza e grossa)
    s.layout("Fina.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"children": [
        ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})], "sticky": "ns"})])
    s.configure("Fina.Vertical.TScrollbar", troughcolor=COR_CARTAO, background="#C5CFCA",
                bordercolor=COR_CARTAO, lightcolor="#C5CFCA", darkcolor="#C5CFCA", arrowsize=8, width=8)
    s.map("Fina.Vertical.TScrollbar", background=[("active", COR_ACCENT)])


# ============================================================
# VASSOURINHA EM PIXEL ART
# ============================================================
# O emoji 🧹 sai cortado no Tk (no cabeçalho e dentro de botões) — por isso
# uma silhueta branca desenhada pixel a pixel, no estilo do gatinho.
VASSOURA = [
    ".........W",
    "........W.",
    ".......W..",
    "......W...",
    ".....W....",
    "...WWW....",
    "..WWWW....",
    ".WWWWW....",
    "WW.W.W....",
    "W.W.W.....",
]


def icone_vassoura(master, escala: int = 2) -> tk.PhotoImage:
    """Fundo transparente. Guarde a referência (ex.: widget.image = ...): sem
    ela o Tk descarta a imagem e o ícone some."""
    img = tk.PhotoImage(master=master, width=len(VASSOURA[0]), height=len(VASSOURA))
    for y, linha in enumerate(VASSOURA):
        for x, c in enumerate(linha):
            if c == "W":
                img.put(COR_BRANCO, (x, y))
    return img.zoom(escala)


# ============================================================
# PEÇAS DAS TELAS
# ============================================================
def cabecalho(parent: tk.Widget, subtitulo: str, etapa_atual: int | None, erro: bool = False) -> tk.Frame:
    """
    Barra de identidade no topo de cada tela: vassourinha + nome + subtítulo
    e, quando a tela faz parte do fluxo linear, as 4 etapas em "pílulas" com a
    atual destacada. O indicador não é decorativo — mostra em qual etapa real
    o usuário está, o que ajuda a orientar num fluxo que pode levar minutos.

    etapa_atual=None: tela fora da sequência (Erro, Carteira) — sem etapas.
    erro=True (só a tela de Erro) troca a cor do cabeçalho, reforçando que
    algo saiu do fluxo esperado.
    """
    fundo = COR_HEADER_ERRO if erro else COR_HEADER
    header = tk.Frame(parent, bg=fundo, padx=20, pady=12)
    header.pack(fill="x", side="top")
    icone = tk.Label(header, bg=fundo)
    icone.image = icone_vassoura(icone, escala=3)
    icone.config(image=icone.image)
    icone.pack(side="left", padx=(0, 10))
    marca = tk.Frame(header, bg=fundo)
    marca.pack(side="left")
    tk.Label(marca, text="Faxineiro", font=(FONT_FAMILY, 14, "bold"), bg=fundo, fg=COR_BRANCO).pack(anchor="w")
    tk.Label(marca, text=subtitulo, font=FONTE_MUTED, bg=fundo, fg=COR_SUBTITULO).pack(anchor="w")
    if etapa_atual is not None:
        passos = tk.Frame(header, bg=fundo)
        passos.pack(side="right")
        for i, nome in enumerate(ETAPAS):
            atual = i == etapa_atual
            tk.Label(passos, text=f" {i + 1}  {nome} ", font=(FONT_FAMILY, 9, "bold"),
                     bg=COR_ACCENT if atual else fundo, fg=COR_BRANCO if atual else COR_ETAPA_OFF,
                     padx=6, pady=3).pack(side="left", padx=(0 if i == 0 else 4, 0))
    return header


def corpo(parent: tk.Widget) -> tk.Frame:
    """Área de conteúdo abaixo do cabeçalho, com o padding padrão das telas."""
    c = tk.Frame(parent, bg=COR_BG, padx=20, pady=12)
    c.pack(fill="both", expand=True)
    return c


def titulo(parent: tk.Widget, texto: str = "") -> tuple[tk.Label, tk.Label]:
    """Título da tela + linha de contexto logo abaixo (ex.: 'Área: vendas · 12 BIs')."""
    t = tk.Label(parent, text=texto, font=FONTE_TITULO, bg=COR_BG, fg=COR_TEXTO)
    t.pack(anchor="w")
    sub = tk.Label(parent, font=FONTE_MUTED, bg=COR_BG, fg=COR_TEXTO_MUTED, justify="left")
    sub.pack(anchor="w")
    return t, sub


def cartao_numero(parent, rotulo: str, destaque: bool = False) -> tuple[tk.Frame, tk.Label]:
    """Cartão branco com um número grande e o rótulo embaixo. Devolve (cartão, Label do número)."""
    c = tk.Frame(parent, bg=COR_CARTAO, highlightthickness=1,
                 highlightbackground=COR_ACCENT if destaque else COR_BORDA, padx=12, pady=8)
    numero = tk.Label(c, text="—", font=FONTE_NUMERO, bg=COR_CARTAO, fg=COR_ACCENT if destaque else COR_TEXTO)
    numero.pack(anchor="w")
    tk.Label(c, text=rotulo, font=FONTE_ROTULO, bg=COR_CARTAO, fg=COR_TEXTO_MUTED,
             justify="left", wraplength=110).pack(anchor="w")
    return c, numero


def linha_de_cartoes(parent, itens: list[tuple[str, str, bool]]) -> tuple[tk.Frame, dict[str, tk.Label]]:
    """Cartões de número lado a lado, mesma largura. itens: (chave, rótulo, destaque)."""
    linha = tk.Frame(parent, bg=COR_BG)
    numeros = {}
    for i, (chave, rotulo, destaque) in enumerate(itens):
        c, n = cartao_numero(linha, rotulo, destaque)
        c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
        linha.grid_columnconfigure(i, weight=1, uniform="cartoes")
        numeros[chave] = n
    return linha, numeros


class Faixa(tk.Frame):
    """Faixa colorida (ok / atencao / erro). mostrar(tipo, texto, **pack) / esconder()."""

    def __init__(self, parent):
        super().__init__(parent, bg=COR_BG, padx=12, pady=7)
        self.label = tk.Label(self, font=FONTE_CORPO, bg=COR_BG, justify="left", wraplength=540, anchor="w")
        self.label.pack(fill="x")

    def mostrar(self, tipo: str, texto: str, **pack):
        fundo, cor = FAIXAS[tipo]
        self.config(bg=fundo)
        self.label.config(text=texto, bg=fundo, fg=cor)
        self.pack(fill="x", **pack)

    def esconder(self):
        self.pack_forget()


def cartao_secao(parent, titulo_secao: str) -> tuple[tk.Frame, tk.Frame, tk.Label]:
    """Cartão branco com título; devolve (cartão, linha do título — pra pôr ações à direita, Label do título)."""
    c = tk.Frame(parent, bg=COR_CARTAO, highlightthickness=1, highlightbackground=COR_BORDA, padx=12, pady=10)
    topo = tk.Frame(c, bg=COR_CARTAO)
    topo.pack(fill="x", pady=(0, 6))
    lbl = tk.Label(topo, text=titulo_secao, font=FONTE_SECAO, bg=COR_CARTAO, fg=COR_TEXTO)
    lbl.pack(side="left")
    return c, topo, lbl


def tabela(parent, colunas: list[tuple[str, str, int]], altura: int, multipla: bool = False,
           moldura: bool = True) -> tuple[tk.Frame, ttk.Treeview]:
    """Lista em tabela (Treeview) com listras, realce ao passar o mouse e barra fina.
    colunas: (id, título, largura). Devolve (moldura, treeview)."""
    m = tk.Frame(parent, bg=COR_CARTAO, highlightthickness=1 if moldura else 0, highlightbackground=COR_BORDA)
    tv = ttk.Treeview(m, columns=[c[0] for c in colunas], show="headings", style="Lista.Treeview",
                      selectmode="extended" if multipla else "browse", height=altura)
    for cid, titulo_col, larg in colunas:
        tv.heading(cid, text=titulo_col, anchor="w")
        tv.column(cid, anchor="w", width=larg, stretch=True)
    tv.tag_configure("listra", background=COR_LISTRA)
    tv.tag_configure("hover", background=COR_HOVER)
    sb = ttk.Scrollbar(m, orient="vertical", command=tv.yview, style="Fina.Vertical.TScrollbar")
    tv.configure(yscrollcommand=sb.set)
    tv.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=1)
    sb.pack(side="right", fill="y")
    _ativar_hover(tv)
    return m, tv


def _ativar_hover(tv: ttk.Treeview) -> None:
    """Realça a linha sob o mouse (só visual; não mexe na seleção)."""
    estado = {"iid": None}

    def mover(event):
        iid = tv.identify_row(event.y) if event else None
        if iid == estado["iid"]:
            return
        antigo = estado["iid"]
        if antigo and tv.exists(antigo):
            tv.item(antigo, tags=[t for t in tv.item(antigo, "tags") if t != "hover"])
        if iid:
            tv.item(iid, tags=list(tv.item(iid, "tags")) + ["hover"])
        estado["iid"] = iid

    tv.bind("<Motion>", mover)
    tv.bind("<Leave>", lambda e: mover(None))


def tags_listra(i: int, *extras: str) -> list[str]:
    """Tags de uma linha da tabela: listra nas linhas ímpares + extras (ex.: cor do texto)."""
    return [t for t in (*extras, "listra" if i % 2 else "") if t]


class CampoBusca(ttk.Entry):
    """Campo de busca com texto de exemplo ('Buscar…') que some ao clicar.
    ao_mudar() é chamado a cada tecla; termo() devolve o texto digitado (minúsculo)."""

    def __init__(self, parent, exemplo: str, ao_mudar, largura: int = 24):
        self._var = tk.StringVar()
        super().__init__(parent, textvariable=self._var, width=largura, style="Busca.TEntry",
                         font=FONTE_CORPO, foreground=COR_TEXTO_MUTED)
        self._exemplo = exemplo
        self.bind("<FocusIn>", self._foco)
        self.bind("<FocusOut>", lambda e: self._mostrar_exemplo())
        self._mostrar_exemplo()
        self._var.trace_add("write", lambda *_: ao_mudar())

    def termo(self) -> str:
        t = self._var.get().strip()
        return "" if t == self._exemplo else t.casefold()

    def limpar(self):
        self._var.set("")
        self._mostrar_exemplo()

    def _foco(self, _):
        if self._var.get() == self._exemplo:
            self.delete(0, tk.END)
            self.config(foreground=COR_TEXTO)

    def _mostrar_exemplo(self):
        if not self._var.get():
            self.insert(0, self._exemplo)
            self.config(foreground=COR_TEXTO_MUTED)
