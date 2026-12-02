"""
Exporta o resultado do cruzamento para um arquivo XLSX, com formatação
nativa do Excel: largura de coluna automática, cabeçalho fixo (freeze
pane), cor por severidade, e uma aba de resumo separada da aba de
detalhe por coluna.

Formato de exportação oficial a partir da Semana 4 — substituiu o CSV
depois de comparação lado a lado (CSV exigia ajuste manual de largura
de coluna toda vez que era aberto; XLSX resolve isso nativamente).
"""

from __future__ import annotations
import math
from pathlib import Path
from datetime import date, datetime
from typing import TYPE_CHECKING

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from cross_reference import ColumnVerdict
from severity import TableSeverity, AutoDateWarning, SEVERITY_HIGH, SEVERITY_MEDIUM, SEVERITY_LOW, is_auto_date_table
from parsers.sql_lineage import ModelSourceSummary

if TYPE_CHECKING:  # só pro editor/tipagem — o export_report não depende do cleaner/portfolio ao rodar
    from cleaner import CleanResult
    from git_history import GitHistory
    from portfolio import PortfolioRow

SEVERITY_FILL = {
    SEVERITY_HIGH: PatternFill(start_color="F8CBCB", end_color="F8CBCB", fill_type="solid"),
    SEVERITY_MEDIUM: PatternFill(start_color="FCE8B2", end_color="FCE8B2", fill_type="solid"),
    SEVERITY_LOW: PatternFill(start_color="D9EAD3", end_color="D9EAD3", fill_type="solid"),
}

HEADER_FILL = PatternFill(start_color="434343", end_color="434343", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True)
AUTO_DATE_FILL = PatternFill(start_color="E0E0E0", end_color="E0E0E0", fill_type="solid")

UNCERTAIN_FILL = PatternFill(start_color="CFE2F3", end_color="CFE2F3", fill_type="solid")

SOURCE_SUMMARY_FILL = PatternFill(start_color="E0E0E0", end_color="E0E0E0", fill_type="solid")


def _autosize_columns(ws, min_width: int = 8, max_width: int = 45) -> None:
    """Ajusta a largura de cada coluna com base no maior conteúdo encontrado."""
    for col_cells in ws.columns:
        length = max(
            (len(str(cell.value)) for cell in col_cells if cell.value is not None),
            default=min_width,
        )
        col_letter = get_column_letter(col_cells[0].column)
        ws.column_dimensions[col_letter].width = min(max(length + 2, min_width), max_width)


def _format_source_summary_message(source_summary: ModelSourceSummary) -> str:
    """
    Monta o texto multilinha do bloco "Fontes de Dados do Modelo", no
    mesmo espírito do texto de auto_date_warning.message: um parágrafo
    só, com quebras de linha, pra caber numa célula com wrap_text.
    """
    linhas: list[str] = []

    if source_summary.sql_servers:
        linhas.append("Servidor(es) SQL Server: " + ", ".join(source_summary.sql_servers))
        linhas.append("")

    if source_summary.sql_tables:
        linhas.append(f"Tabelas SQL Server utilizadas ({len(source_summary.sql_tables)}):")
        linhas.extend(f"   - {t}" for t in source_summary.sql_tables)
        linhas.append("")

    if source_summary.sql_tables_sem_schema:
        linhas.append(
            f"⚠️ Tabelas SQL Server sem schema explícito na query, revisar "
            f"({len(source_summary.sql_tables_sem_schema)}):"
        )
        # CTEs ("WITH nome AS (" / ", nome AS (") já são descartadas pelo
        # sql_lineage antes de chegar nesta lista. Deixar isso explícito
        # evita que quem lê o relatório perca tempo conferindo se um nome
        # da lista é, na verdade, uma CTE. Fica numa linha própria e curta
        # (não no título acima) pra não estourar a largura da célula
        # mesclada — a altura da linha é calculada pela contagem de "\n".
        linhas.append("   (CTEs da própria query, via WITH ... AS, já foram descartadas; não precisa conferi-las)")
        linhas.extend(f"   - {t}" for t in source_summary.sql_tables_sem_schema)
        linhas.append("")

    if source_summary.excel_files:
        linhas.append(f"Arquivos Excel utilizados ({len(source_summary.excel_files)}):")
        linhas.extend(f"   - {f}" for f in source_summary.excel_files)
        linhas.append("")

    if source_summary.sharepoint_sites:
        linhas.append(f"SharePoint utilizado ({len(source_summary.sharepoint_sites)} site(s)):")
        linhas.extend(f"   - {s}" for s in source_summary.sharepoint_sites)
        linhas.append("")

    if source_summary.web_urls:
        linhas.append(f"APIs/Web externas utilizadas ({len(source_summary.web_urls)}):")
        linhas.extend(f"   - {u}" for u in source_summary.web_urls)
        linhas.append("")

    if source_summary.tabelas_dados_colados:
        nomes = ", ".join(source_summary.tabelas_dados_colados)
        linhas.append(
            f"📎 Dados colados/estáticos direto no Power Query, sem conexão "
            f"externa ({len(source_summary.tabelas_dados_colados)}): {nomes}"
        )
        linhas.append("")

    if source_summary.tables_nao_identificadas:
        nomes = ", ".join(source_summary.tables_nao_identificadas)
        linhas.append(
            f"⚠️ Origem não identificada automaticamente, revisar manualmente "
            f"({len(source_summary.tables_nao_identificadas)}): {nomes}"
        )

    return "\n".join(linhas).strip()


