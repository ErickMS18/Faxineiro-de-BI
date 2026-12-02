"""
Faxineiro Automatizado de BI — interface gráfica (Tkinter).

Fluxo entre as telas:
Selecionar área -> Selecionar modelo -> Processando -> Resultado -> (Exceções)
       |                                     |
       v                                     v
    Carteira                               Erro

discovery.py (Telas 1 e 2), audit_runner.py (Tela 3) e portfolio.py
(Carteira) já estão plugados de verdade. A aparência (paleta, cabeçalho,
cartões, listas) vem de visual.py; o gatinho das telas de espera, de
gato_pixel.py.

BUILD EXE (sempre a partir da raiz do projeto):
python -m PyInstaller --onefile --windowed --name Faxineiro --paths=src --clean src\\gui\\app.py
"""

import contextlib
import io
import queue
import os
import subprocess
import sys
import threading
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, ttk

# src/gui/app.py -> parents[1] é src/, onde discovery.py e audit_runner.py moram.
# ÚNICO sys.path.append do projeto: este é o ponto de entrada, e os demais
# módulos importam uns aos outros a partir de src/ (no .exe, o PyInstaller
# resolve isso pelo --paths=src do build).
sys.path.append(str(Path(__file__).resolve().parents[1]))
from discovery import ModelInfo, list_areas, list_models_in_area, validate_clones_root
from user_config import get_clones_root, is_default_clones_root, set_clones_root
from audit_runner import run_audit, AuditResult
from portfolio import run_portfolio
from exceptions_handler import load_exceptions, save_exceptions
from project_paths import exceptions_file_for
from severity import is_auto_date_table

from visual import (
    COR_BG, COR_TEXTO, COR_TEXTO_MUTED, COR_AVISO, COR_CARTAO,
    FONTE_CORPO, FONTE_MUTED, FONTE_SECAO, FONTE_ROTULO,
    configurar_estilo, cabecalho, corpo, titulo, linha_de_cartoes, Faixa, cartao_secao,
    tabela, tags_listra, CampoBusca, icone_vassoura,
)
from gato_pixel import GatoVarrendo, Rodizio


# Tamanho padrão da janela, calibrado pras telas do fluxo principal
# (cabem confortavelmente nesse tamanho). A TelaExcecoes (três cartões com
# listas e campos) e a TelaCarteira (lista de todos os BIs) precisam de mais
# espaço — em vez de aumentar a janela pra todo mundo (o que deixava as telas
# simples com espaço vazio sobrando, ruim visualmente), o tamanho muda
# dinamicamente só quando essas telas abrem. Valores medidos rodando as
# telas de verdade (não chute), com margem de folga.
GEOMETRIA_PADRAO = "620x460"
MINSIZE_PADRAO = (560, 400)
GEOMETRIA_EXCECOES = "720x585"
MINSIZE_EXCECOES = (615, 465)

SUBTITULO = "Auditoria de modelos Power BI"

# Gatinho das telas de espera: Processando e Carteira puxam da mesma fila,
# então cada processamento mostra o próximo gato.
RODIZIO_GATOS = Rodizio()


def _abrir_arquivo(caminho: Path) -> str | None:
    """
    Abre um arquivo com o programa padrão do sistema. Retorna None em caso
    de sucesso, ou uma mensagem de erro amigável em caso de falha — quem
    chama decide onde mostrar essa mensagem, essa função não toca em UI.

    subprocess.Popen (não .run) nos ramos de Mac/Linux de propósito: .run()
    espera o processo filho terminar antes de devolver o controle — se o
    programa aberto (um editor de texto, por exemplo) não retornar sozinho,
    a GUI trava esperando. Popen só dispara e segue. Não afeta o Windows,
    que já usa os.startfile (sempre não-bloqueante), mas é um bug real nos
    outros dois ramos, então corrigido aqui também.
    """
    try:
        if sys.platform == "win32":
            os.startfile(caminho)  # ambiente de produção (Windows) — não-bloqueante
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(caminho)])
        else:
            subprocess.Popen(["xdg-open", str(caminho)])
        return None
    except OSError as e:
        return f"Salvo em {caminho}, mas não consegui abrir automaticamente: {e}"


def _texto_curto(texto: str, limite: int = 300) -> str:
    """Corta mensagens longas: as telas não têm scroll, e um texto grande
    empurrava os botões pra fora da janela (usuário ficava preso)."""
    return texto if len(texto) <= limite else texto[:limite].rstrip() + "… (mensagem cortada)"


def _caminho_curto(caminho: Path, limite: int = 58) -> str:
    """Caminho longo com '…' no meio (o começo e a pasta final são o que o analista reconhece)."""
    texto = str(caminho)
    if len(texto) <= limite:
        return texto
    metade = (limite - 1) // 2
    return texto[:metade] + "…" + texto[-metade:]


