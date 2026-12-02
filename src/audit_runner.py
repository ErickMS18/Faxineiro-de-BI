"""
Orquestra a auditoria completa de um modelo (parsers, cruzamento,
exceções, severidade, histórico no Git, cópia limpa e XLSX) e devolve um resultado
estruturado em vez de imprimir.

Chamado pela GUI, rodando em thread separada:
- o ModelInfo já vem escolhido por quem chama;
- nunca deixa print() vazar pro console — na versão .exe empacotada
  ninguém veria; tudo é redirecionado pra um buffer e gravado num
  arquivo de log ao lado do XLSX;
- levanta exceção normalmente em vez de tratar aqui — quem chama (a
  thread de trabalho da GUI) decide o que fazer com a falha.
"""

from __future__ import annotations
import contextlib
import io
import sys
import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from parsers.sql_lineage import summarize_model_sources, ModelSourceSummary
from model_analysis import analyze_model, extract_avisos
from export_report import export_to_xlsx
from severity import AutoDateWarning, calculate_table_severity
from auto_date import diagnose_auto_date
from discovery import ModelInfo
from cleaner import run_clean, CleanResult
from git_history import read_git_history
from project_paths import RESULTS_DIR, exceptions_file_for
from cross_reference import ColumnVerdict


@dataclass
class AuditResult:
    model_name: str
    total_colunas: int
    nao_usadas: int  # is_flagged: não usada e sem exceção cadastrada
    xlsx_path: Path
    log_path: Path | None
    avisos: list[str]  # linhas de [AVISO]/⚠️ extraídas do log, resumidas pra tela
    verdicts: list[ColumnVerdict]  # necessário pra tela de exceções poder
    # listar quais colunas existem e qual o veredito atual de cada uma,
    # sem precisar reprocessar o modelo do zero.
    exceptions_file: Path  # mesmo caminho já usado internamente pra chamar
    # apply_exceptions(); exposto pra quem for salvar uma nova exceção
    # saber em qual arquivo escrever.
    source_summary: ModelSourceSummary  # fontes de dados do modelo
    # (SQL Server: banco.schema.tabela / Excel: nome do arquivo), agregado
    # por modelo inteiro. Exposto aqui pelo mesmo motivo dos dois campos
    # acima: já foi calculado pra alimentar o XLSX, não custa nada deixar
    # disponível também pra GUI mostrar na tela se um dia fizer sentido.
    clean_result: CleanResult | None = None  # cópia limpa (None se não rodou ou falhou)
    clean_error: str | None = None  # motivo, se a limpeza falhou
    auto_date_warning: AutoDateWarning | None = None  # veredito "pode desligar / quebra N usos" (tela de Resultado)


MAX_ERRO_RESUMO = 300


def _resumo_erro(e: Exception) -> str:
    """Primeira linha da mensagem, cortada em MAX_ERRO_RESUMO caracteres."""
    texto = (str(e).strip() or type(e).__name__).splitlines()[0]
    if len(texto) > MAX_ERRO_RESUMO:
        texto = texto[:MAX_ERRO_RESUMO].rstrip() + "… (detalhes no log)"
    return texto


def run_audit(
    model_info: ModelInfo,
    exceptions_file: Path | None = None,
    output_folder: Path | None = None,
    clean: bool = True,
    clean_output_root: Path | None = None,
) -> AuditResult:
    """
    Roda a auditoria completa de um modelo já escolhido (parsers ->
    cross_reference -> exceções -> severidade -> cópia limpa -> XLSX).
    Não imprime nada no console nem lê input — pensada pra rodar em thread
    separada da GUI.

    A cópia limpa (cleaner.run_clean) roda ANTES da exportação, pra que o
    XLSX já saia com o bloco "Cópia Limpa" no Resumo e as colunas
    limpeza/motivo_limpeza no Detalhe, numa escrita só. Uma falha na
    limpeza NÃO derruba a auditoria: vira clean_error, mostrado no próprio
    relatório e na tela. clean=False desliga a limpeza.
    """
    exceptions_file = exceptions_file or exceptions_file_for(model_info.name)
    output_folder = output_folder or RESULTS_DIR

    log_buffer = io.StringIO()
    with contextlib.redirect_stdout(log_buffer):
        analysis = analyze_model(model_info, exceptions_file)
        verdicts = analysis.verdicts

        # De onde vêm os dados do modelo (SQL Server: banco.schema.
        # tabela / Excel: arquivo) — agregado do modelo inteiro, não por
        # tabela do BI. Só depende do texto cru (source_expression) que o
        # tmdl_parser capturou em cada tabela.
        source_summary = summarize_model_sources(analysis.tables)

        auto_date_warning = diagnose_auto_date(model_info, analysis.tables, verdicts)
        table_severity = calculate_table_severity(verdicts)

        # Última alteração do BI e sincronização do clone (só leitura no
        # .git). Nunca levanta exceção: se não der pra ler, vem o motivo,
        # que vai pro bloco do Resumo — a auditoria segue igual.
        git_history = read_git_history(model_info)

        clean_result, clean_error = None, None
        if clean:
            try:
                clean_result = run_clean(
                    model_info,
                    exceptions_file=exceptions_file,
                    output_root=clean_output_root,
                )
            except Exception as e:
                # O erro completo pode ser enorme (ex: um shutil.Error lista
                # todos os arquivos que falharam) — vai inteiro pro log;
                # tela e XLSX recebem só o resumo.
                print("[ERRO] Cópia limpa não gerada:")
                traceback.print_exc(file=sys.stdout)
                clean_error = _resumo_erro(e)

        xlsx_path = export_to_xlsx(
            verdicts,
            output_folder,
            model_name=model_info.name,
            table_severity=table_severity,
            auto_date_warning=auto_date_warning,
            source_summary=source_summary,
            clean_result=clean_result,
            clean_error=clean_error,
            git_history=git_history,
        )

    log_text = log_buffer.getvalue()

    output_folder.mkdir(parents=True, exist_ok=True)
    if log_text.strip():
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = output_folder / f"log_{model_info.name}_{timestamp}.txt"
        log_path.write_text(log_text, encoding="utf-8")
    else:
        # Nada foi capturado (nenhum [AVISO], nenhum print de robustez) —
        # não faz sentido gravar um arquivo vazio pra toda auditoria.
        log_path = None

    avisos = extract_avisos(log_text)

    flagged = [v for v in verdicts if v.is_flagged]

    return AuditResult(
        model_name=model_info.name,
        total_colunas=len(verdicts),
        nao_usadas=len(flagged),
        xlsx_path=xlsx_path,
        log_path=log_path,
        avisos=avisos,
        verdicts=verdicts,
        exceptions_file=exceptions_file,
        source_summary=source_summary,
        clean_result=clean_result,
        clean_error=clean_error,
        auto_date_warning=auto_date_warning,
    )