MAX_MENSAGEM_COMMIT = 80


def _ha_dias(d: date, hoje: date) -> str:
    dias = (hoje - d).days
    if dias <= 0:
        return "hoje"
    return "há 1 dia" if dias == 1 else f"há {dias} dias"


def _format_git_history_message(h: GitHistory, hoje: date | None = None) -> str:
    """
    Texto do bloco "Histórico no Git" (topo do Resumo) — enxuto de propósito:
    última alteração e sincronização. O ⚠️ só aparece quando há alteração do
    BI comprovadamente pendente no GitHub; data de sincronização antiga não
    vira alerta (não há um limite que sirva pra toda branch) — fica a data,
    o analista julga.
    """
    hoje = hoje or date.today()
    if not h.ok:
        return f"Histórico não lido: {h.reason}"
    msg = h.message if len(h.message) <= MAX_MENSAGEM_COMMIT else h.message[:MAX_MENSAGEM_COMMIT].rstrip() + "…"
    linhas = [
        f"Última alteração: {h.last_date:%d/%m/%Y} ({_ha_dias(h.last_date.date(), hoje)}) · {h.author} · \"{msg}\""
    ]
    if h.last_sync is None:
        sync = "sem registro de sincronização com o GitHub"
    else:
        sync = f"sincronizado com o GitHub em {h.last_sync:%d/%m/%Y} ({_ha_dias(h.last_sync.date(), hoje)})"
    if h.not_pulled is None:
        sync += " · branch só deste computador (não existe no GitHub)"
    linhas.append(f"Branch {h.branch} · {sync}")
    if h.not_pulled:
        linhas.append(
            f"⚠️ {h.not_pulled} alteração(ões) deste BI no GitHub ainda não baixada(s): este relatório analisou "
            "uma versão desatualizada. Clique em \"Pull origin\" no GitHub Desktop e rode de novo."
        )
    return "\n".join(linhas)


def _format_clean_message(clean_result: CleanResult | None, clean_error: str | None) -> str:
    """Texto do bloco "Cópia Limpa do Modelo" (aba Resumo), uma linha por item."""
    if clean_error:
        return (
            f"⚠️ A cópia limpa não foi gerada: {clean_error}\n"
            "O restante deste relatório continua válido — ele analisa o modelo original."
        )
    r = clean_result
    em_cascata = sum(1 for x in r.removed if x.pass_number > 1)
    linhas = [
        f"Pasta: {r.output_dir}",
        f"Colunas: {r.total_columns_before} → {r.total_columns_after}  ({len(r.removed)} removidas)",
    ]
    if em_cascata:
        linhas.append(
            f"   • {em_cascata} delas em cascata: só eram usadas por colunas que também foram removidas"
        )
    ajustadas = r.queries_adjusted
    if ajustadas:
        linhas.append(
            f"Consulta Power Query ajustada em {len(ajustadas)} tabela(s) — passo \"Colunas removidas pelo Faxineiro\", "
            "pra as colunas não voltarem ao atualizar"
        )
    if r.kept_auto_date:
        linhas.append(
            f"Auto Date/Time: {r.kept_auto_date} colunas — não removidas pela ferramenta (ver bloco 📅 Auto Date/Time)"
        )
    linhas += [
        f"Sem uso, mantidas por segurança: {r.kept_safety} (motivos na aba Detalhe, coluna motivo_limpeza)",
        "O modelo original não foi alterado.",
    ]
    linhas += [f"⚠️ {w}" for w in r.warnings]
    return "\n".join(linhas)


