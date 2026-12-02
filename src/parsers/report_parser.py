"""
Parser de relatórios Power BI — extrai quais colunas/medidas são
referenciadas em visuais e filtros.

Suporta os dois formatos de serialização de relatório que existem hoje:

- PBIR (novo, a partir de versões recentes do Power BI Desktop):
  um arquivo visual.json por visual, dentro de definition/pages/.
  Referência de tabela vem direto em SourceRef.Entity.

- Legado (report.json único na raiz do .Report, sem definition/pages):
  usado por relatórios que nunca foram re-salvos no formato novo.
  Referência de tabela vem indireta: SourceRef.Source é um ALIAS
  ("m", "t", "d"...) que precisa ser resolvido contra uma lista
  "From": [{"Name": "m", "Entity": "Medidas"}, ...] específica de cada
  query — sem essa resolução, nenhuma referência é encontrada, e o
  modelo inteiro passa a parecer "sem nenhum campo em uso" (foi
  exatamente esse sintoma que motivou dar suporte a este formato).

A escolha de qual formato ler é automática, baseada em qual estrutura
existe em disco — parse_report() decide isso, quem chama não precisa
saber a diferença.

Os arquivos são lidos INTEIROS, não só a "query" de cada visual: filtro de
relatório (definition/report.json), filtro de página (page.json),
formatação condicional e parâmetro de campo também citam colunas. Antes,
uma coluna usada só num desses lugares saía "não utilizada" e a cópia limpa
a removia — o filtro sumia e os visuais passavam a mostrar dados a mais,
sem nenhum erro aparente (caso real: um filtro de relatório "Cancelado é 0").
"""

import json
from pathlib import Path
from typing import Optional

from models.inventory import FieldUsage

# Teto de segurança para a recursão sobre a árvore do JSON. Visuais reais
# gerados pelo Power BI não chegam nem perto disso (estruturas reais giram
# em torno de 10-20 níveis) — o limite existe só para conter um visual.json
# adversarial ou corrompido com aninhamento artificial, já que esse arquivo
# vem de modelos versionados por outras pessoas do time, não é input 100%
# confiável. Ultrapassar o limite não derruba o programa: aquele ramo da
# árvore é abandonado e um aviso é emitido.
MAX_JSON_DEPTH = 200


def _find_entity(
    node,
    alias_map: Optional[dict[str, str]] = None,
    depth: int = 0,
    _source_path: Optional[str] = None,
) -> Optional[str]:
    """
    Busca recursivamente pelo nome real de uma tabela dentro de um nó do
    JSON. Cobre os dois formatos:
    - SourceRef.Entity: nome direto (PBIR, e também o campo "expression"
      de nível superior dos filtros no formato legado).
    - SourceRef.Source + alias_map: alias que precisa ser resolvido
      (formato legado, dentro de prototypeQuery/filter.Where).

    alias_map é None por padrão — nesse caso o comportamento é idêntico
    ao original (só reconhece Entity direto), então chamadas existentes
    para o formato PBIR não mudam de comportamento.
    """
    if depth > MAX_JSON_DEPTH:
        print(
            f"[AVISO] Profundidade máxima ({MAX_JSON_DEPTH}) excedida ao "
            f"buscar SourceRef.Entity em '{_source_path}'. Ramo abandonado."
        )
        return None

    if isinstance(node, dict):
        source_ref = node.get("SourceRef")
        if isinstance(source_ref, dict):
            if "Entity" in source_ref:
                return source_ref["Entity"]
            if alias_map and "Source" in source_ref:
                resolved = alias_map.get(source_ref["Source"])
                if resolved:
                    return resolved
        for value in node.values():
            found = _find_entity(value, alias_map, depth + 1, _source_path)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _find_entity(item, alias_map, depth + 1, _source_path)
            if found:
                return found
    return None


