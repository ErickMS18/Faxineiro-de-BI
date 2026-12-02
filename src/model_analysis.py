"""
Miolo da análise de um modelo: parsers -> cruzamento -> exceções.

Fonte única desse pipeline, usada pela auditoria (audit_runner, sobre o
modelo original) e pela limpeza (cleaner, sobre a cópia, a cada passada).
Fica num módulo próprio porque o audit_runner importa o cleaner — o
cleaner não pode importar do audit_runner sem criar ciclo.

Não captura print(): cada chamador decide onde o log vai parar.
"""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path

from parsers.tmdl_parser import parse_tables_folder
from parsers.report_parser import parse_report
from parsers.relationships_parser import parse_relationships_file
from models.inventory import Table, FieldUsage
from cross_reference import cross_reference, ColumnVerdict
from exceptions_handler import apply_exceptions
from discovery import ModelInfo


@dataclass
class ModelAnalysis:
    tables: list[Table]
    usages: list[FieldUsage]
    relationship_refs: set[tuple[str, str]]
    verdicts: list[ColumnVerdict]  # já com as exceções aplicadas


def analyze_model(model: ModelInfo, exceptions_file: Path) -> ModelAnalysis:
    """
    parse_report detecta sozinho se o relatório está no formato PBIR novo
    (definition/pages/) ou no legado (report.json único); se nenhum dos dois
    existir, ela mesma emite o [AVISO] e devolve lista vazia.
    """
    definition = model.semantic_model_folder / "definition"
    tables = parse_tables_folder(definition / "tables")
    usages = parse_report(model.report_folder) if model.has_report else []
    relationship_refs = parse_relationships_file(definition / "relationships.tmdl")
    verdicts = apply_exceptions(cross_reference(tables, usages, relationship_refs), exceptions_file)
    return ModelAnalysis(tables, usages, relationship_refs, verdicts)


def extract_avisos(log_text: str) -> list[str]:
    """Linhas de [AVISO]/⚠️ de um log capturado, pra resumir na tela/relatório."""
    return [linha.strip() for linha in log_text.splitlines() if "[AVISO]" in linha or "⚠️" in linha]