def _clean_columns(v: ColumnVerdict, removed: dict, kept: dict) -> tuple[str, str]:
    """
    Valores de "limpeza" e "motivo_limpeza" de uma linha do Detalhe.

    O "veredito" descreve o modelo ORIGINAL; "limpeza" descreve a CÓPIA
    LIMPA, no estado final (depois de todas as passadas). Por isso uma
    coluna pode aparecer como "em uso" e "removida" ao mesmo tempo: no
    original ela é usada, mas só por colunas que também saíram da cópia
    (cascata). O motivo diz quais eram, pra linha se explicar sozinha.
    """
    key = (v.table, v.column)
    if key in removed:
        r = removed[key]
        if r.pass_number == 1:
            return "removida", ""
        if r.used_by:
            quem = ", ".join(r.used_by)
            fim = "que também foi removida" if len(r.used_by) == 1 else "que também foram removidas"
            return "removida", f"em cascata: só era usada por {quem}, {fim}"
        return "removida", "em cascata: ficou sem uso depois que outras colunas foram removidas"
    if key in kept:
        return "mantida", kept[key]
    if v.is_unused and v.exception_reason is not None:
        return "mantida", "exceção cadastrada"
    return "—", ""


def _build_resumo_sheet(
    wb: Workbook,
    model_name: str,
    table_severity: dict,
    auto_date_warning: AutoDateWarning,
    source_summary: ModelSourceSummary | None = None,
    clean_result: CleanResult | None = None,
    clean_error: str | None = None,
    git_history: GitHistory | None = None,
) -> None:
    ws = wb.active
    ws.title = "Resumo"

    ws["A1"] = f"Auditoria BI — {model_name}"
    ws["A1"].font = Font(bold=True, size=14)
    ws.merge_cells("A1:E1")

    # Blocos de texto (Cópia Limpa, Fontes de Dados): UMA LINHA DA PLANILHA
    # POR LINHA DE TEXTO, não uma única célula gigante. O Excel rola de linha
    # em linha — com o bloco inteiro numa célula só, modelos com 20+
    # importações geravam uma linha altíssima e o scroll "pulava" o bloco
    # inteiro. Cada linha fica mesclada de A a F, com fundo cinza.
    blocos_texto: list[tuple[int, str]] = []  # (linha da planilha, texto) — altura ajustada após o autosize

    def escrever_bloco(row: int, titulo: str, message: str) -> int:
        ws.cell(row=row, column=1, value=titulo).font = Font(bold=True)
        row += 1
        for texto_linha in message.split("\n"):
            cell = ws.cell(row=row, column=1, value=texto_linha or None)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.fill = SOURCE_SUMMARY_FILL
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
            blocos_texto.append((row, texto_linha))
            row += 1
        return row + 1  # linha em branco depois do bloco

    row = 3
    # Histórico no topo: se o clone estiver atrás do GitHub, todo o resto do
    # relatório analisou uma versão desatualizada — é a primeira coisa a ver.
    if git_history is not None:
        row = escrever_bloco(row, "🕓 Histórico no Git", _format_git_history_message(git_history))

    # Cópia limpa logo depois: é o principal resultado da execução.
    if clean_result is not None or clean_error:
        row = escrever_bloco(row, "🧹 Cópia Limpa do Modelo", _format_clean_message(clean_result, clean_error))

    if auto_date_warning.has_findings:
        # Veredito "pode desligar / quebra N usos" + onde, uma linha de planilha por linha de texto.
        row = escrever_bloco(row, "📅 Auto Date/Time", auto_date_warning.message)

    if source_summary is not None:
        message = _format_source_summary_message(source_summary)
        if message:
            row = escrever_bloco(row, "📦 Fontes de Dados do Modelo", message)

    ws.cell(row=row, column=1, value="Severidade por tabela (ranking dinâmico do modelo atual)").font = Font(bold=True)
    row += 1

    headers = ["tabela", "colunas_nao_usadas", "total_colunas", "pct_nao_usada", "severidade"]
    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=col_idx, value=h)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    row += 1

    order = {SEVERITY_HIGH: 0, SEVERITY_MEDIUM: 1, SEVERITY_LOW: 2}
    ranked_first = sorted(
        table_severity.values(),
        key=lambda s: (order.get(s.severity, 3), -s.unused_pct),
    )

    def linha_severidade(valores: list, fill) -> None:
        nonlocal row
        for col_idx, val in enumerate(valores, start=1):
            ws.cell(row=row, column=col_idx, value=val)
            if fill:
                ws.cell(row=row, column=col_idx).fill = fill
        row += 1

    for sev in ranked_first:
        if sev.is_auto_date_table or sev.unused_columns == 0:
            continue
        linha_severidade([sev.table, sev.unused_columns, sev.total_columns, f"{sev.unused_pct:.1f}%", sev.severity],
                         SEVERITY_FILL.get(sev.severity))

    # Tabelas de Auto Date/Time numa linha só: os nomes têm GUID e a ação é
    # uma só (desligar o recurso) — uma linha por tabela era só ruído.
    auto = [s for s in table_severity.values() if s.is_auto_date_table]
    if auto:
        nao_usadas, total = sum(s.unused_columns for s in auto), sum(s.total_columns for s in auto)
        linha_severidade([f"Auto Date/Time ({len(auto)} tabelas automáticas)", nao_usadas, total,
                          f"{(nao_usadas / total * 100) if total else 0:.1f}%", "auto date table"], AUTO_DATE_FILL)

    # SEM freeze_panes aqui de propósito (removido numa revisão anterior). O
    # bloco "Fontes de Dados do Modelo" acima pode ter dezenas de linhas
    # (modelos com muitas tabelas SQL), e como freeze_panes trava tudo acima
    # da linha informada, a área congelada passava a ocupar quase a tela
    # inteira em monitores menores, sobrando quase nada pra rolar até a
    # tabela de severidade. A aba Resumo é pra ser lida de cima a baixo
    # como um relatório, não uma tabela de milhares de linhas — não precisa
    # de cabeçalho fixo.
    _autosize_columns(ws)

    if blocos_texto:
        # Antes, a coluna A chegava a 45 porque a célula única do bloco tinha
        # o texto inteiro (sempre longo). Agora cada linha é curta, então o
        # autosize poderia encolher a coluna A e mudar o visual — fixamos
        # no mesmo teto de antes pra manter o layout idêntico.
        ws.column_dimensions["A"].width = 45
        # Linha mais comprida que a largura útil (A..F mescladas) quebra em
        # mais de uma linha visual: sobe a altura só dessas linhas.
        largura_total = sum(ws.column_dimensions[get_column_letter(c)].width for c in range(1, 7))
        for linha_planilha, texto_linha in blocos_texto:
            linhas_visuais = max(1, math.ceil(len(texto_linha) / largura_total))
            if linhas_visuais > 1:
                ws.row_dimensions[linha_planilha].height = 15 * linhas_visuais


