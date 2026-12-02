"""
Visão da carteira: uma linha por BI clonado nesta máquina, pra decidir por
qual começar a limpeza e onde o Auto Date/Time pode ser desligado.

SÓ LEITURA — não gera cópia limpa nem relatório individual. Reaproveita o
pipeline da auditoria (analyze_model, com as exceções de cada BI), a
decisão da 1ª passada da limpeza (sem a cascata) e o diagnóstico de Auto
Date/Time. Um BI que falhar vira uma linha com o erro; a varredura segue.
"""

from __future__ import annotations
import contextlib
import io
import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from auto_date import diagnose_auto_date
from cleaner import WHOLE_TABLE_UNUSED_REASON, plan_first_pass
from discovery import GITHUB_ROOT, ModelInfo, list_areas, list_models_in_area
from export_report import export_portfolio_xlsx
from model_analysis import analyze_model, extract_avisos
from project_paths import RESULTS_DIR, exceptions_file_for
from severity import is_auto_date_table

MAX_ERRO_LINHA = 200


@dataclass
class PortfolioRow:
    area: str
    model: str
    total_columns: int = 0
    unused: int = 0               # não utilizadas, sem exceção (inclui as de Auto Date/Time)
    removable: int = 0            # que a limpeza removeria na 1ª passada (sem cascata)
    whole_unused_tables: int = 0  # tabelas com TODAS as colunas sem uso
    auto_date_tables: int = 0
    auto_date_columns: int = 0
    auto_date_verdict: str = ""   # "desligado" / "pode desligar" / "quebra N uso(s)"
    error: str = ""

    @property
    def potential(self) -> int:
        """Colunas que saem do modelo: removíveis + as de Auto Date/Time (ao desligar o recurso)."""
        return self.removable + self.auto_date_columns


@dataclass
class PortfolioResult:
    rows: list[PortfolioRow]
    xlsx_path: Path
    log_path: Path | None
    avisos: list[str]


def _row(area: str, model: ModelInfo) -> PortfolioRow:
    a = analyze_model(model, exceptions_file_for(model.name))
    removable, kept = plan_first_pass(model, a)
    w = diagnose_auto_date(model, a.tables, a.verdicts)
    return PortfolioRow(
        area=area,
        model=model.name,
        total_columns=len(a.verdicts),
        unused=sum(1 for v in a.verdicts if v.is_flagged),
        removable=sum(len(c) for c in removable.values()),
        whole_unused_tables=len({k.table for k in kept if k.reason == WHOLE_TABLE_UNUSED_REASON}),
        auto_date_tables=w.table_count,
        auto_date_columns=sum(1 for v in a.verdicts if is_auto_date_table(v.table)),
        auto_date_verdict=w.verdict,
    )


def run_portfolio(
    progress: Callable[[int, int, str], None] | None = None,
    output_folder: Path | None = None,
    root: Path = GITHUB_ROOT,
) -> PortfolioResult:
    """
    Varre todas as áreas/BIs de `root` e gera relatorios/carteira_{data}.xlsx.
    progress(i, total, "área / modelo") é chamado antes de cada BI (a GUI
    usa pra barra de progresso). Mesmo padrão do run_audit: print() vai pro
    log, nada no console.
    """
    output_folder = output_folder or RESULTS_DIR
    rows: list[PortfolioRow] = []
    log_buffer = io.StringIO()
    with contextlib.redirect_stdout(log_buffer):
        modelos = [(area, m) for area in list_areas(root) for m in list_models_in_area(area, root)]
        for i, (area, m) in enumerate(modelos, start=1):
            if progress:
                progress(i, len(modelos), f"{area} / {m.name}")
            try:
                rows.append(_row(area, m))
            except Exception as e:
                print(f"[AVISO] Carteira: '{area} / {m.name}' não pôde ser analisado:")
                traceback.print_exc()
                texto = (str(e).strip() or type(e).__name__).splitlines()[0]
                rows.append(PortfolioRow(area, m.name, error=texto[:MAX_ERRO_LINHA]))
        xlsx_path = export_portfolio_xlsx(rows, output_folder)

    log_text = log_buffer.getvalue()
    log_path = None
    if log_text.strip():
        log_path = output_folder / f"log_carteira_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        log_path.write_text(log_text, encoding="utf-8")
    return PortfolioResult(rows, xlsx_path, log_path, extract_avisos(log_text))
