"""
Preferências do analista, lembradas entre uma execução e outra — hoje só a
pasta onde estão os clones dos BIs (o GitHub Desktop clona por padrão em
Documents/GitHub, mas o analista pode ter escolhido outro lugar).

Gravadas em config/faxineiro.json, ao lado do .exe (mesma pasta das
exceções): cada analista roda a própria cópia do Faxineiro, então a
configuração já é por pessoa.

Preferência não é dado crítico: arquivo ausente, ilegível ou fora do
formato vira "usar o padrão", sem travar nada (diferente do YAML de
exceções, que interrompe a auditoria). A próxima gravação o reescreve.
"""

from __future__ import annotations
import json
import os
from pathlib import Path

from discovery import GITHUB_ROOT
from project_paths import PROJECT_ROOT

CONFIG_FILE = PROJECT_ROOT / "config" / "faxineiro.json"
CHAVE_PASTA_CLONES = "pasta_clones"


def _ler() -> dict:
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            dados = json.load(f)
    except (OSError, ValueError):  # não existe, sem permissão, JSON malformado
        return {}
    return dados if isinstance(dados, dict) else {}


def _gravar(dados: dict) -> None:
    """Grava num arquivo temporário e troca: uma falha no meio nunca deixa o JSON pela metade."""
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporario = CONFIG_FILE.with_suffix(".json.tmp")
    with open(temporario, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
    os.replace(temporario, CONFIG_FILE)


def get_clones_root() -> Path:
    """
    Pasta dos clones escolhida pelo analista, ou a padrão (Documents/GitHub).
    Devolve a escolhida mesmo que ela não exista mais (ex: pasta movida) —
    quem chama mostra o problema e oferece "Voltar ao padrão", em vez de
    trocar de pasta em silêncio.
    """
    pasta = _ler().get(CHAVE_PASTA_CLONES)
    return Path(pasta) if isinstance(pasta, str) and pasta.strip() else GITHUB_ROOT


def is_default_clones_root() -> bool:
    return get_clones_root() == GITHUB_ROOT


def set_clones_root(pasta: Path | None) -> None:
    """Lembra a pasta escolhida. None (ou a própria pasta padrão) = voltar ao padrão."""
    dados = _ler()
    if pasta is None or Path(pasta) == GITHUB_ROOT:
        dados.pop(CHAVE_PASTA_CLONES, None)
    else:
        dados[CHAVE_PASTA_CLONES] = str(pasta)
    _gravar(dados)