def _milhar(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _rodape(parent) -> tk.Frame:
    """Faixa de botões no pé da tela. Empacotada ANTES do conteúdo (side=bottom):
    assim as listas ocupam só o espaço que sobra e nunca esmagam os botões."""
    f = tk.Frame(parent, bg=COR_BG)
    f.pack(side="bottom", fill="x", pady=(10, 0))
    return f


class AppState:
    """Estado compartilhado entre as telas durante a navegação."""

    def __init__(self):
        # Pasta dos clones em uso (lembrada em config/faxineiro.json). A tela 1
        # relê a cada exibição; Modelo e Carteira usam esta mesma, pra todas as
        # telas da sessão olharem pro mesmo lugar.
        self.pasta_clones: Path = get_clones_root()
        self.area_selecionada: str | None = None
        self.modelo_selecionado: ModelInfo | None = None
        self.resultado: AuditResult | None = None  # preenchido após o processamento
        self.mensagem_erro: str | None = None
        # Pra onde "Tentar novamente" volta — depende de onde o erro
        # aconteceu (falha listando área != falha processando modelo).
        self.tela_retorno_erro: type = TelaSelecionarModelo


class FaxineiroApp(tk.Tk):
    """Janela principal — controla qual tela está visível e o estado compartilhado."""

    def __init__(self):
        super().__init__()
        self.title("Faxineiro Automatizado de BI")
        self.geometry(GEOMETRIA_PADRAO)
        self.minsize(*MINSIZE_PADRAO)
        self.configure(bg=COR_BG)
        configurar_estilo(self)

        self.state_dados = AppState()
        self.tela_atual: type | None = None  # o gatinho só anima enquanto a tela dele é a visível

        container = tk.Frame(self, bg=COR_BG)
        container.pack(fill="both", expand=True)
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)

        self.frames: dict[type, tk.Frame] = {}
        for TelaCls in (
            TelaSelecionarArea,
            TelaSelecionarModelo,
            TelaProcessando,
            TelaResultado,
            TelaExcecoes,
            TelaErro,
            TelaCarteira,
        ):
            frame = TelaCls(container, self)
            self.frames[TelaCls] = frame
            frame.grid(row=0, column=0, sticky="nsew")

        self.show_frame(TelaSelecionarArea)

    def show_frame(self, tela_cls: type):
        """Traz a tela pedida pra frente e dispara seu on_show(), se existir.

        Ajusta o tamanho da janela conforme a tela: Exceções e Carteira
        precisam de mais espaço que as outras (ver GEOMETRIA_EXCECOES); todas
        as demais usam o tamanho padrão. Isso evita janela pequena demais
        cortando essas telas, ou janela grande demais deixando as telas mais
        simples com espaço vazio sobrando.
        """
        if tela_cls in (TelaExcecoes, TelaCarteira):
            self.geometry(GEOMETRIA_EXCECOES)
            self.minsize(*MINSIZE_EXCECOES)
        else:
            self.geometry(GEOMETRIA_PADRAO)
            self.minsize(*MINSIZE_PADRAO)

        self.tela_atual = tela_cls
        frame = self.frames[tela_cls]
        frame.tkraise()
        if hasattr(frame, "on_show"):
            frame.on_show()


class TelaSelecionarArea(tk.Frame):
    """Tela 1 — escolhe a área (subpasta da pasta dos clones; padrão
    Documents/GitHub). Lista com busca e o nº de BIs de cada área; áreas sem
    BI vão pro fim, apagadas, e não avançam. Logo abaixo do título, a pasta
    dos clones em uso, com "Procurar outra pasta…" e "Voltar ao padrão"."""

    def __init__(self, parent, controller: FaxineiroApp):
        super().__init__(parent, bg=COR_BG)
        self.controller = controller
        cabecalho(self, SUBTITULO, etapa_atual=0)
        c = corpo(self)

        topo = tk.Frame(c, bg=COR_BG)
        topo.pack(fill="x")
        textos = tk.Frame(topo, bg=COR_BG)
        textos.pack(side="left", fill="x", expand=True)
        _, self.label_contagem = titulo(textos, "Escolha a área")
        self.busca = CampoBusca(topo, "Buscar área…", self._filtrar)
        self.busca.pack(side="right", pady=(6, 0))

        # Pasta dos clones: caminho + ações em forma de link (discretas — a
        # maioria dos analistas nunca vai trocar).
        linha_pasta = tk.Frame(c, bg=COR_BG)
        linha_pasta.pack(fill="x", pady=(4, 0))
        self.label_pasta = tk.Label(linha_pasta, font=FONTE_MUTED, bg=COR_BG, fg=COR_TEXTO_MUTED, anchor="w")
        self.label_pasta.pack(side="left")
        self.botao_padrao = ttk.Button(linha_pasta, text="Voltar ao padrão", style="Link.TButton",
                                       command=self._voltar_ao_padrao)
        self.botao_procurar = ttk.Button(linha_pasta, text="Procurar outra pasta…", style="Link.TButton",
                                         command=self._procurar_pasta)
        self.botao_procurar.pack(side="right")

        botoes = _rodape(c)
        self.botao_carteira = ttk.Button(botoes, text="📊  Visão da carteira", style="Secondary.TButton",
                                         command=lambda: controller.show_frame(TelaCarteira))
        self.botao_carteira.pack(side="left")
        self.botao_avancar = ttk.Button(botoes, text="Avançar  →", style="Primary.TButton", command=self._avancar)
        self.botao_avancar.pack(side="right")
        self.label_vazio = tk.Label(c, font=FONTE_MUTED, bg=COR_BG, fg=COR_TEXTO_MUTED, justify="left", wraplength=560)
        self.label_vazio.pack(side="bottom", anchor="w")

        self.faixa = Faixa(c)  # pasta inválida (escolhida agora ou salva que sumiu)

        self.moldura_lista, self.lista = tabela(c, [("area", "ÁREA", 400), ("bis", "BIs", 110)], altura=7)
        self.lista.column("bis", anchor="e", stretch=False)
        self.lista.heading("bis", anchor="e")
        self.lista.tag_configure("vazia", foreground="#A3AEA8")
        self.moldura_lista.pack(fill="both", expand=True, pady=(10, 0))
        self.lista.bind("<Double-1>", lambda e: self._avancar())
        self.lista.bind("<Return>", lambda e: self._avancar())
        self.lista.bind("<<TreeviewSelect>>", lambda e: self._atualizar_botao())

        self._areas: dict[str, int] = {}  # área -> nº de BIs

    def _mostrar_faixa(self, texto: str):
        # before=: a faixa entra entre a linha da pasta e a lista (não embaixo da lista)
        self.faixa.mostrar("atencao", _texto_curto(texto, 260), pady=(8, 0), before=self.moldura_lista)

    def on_show(self):
        estado = self.controller.state_dados
        estado.pasta_clones = pasta = get_clones_root()
        self.label_pasta.config(text=f"📂  {_caminho_curto(pasta)}")
        if is_default_clones_root():
            self.botao_padrao.pack_forget()
        else:
            self.botao_padrao.pack(side="right", before=self.botao_procurar, padx=(8, 0))

        problema = validate_clones_root(pasta)
        areas: list[str] = []
        if problema is None:
            try:
                areas = list_areas(pasta)
            except OSError as e:  # pasta some/perde acesso entre a validação e a leitura
                problema = f"Não foi possível ler a pasta {pasta}: {e}"

        if problema:
            # Pasta salva que não serve mais (ex: movida): fica na tela 1, com
            # "Voltar ao padrão"/"Procurar" à mão — antes isso ia pra TelaErro.
            self._mostrar_faixa(problema)
            self._areas = {}
            self.label_contagem.config(text="Nenhuma área para mostrar")
        else:
            self.faixa.esconder()
            # Contar os BIs de todas as áreas é só ler nomes de arquivo (~0,1 s nos
            # 107 BIs). O aviso de .pbip órfão que list_models_in_area imprime não
            # tem onde aparecer na GUI — descartado aqui como sempre foi.
            with contextlib.redirect_stdout(io.StringIO()):
                self._areas = {a: len(list_models_in_area(a, pasta)) for a in areas}
            com_bi = sum(1 for n in self._areas.values() if n)
            self.label_contagem.config(
                text=f"{com_bi} áreas com BIs · {sum(self._areas.values())} BIs encontrados")
        self.botao_carteira.config(state="disabled" if problema else "normal")
        self._filtrar()

    def _procurar_pasta(self):
        atual = self.controller.state_dados.pasta_clones
        escolhida = filedialog.askdirectory(
            parent=self, title="Escolha a pasta onde estão os clones dos BIs (as pastas das áreas)",
            initialdir=str(atual if atual.is_dir() else Path.home()), mustexist=True)
        if not escolhida:  # cancelou
            return
        escolhida = Path(escolhida)
        problema = validate_clones_root(escolhida)
        if problema:
            # Não grava: a pasta que estava em uso continua valendo.
            self._mostrar_faixa(f"Pasta não usada. {problema}")
            return
        set_clones_root(escolhida)
        self.busca.limpar()
        self.on_show()

    def _voltar_ao_padrao(self):
        set_clones_root(None)
        self.busca.limpar()
        self.on_show()

    def _filtrar(self):
        termo = self.busca.termo()
        self.lista.delete(*self.lista.get_children())
        visiveis = sorted((a for a in self._areas if termo in a.casefold()),
                          key=lambda a: (self._areas[a] == 0, a))  # sem BI vão pro fim
        for i, area in enumerate(visiveis):
            n = self._areas[area]
            rotulo = (f"{n} BI{'s' if n != 1 else ''}") if n else "nenhum BI"
            self.lista.insert("", "end", iid=area, values=(f"📁  {area}", rotulo),
                              tags=tags_listra(i, "" if n else "vazia"))
        if not self._areas:
            self.label_vazio.config(text="")  # o motivo já está na faixa acima
        else:
            self.label_vazio.config(text="" if visiveis else "Nenhuma área com esse nome.")
        self._atualizar_botao()

    def _selecionada(self) -> str | None:
        sel = self.lista.selection()
        return sel[0] if sel else None

    def _atualizar_botao(self):
        area = self._selecionada()
        self.botao_avancar.config(state="normal" if area and self._areas.get(area) else "disabled")

    def _avancar(self):
        area = self._selecionada()
        if not area or not self._areas.get(area):
            return
        self.controller.state_dados.area_selecionada = area
        self.controller.show_frame(TelaSelecionarModelo)