def _find_field_refs(
    node,
    results: list[tuple[str, str]],
    alias_map: Optional[dict[str, str]] = None,
    depth: int = 0,
    _source_path: Optional[str] = None,
):
    """Busca recursivamente por pares (Entity, Property) em qualquer parte do JSON."""
    if depth > MAX_JSON_DEPTH:
        print(
            f"[AVISO] Profundidade máxima ({MAX_JSON_DEPTH}) excedida ao "
            f"buscar referências de campo em '{_source_path}'. Ramo abandonado."
        )
        return

    if isinstance(node, dict):
        # Uma lista "From" vale pro trecho onde aparece e tudo abaixo dele.
        # Caso real: filtro Top N de visual (PBIR), cuja subconsulta cita a
        # coluna de ordenação por alias ("Source") — sem resolver, a coluna
        # saía "não utilizada".
        if isinstance(node.get("From"), list):
            alias_map = {**(alias_map or {}), **_build_alias_map(node["From"])}
        if "Property" in node and "Expression" in node:
            entity = _find_entity(node["Expression"], alias_map, depth + 1, _source_path)
            if entity:
                results.append((entity, node["Property"]))
        for value in node.values():
            _find_field_refs(value, results, alias_map, depth + 1, _source_path)
    elif isinstance(node, list):
        for item in node:
            _find_field_refs(item, results, alias_map, depth + 1, _source_path)


def _build_alias_map(from_clause: list[dict]) -> dict[str, str]:
    """Converte a lista 'From' de uma query ([{"Name": "m", "Entity": "Medidas"}, ...])
    num dict alias -> nome real da tabela."""
    return {
        item["Name"]: item["Entity"]
        for item in from_clause
        if isinstance(item, dict) and "Name" in item and "Entity" in item
    }


# ---------------------------------------------------------------------------
# Formato PBIR (definition/pages/{id}/visuals/{id}/visual.json)
# ---------------------------------------------------------------------------

def parse_visual_file(filepath: Path, page_id: str) -> list[FieldUsage]:
    """Lê um único visual.json (formato PBIR) e retorna os campos usados em
    visual e em filtro. filterConfig conta como filtro; TODO o resto do
    arquivo conta como visual — não só visual.query, mas também formatação
    condicional (ex: cor por uma coluna), parâmetro de campo etc."""
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)

    visual_id = filepath.parent.name
    visual_type = data.get("visual", {}).get("visualType", "")
    source_path = str(filepath)

    usages = []

    # Uso dentro do próprio visual: o arquivo inteiro, menos os filtros
    resto = {k: v for k, v in data.items() if k != "filterConfig"}
    visual_refs = []
    _find_field_refs(resto, visual_refs, _source_path=source_path)
    for table, column in set(visual_refs):
        usages.append(FieldUsage(table, column, "visual", page_id, visual_id, visual_type))

    # Uso em filtros aplicados a este visual
    filter_config = data.get("filterConfig", {})
    filter_refs = []
    _find_field_refs(filter_config, filter_refs, _source_path=source_path)
    for table, column in set(filter_refs):
        usages.append(FieldUsage(table, column, "filter", page_id, visual_id, visual_type))

    return usages


