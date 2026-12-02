"""
Carrega e aplica o arquivo de exceções (allowlist) sobre os vereditos
do cruzamento, para reduzir ruído no relatório final.

O arquivo é gravado só pela tela de Exceções da GUI (save_exceptions), no
formato {"exceptions": [{"table": ..., "column": ... ou "*", "reason": ...}]},
com os nomes sem aspas — os mesmos do inventário.
"""

import yaml
from pathlib import Path
from dataclasses import replace

from cross_reference import ColumnVerdict


def load_exceptions(exceptions_file: Path) -> list[dict]:
    """
    Lê o arquivo YAML de exceções. Retorna lista vazia se o arquivo não
    existir ou estiver vazio.

    yaml.safe_load() (nunca yaml.load() puro) restringe a desserialização a
    tipos básicos e impede a construção de objetos Python arbitrários.

    Se o arquivo existir mas não puder ser lido, levanta ValueError em vez de
    seguir sem as exceções: a limpeza removeria da cópia colunas que o
    analista protegeu. Parar a auditoria é mais seguro.
    """
    if not exceptions_file.exists():
        return []

    try:
        with open(exceptions_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ValueError(
            f"Arquivo de exceções '{exceptions_file}' ilegível — auditoria "
            f"interrompida para não gerar a cópia limpa sem as exceções. Detalhe: {e}"
        ) from e

    if data is None:
        return []

    exceptions = data.get("exceptions") if isinstance(data, dict) else None
    if not isinstance(exceptions, list) or not all(isinstance(e, dict) for e in exceptions):
        raise ValueError(
            f"Arquivo de exceções '{exceptions_file}' fora do formato gravado "
            f"pela tela de Exceções — auditoria interrompida para não gerar a "
            f"cópia limpa sem as exceções."
        )

    return exceptions


def is_excepted(verdict: ColumnVerdict, exceptions: list[dict]) -> str | None:
    """
    Verifica se um ColumnVerdict corresponde a alguma exceção cadastrada
    (coluna específica ou tabela inteira, column "*"). Retorna o motivo
    (reason) se houver match, ou None caso contrário.
    """
    for exc in exceptions:
        if exc.get("table") == verdict.table and exc.get("column") in ("*", verdict.column):
            return exc.get("reason", "Sem motivo informado")
    return None


def apply_exceptions(verdicts: list[ColumnVerdict], exceptions_file: Path) -> list[ColumnVerdict]:
    """
    Retorna uma nova lista de ColumnVerdict, com o campo exception_reason
    preenchido para os casos que batem com o arquivo de exceções.
    """
    exceptions = load_exceptions(exceptions_file)

    updated = []
    for v in verdicts:
        reason = is_excepted(v, exceptions)
        updated.append(replace(v, exception_reason=reason))
    return updated


def save_exceptions(exceptions_file: Path, exceptions: list[dict]) -> None:
    """
    Grava a lista de exceções no YAML, sobrescrevendo o arquivo inteiro
    com o conteúdo passado (não faz append incremental). Escolha
    deliberada: append incremental exigiria reabrir e mesclar o arquivo
    a cada chamada, com mais chance de duplicar entrada ou deixar o
    arquivo num estado parcial se a tela for fechada no meio de uma
    edição. Sobrescrever com a lista completa, montada por quem chama
    (tipicamente: carregar com load_exceptions(), editar em memória,
    salvar de volta), é mais simples e previsível.

    Cria a pasta config/exceptions/ se ainda não existir — mesmo padrão
    de output_folder.mkdir(parents=True, exist_ok=True) já usado em
    audit_runner.py e export_report.py.
    """
    exceptions_file.parent.mkdir(parents=True, exist_ok=True)
    data = {"exceptions": exceptions}
    with open(exceptions_file, "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)