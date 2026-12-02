"""
Diagnóstico do Auto Date/Time: dá pra desligar o recurso sem quebrar nada?

Desligar "Data/hora automática" apaga as tabelas LocalDateTable_* e
DateTableTemplate_*. Quebra o que depende delas:
- visual, filtro ou indicador (bookmark) usando a hierarquia automática de
  uma coluna de data (ex: Fato[Data] > Ano > Mês) — lido pelo report_parser;
- DAX com a sintaxe da hierarquia ('Fato'[Data].[Ano]) ou citando uma
  LocalDateTable_/DateTableTemplate_ direto.

Governança: a ferramenta só diagnostica. Quem desliga é o analista, no
Power BI Desktop. E só este PBIP é enxergado: relatórios no Power BI
Service ligados ao modelo publicado ficam de fora — por isso o "pode
desligar" sempre vem com essa ressalva (ver severity.AutoDateWarning).
"""

from __future__ import annotations
import re
from dataclasses import dataclass

from cross_reference import ColumnVerdict
from discovery import ModelInfo
from models.inventory import Table
from parsers.report_parser import parse_date_hierarchy_usages
from severity import AutoDateWarning, build_auto_date_warning, is_auto_date_table

# 'Tabela'[Coluna].[Nível] / Tabela[Coluna].[Nível] / [Coluna].[Nível]
VARIATION_DAX_PATTERN = re.compile(r"(?:'([^']+)'|([A-Za-z0-9_]+))?\[([^\]]+)\]\s*\.\s*\[[^\]]+\]")
AUTO_TABLE_DAX_PATTERN = re.compile(r"LocalDateTable_|DateTableTemplate_")


@dataclass(frozen=True)
class AutoDateDependency:
    table: str
    column: str  # coluna de data cuja hierarquia automática é usada ("" se a tabela automática é citada direto)
    where: str   # ex: "página 'Visão Geral' — visual lineChart", "medida [Total Mês]"
    kind: str    # "relatório" | "DAX"


def find_auto_date_dependencies(model: ModelInfo, tables: list[Table]) -> list[AutoDateDependency]:
    """Tudo neste PBIP que deixaria de funcionar se o Auto Date/Time fosse desligado."""
    deps: set[AutoDateDependency] = set()
    if model.has_report:
        deps.update(AutoDateDependency(t, c, onde, "relatório")
                    for t, c, onde in parse_date_hierarchy_usages(model.report_folder))

    for t in tables:
        if is_auto_date_table(t.name):
            continue  # somem junto com o recurso
        textos = [(f"medida [{m.name}]", m.expression) for m in t.measures]
        textos += [(f"coluna calculada {t.name}[{c.name}]", c.expression) for c in t.columns if c.expression]
        if t.calculated_table_expression:
            textos.append((f"tabela calculada {t.name}", t.calculated_table_expression))
        for onde, texto in textos:
            for m in VARIATION_DAX_PATTERN.finditer(texto):
                deps.add(AutoDateDependency(m.group(1) or m.group(2) or t.name, m.group(3), onde, "DAX"))
            if AUTO_TABLE_DAX_PATTERN.search(texto):
                deps.add(AutoDateDependency("(tabela automática citada direto)", "", onde, "DAX"))

    return sorted(deps, key=lambda d: (d.table, d.column, d.kind, d.where))


def diagnose_auto_date(model: ModelInfo, tables: list[Table], verdicts: list[ColumnVerdict]) -> AutoDateWarning:
    """Aviso de Auto Date/Time com o veredito "pode desligar / quebra N usos".
    Só procura dependências se o recurso estiver ligado (há tabela automática)."""
    ligado = any(is_auto_date_table(t.name) for t in tables)
    deps = find_auto_date_dependencies(model, tables) if ligado else []
    return build_auto_date_warning(verdicts, deps)