def _auto_date_detail_row(verdicts: list[ColumnVerdict], warning: AutoDateWarning, with_clean: bool) -> list | None:
    """Linha única do Detalhe pras colunas de Auto Date/Time (no lugar de uma
    linha por coluna de LocalDateTable_*). Mantém a contagem por coluna, pra
    soma do Detalhe continuar batendo com o total da tela."""
    auto = [v for v in verdicts if is_auto_date_table(v.table)]
    if not auto:
        return None
    tabelas = len({v.table for v in auto})
    nao_usadas = sum(1 for v in auto if v.is_flagged)
    veredito = ("pode desligar (ver Resumo)" if warning.can_disable
                else f"desligar quebra {len(warning.dependencies)} uso(s) (ver Resumo)")
    linha = ["auto date table", f"Auto Date/Time ({tabelas} tabelas automáticas)",
             f"{len(auto)} colunas ({nao_usadas} não utilizadas)", veredito, "", "", "—", "—", "—", "—"]
    if with_clean:
        motivo = ("Não removidas pela ferramenta. Desligue 'Data/hora automática' no Desktop: nada depende delas."
                  if warning.can_disable else
                  f"Não removidas pela ferramenta. Antes de desligar 'Data/hora automática', ajuste os "
                  f"{len(warning.dependencies)} uso(s) listados no Resumo.")
        linha += ["mantida", motivo]
    return linha