class TelaSelecionarModelo(tk.Frame):
    """Tela 2 — escolhe o modelo (.pbip) dentro da área escolhida. Mesmo padrão
    da tela 1, com a quantidade de exceções já cadastradas em cada modelo."""

    def __init__(self, parent, controller: FaxineiroApp):
        super().__init__(parent, bg=COR_BG)
        self.controller = controller
        cabecalho(self, SUBTITULO, etapa_atual=1)
        c = corpo(self)

        topo = tk.Frame(c, bg=COR_BG)
        topo.pack(fill="x")
        textos = tk.Frame(topo, bg=COR_BG)
        textos.pack(side="left", fill="x", expand=True)
        _, self.label_area = titulo(textos, "Escolha o modelo")
        self.busca = CampoBusca(topo, "Buscar modelo…", self._filtrar)
        self.busca.pack(side="right", pady=(6, 0))

        botoes = _rodape(c)
        ttk.Button(botoes, text="←  Voltar", style="Secondary.TButton",
                   command=lambda: controller.show_frame(TelaSelecionarArea)).pack(side="left")
        self.botao_rodar = ttk.Button(botoes, text="Rodar auditoria  →", style="Primary.TButton", command=self._rodar)
        self.botao_rodar.pack(side="right")
        self.aviso = tk.Label(c, font=FONTE_MUTED, bg=COR_BG, fg=COR_AVISO, justify="left", wraplength=560)
        self.aviso.pack(side="bottom", anchor="w")

        m, self.lista = tabela(c, [("modelo", "MODELO", 400), ("exc", "EXCEÇÕES", 110)], altura=7)
        self.lista.column("exc", anchor="e", stretch=False)
        self.lista.heading("exc", anchor="e")
        m.pack(fill="both", expand=True, pady=(12, 0))
        self.lista.bind("<Double-1>", lambda e: self._rodar())
        self.lista.bind("<Return>", lambda e: self._rodar())
        self.lista.bind("<<TreeviewSelect>>", lambda e: self._atualizar_botao())

        self._models: dict[str, ModelInfo] = {}
        self._excecoes: dict[str, int | None] = {}

    def on_show(self):
        area = self.controller.state_dados.area_selecionada
        self.aviso.config(text="")
        self.busca.limpar()
        try:
            # .pbip órfão sem .SemanticModel já vem pulado por list_models_in_area
            # (o print de aviso dela não tem onde aparecer na GUI — descartado).
            with contextlib.redirect_stdout(io.StringIO()):
                modelos = list_models_in_area(area, self.controller.state_dados.pasta_clones)
        except FileNotFoundError as e:
            estado = self.controller.state_dados
            estado.mensagem_erro = str(e)
            estado.tela_retorno_erro = TelaSelecionarArea
            self.controller.show_frame(TelaErro)
            return
        self._models = {m.name: m for m in modelos}
        self._excecoes = {}
        for m in modelos:
            try:
                self._excecoes[m.name] = len(load_exceptions(exceptions_file_for(m.name)))
            except ValueError:  # YAML ilegível: a auditoria interrompe e explica; aqui só sinaliza
                self._excecoes[m.name] = None
        n = len(modelos)
        self.label_area.config(text=f"Área: {area} · {n} BI{'s' if n != 1 else ''}")
        if not modelos:
            self.aviso.config(text=f"Nenhum modelo válido encontrado em '{area}'. Volte e escolha outra área.")
        self._filtrar()

    def _filtrar(self):
        termo = self.busca.termo()
        self.lista.delete(*self.lista.get_children())
        nomes = sorted((n for n in self._models if termo in n.casefold()), key=str.casefold)
        for i, nome in enumerate(nomes):
            exc = self._excecoes.get(nome)
            txt = "arquivo ilegível" if exc is None else (f"{exc} cadastrada{'s' if exc != 1 else ''}" if exc else "—")
            self.lista.insert("", "end", iid=nome, values=(f"📊  {nome}", txt), tags=tags_listra(i))
        if self._models:
            self.aviso.config(text="" if nomes else "Nenhum modelo com esse nome.")
        self._atualizar_botao()

    def _selecionado(self) -> ModelInfo | None:
        sel = self.lista.selection()
        return self._models.get(sel[0]) if sel else None

    def _atualizar_botao(self):
        self.botao_rodar.config(state="normal" if self._selecionado() else "disabled")

    def _rodar(self):
        modelo = self._selecionado()
        if modelo is None:
            return
        self.controller.state_dados.modelo_selecionado = modelo
        self.controller.show_frame(TelaProcessando)