def _parse_filter_file(filepath: Path, page_id: str) -> list[FieldUsage]:
    """Lê um page.json ou o definition/report.json (formato PBIR) inteiro e
    devolve as colunas citadas como uso em FILTRO: filtro da página / do
    relatório (filterConfig) e o que mais o arquivo citar (ex: campos de
    drill-through da página). JSON malformado levanta erro de propósito —
    pular o arquivo esconderia um filtro e liberaria a coluna pra remoção."""
    with open(filepath, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    refs: list[tuple[str, str]] = []
    _find_field_refs(data, refs, _source_path=str(filepath))
    return [FieldUsage(table, column, "filter", page_id, "", "") for table, column in set(refs)]


def parse_pages_folder(pages_folder: Path) -> list[FieldUsage]:
    """Percorre todas as páginas (page.json) e visuais dentro de definition/pages/ (formato PBIR)."""
    all_usages = []
    for page_json in pages_folder.glob("*/page.json"):
        all_usages.extend(_parse_filter_file(page_json, page_json.parent.name))
    for visual_json in pages_folder.glob("*/visuals/*/visual.json"):
        page_id = visual_json.parents[2].name
        all_usages.extend(parse_visual_file(visual_json, page_id))
    return all_usages


# ---------------------------------------------------------------------------
# Formato legado (report.json único, sections[].visualContainers[])
# ---------------------------------------------------------------------------

def _parse_legacy_filters_raw(
    filters_raw: str,
    page_id: str,
    visual_id: str,
    visual_type: str,
    source_path: str,
) -> list[FieldUsage]:
    """
    Interpreta o campo 'filters' (string JSON) de uma section ou de um
    visualContainer do formato legado. Cada filtro tem um "expression"
    de nível superior com Entity direto (o campo que o filtro afeta) e,
    dentro de "filter", sua própria cláusula "From" com alias — cada
    filtro é resolvido com o alias_map dele mesmo, não o do visual.
    """
    if not filters_raw or filters_raw == "[]":
        return []

    try:
        filters = json.loads(filters_raw)
    except (json.JSONDecodeError, TypeError):
        print(f"[AVISO] Campo 'filters' malformado em '{source_path}'. Ignorado.")
        return []

    usages = []
    for filt in filters:
        if not isinstance(filt, dict):
            continue
        own_from = filt.get("filter", {}).get("From", []) if isinstance(filt.get("filter"), dict) else []
        alias_map = _build_alias_map(own_from)

        refs: list[tuple[str, str]] = []
        _find_field_refs(filt, refs, alias_map, _source_path=source_path)
        for table, column in set(refs):
            usages.append(FieldUsage(table, column, "filter", page_id, visual_id, visual_type))

    return usages


def _parse_legacy_visual_container(
    vc: dict,
    page_id: str,
    index: int,
    source_path_prefix: str,
) -> list[FieldUsage]:
    """Interpreta um visualContainer do formato legado (um visual dentro de uma section)."""
    config_raw = vc.get("config", "")
    try:
        cfg = json.loads(config_raw) if config_raw else {}
    except (json.JSONDecodeError, TypeError):
        print(f"[AVISO] Campo 'config' malformado em '{source_path_prefix}', visualContainer {index}. Ignorado.")
        return []

    sv = cfg.get("singleVisual", {})
    visual_type = sv.get("visualType", "")
    visual_id = cfg.get("name") or f"visual_{index}"
    source_path = f"{source_path_prefix} :: {visual_id}"

    usages = []

    # Uso dentro do próprio visual (prototypeQuery == equivalente legado
    # de "query" no PBIR) — precisa resolver alias via "From" da própria query.
    prototype_query = sv.get("prototypeQuery", {})
    alias_map = _build_alias_map(prototype_query.get("From", []))

    query_refs: list[tuple[str, str]] = []
    _find_field_refs(prototype_query, query_refs, alias_map, _source_path=source_path)

    # Resto do visual (formatação condicional, "query", "dataTransforms"):
    # mesmo motivo do PBIR. Cada trecho resolve os aliases pelas listas
    # "From" que ele mesmo trouxer.
    trechos = [dict(cfg, singleVisual={k: v for k, v in sv.items() if k != "prototypeQuery"})]
    for chave in ("query", "dataTransforms"):
        raw = vc.get(chave)
        if not raw:
            continue
        try:
            trechos.append(json.loads(raw))
        except (json.JSONDecodeError, TypeError):
            print(f"[AVISO] Campo '{chave}' malformado em '{source_path}'. Ignorado.")
    for trecho in trechos:
        aliases: dict[str, str] = {}
        _collect_aliases(trecho, aliases)
        _find_field_refs(trecho, query_refs, aliases or None, _source_path=source_path)

    for table, column in set(query_refs):
        usages.append(FieldUsage(table, column, "visual", page_id, visual_id, visual_type))

    # Filtros aplicados a este visual especificamente
    usages.extend(
        _parse_legacy_filters_raw(vc.get("filters", ""), page_id, visual_id, visual_type, source_path)
    )

    return usages


def parse_legacy_report_json(report_json_path: Path) -> list[FieldUsage]:
    """
    Lê um report.json no formato legado (sections[].visualContainers[]),
    usado por relatórios que nunca foram re-salvos no formato PBIR mais
    recente do Power BI Desktop.
    """
    with open(report_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    all_usages = []
    # Filtros do relatório inteiro (valem pra todas as páginas)
    all_usages.extend(
        _parse_legacy_filters_raw(
            data.get("filters", ""), "", "", "", f"{report_json_path} :: filtros do relatório"
        )
    )
    for section in data.get("sections", []):
        page_id = section.get("name", "") or section.get("displayName", "")
        source_path_prefix = f"{report_json_path} :: página {page_id}"

        # Filtros aplicados a nível de página inteira
        all_usages.extend(
            _parse_legacy_filters_raw(
                section.get("filters", ""), page_id, "", "", source_path_prefix
            )
        )

        for index, vc in enumerate(section.get("visualContainers", [])):
            all_usages.extend(
                _parse_legacy_visual_container(vc, page_id, index, source_path_prefix)
            )

    return all_usages


# ---------------------------------------------------------------------------
# Ponto de entrada único — detecta o formato automaticamente
# ---------------------------------------------------------------------------

def parse_report(report_folder: Path) -> list[FieldUsage]:
    """
    Lê todos os usos de campo (visual + filtro) de um relatório .Report,
    detectando automaticamente qual dos dois formatos ele usa. Quem chama
    não precisa saber a diferença nem checar qual pasta/arquivo existe.

    Emite [AVISO] e retorna lista vazia se nenhum dos dois formatos
    conhecidos for encontrado — isso é diferente de "relatório existe mas
    genuinamente não tem visuais", mas na prática ambos os casos resultam
    em "nenhum uso encontrado", o que é o comportamento seguro (colunas
    ficam sujeitas a flag de não uso, revisão fica por conta de quem lê
    o relatório, igual já era o comportamento antes desta mudança).
    """
    pages_folder = report_folder / "definition" / "pages"
    if pages_folder.exists():
        usages = parse_pages_folder(pages_folder)
        report_json = report_folder / "definition" / "report.json"
        if report_json.exists():  # filtros do relatório inteiro (todas as páginas)
            usages.extend(_parse_filter_file(report_json, ""))
        return usages

    legacy_report_json = report_folder / "report.json"
    if legacy_report_json.exists():
        return parse_legacy_report_json(legacy_report_json)

    print(
        f"[AVISO] Nem 'definition/pages' (formato novo) nem 'report.json' "
        f"(formato legado) encontrados em {report_folder}. Nenhum uso de "
        f"campo em visual/filtro pôde ser identificado para este relatório."
    )
    return []


# ---------------------------------------------------------------------------
# Hierarquia automática de datas (Auto Date/Time)
# ---------------------------------------------------------------------------
# Um campo como Fato[Data] > Ano > Mês num eixo ou filtro aparece no JSON como
# um nó "PropertyVariationSource" (a "variação" de data da coluna). É isso que
# deixa de funcionar se o Auto Date/Time for desligado.

_VARIATION_TOKEN = "PropertyVariationSource"


def _find_variation_refs(node, results: list[tuple[str, str]], alias_map=None, depth: int = 0, _source_path=None):
    """Pares (tabela, coluna de data) de cada nó PropertyVariationSource."""
    if depth > MAX_JSON_DEPTH:
        print(f"[AVISO] Profundidade máxima ({MAX_JSON_DEPTH}) excedida ao buscar hierarquia de datas em '{_source_path}'. Ramo abandonado.")
        return
    if isinstance(node, dict):
        pvs = node.get(_VARIATION_TOKEN)
        if isinstance(pvs, dict) and "Property" in pvs:
            entity = _find_entity(pvs.get("Expression"), alias_map, depth + 1, _source_path)
            results.append((entity or "?", pvs["Property"]))
        for value in node.values():
            _find_variation_refs(value, results, alias_map, depth + 1, _source_path)
    elif isinstance(node, list):
        for item in node:
            _find_variation_refs(item, results, alias_map, depth + 1, _source_path)


def _collect_aliases(node, aliases: dict[str, str]) -> None:
    """Junta todas as listas "From" (alias -> tabela) de um objeto do formato legado."""
    if isinstance(node, dict):
        if isinstance(node.get("From"), list):
            aliases.update(_build_alias_map(node["From"]))
        for value in node.values():
            _collect_aliases(value, aliases)
    elif isinstance(node, list):
        for item in node:
            _collect_aliases(item, aliases)


def _date_hierarchy_pbir(definition: Path) -> list[tuple[str, str, str]]:
    usos: list[tuple[str, str, str]] = []
    nomes_pagina: dict[str, str] = {}

    def nome_pagina(page_id: str) -> str:
        if page_id not in nomes_pagina:
            try:
                with open(definition / "pages" / page_id / "page.json", "r", encoding="utf-8-sig") as f:
                    nomes_pagina[page_id] = json.load(f).get("displayName") or page_id
            except (OSError, ValueError):
                nomes_pagina[page_id] = page_id
        return nomes_pagina[page_id]

    for f in sorted(definition.rglob("*.json")):
        try:
            texto = f.read_text(encoding="utf-8-sig")
            if _VARIATION_TOKEN not in texto:
                continue
            data = json.loads(texto)
        except (OSError, ValueError):
            print(f"[AVISO] Não consegui ler '{f}' ao procurar a hierarquia de datas. Ignorado.")
            continue
        partes = f.relative_to(definition).parts
        if partes[0] == "pages" and len(partes) > 3 and partes[2] == "visuals":
            tipo = (data.get("visual") or {}).get("visualType", "") if isinstance(data, dict) else ""
            onde = f"página '{nome_pagina(partes[1])}' — visual {tipo}".rstrip()
        elif partes[0] == "pages" and len(partes) > 1:
            onde = f"página '{nome_pagina(partes[1])}' — filtro da página"
        elif partes[0] == "bookmarks":
            nome = data.get("displayName", f.stem) if isinstance(data, dict) else f.stem
            onde = f"indicador (bookmark) '{nome}'"
        elif partes == ("report.json",):
            onde = "filtro do relatório"
        else:
            onde = "/".join(partes)
        refs: list[tuple[str, str]] = []
        _find_variation_refs(data, refs, _source_path=str(f))
        usos.extend((t, c, onde) for t, c in refs)
    return usos


def _date_hierarchy_legacy(report_json_path: Path) -> list[tuple[str, str, str]]:
    with open(report_json_path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    usos: list[tuple[str, str, str]] = []

    def ler(texto, onde: str) -> None:
        if not isinstance(texto, str) or _VARIATION_TOKEN not in texto:
            return
        try:
            obj = json.loads(texto)
        except ValueError:
            print(f"[AVISO] Trecho malformado em '{report_json_path}' ({onde}) ao procurar a hierarquia de datas. Ignorado.")
            return
        aliases: dict[str, str] = {}
        _collect_aliases(obj, aliases)
        refs: list[tuple[str, str]] = []
        _find_variation_refs(obj, refs, aliases or None, _source_path=str(report_json_path))
        usos.extend((t, c, onde) for t, c in refs)

    for section in data.get("sections", []):
        pagina = section.get("displayName") or section.get("name", "")
        ler(section.get("filters"), f"página '{pagina}' — filtro da página")
        for vc in section.get("visualContainers", []):
            try:
                tipo = json.loads(vc.get("config") or "{}").get("singleVisual", {}).get("visualType", "")
            except ValueError:
                tipo = ""
            onde = f"página '{pagina}' — visual {tipo}".rstrip()
            for chave in ("config", "filters", "query", "dataTransforms"):
                ler(vc.get(chave), onde)
    ler(data.get("filters"), "filtro do relatório")
    ler(data.get("config"), "configuração do relatório (ex: indicadores)")
    return usos


def parse_date_hierarchy_usages(report_folder: Path) -> list[tuple[str, str, str]]:
    """
    (tabela, coluna de data, onde) de cada uso da hierarquia automática de
    datas no relatório — visuais, filtros de página/relatório e indicadores
    (bookmarks), no formato PBIR ou legado. Sem repetição. Lista vazia se o
    relatório não existir ou não usar a hierarquia.
    """
    definition = report_folder / "definition"
    if (definition / "pages").exists():
        usos = _date_hierarchy_pbir(definition)
    elif (report_folder / "report.json").exists():
        usos = _date_hierarchy_legacy(report_folder / "report.json")
    else:
        return []
    return sorted(set(usos))