def _build_detalhe_sheet(
    wb: Workbook, verdicts: list[ColumnVerdict], table_severity: dict, clean_result: CleanResult | None = None,
    auto_date_warning: AutoDateWarning | None = None,
) -> None:
    ws = wb.create_sheet("Detalhe")

    headers = [
        "severidade_tabela",
        "tabela",
        "coluna",
        "veredito",
        "exceção",
        # motivo_incerteza saiu: viria de ColumnVerdict.uncertain_reason (a
        # própria ferramenta dizendo "não tenho certeza"), que nenhum módulo
        # preenche hoje — a coluna saía sempre vazia. O motivo de uma exceção
        # cadastrada pelo analista continua na coluna "exceção".
        "tipo",
        "usada_em_visual",
        "usada_em_filtro",
        "usada_em_medida",
        "usada_em_relacionamento",
        # pct_nao_usada_tabela e tabela_auto_date saíram: a severidade da
        # tabela (1ª coluna, que já diz "auto date table") e a cor da linha
        # cobrem as duas informações — ficavam redundantes.
    ]
    # O que a limpeza fez com cada coluna, no fim da tabela (sem empurrar as
    # colunas que já existiam). Só aparece quando houve cópia limpa.
    if clean_result is not None:
        headers += ["limpeza", "motivo_limpeza"]
        removed = {(r.table, r.column): r for r in clean_result.removed}
        kept = {(k.table, k.column): k.reason for k in clean_result.kept}

    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT

    row_idx = 2
    linha_auto = _auto_date_detail_row(verdicts, auto_date_warning, clean_result is not None) if auto_date_warning else None
    if linha_auto:  # primeira linha, logo abaixo do cabeçalho
        for col_idx, val in enumerate(linha_auto, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.fill = AUTO_DATE_FILL
        row_idx += 1

    for v in verdicts:
        sev = table_severity.get(v.table)
        if linha_auto and is_auto_date_table(v.table):
            continue
        severity_label = sev.severity if sev else "não classificado"
        is_auto_date = sev.is_auto_date_table if sev else False

        veredito_label = "NÃO UTILIZADA" if v.verdict == "não utilizada" else v.verdict

        values = [
            "auto date table" if is_auto_date else severity_label,
            v.table,
            v.column,
            veredito_label,
            v.exception_reason or "",
            "calculada" if v.is_calculated else "importada",
            "sim" if v.used_in_visual else "não",
            "sim" if v.used_in_filter else "não",
            "sim" if v.used_in_measure else "não",
            "sim" if v.used_in_relationship else "não",
        ]
        if clean_result is not None:
            values += list(_clean_columns(v, removed, kept))
        for col_idx, val in enumerate(values, start=1):
            ws.cell(row=row_idx, column=col_idx, value=val)

        if v.verdict == "não confirmado":
            fill = UNCERTAIN_FILL
        elif is_auto_date:
            fill = AUTO_DATE_FILL
        else:
            fill = SEVERITY_FILL.get(severity_label)
        if fill:
            for col_idx in range(1, len(headers) + 1):
                ws.cell(row=row_idx, column=col_idx).fill = fill
        row_idx += 1

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    _autosize_columns(ws)


def export_to_xlsx(
    verdicts: list[ColumnVerdict],
    output_folder: Path,
    model_name: str = "modelo",
    table_severity: dict[str, TableSeverity] | None = None,
    auto_date_warning: AutoDateWarning | None = None,
    source_summary: ModelSourceSummary | None = None,
    clean_result: CleanResult | None = None,
    clean_error: str | None = None,
    git_history: GitHistory | None = None,
) -> Path:
    if table_severity is None or auto_date_warning is None:
        raise ValueError(
            "export_to_xlsx requer table_severity e auto_date_warning "
            "(calcule com severity.py antes de chamar esta função)."
        )

    output_folder.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filepath = output_folder / f"auditoria_{model_name}_{timestamp}.xlsx"

    wb = Workbook()
    _build_resumo_sheet(wb, model_name, table_severity, auto_date_warning, source_summary, clean_result, clean_error,
                        git_history)
    _build_detalhe_sheet(wb, verdicts, table_severity, clean_result, auto_date_warning)
    wb.save(filepath)

    return filepath


# ---------------------------------------------------------------------------
# Visão da carteira (portfolio.run_portfolio) — uma aba, uma linha por BI
# ---------------------------------------------------------------------------

PORTFOLIO_HEADERS = [
    "área", "modelo", "colunas", "não utilizadas", "removíveis pela limpeza",
    "tabelas inteiras sem uso", "tabelas Auto Date/Time", "colunas Auto Date/Time",
    "desligar Auto Date/Time", "potencial (colunas que saem)", "erro",
]


def export_portfolio_xlsx(rows: list[PortfolioRow], output_folder: Path) -> Path:
    output_folder.mkdir(parents=True, exist_ok=True)
    agora = datetime.now()
    filepath = output_folder / f"carteira_{agora.strftime('%Y%m%d_%H%M%S')}.xlsx"

    ok = [r for r in rows if not r.error]
    ordenadas = sorted(ok, key=lambda r: -r.potential) + [r for r in rows if r.error]

    wb = Workbook()
    ws = wb.active
    ws.title = "Carteira"
    ws["A1"] = f"Visão da carteira — {len(rows)} BIs clonados nesta máquina ({agora.strftime('%d/%m/%Y %H:%M')})"
    ws["A1"].font = Font(bold=True, size=14)
    notas = [
        f"Colunas: {sum(r.total_columns for r in ok)} | não utilizadas: {sum(r.unused for r in ok)} | "
        f"removíveis pela limpeza: {sum(r.removable for r in ok)} | colunas de Auto Date/Time: "
        f"{sum(r.auto_date_columns for r in ok)} | Auto Date/Time ligado em {sum(1 for r in ok if r.auto_date_tables)} BIs, "
        f"{sum(1 for r in ok if r.auto_date_verdict == 'pode desligar')} podem desligar sem quebrar nada no PBIP.",
        "Ordenado pelo potencial: removíveis + colunas de Auto Date/Time (que saem ao desligar o recurso).",
        "'Removíveis' = 1ª passada da limpeza; a cascata (colunas que só eram usadas por removidas) aumenta um pouco esse número.",
        "'Pode desligar' = nada neste PBIP usa a hierarquia automática de datas. Relatórios no Power BI Service ligados ao modelo publicado não são vistos — confira-os antes.",
        "Para o detalhe de um BI (o que sai, por quê, onde a hierarquia de datas é usada), rode a auditoria dele.",
    ]
    for i, nota in enumerate(notas, start=2):
        ws.cell(row=i, column=1, value=nota)

    header_row = len(notas) + 3
    for col, h in enumerate(PORTFOLIO_HEADERS, start=1):
        cell = ws.cell(row=header_row, column=col, value=h)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    for i, r in enumerate(ordenadas, start=header_row + 1):
        valores = [r.area, r.model, r.total_columns, r.unused, r.removable, r.whole_unused_tables,
                   r.auto_date_tables, r.auto_date_columns, r.auto_date_verdict, r.potential, r.error]
        if r.error:
            valores = [r.area, r.model] + [None] * 8 + [r.error]
        for col, val in enumerate(valores, start=1):
            ws.cell(row=i, column=col, value=val)
        fill = (AUTO_DATE_FILL if r.error
                else SEVERITY_FILL[SEVERITY_LOW] if r.auto_date_verdict == "pode desligar"
                else SEVERITY_FILL[SEVERITY_MEDIUM] if r.auto_date_verdict.startswith("quebra")
                else None)
        if fill:
            ws.cell(row=i, column=9).fill = fill

    ultima = header_row + len(ordenadas)
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(PORTFOLIO_HEADERS))}{ultima}"
    # Largura pela tabela (as notas do topo são longas e transbordam pras células vazias ao lado).
    for col in range(1, len(PORTFOLIO_HEADERS) + 1):
        maior = max((len(str(ws.cell(row=r, column=col).value or "")) for r in range(header_row, ultima + 1)), default=8)
        ws.column_dimensions[get_column_letter(col)].width = min(max(maior + 2, 8), 45)
    wb.save(filepath)
    return filepath