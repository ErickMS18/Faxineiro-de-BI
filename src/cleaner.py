"""
Limpeza automática de colunas sem uso — gera uma CÓPIA limpa do modelo.

Princípio inegociável (o mesmo do resto da ferramenta): o modelo ORIGINAL
nunca é tocado. Este módulo só LÊ a pasta do modelo e ESCREVE numa pasta
separada (BIs_Limpos/{área}/{modelo, 20 primeiros caracteres}_{data}),
nunca dentro da área do Git.
O detalhe do que foi removido ou mantido (com o motivo) entra no próprio
XLSX da auditoria (bloco no Resumo + colunas limpeza/motivo_limpeza no
Detalhe) — quem monta isso é o export_report, a partir do CleanResult
devolvido aqui. Não há relatório separado. Antes e depois da limpeza, uma "impressão digital" (caminho, tamanho e data
de modificação) dos arquivos originais é comparada: se algo mudou, a
execução aborta com erro.

Escopo desta versão: SÓ COLUNAS (tabelas inteiras ficam de fora).

Uma coluna só é removida se:
  - está "não utilizada" no cruzamento, sem exceção cadastrada e sem
    incerteza (ColumnVerdict.is_flagged), E
  - passa por todas as travas (_protection_reason) — qualquer dúvida mantém
    a coluna e registra o motivo no relatório, E
  - o arquivo editado, relido pelo próprio parser, continua idêntico ao
    original menos as colunas removidas (se não, o arquivo NÃO é alterado).

Como remover uma coluna tira um uso de outras (ex: coluna B só era usada na
fórmula da coluna calculada A, que estava morta), a limpeza roda em passadas
até não haver mais nada a remover (limite de MAX_PASSES).

No fim, uma verificação de integridade varre TODOS os JSON do relatório da
cópia (filtros de relatório/página/visual, formatação, bookmarks...), por
conta própria — sem passar pelo report_parser —, e se algum citar uma coluna
que a limpeza removeu, a limpeza falha e a cópia é apagada. Um filtro
apontando pra coluna que não existe não dá erro no Desktop: ele só deixa de
filtrar, e os visuais passam a mostrar dados a mais em silêncio.
"""

from __future__ import annotations
import contextlib
import json
import io
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from parsers.tmdl_parser import parse_tmdl_file, parse_tables_folder
from parsers.tmdl_names import unquote_tmdl_name, split_declaration
from cross_reference import (
    build_dax_usage_set, iter_dax_column_refs,
    DAX_COLUMN_REF_PATTERN, UNQUALIFIED_REF_PATTERN,
)
from model_analysis import ModelAnalysis, analyze_model, extract_avisos
from discovery import ModelInfo
from project_paths import CLEAN_DIR, exceptions_file_for
# Tabelas de Auto Date/Time: a solução é desligar o recurso no Desktop
# (manual, como o aviso do relatório diz), não apagar colunas delas.
from severity import is_auto_date_table


MAX_PASSES = 10

# Limite de caminho do Windows com "caminhos longos" desligado (o padrão):
# 260 incluindo o terminador; pastas, 12 a menos (CreateDirectory reserva
# espaço pra um nome 8.3). Acima disso a cópia falha no meio — e, mesmo que
# o Python conseguisse gravar, o Power BI Desktop não abriria a cópia.
MAX_FILE_PATH = 259
MAX_DIR_PATH = 247
# Trecho do nome do modelo no nome da pasta da cópia: mantém a pasta
# reconhecível sem estourar o limite acima (o nome completo continua no
# .pbip e nas pastas .SemanticModel/.Report dentro dela).
COPY_NAME_CHARS = 20

# Motivo de "mantida" quando a tabela inteira ficaria sem colunas (a visão da
# carteira conta as tabelas inteiras sem uso por ele).
WHOLE_TABLE_UNUSED_REASON = "todas as colunas da tabela estão sem uso — avaliar a tabela inteira (fora do escopo desta versão)"


@dataclass
class RemovedColumn:
    table: str
    column: str
    is_calculated: bool
    pass_number: int
    # Só pra remoções em cascata (passada > 1): quais colunas, também
    # removidas, eram as únicas que usavam esta no modelo original
    # ("Total" se for da mesma tabela, "Tabela.Coluna" se de outra).
    used_by: list[str] = field(default_factory=list)


@dataclass
class KeptColumn:
    table: str
    column: str
    reason: str


@dataclass
class CleanResult:
    model_name: str
    output_dir: Path
    removed: list[RemovedColumn] = field(default_factory=list)
    kept: list[KeptColumn] = field(default_factory=list)
    passes: int = 0
    total_columns_before: int = 0
    total_columns_after: int = 0
    warnings: list[str] = field(default_factory=list)
    queries_adjusted: list[str] = field(default_factory=list)  # tabelas cuja consulta M ganhou o passo de remoção

    @property
    def kept_auto_date(self) -> int:
        """Mantidas por serem de tabelas de Auto Date/Time. Contadas à parte:
        são lixo de verdade, só que saem desligando o recurso no Desktop —
        somá-las às "mantidas por segurança" fazia o modelo parecer limpo."""
        return sum(1 for k in self.kept if is_auto_date_table(k.table))

    @property
    def kept_safety(self) -> int:
        return len(self.kept) - self.kept_auto_date


