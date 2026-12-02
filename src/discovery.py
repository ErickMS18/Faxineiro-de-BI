"""
Descobre os modelos Power BI (PBIP) disponíveis na pasta padrão da empresa
(Documents/GitHub/{área}/{modelo}.pbip + .SemanticModel + .Report).

Estritamente leitura — mesmo princípio de sempre: a ferramenta nunca escreve
na pasta do Git, só escaneia nomes de pasta e arquivo pra montar os caminhos
que os parsers já sabem ler.
"""

from __future__ import annotations
import json
import os
from dataclasses import dataclass
from pathlib import Path

# Padrão fixo confirmado com o time: sempre Documents/GitHub dentro da pasta
# do usuário logado no Windows. Path.home() resolve isso automaticamente
# em qualquer máquina, sem precisar hardcodar o nome de usuário.
GITHUB_ROOT = Path.home() / "Documents" / "GitHub"


@dataclass
class ModelInfo:
    name: str
    area: str
    semantic_model_folder: Path
    report_folder: Path
    has_report: bool  # False = roda sem a dimensão de uso em visual/filtro
    # Arquivo .pbip do modelo. Necessário pra gerar a cópia limpa completa
    # (o .pbip aponta pras pastas .Report/.SemanticModel). Default None pra
    # não quebrar quem constrói ModelInfo sem esse campo.
    pbip_file: Path | None = None


def list_areas(root: Path = GITHUB_ROOT) -> list[str]:
    """Lista as pastas de área existentes dentro da pasta GitHub."""
    if not root.exists():
        raise FileNotFoundError(
            f"Pasta GitHub não encontrada em {root}. "
            f"Confirme se você tem algum repositório da empresa clonado aí."
        )
    return sorted(p.name for p in root.iterdir() if p.is_dir())


def validate_clones_root(root: Path) -> str | None:
    """
    Confere se `root` serve como pasta dos clones: precisa ter pelo menos uma
    área (subpasta) com algum .pbip. Devolve None se serve, ou a mensagem
    pro analista dizendo o que está errado. Só lê nomes de pasta/arquivo.

    Caso comum tratado à parte: escolher a pasta de UMA área (os .pbip
    direto nela) em vez da pasta que contém as áreas.
    """
    try:
        if not root.is_dir():
            return f"A pasta {root} não existe mais (foi movida ou apagada?)."
        if any(root.glob("*.pbip")):
            return (f"A pasta {root.name} parece ser de uma área só (os .pbip estão direto nela). "
                    f"Escolha a pasta acima dela, que contém as pastas das áreas.")
        if not any(any(area.glob("*.pbip")) for area in root.iterdir() if area.is_dir()):
            return (f"Nenhum BI (.pbip) encontrado nas pastas dentro de {root}. "
                    f"Escolha a pasta onde o GitHub Desktop clonou os repositórios das áreas.")
    except OSError as e:  # sem permissão, unidade de rede fora do ar etc.
        return f"Não foi possível ler a pasta {root}: {e.strerror or e}"
    return None


def _read_json(path: Path) -> dict | None:
    """
    Lê um JSON pequeno (.pbip / definition.pbir). Devolve None se o arquivo
    não existir, estiver ilegível ou malformado, ou se a raiz não for um
    objeto — quem chama cai no fallback por convenção de nome em vez de
    travar a descoberta. utf-8-sig porque o Power BI/editores às vezes
    gravam BOM.
    """
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):  # JSONDecodeError e UnicodeDecodeError herdam de ValueError
        return None
    return data if isinstance(data, dict) else None


def _resolve_report_folder(pbip_file: Path) -> Path:
    """
    Pasta .Report do modelo, pelo que o PRÓPRIO .pbip declara
    (artifacts[].report.path, relativo à pasta do .pbip). Só se o .pbip não
    declarar, ou apontar pra uma pasta que não existe, cai na convenção
    "{nome do .pbip}.Report".
    """
    data = _read_json(pbip_file)
    if data:
        artifacts = data.get("artifacts")
        for artifact in artifacts if isinstance(artifacts, list) else []:
            report = artifact.get("report") if isinstance(artifact, dict) else None
            path = report.get("path") if isinstance(report, dict) else None
            if isinstance(path, str):
                candidate = Path(os.path.normpath(pbip_file.parent / path))
                if candidate.is_dir():
                    return candidate
    return pbip_file.parent / f"{pbip_file.stem}.Report"


def _resolve_semantic_folder(report_folder: Path, pbip_file: Path) -> Path | None:
    """
    Pasta .SemanticModel do modelo. A fonte da verdade é o definition.pbir
    dentro da pasta .Report (datasetReference.byPath.path, relativo à
    própria .Report) — não o nome das pastas: o .pbip pode se chamar
    "Relatório Vendas" e as pastas "Relatório_Vendas".

    Se esse arquivo não existir ou não tiver byPath (ex: relatório sem
    .Report, ou sem referência por caminho), cai na convenção
    "{nome do .pbip}.SemanticModel". Se o definition.pbir DECLARA um
    caminho mas ele não existe, devolve None — modelo quebrado de verdade,
    e cair na convenção arriscaria auditar outro modelo em silêncio.
    """
    data = _read_json(report_folder / "definition.pbir")
    ref = data.get("datasetReference") if data else None
    by_path = ref.get("byPath") if isinstance(ref, dict) else None
    path = by_path.get("path") if isinstance(by_path, dict) else None
    if isinstance(path, str):
        candidate = Path(os.path.normpath(report_folder / path))
        return candidate if candidate.is_dir() else None

    fallback = pbip_file.parent / f"{pbip_file.stem}.SemanticModel"
    return fallback if fallback.is_dir() else None


def list_models_in_area(area_name: str, root: Path = GITHUB_ROOT) -> list[ModelInfo]:
    """
    Escaneia uma pasta de área em busca de BIs válidos: para cada .pbip
    encontrado, localiza a pasta .SemanticModel (obrigatória — sem ela não
    tem TMDL pra ler) e a .Report (opcional — sem ela, o pipeline roda
    normalmente, só sem a dimensão de uso em visual/filtro, igual já
    acontece hoje quando PAGES_FOLDER não existe).

    As pastas são localizadas pelas REFERÊNCIAS do próprio modelo
    (.pbip -> .Report -> definition.pbir -> .SemanticModel), não pela
    convenção de nome: o nome do .pbip e o das pastas podem divergir
    (ex: "Relatório Vendas.pbip" com pastas "Relatório_Vendas.*"). A convenção
    só entra como fallback quando a referência não está disponível.
    """
    area_path = root / area_name
    if not area_path.exists():
        raise FileNotFoundError(f"Área '{area_name}' não encontrada em {root}")

    models: list[ModelInfo] = []
    skipped: list[str] = []

    for pbip_file in sorted(area_path.glob("*.pbip")):
        base_name = pbip_file.stem  # nome do modelo (e das exceções YAML) continua sendo o do .pbip
        report_folder = _resolve_report_folder(pbip_file)
        semantic_folder = _resolve_semantic_folder(report_folder, pbip_file)

        if semantic_folder is None:
            skipped.append(base_name)
            continue

        models.append(ModelInfo(
            name=base_name,
            area=area_name,
            semantic_model_folder=semantic_folder,
            report_folder=report_folder,
            has_report=report_folder.is_dir(),
            pbip_file=pbip_file,
        ))

    if skipped:
        print(
            f"⚠️  {len(skipped)} .pbip ignorado(s) em '{area_name}' por não ter "
            f".SemanticModel localizável: {', '.join(skipped)}"
        )

    return models