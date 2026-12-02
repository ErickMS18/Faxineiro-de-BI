"""
Calcula severidade dinâmica por tabela (baseada em percentual de colunas
não utilizadas, relativo ao próprio modelo em cada execução) e detecta
tabelas de data automáticas (Auto Date/Time do Power BI) para emitir um
aviso consolidado.

Governança: este módulo NUNCA sugere remoção automática. Só classifica
achados (para priorizar revisão humana) e alerta sobre uma configuração
manual recomendada (Auto Date/Time), que só o próprio usuário pode
desligar no Power BI Desktop — a ferramenta não tem como fazer isso por ele.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from cross_reference import ColumnVerdict

if TYPE_CHECKING:  # só tipagem — auto_date importa daqui (is_auto_date_table)
    from auto_date import AutoDateDependency

# Tabelas geradas automaticamente pelo recurso "Auto Date/Time" do Power BI,
# uma por coluna de data do modelo. Não representam achado de limpeza —
# representam uma configuração a ser desligada. Fonte única dessa regra
# (o cleaner também usa).
AUTO_DATE_PREFIXES = ("LocalDateTable_", "DateTableTemplate_")


def is_auto_date_table(table_name: str) -> bool:
    return table_name.startswith(AUTO_DATE_PREFIXES)

# Piso estatístico: tabelas com menos colunas que isso não entram no ranking
# de severidade, porque percentual não é confiável em amostra pequena
# (ex: 1 coluna não usada em uma tabela de 2 colunas = 50%, mas isso não
# significa "peso morto" relevante). NÃO é uma calibração de negócio.
MIN_TABLE_SIZE_FOR_RANKING = 5

SEVERITY_NOT_CLASSIFIED = "não classificado"
SEVERITY_HIGH = "alto"
SEVERITY_MEDIUM = "médio"
SEVERITY_LOW = "baixo"


@dataclass
class TableSeverity:
    table: str
    total_columns: int
    unused_columns: int  # is_flagged: não usada E sem exceção cadastrada
    unused_pct: float
    severity: str = SEVERITY_NOT_CLASSIFIED
    is_auto_date_table: bool = False


MAX_USOS_LISTADOS_POR_COLUNA = 4


@dataclass
class AutoDateWarning:
    table_count: int
    unused_column_count: int
    # O que quebraria ao desligar o recurso (auto_date.find_auto_date_dependencies).
    dependencies: list[AutoDateDependency] = field(default_factory=list)

    @property
    def has_findings(self) -> bool:
        return self.table_count > 0

    @property
    def can_disable(self) -> bool:
        """Ligado e nada neste PBIP depende da hierarquia automática."""
        return self.has_findings and not self.dependencies

    @property
    def verdict(self) -> str:
        """Veredito curto (tela de Resultado e visão da carteira)."""
        if not self.has_findings:
            return "desligado"
        if self.can_disable:
            return "pode desligar"
        return f"quebra {len(self.dependencies)} uso(s)"

    @property
    def message(self) -> str:
        """Texto do bloco Auto Date/Time do Resumo — uma linha por linha de planilha."""
        if not self.has_findings:
            return ""
        tabelas = (f"{self.table_count} tabelas de data automáticas (LocalDateTable_*/DateTableTemplate_*), "
                   f"com {self.unused_column_count} colunas não utilizadas")
        como = ("Desligar: Arquivo > Opções e configurações > Opções > Arquivo Atual > Carregamento de Dados > "
                "desmarque 'Data/hora automática' (manual, no Power BI Desktop — esta ferramenta não altera "
                "configurações do modelo).")
        fim = "Essas tabelas ficam fora do ranking de severidade abaixo."
        if self.can_disable:
            return "\n".join([
                "✅ Pode desligar: nenhum visual, filtro, indicador ou fórmula DAX deste PBIP usa a hierarquia automática de datas.",
                f"Ao desligar, somem {tabelas}.",
                como,
                "Ressalva: a ferramenta só enxerga este PBIP. Se outros relatórios no Power BI Service usam este modelo publicado, confira-os antes.",
                fim,
            ])
        n_rel = sum(1 for d in self.dependencies if d.kind == "relatório")
        n_dax = len(self.dependencies) - n_rel
        linhas = [
            f"⚠️ Desligar agora quebra {len(self.dependencies)} uso(s) da hierarquia automática de datas "
            f"({n_rel} em visuais/filtros/indicadores, {n_dax} em fórmulas DAX).",
            "Antes, troque esses campos por uma tabela de datas própria (ex: Dim_Data). Usos por coluna de data:",
        ]
        por_coluna: dict[str, list[str]] = {}
        for d in self.dependencies:
            chave = f"{d.table}[{d.column}]" if d.column else d.table
            por_coluna.setdefault(chave, []).append(d.where)
        for chave, onde in por_coluna.items():
            mais = len(onde) - MAX_USOS_LISTADOS_POR_COLUNA
            lista = "; ".join(onde[:MAX_USOS_LISTADOS_POR_COLUNA]) + (f"; +{mais}" if mais > 0 else "")
            linhas.append(f"   • {chave}: {len(onde)} uso(s) — {lista}")
        linhas += [f"Depois disso, desligar remove {tabelas}.", como, fim]
        return "\n".join(linhas)


def build_auto_date_warning(
    verdicts: list[ColumnVerdict],
    dependencies: list[AutoDateDependency] | None = None,
) -> AutoDateWarning:
    """
    Varre os vereditos e monta o aviso consolidado sobre auto date tables,
    sem remover nada da lista original. dependencies: o que quebraria ao
    desligar o recurso (auto_date.find_auto_date_dependencies).
    """
    auto_date_tables: set[str] = set()
    auto_date_unused = 0

    for v in verdicts:
        if is_auto_date_table(v.table):
            auto_date_tables.add(v.table)
            if v.is_flagged:
                auto_date_unused += 1

    return AutoDateWarning(
        table_count=len(auto_date_tables),
        unused_column_count=auto_date_unused,
        dependencies=list(dependencies or []) if auto_date_tables else [],
    )


def calculate_table_severity(
    verdicts: list[ColumnVerdict],
    min_table_size: int = MIN_TABLE_SIZE_FOR_RANKING,
) -> dict[str, TableSeverity]:
    """
    Agrupa TODOS os vereditos por tabela (incluindo auto date tables, para
    que o CSV final tenha números reais e não buracos) e calcula severidade
    relativa via quartis, recalculados a cada execução (ranking dinâmico,
    sem limiar fixo).

    Ficam fora do ranking de quartil (mas continuam com total/unused/pct
    reais no retorno):
    - Auto date tables (LocalDateTable_*/DateTableTemplate_*) — tratadas
      à parte via AutoDateWarning, não são "achado" de limpeza.
    - Tabelas com menos de `min_table_size` colunas totais — amostra
      pequena demais para percentual confiável.
    - Tabelas sem nenhuma coluna sinalizada (is_flagged) — nada a
      priorizar.
    """
    by_table: dict[str, list[ColumnVerdict]] = {}
    for v in verdicts:
        by_table.setdefault(v.table, []).append(v)

    stats: dict[str, TableSeverity] = {}
    rankable: list[tuple[str, float]] = []

    for table, cols in by_table.items():
        total = len(cols)
        unused = sum(1 for c in cols if c.is_flagged)
        pct = (unused / total * 100) if total else 0.0
        is_auto_date = is_auto_date_table(table)

        stats[table] = TableSeverity(
            table=table,
            total_columns=total,
            unused_columns=unused,
            unused_pct=round(pct, 1),
            is_auto_date_table=is_auto_date,
        )

        if not is_auto_date and total >= min_table_size and unused > 0:
            rankable.append((table, pct))

    if not rankable:
        return stats

    # Quartis dinâmicos: top 25% = alto, próximos 25% = médio, resto = baixo.
    # Recalculado a cada execução — não há número fixo de corte.
    rankable.sort(key=lambda item: -item[1])
    n = len(rankable)
    top_cut = max(1, round(n * 0.25))
    mid_cut = max(top_cut, round(n * 0.50))

    for i, (table, _) in enumerate(rankable):
        if i < top_cut:
            stats[table].severity = SEVERITY_HIGH
        elif i < mid_cut:
            stats[table].severity = SEVERITY_MEDIUM
        else:
            stats[table].severity = SEVERITY_LOW

    return stats