# ---------------------------------------------------------------------------
# Texto / TMDL em baixo nível
# ---------------------------------------------------------------------------

def _indent(line: str) -> int:
    return len(line) - len(line.lstrip("\t"))


def _split_keepends(text: str) -> list[str]:
    """Divide em linhas mantendo o terminador original (\\n ou \\r\\n) de cada uma.
    (str.splitlines também quebra em separadores raros — U+2028, \\x0b... — que
    podem aparecer dentro de um comentário DAX e bagunçariam a edição.)"""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def _fingerprint(folder: Path | None) -> dict[str, tuple[int, int]]:
    if folder is None or not folder.exists():
        return {}
    return {
        str(p.relative_to(folder)): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in folder.rglob("*") if p.is_file()
    }


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def remove_columns_from_text(text: str, names: set[str]) -> tuple[str, int]:
    """
    Remove de um .tmdl de tabela os blocos "column X" (X em `names`, sem aspas).
    O bloco é: comentários /// imediatamente acima + a linha "column", tudo o
    que está indentado abaixo (propriedades, fórmula de várias linhas, bloco
    entre crases) + as linhas em branco até o próximo item de indentação 1.
    Todo o resto do arquivo, incluindo o terminador de linha, fica byte a byte.
    """
    lines = _split_keepends(text)
    out: list[str] = []
    removed = 0
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if _indent(line) == 1 and stripped.startswith("column "):
            raw_name, _ = split_declaration(stripped[len("column "):])
            if unquote_tmdl_name(raw_name) in names:
                while out and out[-1].strip().startswith("///") and _indent(out[-1]) == 1:
                    out.pop()
                in_fence = line.count("```") % 2 == 1
                j = i + 1
                while j < n:
                    nxt = lines[j]
                    if in_fence:  # dentro de crases triplas, tudo pertence ao bloco
                        if nxt.count("```") % 2 == 1:
                            in_fence = False
                        j += 1
                        continue
                    if not nxt.strip():
                        j += 1
                        continue
                    if _indent(nxt) <= 1:
                        break
                    if nxt.count("```") % 2 == 1:
                        in_fence = True
                    j += 1
                i = j
                removed += 1
                continue
        out.append(line)
        i += 1
    return "".join(out), removed


FAXINEIRO_STEP = '#"Colunas removidas pelo Faxineiro"'
_ORIGIN_STEP = '#"Origem (Faxineiro)"'
_SIMPLE_RESULT = re.compile(r'^(#"(?:[^"]|"")*"|[A-Za-z_][\w.]*)$')
_FAX_LINE = re.compile(r'^(?P<pre>.*Table\.RemoveColumns\((?P<src>.+?), )\{(?P<names>.*)\}(?P<post>, MissingField\.Ignore\).*)$')