class TelaProcessando(tk.Frame):
    """
    Tela 3 — roda a auditoria em thread separada (com o gatinho varrendo).

    Regra que não pode ser quebrada: Tkinter não é thread-safe. Só a thread
    principal (a do mainloop) pode tocar em widgets. A thread de trabalho
    (_trabalho_pesado) nunca chama métodos de widget nem show_frame
    diretamente — ela só põe o resultado numa queue.Queue, que é
    thread-safe. Quem lê a fila e atualiza a UI é sempre a thread principal,
    via self.after() checando a fila periodicamente (_checar_fila).
    """

    INTERVALO_POLL_MS = 100

    def __init__(self, parent, controller: FaxineiroApp):
        super().__init__(parent, bg=COR_BG)
        self.controller = controller
        self._fila: queue.Queue | None = None

        cabecalho(self, SUBTITULO, etapa_atual=2)
        c = corpo(self)
        _, self.label_status = titulo(c, "Processando")
        self.label_status.config(font=FONTE_CORPO)
        self.gato = GatoVarrendo(c, COR_BG, ativo=lambda: controller.tela_atual is TelaProcessando)
        self.gato.pack(pady=(18, 0))
        self.progress = ttk.Progressbar(c, mode="indeterminate", style="Accent.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(16, 0))

    def on_show(self):
        m = self.controller.state_dados.modelo_selecionado
        self.label_status.config(text=f"Auditando {m.name} · {m.area}\n"
                                      "Lendo o modelo, montando o relatório e a cópia limpa…")
        self.gato.usar(RODIZIO_GATOS.proximo())
        self.gato.iniciar()
        self.progress.start(12)
        self._fila = queue.Queue()

        thread = threading.Thread(
            target=self._trabalho_pesado,
            args=(m, self._fila),
            daemon=True,  # não impede o app de fechar se a thread ainda estiver rodando
        )
        thread.start()
        self.after(self.INTERVALO_POLL_MS, self._checar_fila)

    @staticmethod
    def _trabalho_pesado(modelo_info: "ModelInfo", saida: "queue.Queue"):
        """
        Roda na thread separada. NUNCA toca em widgets nem chama
        show_frame diretamente aqui dentro — só escreve na fila.

        Qualquer exceção é capturada e mandada pra fila como erro, em vez
        de vazar: uma exceção não tratada numa thread secundária não
        propaga pra thread principal — ela mata a thread em silêncio e a
        UI ficaria travada pra sempre na tela de Processando, esperando um
        resultado que nunca chegaria.
        """
        # O AuditResult vai inteiro pra fila (inclusive a cópia limpa, que roda
        # dentro do run_audit; uma falha nela vem como clean_error, sem
        # derrubar a auditoria).
        try:
            saida.put(("ok", run_audit(modelo_info)))
        except Exception as e:
            saida.put(("erro", str(e)))

    def _checar_fila(self):
        """Roda na thread principal — única thread com permissão de tocar na UI."""
        try:
            status, dado = self._fila.get_nowait()
        except queue.Empty:
            self.after(self.INTERVALO_POLL_MS, self._checar_fila)
            return

        self.progress.stop()
        estado = self.controller.state_dados

        if status == "ok":
            estado.resultado = dado
            self.controller.show_frame(TelaResultado)
        else:
            estado.mensagem_erro = f"Falha ao processar o modelo: {dado}"
            # Falha ao processar volta pra escolha do modelo — explícito aqui
            # porque um erro anterior (ex: listando áreas) pode ter deixado
            # outro destino gravado no estado.
            estado.tela_retorno_erro = TelaSelecionarModelo
            self.controller.show_frame(TelaErro)


class TelaResultado(tk.Frame):
    """Tela 4 — cartões com os números, faixas de destaque (Auto Date/Time, falha
    da cópia) e acesso ao relatório, à cópia limpa e ao log."""

    def __init__(self, parent, controller: FaxineiroApp):
        super().__init__(parent, bg=COR_BG)
        self.controller = controller
        self._r: AuditResult | None = None
        cabecalho(self, SUBTITULO, etapa_atual=3)
        c = corpo(self)
        _, self.label_modelo = titulo(c, "Resultado")

        # Dois grupos de botões, cada um empilhado e com botões da mesma
        # largura: à esquerda a navegação (secundários, brancos), à direita
        # abrir o que a auditoria gerou (primários, verdes). Grade de 2 linhas
        # com sticky="nsew": os estilos Primary/Secondary têm alturas
        # levemente diferentes, e assim cada linha fica alinhada dos dois lados.
        botoes = _rodape(c)
        botoes.grid_columnconfigure(1, weight=1)  # coluna do meio empurra os grupos pras bordas
        ttk.Button(botoes, text="Auditar outro modelo", style="Secondary.TButton",
                   command=self._auditar_outro).grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        ttk.Button(botoes, text="Gerenciar exceções", style="Secondary.TButton",
                   command=lambda: controller.show_frame(TelaExcecoes)).grid(row=1, column=0, sticky="nsew")
        ttk.Button(botoes, text="📄  Abrir relatório", style="Primary.TButton",
                   command=lambda: self._abrir(self._r.xlsx_path)).grid(row=0, column=2, sticky="nsew", pady=(0, 8))
        self._icone_vassoura = icone_vassoura(self)  # referência guardada (senão o Tk descarta a imagem)
        self.botao_limpo = ttk.Button(botoes, text="  Abrir modelo limpo", image=self._icone_vassoura,
                                      compound="left", style="Primary.TButton",
                                      command=lambda: self._abrir(self._r.clean_result.output_dir))
        # Não entra na grade aqui — só aparece quando a cópia limpa foi gerada (on_show).

        linha, self.numeros = linha_de_cartoes(c, [
            ("total", "colunas analisadas", False),
            ("nao_usadas", "não utilizadas", False),
            ("removidas", "removidas na cópia limpa", True),
            ("mantidas", "mantidas por segurança", False),
        ])
        linha.pack(fill="x", pady=(10, 0))
        self.faixa_auto = Faixa(c)
        self.faixa_erro = Faixa(c)
        self._linha_avisos = tk.Frame(c, bg=COR_BG)
        self._linha_avisos.pack(fill="x", pady=(6, 0))
        self.label_avisos = tk.Label(self._linha_avisos, font=FONTE_MUTED, bg=COR_BG, fg=COR_AVISO)
        self.label_avisos.pack(side="left")
        self.botao_log = ttk.Button(self._linha_avisos, text="abrir log", style="Link.TButton",
                                    command=lambda: self._abrir(self._r.log_path))
        # "abrir log" só aparece quando há log (on_show).

    def on_show(self):
        estado = self.controller.state_dados
        r = self._r = estado.resultado  # sempre preenchido: esta tela só abre depois de uma auditoria ok
        m = estado.modelo_selecionado
        self.label_modelo.config(text=f"Modelo: {m.name} · {m.area}" if m else "")
        limpeza = r.clean_result
        self.numeros["total"].config(text=_milhar(r.total_colunas))
        self.numeros["nao_usadas"].config(text=_milhar(r.nao_usadas))
        self.numeros["removidas"].config(text=_milhar(len(limpeza.removed)) if limpeza else "—")
        self.numeros["mantidas"].config(text=_milhar(limpeza.kept_safety) if limpeza else "—")

        self.faixa_auto.esconder()
        self.faixa_erro.esconder()
        w = r.auto_date_warning
        if w is not None and w.has_findings:
            # Auto Date/Time em destaque próprio: é lixo de verdade, só que sai
            # desligando o recurso no Desktop. Somado às "mantidas por
            # segurança", fazia o modelo parecer quase sem lixo.
            colunas = f" ({_milhar(limpeza.kept_auto_date)} colunas)" if limpeza and limpeza.kept_auto_date else ""
            if w.can_disable:
                self.faixa_auto.mostrar("ok", f"📅  Auto Date/Time{colunas}: pode desligar — nada neste BI usa a "
                                              "hierarquia automática.", pady=(10, 0), before=self._linha_avisos)
            else:
                self.faixa_auto.mostrar("atencao", f"📅  Auto Date/Time{colunas}: desligar agora quebra "
                                                   f"{len(w.dependencies)} uso(s) — a lista está no relatório.",
                                        pady=(10, 0), before=self._linha_avisos)
        if r.clean_error:  # no máximo 2-3 linhas; o erro completo fica no log
            self.faixa_erro.mostrar("erro", f"⚠  Cópia limpa não gerada: {_texto_curto(r.clean_error, 140)}",
                                    pady=(8, 0), before=self._linha_avisos)

        if limpeza is not None:
            self.botao_limpo.grid(row=1, column=2, sticky="nsew")
        else:
            self.botao_limpo.grid_remove()
        self.label_avisos.config(text=f"⚠ {len(r.avisos)} aviso(s) durante o processamento" if r.avisos else "")
        if r.log_path:
            self.botao_log.pack(side="left", padx=(4, 0))
        else:
            self.botao_log.pack_forget()

    def _abrir(self, caminho: Path | None):
        if not caminho:
            return
        erro = _abrir_arquivo(caminho)
        if erro:
            self.label_avisos.config(text=_texto_curto(erro, 120))

    def _auditar_outro(self):
        self.controller.state_dados = AppState()
        self.controller.show_frame(TelaSelecionarArea)


class TelaExcecoes(tk.Frame):
    """
    Tela satélite da TelaResultado — gerencia o arquivo de exceções
    (allowlist) do modelo que acabou de ser auditado. É a única forma de
    cadastrar exceções: o YAML não é editado à mão. Três cartões: já
    cadastradas / colunas não utilizadas (com busca) / tabela inteira.

    Cada ação (adicionar, remover) escreve no disco imediatamente via
    save_exceptions() — não fica nada "pendente" em memória esperando um
    botão de salvar geral. Isso evita perder edição se a tela for fechada
    no meio do processo, e mantém a lista "já cadastradas" sempre
    reproduzindo o que está de fato no arquivo.

    "Rodar auditoria novamente" não precisa saber nada sobre o que mudou
    no YAML — run_audit() já relê o arquivo de exceções do zero a cada
    chamada, então basta reaproveitar TelaProcessando como está.
    """

    def __init__(self, parent, controller: FaxineiroApp):
        super().__init__(parent, bg=COR_BG)
        self.controller = controller
        self._exceptions_file: Path | None = None
        self._exceptions_atuais: list[dict] = []  # iid da tabela "cadastradas" = índice aqui
        self._candidatas: list = []               # iid da tabela de colunas = índice aqui

        cabecalho(self, SUBTITULO, etapa_atual=3)

        # --- Rolagem da página inteira (Canvas + Scrollbar) ---
        self.canvas = tk.Canvas(self, bg=COR_BG, highlightthickness=0, bd=0)
        scroll_pagina = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="Fina.Vertical.TScrollbar")
        c = tk.Frame(self.canvas, bg=COR_BG, padx=20, pady=12)
        c.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        janela = self.canvas.create_window((0, 0), window=c, anchor="nw")
        # Ajusta a largura do conteúdo dinamicamente ao redimensionar a janela
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfig(janela, width=e.width))
        self.canvas.configure(yscrollcommand=scroll_pagina.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scroll_pagina.pack(side="right", fill="y")
        # O bind da roda do mouse NÃO é feito aqui: bind_all é global à
        # aplicação, e como todas as telas são criadas na abertura do app,
        # fazer o bind no __init__ deixava o scroll desta tela reagindo à
        # roda em qualquer outra tela. Ver on_show() / _sair().

        _, self.label_contexto = titulo(c, "Gerenciar exceções")
        self.faixa_status = Faixa(c)

        # 1. Já cadastradas
        c1, topo1, self.titulo_cad = cartao_secao(c, "Já cadastradas")
        c1.pack(fill="x", pady=(10, 0))
        self._primeiro_cartao = c1
        self.botao_remover = ttk.Button(topo1, text="Remover selecionada(s)", style="LinkCartao.TButton",
                                        command=self._remover_selecionadas)
        self._moldura_cad, self.tv_cad = tabela(c1, [("tabela", "TABELA", 170), ("coluna", "COLUNA", 170),
                                                     ("motivo", "MOTIVO", 200)], altura=4, multipla=True)
        self._vazio_cad = tk.Label(c1, text="Nenhuma exceção cadastrada neste modelo.", font=FONTE_MUTED,
                                   bg=COR_CARTAO, fg=COR_TEXTO_MUTED)

        # 2. Colunas não utilizadas — marcar como exceção
        c2, topo2, self.titulo_col = cartao_secao(c, "Colunas não utilizadas")
        c2.pack(fill="x", pady=(10, 0))
        self.busca = CampoBusca(topo2, "Buscar tabela ou coluna…", self._filtrar_colunas, largura=26)
        self.busca.pack(side="right")
        m2, self.tv_col = tabela(c2, [("tabela", "TABELA", 260), ("coluna", "COLUNA", 280)], altura=5, multipla=True)
        m2.pack(fill="x")
        linha2 = tk.Frame(c2, bg=COR_CARTAO)
        linha2.pack(fill="x", pady=(8, 0))
        tk.Label(linha2, text="Motivo:", font=FONTE_MUTED, bg=COR_CARTAO, fg=COR_TEXTO_MUTED).pack(side="left")
        self.entry_motivo_colunas = ttk.Entry(linha2, font=FONTE_CORPO)
        self.entry_motivo_colunas.pack(side="left", fill="x", expand=True, padx=(6, 8))
        ttk.Button(linha2, text="Adicionar exceção", style="Secondary.TButton",
                   command=self._adicionar_colunas_selecionadas).pack(side="left")

        # 3. Tabela inteira
        c3, _, _ = cartao_secao(c, "Excecionar uma tabela inteira")
        c3.pack(fill="x", pady=(10, 0))
        linha3 = tk.Frame(c3, bg=COR_CARTAO)
        linha3.pack(fill="x")
        self.combo_tabela = ttk.Combobox(linha3, state="readonly", width=30, font=FONTE_CORPO)
        self.combo_tabela.pack(side="left")
        tk.Label(linha3, text="Motivo:", font=FONTE_MUTED, bg=COR_CARTAO, fg=COR_TEXTO_MUTED).pack(side="left", padx=(12, 0))
        self.entry_motivo_tabela = ttk.Entry(linha3, font=FONTE_CORPO)
        self.entry_motivo_tabela.pack(side="left", fill="x", expand=True, padx=(6, 8))
        ttk.Button(linha3, text="Excecionar tabela", style="Secondary.TButton",
                   command=self._excecionar_tabela_inteira).pack(side="left")

        botoes = tk.Frame(c, bg=COR_BG)
        botoes.pack(fill="x", pady=(14, 0))
        ttk.Button(botoes, text="←  Voltar", style="Secondary.TButton", command=self._voltar).pack(side="left")
        ttk.Button(botoes, text="Rodar auditoria novamente  →", style="Primary.TButton",
                   command=self._rodar_novamente).pack(side="right")

    def _on_mousewheel(self, event):
        """Rola a página inteira com a roda do mouse — exceto sobre uma lista, que rola sozinha."""
        if isinstance(self.winfo_containing(event.x_root, event.y_root), ttk.Treeview):
            return
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def on_show(self):
        self.bind_all("<MouseWheel>", self._on_mousewheel)
        estado = self.controller.state_dados
        resultado = estado.resultado
        m = estado.modelo_selecionado
        self.label_contexto.config(text=f"Modelo: {m.name} · {m.area}" if m else "")
        self.faixa_status.esconder()
        self.entry_motivo_colunas.delete(0, tk.END)
        self.entry_motivo_tabela.delete(0, tk.END)
        self.busca.limpar()
        if resultado is None:
            self._status("erro", "Nenhum resultado de auditoria disponível — rode uma auditoria primeiro.")
            return
        self._exceptions_file = resultado.exceptions_file
        self._recarregar_tudo(resultado.verdicts)

    def _status(self, tipo: str, texto: str):
        self.faixa_status.mostrar(tipo, texto, pady=(8, 0), before=self._primeiro_cartao)

    def _recarregar_tudo(self, verdicts):
        self._exceptions_atuais = load_exceptions(self._exceptions_file)
        self.tv_cad.delete(*self.tv_cad.get_children())
        for i, exc in enumerate(self._exceptions_atuais):
            coluna = "(tabela inteira)" if exc.get("column") == "*" else exc.get("column", "?")
            self.tv_cad.insert("", "end", iid=str(i), values=(exc.get("table", "?"), coluna, exc.get("reason", "")),
                               tags=tags_listra(i))
        self.titulo_cad.config(text=f"Já cadastradas ({len(self._exceptions_atuais)})")
        if self._exceptions_atuais:  # tabela só quando há o que mostrar
            self._vazio_cad.pack_forget()
            self._moldura_cad.pack(fill="x")
            self.botao_remover.pack(side="right")
        else:
            self._moldura_cad.pack_forget()
            self.botao_remover.pack_forget()
            self._vazio_cad.pack(anchor="w")

        # Colunas de Auto Date/Time ficam de fora: exceção nelas não muda nada
        # (a limpeza nunca as remove; saem desligando o recurso no Desktop).
        self._candidatas = sorted(
            (v for v in verdicts if v.is_flagged and not is_auto_date_table(v.table)),
            key=lambda v: (v.table, v.column),
        )
        tabelas = sorted({v.table for v in self._candidatas})
        self.combo_tabela.config(values=tabelas)
        if tabelas and self.combo_tabela.get() not in tabelas:
            self.combo_tabela.current(0)
        self._filtrar_colunas()

    def _filtrar_colunas(self):
        termo = self.busca.termo()
        self.tv_col.delete(*self.tv_col.get_children())
        visiveis = [(i, v) for i, v in enumerate(self._candidatas)
                    if termo in v.table.casefold() or termo in v.column.casefold()]
        for n, (i, v) in enumerate(visiveis):
            self.tv_col.insert("", "end", iid=str(i), values=(v.table, v.column), tags=tags_listra(n))
        total = len(self._candidatas)
        self.titulo_col.config(text=f"Colunas não utilizadas ({total})" if len(visiveis) == total
                               else f"Colunas não utilizadas ({len(visiveis)} de {total})")

    def _recarregar_apos_gravar(self):
        self._recarregar_tudo(self.controller.state_dados.resultado.verdicts)

    def _adicionar_colunas_selecionadas(self):
        selecao = self.tv_col.selection()
        motivo = self.entry_motivo_colunas.get().strip()
        if not selecao:
            self._status("atencao", "Selecione ao menos uma coluna na lista.")
            return
        if not motivo:
            self._status("atencao", "Escreva um motivo antes de adicionar.")
            return

        exceptions = load_exceptions(self._exceptions_file)
        ja_existentes = {(e.get("table"), e.get("column")) for e in exceptions}
        adicionadas = 0
        for iid in selecao:
            v = self._candidatas[int(iid)]
            if (v.table, v.column) in ja_existentes:
                continue
            exceptions.append({"table": v.table, "column": v.column, "reason": motivo})
            adicionadas += 1

        save_exceptions(self._exceptions_file, exceptions)
        self.entry_motivo_colunas.delete(0, tk.END)
        self._recarregar_apos_gravar()
        self._status("ok", f"{adicionadas} exceção(ões) adicionada(s). Rode a auditoria novamente pra ver o efeito no relatório.")

    def _excecionar_tabela_inteira(self):
        tabela_escolhida = self.combo_tabela.get().strip()
        motivo = self.entry_motivo_tabela.get().strip()
        if not tabela_escolhida:
            self._status("atencao", "Escolha uma tabela na lista.")
            return
        if not motivo:
            self._status("atencao", "Escreva um motivo antes de excecionar.")
            return

        exceptions = load_exceptions(self._exceptions_file)
        if any(e.get("table") == tabela_escolhida and e.get("column") == "*" for e in exceptions):
            self._status("atencao", f"A tabela '{tabela_escolhida}' já está excecionada inteira.")
            return

        exceptions.append({"table": tabela_escolhida, "column": "*", "reason": motivo})
        save_exceptions(self._exceptions_file, exceptions)
        self.entry_motivo_tabela.delete(0, tk.END)
        self._recarregar_apos_gravar()
        self._status("ok", f"Tabela '{tabela_escolhida}' excecionada inteira. Rode a auditoria novamente pra ver o efeito no relatório.")

    def _remover_selecionadas(self):
        a_remover = {int(i) for i in self.tv_cad.selection()}
        if not a_remover:
            self._status("atencao", "Selecione ao menos uma exceção pra remover.")
            return

        exceptions = [e for i, e in enumerate(load_exceptions(self._exceptions_file)) if i not in a_remover]
        save_exceptions(self._exceptions_file, exceptions)
        self._recarregar_apos_gravar()
        self._status("ok", f"{len(a_remover)} exceção(ões) removida(s). Rode a auditoria novamente pra ver o efeito no relatório.")

    def _sair(self, destino: type):
        self.unbind_all("<MouseWheel>")
        self.controller.show_frame(destino)

    def _voltar(self):
        self._sair(TelaResultado)

    def _rodar_novamente(self):
        self._sair(TelaProcessando)


class TelaErro(tk.Frame):
    """Falha não tratada (listando áreas/modelos ou processando)."""

    def __init__(self, parent, controller: FaxineiroApp):
        super().__init__(parent, bg=COR_BG)
        self.controller = controller

        cabecalho(self, "Algo interrompeu o fluxo", etapa_atual=None, erro=True)
        c = corpo(self)
        t, self.label_mensagem = titulo(c, "Erro")
        t.config(fg="#8C2F26")
        self.label_mensagem.config(font=FONTE_CORPO, fg=COR_TEXTO, wraplength=560)
        self.label_mensagem.pack_configure(pady=(8, 0))
        ttk.Button(c, text="Tentar novamente", style="Primary.TButton",
                   command=self._tentar_novamente).pack(anchor="w", pady=(24, 0))

    def on_show(self):
        mensagem = self.controller.state_dados.mensagem_erro or "Ocorreu um erro inesperado."
        self.label_mensagem.config(text=_texto_curto(mensagem, 400))

    def _tentar_novamente(self):
        destino = self.controller.state_dados.tela_retorno_erro
        self.controller.show_frame(destino)


class TelaCarteira(tk.Frame):
    """
    Visão da carteira (aberta pela Tela 1): varre todos os BIs clonados na
    máquina, só lendo, e gera um XLSX com uma linha por BI. Durante a
    varredura, o gatinho varrendo + barra de progresso BI a BI; no fim,
    cartões com os totais + lista de todos os BIs ordenada pelo potencial.
    Mesmo padrão de thread da TelaProcessando: o worker só escreve na fila;
    quem toca nos widgets é a thread principal (_checar_fila).
    """

    INTERVALO_POLL_MS = 100

    def __init__(self, parent, controller: FaxineiroApp):
        super().__init__(parent, bg=COR_BG)
        self.controller = controller
        self._fila: queue.Queue | None = None
        self._resultado = None

        cabecalho(self, "Visão da carteira", etapa_atual=None)
        c = corpo(self)
        _, self.label_status = titulo(c, "Visão da carteira")

        botoes = _rodape(c)
        self.botao_voltar = ttk.Button(botoes, text="←  Voltar", style="Secondary.TButton",
                                       command=lambda: controller.show_frame(TelaSelecionarArea))
        self.botao_voltar.pack(side="left")
        self.botao_relatorio = ttk.Button(botoes, text="📄  Abrir relatório", style="Primary.TButton",
                                          command=self._abrir_relatorio)
        self.botao_relatorio.pack(side="right")

        # Durante a varredura
        self.gato = GatoVarrendo(c, COR_BG, ativo=lambda: controller.tela_atual is TelaCarteira)
        self.progress = ttk.Progressbar(c, mode="determinate", style="Accent.Horizontal.TProgressbar")

        # No fim — fica escondido até a varredura terminar
        # "Tabelas inteiras sem uso" fica só no XLSX: mais da metade delas são
        # tabelas de medidas (não é lixo), e um cartão em destaque daria peso
        # a um número enganoso.
        self.painel = tk.Frame(c, bg=COR_BG)
        linha, self.numeros = linha_de_cartoes(self.painel, [
            ("bis", "BIs lidos", False),
            ("colunas", "colunas analisadas", False),
            ("removiveis", "removíveis pela limpeza", True),
            ("auto", "com Auto Date/Time ligado", False),
        ])
        linha.pack(fill="x")
        self.sub_auto = tk.Label(self.numeros["auto"].master, font=FONTE_ROTULO, bg=COR_CARTAO, fg="#1F5A45")
        self.sub_auto.pack(anchor="w")
        tk.Label(self.painel, text="BIs por potencial (colunas que saem: removíveis + Auto Date/Time)",
                 font=FONTE_SECAO, bg=COR_BG, fg=COR_TEXTO).pack(anchor="w", pady=(12, 4))
        m, self.lista = tabela(self.painel, [("area", "ÁREA", 205), ("modelo", "MODELO", 225),
                                             ("potencial", "POTENCIAL", 80), ("auto", "AUTO DATE/TIME", 130)], altura=5)
        self.lista.column("area", stretch=False)  # o nome de área mais longo (30 car.) cabe inteiro
        self.lista.column("potencial", anchor="e")
        self.lista.tag_configure("pode", foreground="#1F5A45")
        self.lista.tag_configure("quebra", foreground="#7A4E00")
        self.lista.tag_configure("erro", foreground="#8C2F26")
        m.pack(fill="x")
        tk.Label(self.painel, text="Detalhes e notas (o que é 'removível', ressalva do Service) no relatório.",
                 font=FONTE_MUTED, bg=COR_BG, fg=COR_TEXTO_MUTED).pack(anchor="w", pady=(4, 0))

    def on_show(self):
        self._resultado = None
        self.label_status.config(text="Lendo os BIs clonados nesta máquina (só leitura, nada é alterado)…",
                                 fg=COR_TEXTO_MUTED)
        self.painel.pack_forget()
        self.gato.pack(pady=(10, 0))
        self.progress.config(value=0, maximum=1)
        self.progress.pack(fill="x", pady=(16, 0))
        self.gato.usar(RODIZIO_GATOS.proximo())
        self.gato.iniciar()
        self.botao_voltar.config(state="disabled")  # sem sair no meio: a varredura seguiria sozinha
        self.botao_relatorio.config(state="disabled")
        self._fila = queue.Queue()
        threading.Thread(target=self._trabalho_pesado,
                         args=(self._fila, self.controller.state_dados.pasta_clones), daemon=True).start()
        self.after(self.INTERVALO_POLL_MS, self._checar_fila)

    @staticmethod
    def _trabalho_pesado(saida: "queue.Queue", pasta_clones: Path):
        """Roda na thread separada — NUNCA toca em widgets, só escreve na fila."""
        try:
            resultado = run_portfolio(progress=lambda i, n, nome: saida.put(("progresso", (i, n, nome))),
                                      root=pasta_clones)
            saida.put(("ok", resultado))
        except Exception as e:
            saida.put(("erro", str(e)))

    def _checar_fila(self):
        """Roda na thread principal — única thread com permissão de tocar na UI."""
        while True:
            try:
                status, dado = self._fila.get_nowait()
            except queue.Empty:
                self.after(self.INTERVALO_POLL_MS, self._checar_fila)
                return
            if status == "progresso":
                i, n, nome = dado
                self.progress.config(maximum=n, value=i)
                self.label_status.config(text=f"Lendo {i} de {n}: {nome}")
                continue
            break

        self.botao_voltar.config(state="normal")
        self.gato.parar()
        self.gato.pack_forget()
        self.progress.pack_forget()
        if status == "erro":
            self.label_status.config(text=f"⚠ Não foi possível montar a carteira: {_texto_curto(dado)}", fg="#8C2F26")
            return
        self._resultado = dado
        self._mostrar_resultado(dado)
        self.botao_relatorio.config(state="normal")

    def _mostrar_resultado(self, r):
        ok = [x for x in r.rows if not x.error]
        erros = len(r.rows) - len(ok)
        self.label_status.config(text=f"Pronto: {len(r.rows)} BIs lidos"
                                      + (f" ({erros} com erro — ver relatório)" if erros else "."), fg=COR_TEXTO_MUTED)
        podem = sum(1 for x in ok if x.auto_date_verdict == "pode desligar")
        self.numeros["bis"].config(text=str(len(r.rows)))
        self.numeros["colunas"].config(text=_milhar(sum(x.total_columns for x in ok)))
        self.numeros["removiveis"].config(text=_milhar(sum(x.removable for x in ok)))
        self.numeros["auto"].config(text=str(sum(1 for x in ok if x.auto_date_tables)))
        self.sub_auto.config(text=f"{podem} {'pode' if podem == 1 else 'podem'} desligar")
        self.lista.delete(*self.lista.get_children())
        linhas = sorted(ok, key=lambda x: -x.potential) + [x for x in r.rows if x.error]
        for i, x in enumerate(linhas):
            if x.error:
                valores, cor = (x.area, x.model, "—", "erro ao ler"), "erro"
            else:
                cor = ("pode" if x.auto_date_verdict == "pode desligar"
                       else "quebra" if x.auto_date_verdict.startswith("quebra") else "")
                valores = (x.area, x.model, _milhar(x.potential), x.auto_date_verdict)
            self.lista.insert("", "end", values=valores, tags=tags_listra(i, cor))
        self.painel.pack(fill="both", expand=True, pady=(4, 0))

    def _abrir_relatorio(self):
        if self._resultado is None:
            return
        erro = _abrir_arquivo(self._resultado.xlsx_path)
        if erro:
            self.label_status.config(text=_texto_curto(erro, 160), fg=COR_AVISO)


def main():
    app = FaxineiroApp()
    app.mainloop()


if __name__ == "__main__":
    main()