def _m_literal(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _m_names(list_text: str) -> list[str]:
    return [n.replace('""', '"') for n in re.findall(r'"((?:[^"]|"")*)"', list_text)]


def m_with_removed_columns(expr_lines: list[str], names: set[str]) -> list[str] | None:
    """
    Recebe as linhas da expressão M de uma partition (sem terminador de
    linha) e devolve as linhas com um passo final
        #"Colunas removidas pelo Faxineiro" = Table.RemoveColumns(<resultado>, {...}, MissingField.Ignore)
    — o mesmo tipo de passo que o Power BI Desktop cria quando se exclui
    uma coluna. Sem isso, o Desktop recria a coluna ao atualizar, porque a
    consulta continua devolvendo o dado.

    Três modos, nesta ordem:
      1. o passo do Faxineiro já existe (passada anterior): só amplia a lista;
      2. "let ... in <passo>" simples: acrescenta o passo antes do "in"
         (fica visível e editável em "Etapas Aplicadas" como qualquer outro);
      3. qualquer outro formato: envolve a consulta inteira num let externo.
    MissingField.Ignore: se a coluna já não existir, a consulta não quebra.
    Devolve None se não houver expressão.
    """
    idx = [i for i, l in enumerate(expr_lines) if l.strip()]
    if not idx:
        return None
    lines = list(expr_lines)
    wanted = sorted(names)

    for i in idx:  # 1. passo já existe
        if lines[i].strip().startswith(FAXINEIRO_STEP + " = Table.RemoveColumns("):
            m = _FAX_LINE.match(lines[i])
            if not m:
                return None
            atuais = _m_names(m.group("names"))
            todos = atuais + [n for n in wanted if n not in atuais]
            lines[i] = m.group("pre") + "{" + ", ".join(_m_literal(n) for n in todos) + "}" + m.group("post")
            return lines

    lista = "{" + ", ".join(_m_literal(n) for n in wanted) + "}"
    ultimo = idx[-1]
    em = [i for i in idx if lines[i].strip() == "in"]
    # 2. "in" é a penúltima linha não vazia e o resultado é um nome de passo
    if len(idx) >= 2 and em and em[-1] == idx[-2]:
        i_in = em[-1]
        resultado = lines[ultimo].strip()
        antes = [i for i in idx if i < i_in]
        if _SIMPLE_RESULT.match(resultado) and antes and "//" not in lines[antes[-1]]:
            recuo = lines[ultimo][: len(lines[ultimo]) - len(lines[ultimo].lstrip())]
            lines[antes[-1]] = lines[antes[-1]].rstrip() + ","
            novo_passo = f"{recuo}{FAXINEIRO_STEP} = Table.RemoveColumns({resultado}, {lista}, MissingField.Ignore)"
            lines[ultimo] = recuo + FAXINEIRO_STEP
            return lines[:i_in] + [novo_passo] + lines[i_in:]

    # 3. envolve a consulta inteira
    primeiro = lines[idx[0]]
    recuo = primeiro[: len(primeiro) - len(primeiro.lstrip())]
    return (
        [f"{recuo}let", f"{recuo}    {_ORIGIN_STEP} ="]
        + lines
        + [
            f"{recuo}    , {FAXINEIRO_STEP} = Table.RemoveColumns({_ORIGIN_STEP}, {lista}, MissingField.Ignore)",
            f"{recuo}in",
            f"{recuo}    {FAXINEIRO_STEP}",
        ]
    )


def add_remove_step_to_text(text: str, names: set[str]) -> str | None:
    """Aplica m_with_removed_columns na partition "= m" de um .tmdl de tabela,
    preservando o resto do arquivo e o terminador de linha. None se o
    arquivo não tem uma source M num formato reconhecido."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    p = next((i for i, l in enumerate(lines) if _indent(l) == 1 and l.strip().startswith("partition ")
              and l.strip().split("=", 1)[-1].strip() == "m"), None)
    if p is None:
        return None
    s_i = next((i for i in range(p + 1, len(lines)) if lines[i].strip() and _indent(lines[i]) <= 1), len(lines))
    src = next((i for i in range(p + 1, s_i) if _indent(lines[i]) >= 2 and lines[i].strip().startswith("source =")), None)
    if src is None:
        return None
    head = lines[src].strip()
    if head == "source =":
        lim = _indent(lines[src])
        fim = src + 1
        while fim < len(lines) and (not lines[fim].strip() or _indent(lines[fim]) > lim):
            fim += 1
        while fim > src + 1 and not lines[fim - 1].strip():
            fim -= 1  # linhas em branco do fim ficam fora da região
        ini = src + 1
    elif head.startswith("source =") and head.endswith("```"):
        ini = src + 1
        fim = next((i for i in range(ini, len(lines)) if lines[i].strip() == "```"), None)
        if fim is None:
            return None
    else:
        return None
    novo = m_with_removed_columns(lines[ini:fim], names)
    if novo is None:
        return None
    return nl.join(lines[:ini] + novo + lines[fim:])


_SEMANTIC_LINK = re.compile(
    r'"TableName"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"TableItemName"\s*:\s*"((?:[^"\\]|\\.)*)"'
)


def _json_str(s: str) -> str:
    try:
        return json.loads('"' + s + '"')
    except ValueError:
        return s


@dataclass
class TmdlScan:
    """O que a limpeza precisa do TMDL além do que o tmdl_parser entrega,
    lido numa varredura só (_scan_tmdl). Chaves (tabela, coluna) em minúsculas."""
    # Colunas que o cruzamento não enxerga mas que sustentam outra parte do
    # modelo: alvo de sortByColumn, nível de hierarquia e alvo de vínculo
    # interno do Power BI (annotation __PBI_SemanticLinks — ex: a coluna
    # "(grupos)" criada por "Novo grupo", que a coluna de origem cita pelo
    # nome; apagá-la deixa o vínculo quebrado e o modelo não abre). -> motivo
    protected: dict[tuple[str, str], str] = field(default_factory=dict)
    display: dict[tuple[str, str], str] = field(default_factory=dict)  # -> "Tabela.Coluna" com a grafia original
    # {tabela: (modo da partition, texto cru do bloco da partition)}, lido
    # direto do .tmdl. Independe do parser ter conseguido extrair a expressão:
    # se a partition é "= calculated" mas a expressão não foi capturada
    # (formato que o parser ainda não lê), a limpeza ainda sabe que a tabela
    # é calculada e tem o texto cru pra procurar referências.
    partitions: dict[str, tuple[str, str]] = field(default_factory=dict)
    sort_owners: dict[tuple[str, str], list[str]] = field(default_factory=dict)  # alvo -> colunas que se ordenam por ele
    files: dict[str, Path] = field(default_factory=dict)  # tabela -> arquivo .tmdl


def _scan_tmdl(tables_folder: Path) -> TmdlScan:
    scan = TmdlScan()
    for f in tables_folder.glob("*.tmdl"):
        table_name, block, owner = None, "", None
        mode, partition_lines, in_partition = "", [], False
        for raw in f.read_text(encoding="utf-8-sig").split("\n"):
            line = raw.rstrip("\r")
            ind, content = _indent(line), line.strip()
            if ind == 0 and content.startswith("table "):
                table_name = unquote_tmdl_name(content[len("table "):])
                continue

            # Partition: linhas em branco dentro do bloco entram no texto cru.
            if content and ind <= 1:
                in_partition = False
            if ind == 1 and content.startswith("partition "):
                mode = content.split("=", 1)[1].strip() if "=" in content else ""
                partition_lines, in_partition = [content], True
            elif in_partition:
                partition_lines.append(content)

            if not content or table_name is None:
                continue
            if ind == 1:
                block = content.split(None, 1)[0]
                owner = unquote_tmdl_name(split_declaration(content[len("column "):])[0]) if block == "column" else None
            if "TableItemName" in content:
                for m in _SEMANTIC_LINK.finditer(content):
                    alvo_t, alvo_c = _json_str(m.group(1)), _json_str(m.group(2))
                    trecho = content[m.end(): m.end() + 120]
                    if "UsedInGroup" in trecho:
                        motivo = (f"é coluna de grupo ligada a '{owner or table_name}' — "
                                  "para removê-la, exclua o grupo pelo Power BI Desktop")
                    else:
                        motivo = f"é citada num vínculo interno do Power BI em '{owner or table_name}' (__PBI_SemanticLinks)"
                    key = (alvo_t.casefold(), alvo_c.casefold())
                    scan.protected.setdefault(key, motivo)
                    scan.display.setdefault(key, f"{alvo_t}.{alvo_c}")
            if ind == 2 and block == "column" and content.startswith("sortByColumn:"):
                alvo = unquote_tmdl_name(content.split(":", 1)[1])
                key = (table_name.casefold(), alvo.casefold())
                scan.protected[key] = "é usada como ordenação (sortByColumn) de outra coluna"
                scan.display.setdefault(key, f"{table_name}.{alvo}")
                if owner:
                    scan.sort_owners.setdefault(key, []).append(owner)
            elif ind == 3 and block == "hierarchy" and content.startswith("column:"):
                alvo = unquote_tmdl_name(content.split(":", 1)[1])
                key = (table_name.casefold(), alvo.casefold())
                scan.protected[key] = "é nível de uma hierarquia"
                scan.display.setdefault(key, f"{table_name}.{alvo}")
        if table_name is not None:
            scan.files[table_name] = f
            if mode:
                scan.partitions[table_name] = (mode, "\n".join(partition_lines))
    return scan


def _dangling_internal_refs(tables_folder: Path) -> list[str]:
    """Rede de segurança no fim da limpeza: referências internas do TMDL
    (sortByColumn, nível de hierarquia, __PBI_SemanticLinks) que apontam pra
    uma coluna que não existe mais na cópia. Não deveria acontecer — as
    travas existem pra isso —, mas se acontecer, a cópia provavelmente não
    abre no Desktop e o analista precisa saber."""
    tables = parse_tables_folder(tables_folder)
    existe = {(t.name.casefold(), c.name.casefold()) for t in tables for c in t.columns}
    scan = _scan_tmdl(tables_folder)
    quebradas = [
        f"{scan.display.get((t, c), f'{t}.{c}')} ({motivo.split(' — ')[0]})"
        for (t, c), motivo in scan.protected.items()
        if (t, c) not in existe and t in {x.name.casefold() for x in tables}
    ]
    return sorted(quebradas)


def _report_column_refs(report_folder: Path) -> dict[tuple[str, str], str]:
    """{(tabela, coluna) em minúsculas: onde} de toda referência a coluna em
    qualquer JSON do .Report — nó {"Property": coluna, "Expression":
    {"SourceRef": {"Entity": tabela}}}, ou {"Source": alias} resolvido pela
    lista "From" mais próxima. Textos que são JSON embutido (formato legado:
    "config", "filters"...) também são abertos. De propósito NÃO usa o
    report_parser: é a conferência independente dele. Arquivo ilegível
    levanta erro — sem ler, não dá pra garantir que a cópia está íntegra."""
    definition = report_folder / "definition"
    nomes_pagina: dict[str, str] = {}

    def pagina(page_id: str) -> str:
        if page_id not in nomes_pagina:
            try:
                dados = json.loads((definition / "pages" / page_id / "page.json").read_text(encoding="utf-8-sig"))
                nomes_pagina[page_id] = dados.get("displayName") or page_id
            except (OSError, ValueError, AttributeError):
                nomes_pagina[page_id] = page_id
        return nomes_pagina[page_id]

    def onde(f: Path) -> str:
        partes = f.relative_to(report_folder).parts
        if partes == ("definition", "report.json"):
            return "filtro do relatório"
        if partes[:2] == ("definition", "pages") and len(partes) > 3:
            if partes[3] == "page.json":
                return f"página '{pagina(partes[2])}'"
            return f"visual na página '{pagina(partes[2])}'"
        if partes[:2] == ("definition", "bookmarks"):
            return f"bookmark {f.stem}"
        return "/".join(partes)

    refs: dict[tuple[str, str], str] = {}
    for f in sorted(report_folder.rglob("*.json")):
        if "StaticResources" in f.relative_to(report_folder).parts:
            continue  # temas e imagens: não citam colunas
        try:
            raiz = json.loads(f.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            raise RuntimeError(f"não consegui ler {f.name} do relatório da cópia pra conferir os filtros ({e})") from e
        local = onde(f)
        pilha = [(raiz, {})]
        while pilha:
            no, aliases = pilha.pop()
            if isinstance(no, str):
                texto = no.strip()
                if texto[:1] in ("{", "["):
                    try:
                        pilha.append((json.loads(texto), {}))
                    except ValueError:
                        pass  # texto comum que só começa com chave/colchete
            elif isinstance(no, list):
                pilha.extend((item, aliases) for item in no)
            elif isinstance(no, dict):
                if isinstance(no.get("From"), list):
                    aliases = dict(aliases)
                    aliases.update({i["Name"]: i["Entity"] for i in no["From"]
                                    if isinstance(i, dict) and "Name" in i and "Entity" in i})
                expr, prop = no.get("Expression"), no.get("Property")
                ref = expr.get("SourceRef") if isinstance(expr, dict) else None
                if isinstance(prop, str) and isinstance(ref, dict):
                    tabela = ref.get("Entity") or aliases.get(ref.get("Source"))
                    if isinstance(tabela, str):
                        refs.setdefault((tabela.casefold(), prop.casefold()), local)
                pilha.extend((v, aliases) for v in no.values())
    return refs


def _broken_report_refs(report_folder: Path, removed: list[RemovedColumn]) -> list[str]:
    """Colunas removidas pela limpeza que o relatório da cópia ainda cita."""
    refs = _report_column_refs(report_folder)
    return sorted(
        f"{r.table}[{r.column}] ({refs[(r.table.casefold(), r.column.casefold())]})"
        for r in removed if (r.table.casefold(), r.column.casefold()) in refs
    )


def _referrers(table: str, column: str, original_tables, sort_owners, removed_keys) -> list[str]:
    """Colunas REMOVIDAS que, no modelo original, usavam table.column (em
    fórmula DAX ou como ordenação) — explica uma remoção em cascata."""
    alvo = (table.casefold(), column.casefold())
    achados: list[str] = []

    def rotulo(t_name, c_name):
        return c_name if t_name == table else f"{t_name}.{c_name}"

    for t in original_tables:
        for c in t.columns:
            if not c.expression or (t.name, c.name) not in removed_keys or (t.name, c.name) == (table, column):
                continue
            qualificadas = {(rt.casefold(), rc.casefold()) for rt, rc in iter_dax_column_refs(c.expression)}
            sem_prefixo = {n.casefold() for n in UNQUALIFIED_REF_PATTERN.findall(c.expression)} if t.name == table else set()
            if alvo in qualificadas or column.casefold() in sem_prefixo:
                achados.append(rotulo(t.name, c.name))
    for dono in sort_owners.get(alvo, []):
        if (table, dono) in removed_keys:
            achados.append(rotulo(table, dono))
    return list(dict.fromkeys(achados))


def _extra_reference_texts(model: ModelInfo) -> list[tuple[str, str]]:
    """Textos de lugares que o cruzamento NÃO analisa (RLS, perspectivas,
    bookmarks) — usados só como trava conservadora, por busca de texto."""
    texts: list[tuple[str, str]] = []
    definition = model.semantic_model_folder / "definition"
    candidates = list((definition / "roles").glob("*.tmdl")) if (definition / "roles").is_dir() else []
    candidates += [p for p in [definition / "perspectives.tmdl"] if p.exists()]
    if (definition / "perspectives").is_dir():
        candidates += list((definition / "perspectives").glob("*.tmdl"))
    for p in candidates:
        label = "RLS (roles)" if p.parent.name == "roles" else "perspectiva"
        texts.append((f"é citada em {label} ({p.name})", p.read_text(encoding="utf-8-sig", errors="replace")))
    bookmarks = model.report_folder / "definition" / "bookmarks"
    if model.has_report and bookmarks.is_dir():
        for p in bookmarks.glob("*.json"):
            texts.append((f"é citada em bookmark ({p.name})", p.read_text(encoding="utf-8-sig", errors="replace")))
    # Formato legado: os bookmarks ficam dentro do "config" do report.json
    # (texto JSON embutido), não numa pasta.
    legado = model.report_folder / "report.json"
    if model.has_report and not (model.report_folder / "definition" / "pages").exists() and legado.exists():
        config = json.loads(legado.read_text(encoding="utf-8-sig")).get("config") or ""
        if config:
            texts.append(("é citada na configuração do relatório (bookmarks, report.json)", config))
    return texts


def _mentions(name: str, text: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE) is not None


def _unqualified_dax_refs(tables) -> set[str]:
    """Nomes citados SEM prefixo de tabela em qualquer DAX do modelo
    (ex: "[Qtd] * [Preco]" dentro de uma coluna calculada). O cruzamento só
    reconhece Tabela[Coluna], então essas referências passam batido."""
    names: set[str] = set()
    for t in tables:
        texts = [m.expression for m in t.measures]
        texts += [c.expression for c in t.columns if c.expression]
        if t.calculated_table_expression:
            texts.append(t.calculated_table_expression)
        for text in texts:
            names.update(n.casefold() for n in UNQUALIFIED_REF_PATTERN.findall(text))
    return names


# ---------------------------------------------------------------------------
# Auditoria rápida (mesmo pipeline do audit_runner, via model_analysis,
# sem exportar XLSX)
# ---------------------------------------------------------------------------

def _audit(model: ModelInfo, exceptions_file: Path):
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        a = analyze_model(model, exceptions_file)
    return a.tables, a.usages, a.relationship_refs, a.verdicts, extract_avisos(log.getvalue())


def _plan_pass(model, tables, usages, rels, verdicts, blocked):
    """Decide, pra cada coluna 'is_flagged', se pode ser removida ou fica
    (com o motivo). Devolve ({tabela: {colunas a remover}}, [KeptColumn])."""
    scan = _scan_tmdl(model.semantic_model_folder / "definition" / "tables")
    structural, partitions = scan.protected, scan.partitions
    extra_texts = _extra_reference_texts(model)
    unqualified = _unqualified_dax_refs(tables)
    # Tabelas calculadas cuja expressão o parser NÃO conseguiu ler: o que elas
    # usam não entrou no cruzamento. Trava conservadora sobre o texto cru:
    # Tabela[Coluna] citada, [Coluna] sem prefixo, ou a tabela inteira citada
    # pelo nome (ex: uma cópia "= Fato_X") protegem as colunas correspondentes.
    unread = {t.name: partitions[t.name][1] for t in tables
              if partitions.get(t.name, ("", ""))[0] == "calculated" and not t.calculated_table_expression}
    unread_refs: dict[tuple[str, str], str] = {}
    unread_names: dict[str, str] = {}
    whole_tables: dict[str, str] = {}
    for calc_name, text in unread.items():
        for rt, rc in iter_dax_column_refs(text):
            unread_refs.setdefault((rt.casefold(), rc.casefold()), calc_name)
        for n in UNQUALIFIED_REF_PATTERN.findall(text):
            unread_names.setdefault(n.casefold(), calc_name)

    # Tabela citada SOZINHA (sem [Coluna] logo depois) dentro de QUALQUER
    # tabela calculada — lida pelo parser ou não — pode ter o esquema inteiro
    # copiado (ex: "= Dim_X", UNION('A','B'), ADDCOLUMNS(Dim_X, ...)). Apagar
    # uma coluna dela mudaria o esquema da calculada. Conservador de propósito:
    # SELECTCOLUMNS(T, ...) também protege T inteira.
    for t_calc in tables:
        modo, bruto = partitions.get(t_calc.name, ("", ""))
        if modo != "calculated" and not t_calc.calculated_table_expression:
            continue
        texto = DAX_COLUMN_REF_PATTERN.sub(" ", t_calc.calculated_table_expression or bruto)
        for t in tables:
            if t.name != t_calc.name and _mentions(t.name, texto):
                whole_tables.setdefault(t.name, t_calc.name)

    ci_used = {(t.casefold(), c.casefold()) for t, c in
               {(u.table, u.column) for u in usages} | build_dax_usage_set(tables) | rels}
    by_table = {t.name: t for t in tables}

    removable: dict[str, set[str]] = {}
    kept: list[KeptColumn] = []

    def keep(v, reason):
        kept.append(KeptColumn(v.table, v.column, reason))

    for v in verdicts:
        if not v.is_flagged:
            continue
        table = by_table[v.table]
        key = (v.table.casefold(), v.column.casefold())
        col = next(c for c in table.columns if c.name == v.column)

        if is_auto_date_table(v.table):
            keep(v, "tabela de Auto Date/Time — desligue o recurso no Power BI Desktop")
        elif (v.table, v.column) in blocked:
            keep(v, "a verificação do arquivo após a edição falhou — tabela mantida intacta")
        elif key in structural:
            keep(v, structural[key])
        elif v.table in whole_tables:
            keep(v, f"a tabela calculada {whole_tables[v.table]} usa esta tabela inteira (o esquema dela depende de todas as colunas)")
        elif key in unread_refs or v.column.casefold() in unread_names:
            origem = unread_refs.get(key) or unread_names.get(v.column.casefold())
            keep(v, f"pode ser usada pela tabela calculada {origem} (expressão num formato que a ferramenta ainda não lê)")
        elif key in ci_used:
            keep(v, "referenciada com diferença de maiúsculas/minúsculas no nome")
        elif v.column.casefold() in unqualified:
            keep(v, "citada sem prefixo de tabela em alguma fórmula DAX")
        else:
            hit = next((why for why, text in extra_texts if _mentions(v.column, text)), None)
            if hit:
                keep(v, hit)
            elif col.source_column == "":
                removable.setdefault(v.table, set()).add(v.column)   # coluna calculada
            elif table.source_expression:
                # Importada: além de sair do modelo, precisa sair da consulta M
                # (senão o Desktop a recria ao atualizar). Só remove se a
                # consulta tiver um formato que a ferramenta sabe ajustar.
                if m_with_removed_columns(table.source_expression.split("\n"), {col.source_column}) is not None:
                    removable.setdefault(v.table, set()).add(v.column)
                else:
                    keep(v, "a consulta Power Query desta tabela não pôde ser ajustada — a coluna voltaria ao atualizar")
            elif table.calculated_table_expression or partitions.get(v.table, ("", ""))[0] == "calculated":
                keep(v, "coluna de tabela calculada — o formato vem do DAX da tabela; remover exige reescrever o DAX")
            else:
                keep(v, "origem da tabela não reconhecida (nem partition M nem tabela calculada)")

    # Uma tabela não pode ficar sem nenhuma coluna.
    for tname, names in list(removable.items()):
        if len(names) >= len(by_table[tname].columns):
            for name in sorted(names):
                kept.append(KeptColumn(tname, name, WHOLE_TABLE_UNUSED_REASON))
            del removable[tname]
    return removable, kept


def plan_first_pass(model: ModelInfo, analysis: ModelAnalysis) -> tuple[dict[str, set[str]], list[KeptColumn]]:
    """O que a 1ª passada da limpeza removeria/manteria, sem copiar nada
    (a cascata das passadas seguintes não entra). Usada pela visão da carteira."""
    return _plan_pass(model, analysis.tables, analysis.usages, analysis.relationship_refs, analysis.verdicts, set())


def _same_except(before, after, removed_names: set[str], expected_source: str | None = None) -> bool:
    """O arquivo editado, relido, tem que ser o original menos as colunas
    removidas — e, se a consulta M foi ajustada, com a source esperada."""
    if before is None or after is None:
        return False
    if expected_source is None:
        expected_source = before.source_expression
    expected = [vars(c) for c in before.columns if c.name not in removed_names]
    return (
        before.name == after.name
        and expected == [vars(c) for c in after.columns]
        and [vars(m) for m in before.measures] == [vars(m) for m in after.measures]
        and before.calculated_table_expression == after.calculated_table_expression
        and expected_source == after.source_expression
        and not ({c.name for c in after.columns} & removed_names)
    )


# ---------------------------------------------------------------------------
# Cópia, relatório e ponto de entrada
# ---------------------------------------------------------------------------

def _longest_copy_paths(model: ModelInfo, dest: Path) -> tuple[int, int]:
    """(maior caminho de arquivo, maior caminho de pasta) que a cópia teria em
    dest — mesma lista que _copy_model copia. Calculado ANTES de copiar."""
    maior_arq = len(str(dest / model.pbip_file.name)) if model.pbip_file else 0
    maior_pasta = len(str(dest))
    for pasta in [model.semantic_model_folder] + ([model.report_folder] if model.has_report else []):
        maior_pasta = max(maior_pasta, len(str(dest / pasta.name)))
        for p in pasta.rglob("*"):
            if p.name == "cache.abf":
                continue
            tamanho = len(str(dest / pasta.name / p.relative_to(pasta)))
            if p.is_dir():
                maior_pasta = max(maior_pasta, tamanho)
            else:
                maior_arq = max(maior_arq, tamanho)
    return maior_arq, maior_pasta


def _remove_partial_copy(out_dir: Path) -> None:
    """Apaga a cópia que ESTA execução criou e não terminou. O prefixo \\\\?\\
    deixa o Windows apagar mesmo arquivos com caminho acima do limite."""
    alvo = str(out_dir.resolve())
    if sys.platform == "win32":
        alvo = "\\\\?\\" + alvo
    shutil.rmtree(alvo, ignore_errors=True)


def _copy_model(model: ModelInfo, dest: Path, warnings: list[str]) -> ModelInfo:
    ignore = shutil.ignore_patterns("cache.abf")  # cache de dados do Desktop: ficaria desatualizado
    if model.pbip_file is not None and model.pbip_file.exists():
        shutil.copy2(model.pbip_file, dest / model.pbip_file.name)
    else:
        warnings.append("Arquivo .pbip não encontrado — a cópia contém só as pastas do modelo/relatório.")
    sem = dest / model.semantic_model_folder.name
    shutil.copytree(model.semantic_model_folder, sem, ignore=ignore)
    rep = dest / model.report_folder.name
    if model.has_report:
        shutil.copytree(model.report_folder, rep, ignore=ignore)
    return ModelInfo(
        name=model.name, area=model.area, semantic_model_folder=sem,
        report_folder=rep, has_report=model.has_report,
        pbip_file=(dest / model.pbip_file.name) if model.pbip_file else None,
    )


def run_clean(
    model_info: ModelInfo,
    exceptions_file: Path | None = None,
    output_root: Path | None = None,
) -> CleanResult:
    """
    Gera, em output_root/{área}/{modelo[:20]}_{data}/, uma cópia do modelo
    sem as colunas sem uso que passam por todas as travas, e devolve o que
    foi removido/mantido (com motivos) pra entrar no relatório da auditoria.
    Levanta exceção se o destino ficar dentro do modelo original, se algum
    caminho da cópia passar do limite do Windows (nada é copiado) ou se o
    original mudar. Se falhar depois de criar a pasta da cópia, ela é apagada.
    """
    output_root = output_root or CLEAN_DIR
    exceptions_file = exceptions_file or exceptions_file_for(model_info.name)

    source_dirs = [model_info.semantic_model_folder] + ([model_info.report_folder] if model_info.has_report else [])
    for d in source_dirs:
        if _is_inside(output_root, d) or _is_inside(d, output_root):
            raise ValueError(f"A pasta de saída ({output_root}) não pode ficar dentro nem acima do modelo original ({d}).")

    before = [_fingerprint(d) for d in source_dirs]

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    nome_curto = model_info.name[:COPY_NAME_CHARS].rstrip(" .")  # Windows não aceita pasta terminada em espaço/ponto
    out_dir = output_root / model_info.area / f"{nome_curto}_{stamp}"
    sufixo = 2
    while out_dir.exists():  # duas execuções no mesmo segundo (ex: "Rodar novamente" rápido)
        out_dir = output_root / model_info.area / f"{nome_curto}_{stamp}_{sufixo}"
        sufixo += 1

    maior_arq, maior_pasta = _longest_copy_paths(model_info, out_dir)
    if maior_arq > MAX_FILE_PATH or maior_pasta > MAX_DIR_PATH:
        raise ValueError(
            f"o caminho da cópia ficaria com {max(maior_arq, maior_pasta)} caracteres, acima do limite "
            f"do Windows (260) — nem o Power BI Desktop abriria. Mova a pasta do Faxineiro para um "
            f"local mais curto (ex: C:\\Faxineiro) e rode de novo."
        )

    out_dir.mkdir(parents=True, exist_ok=False)  # criada AGORA, por esta execução
    try:
        return _clean_into(model_info, out_dir, exceptions_file, source_dirs, before)
    except Exception:
        _remove_partial_copy(out_dir)  # sem cópia pela metade em BIs_Limpos
        raise


def _clean_into(model_info: ModelInfo, out_dir: Path, exceptions_file: Path,
                source_dirs: list[Path], before: list) -> CleanResult:
    """Corpo da limpeza (out_dir já criada e vazia): copia, roda as passadas
    e confere que o original não mudou."""
    warnings: list[str] = []
    result = CleanResult(model_name=model_info.name, output_dir=out_dir, warnings=warnings)

    clean = _copy_model(model_info, out_dir, warnings)
    tables_folder = clean.semantic_model_folder / "definition" / "tables"
    blocked: set[tuple[str, str]] = set()
    seen_avisos: set[str] = set()
    kept: list[KeptColumn] = []

    for pass_no in range(1, MAX_PASSES + 1):
        tables, usages, rels, verdicts, avisos = _audit(clean, exceptions_file)
        warnings.extend(a for a in avisos if a not in seen_avisos)
        seen_avisos.update(avisos)
        if pass_no == 1:
            result.total_columns_before = sum(len(t.columns) for t in tables)
            # Estado ORIGINAL (a cópia ainda não foi editada), usado no fim
            # pra explicar as remoções em cascata.
            original_tables = tables
            sort_owners = _scan_tmdl(tables_folder).sort_owners
        result.total_columns_after = sum(len(t.columns) for t in tables)
        result.passes = pass_no

        removable, kept = _plan_pass(clean, tables, usages, rels, verdicts, blocked)
        if not removable:
            break

        files = _scan_tmdl(tables_folder).files
        by_table = {t.name: t for t in tables}
        calculated = {(t.name, c.name): c.source_column == "" for t in tables for c in t.columns}
        for tname, names in removable.items():
            path = files[tname]
            original_bytes = path.read_bytes()
            text = original_bytes.decode("utf-8")
            new_text, n = remove_columns_from_text(text, names)
            if n != len(names):
                blocked.update((tname, nm) for nm in names)
                warnings.append(f"{tname}: esperava remover {len(names)} coluna(s) e o editor achou {n} — tabela mantida intacta.")
                continue
            # Importadas também saem da consulta M (senão voltam ao atualizar).
            tabela = by_table[tname]
            m_names = {c.source_column for c in tabela.columns if c.name in names and c.source_column}
            expected_source = None
            if m_names:
                ajustado = add_remove_step_to_text(new_text, m_names)
                esperado = m_with_removed_columns(tabela.source_expression.split("\n"), m_names)
                if ajustado is None or esperado is None:
                    blocked.update((tname, nm) for nm in names)
                    warnings.append(f"{tname}: não consegui ajustar a consulta Power Query — tabela mantida intacta.")
                    continue
                new_text = ajustado
                expected_source = "\n".join(l.strip() for l in esperado if l.strip())
            path.write_bytes(new_text.encode("utf-8"))
            if not _same_except(tabela, parse_tmdl_file(path), names, expected_source):
                path.write_bytes(original_bytes)  # desfaz
                blocked.update((tname, nm) for nm in names)
                warnings.append(f"{tname}: a verificação após a edição falhou — arquivo restaurado, tabela mantida intacta.")
                continue
            result.removed.extend(RemovedColumn(tname, nm, calculated[(tname, nm)], pass_no) for nm in sorted(names))
            if m_names and tname not in result.queries_adjusted:
                result.queries_adjusted.append(tname)
        # Sem progresso, mas com colunas bloqueadas: a próxima passada as lista
        # em "Mantidas" com o motivo e encerra (cada passada ou remove algo ou
        # bloqueia algo, então o laço sempre termina).
    else:
        warnings.append(f"Limite de {MAX_PASSES} passadas atingido — rode a limpeza de novo na cópia para continuar.")

    for ref in _dangling_internal_refs(tables_folder):
        warnings.append(f"A cópia tem uma referência interna quebrada e pode não abrir no Desktop: {ref}")

    # Filtro/visual citando coluna removida: o Desktop não acusa erro, o
    # filtro só para de filtrar. Por isso aqui é falha (a cópia é apagada
    # pelo run_clean), não aviso.
    if clean.has_report:
        quebradas = _broken_report_refs(clean.report_folder, result.removed)
        if quebradas:
            raise RuntimeError(
                "cópia descartada por segurança — o relatório usa coluna(s) que a limpeza "
                "removeria e os filtros/visuais mudariam sem aviso: " + "; ".join(quebradas)
            )

    # Relê o estado final pra os totais refletirem exatamente o que está em disco.
    final_tables = parse_tables_folder(tables_folder)
    result.total_columns_after = sum(len(t.columns) for t in final_tables)
    result.kept = kept

    after = [_fingerprint(d) for d in source_dirs]
    if before != after:
        raise RuntimeError("O modelo original foi alterado durante a limpeza — isso não deveria acontecer. Abortado.")

    removed_keys = {(r.table, r.column) for r in result.removed}
    for r in result.removed:
        if r.pass_number > 1:
            r.used_by = _referrers(r.table, r.column, original_tables, sort_owners, removed_keys)
    return result