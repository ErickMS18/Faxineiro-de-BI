"""
Extrai, a partir do texto cru de source_expression (M/Power Query) de cada
tabela, de onde os dados do modelo vêm: SQL Server (banco.schema.tabela),
Excel/arquivo, ou dados colados/estáticos direto no Power Query (sem
conexão externa nenhuma). Agrega o resultado por MODELO inteiro (todas as
tabelas do .pbip), não por tabela individual — o objetivo é um aviso
único, no estilo do aviso de Auto Date/Time, listando as fontes distintas
do BI.

Escopo deliberado: só origem, não fluxo de dados entre tabelas do BI.
"Melhor esforço" via regex sobre o texto — não é um parser de SQL completo,
então SQL dinâmico, PIVOT ou funções table-valued incomuns podem não ser
capturados; nesses casos o resultado cai em "não identificado" em vez de
arriscar um dado errado.
"""

import re
from dataclasses import dataclass, field

SOURCE_TYPE_SQL_SERVER = "sql_server"
SOURCE_TYPE_EXCEL = "excel"
SOURCE_TYPE_SHAREPOINT = "sharepoint"
SOURCE_TYPE_WEB = "web"
SOURCE_TYPE_DADOS_COLADOS = "dados_colados"
SOURCE_TYPE_NAO_IDENTIFICADO = "nao_identificado"


@dataclass
class TableSourceLineage:
    """Origem de UMA tabela do BI (uso interno, insumo da agregação)."""
    table_name: str
    source_type: str
    server: str = ""
    connection_database: str = ""
    sql_tables: list[str] = field(default_factory=list)         # com schema conhecido
    sql_tables_sem_schema: list[str] = field(default_factory=list)  # schema não especificado na query
    file_name: str = ""
    sharepoint_site: str = ""
    web_url: str = ""


@dataclass
class ModelSourceSummary:
    """Resumo agregado de TODO o modelo — isso que vira o aviso no relatório."""
    sql_servers: list[str] = field(default_factory=list)              # ex: ["SERVIDOR\\INSTANCIA"]
    sql_tables: list[str] = field(default_factory=list)                # ex: ["DW.dbo.Dim_Produto", ...]
    sql_tables_sem_schema: list[str] = field(default_factory=list)     # ex: ["DW.Fato_Vendas"]
    excel_files: list[str] = field(default_factory=list)               # ex: ["Cadastro.xlsx"]
    sharepoint_sites: list[str] = field(default_factory=list)          # ex: ["https://.../sites/Equipe..."]
    web_urls: list[str] = field(default_factory=list)                  # ex: ["https://api.bcb.gov.br/..."]
    tabelas_dados_colados: list[str] = field(default_factory=list)     # nomes de tabela do BI
    tables_nao_identificadas: list[str] = field(default_factory=list)  # nomes de tabela do BI


def _normalize_m_escapes(text: str) -> str:
    """
    O Power Query/M escapa caracteres de controle dentro de strings como
    texto literal (#(lf), #(cr), #(tab)) em vez de caractere real. Isso é
    invisível pra quem lê o M no editor, mas quebra qualquer regex que
    dependa de \\s real logo depois de uma palavra-chave (ex: "WITH#(lf)
    nome AS (" não bate com "\\s*" porque não há espaço de verdade ali —
    "#", "(", "l", "f", ")" não são espaço). Normalizado uma vez, no
    início, pra todos os regexes abaixo trabalharem sobre texto consistente.
    """
    return (
        text.replace("#(lf)", " ")
        .replace("#(cr)", " ")
        .replace("#(tab)", " ")
    )


# Sql.Database("servidor", "banco" [, [Query="..."]])
_SQL_DATABASE_RE = re.compile(r'Sql\.Database\(\s*"([^"]*)"\s*,\s*"([^"]*)"')

# Sql.Databases("servidor") — plural, lista os bancos do servidor sem
# escolher um. O banco específico vem depois por navegação M, não como
# argumento da função: Fonte{[Name="DW"]}[Data]. Padrão visto em modelos
# reais junto com passagem direta (sem SQL cru) via Schema/Item — os dois
# juntos cobrem o mesmo caso que Sql.Database(server, banco) cobre.
_SQL_DATABASES_RE = re.compile(r'Sql\.Databases\(\s*"([^"]*)"', re.IGNORECASE)
_DB_NAME_NAV_RE = re.compile(r'\{\[Name="([^"]+)"\]\}', re.IGNORECASE)

# Referência de 3 partes: [banco].[schema].[tabela] ou banco.schema.tabela.
_TABLE_REF_3PART_RE = re.compile(
    r'\b(?:FROM|JOIN)\b\s+'
    r'\[?([A-Za-z0-9_]+)\]?\.\[?([A-Za-z0-9_]+)\]?\.\[?([A-Za-z0-9_]+)\]?\b',
    re.IGNORECASE,
)

# Referência de 2 partes: [schema].[tabela] ou schema.tabela (banco = o
# da conexão).
_TABLE_REF_2PART_RE = re.compile(
    r'\b(?:FROM|JOIN)\b\s+'
    r'\[?([A-Za-z0-9_]+)\]?\.\[?([A-Za-z0-9_]+)\]?\b',
    re.IGNORECASE,
)

# Referência de 1 parte: nome puro, sem schema nenhum (banco = o da
# conexão, schema = não especificado na query — não assumimos "dbo"
# silenciosamente, isso fica marcado como incerto no relatório).
_TABLE_REF_1PART_RE = re.compile(
    r'\b(?:FROM|JOIN)\b\s+\[?([A-Za-z0-9_]+)\]?\b',
    re.IGNORECASE,
)

# Nome de CTE: "WITH nome AS (" ou continuação "..., nome AS (". O \b só
# se aplica a WITH — colocá-lo também antes da vírgula não funciona, porque
# a vírgula de continuação normalmente vem logo depois de ")" (fim da CTE
# anterior), e \b nunca bate entre dois caracteres não-palavra (")" e ",").
# Precisa rodar sobre o texto JÁ normalizado (ver _normalize_m_escapes) —
# senão "WITH#(lf)nome" não bate por falta de espaço real entre as palavras.
_CTE_NAME_RE = re.compile(r'(?:\bWITH\b|,)\s*([A-Za-z0-9_]+)\s+AS\s*\(', re.IGNORECASE)

# Passagem direta sem SQL cru: Fonte{[Schema="dbo",Item="Dim_Cliente"]}[Data]
_SCHEMA_ITEM_RE = re.compile(r'\{\[Schema="([^"]+)"\s*,\s*Item="([^"]+)"\]\}')

_EXCEL_HINT_RE = re.compile(
    r'Excel\.Workbook\(|Folder\.Files\(|Csv\.Document\(', re.IGNORECASE
)
# Padrão 1: Folder.Files + acesso por Name="arquivo.xlsx".
_EXCEL_FILENAME_RE = re.compile(r'Name\s*=\s*"([^"]+\.xlsx?)"', re.IGNORECASE)
# Padrão 2: Excel.Workbook(File.Contents("caminho\...\arquivo.xlsx")).
_FILE_CONTENTS_RE = re.compile(r'File\.Contents\(\s*"([^"]+)"\s*\)', re.IGNORECASE)

# SharePoint (lista/biblioteca, não arquivo). Checado ANTES do Excel, porque
# um fluxo real pode ser SharePoint.Files(...) seguido de Excel.Workbook(...)
# — nesse caso a origem real é o SharePoint, e "Excel" seria enganoso.
_SHAREPOINT_HINT_RE = re.compile(
    r'SharePoint\.(?:Tables|Files|Contents)\(', re.IGNORECASE
)
_SHAREPOINT_URL_RE = re.compile(
    r'SharePoint\.(?:Tables|Files|Contents)\(\s*"([^"]+)"', re.IGNORECASE
)

# Web/API externa via Web.Contents("url"). Comum pra fontes públicas (ex:
# API do Banco Central) ou APIs internas de terceiros.
_WEB_HINT_RE = re.compile(r'Web\.Contents\(', re.IGNORECASE)
_WEB_URL_RE = re.compile(r'Web\.Contents\(\s*"([^"]+)"', re.IGNORECASE)

# Dados colados/estáticos direto no Power Query — sem conexão externa
# nenhuma. Duas assinaturas cobertas: colar uma tabela via Ctrl+V /
# "Inserir dados" (gera Table.FromRows(Json.Document(Binary.Decompress...)),
# e construção literal via #table({colunas}, {{valores}}) — essa segunda
# pode inclusive ter valor calculado em tempo de execução (ex: uma linha
# só com DateTime.LocalNow()), mas o ponto de governança é o mesmo: nada
# disso vem de fora, é gerado ou fixado dentro do próprio Power Query.
_PASTED_DATA_HINT_RE = re.compile(
    r'Table\.FromRows\(\s*Json\.Document\(\s*Binary\.Decompress\(\s*Binary\.FromText\('
    r'|#table\s*\(',
    re.IGNORECASE,
)


def _extract_excel_filename(source_expression: str) -> str:
    """Tenta os padrões conhecidos de nome de arquivo Excel, em ordem."""
    name_match = _EXCEL_FILENAME_RE.search(source_expression)
    if name_match:
        return name_match.group(1)

    file_contents_match = _FILE_CONTENTS_RE.search(source_expression)
    if file_contents_match:
        caminho = file_contents_match.group(1)
        normalizado = caminho.replace("/", "\\")
        return normalizado.rsplit("\\", 1)[-1]

    return ""


def _spans_overlap(span, spans_list):
    s0, e0 = span
    return any(s0 < e1 and s1 < e0 for (s1, e1) in spans_list)


def _extract_cte_names(sql_text: str) -> set[str]:
    return {name.lower() for name in _CTE_NAME_RE.findall(sql_text)}


def _extract_table_refs(sql_text: str, connection_database: str) -> tuple[dict[str, str], dict[str, str]]:
    """
    Retorna dois dicts {chave_normalizada: valor de exibição}:
    - o primeiro com schema conhecido ('BANCO.schema.tabela')
    - o segundo com schema não especificado na query ('BANCO.tabela')
    """
    com_schema: dict[str, str] = {}
    sem_schema: dict[str, str] = {}
    cte_names = _extract_cte_names(sql_text)

    matches3 = list(_TABLE_REF_3PART_RE.finditer(sql_text))
    spans_ocupados = [m.span() for m in matches3]
    for m in matches3:
        db, schema, tbl = m.group(1), m.group(2), m.group(3)
        key = f"{db.lower()}.{schema.lower()}.{tbl.lower()}"
        com_schema.setdefault(key, f"{db.upper()}.{schema}.{tbl}")

    matches2 = []
    for m in _TABLE_REF_2PART_RE.finditer(sql_text):
        if _spans_overlap(m.span(), spans_ocupados):
            continue  # já capturado como parte de uma referência de 3 partes
        matches2.append(m)
        schema, tbl = m.group(1), m.group(2)
        key = f"{connection_database.lower()}.{schema.lower()}.{tbl.lower()}"
        com_schema.setdefault(key, f"{connection_database.upper()}.{schema}.{tbl}")
    spans_ocupados.extend(m.span() for m in matches2)

    for m in _TABLE_REF_1PART_RE.finditer(sql_text):
        if _spans_overlap(m.span(), spans_ocupados):
            continue  # já capturado como parte de referência de 2 ou 3 partes
        nome = m.group(1)
        if nome.lower() in cte_names:
            continue  # é uma CTE definida na própria query, não uma tabela real
        key = f"{connection_database.lower()}.{nome.lower()}"
        sem_schema.setdefault(key, f"{connection_database.upper()}.{nome}")

    if not com_schema and not sem_schema:
        # Sem FROM/JOIN nenhum: passagem direta via Schema/Item.
        for schema, tbl in _SCHEMA_ITEM_RE.findall(sql_text):
            key = f"{connection_database.lower()}.{schema.lower()}.{tbl.lower()}"
            com_schema.setdefault(key, f"{connection_database.upper()}.{schema}.{tbl}")

    return com_schema, sem_schema


def extract_table_lineage(table_name: str, source_expression: str) -> TableSourceLineage:
    """Analisa o source (M) de UMA tabela. Bloco interno — ver summarize_model_sources."""
    if not source_expression:
        return TableSourceLineage(table_name=table_name, source_type=SOURCE_TYPE_NAO_IDENTIFICADO)

    texto = _normalize_m_escapes(source_expression)

    sql_db_match = _SQL_DATABASE_RE.search(texto)
    if sql_db_match:
        server, connection_database = sql_db_match.group(1), sql_db_match.group(2)
        com_schema, sem_schema = _extract_table_refs(texto, connection_database)
        return TableSourceLineage(
            table_name=table_name,
            source_type=SOURCE_TYPE_SQL_SERVER,
            server=server,
            connection_database=connection_database,
            sql_tables=sorted(com_schema.values()),
            sql_tables_sem_schema=sorted(sem_schema.values()),
        )

    sql_databases_match = _SQL_DATABASES_RE.search(texto)
    if sql_databases_match:
        server = sql_databases_match.group(1)
        db_name_match = _DB_NAME_NAV_RE.search(texto)
        connection_database = db_name_match.group(1) if db_name_match else ""
        com_schema, sem_schema = _extract_table_refs(texto, connection_database)
        return TableSourceLineage(
            table_name=table_name,
            source_type=SOURCE_TYPE_SQL_SERVER,
            server=server,
            connection_database=connection_database,
            sql_tables=sorted(com_schema.values()),
            sql_tables_sem_schema=sorted(sem_schema.values()),
        )

    if _SHAREPOINT_HINT_RE.search(texto):
        url_match = _SHAREPOINT_URL_RE.search(texto)
        return TableSourceLineage(
            table_name=table_name,
            source_type=SOURCE_TYPE_SHAREPOINT,
            sharepoint_site=url_match.group(1) if url_match else "",
        )

    if _EXCEL_HINT_RE.search(texto):
        return TableSourceLineage(
            table_name=table_name,
            source_type=SOURCE_TYPE_EXCEL,
            file_name=_extract_excel_filename(texto),
        )

    if _WEB_HINT_RE.search(texto):
        url_match = _WEB_URL_RE.search(texto)
        return TableSourceLineage(
            table_name=table_name,
            source_type=SOURCE_TYPE_WEB,
            web_url=url_match.group(1) if url_match else "",
        )

    if _PASTED_DATA_HINT_RE.search(texto):
        return TableSourceLineage(table_name=table_name, source_type=SOURCE_TYPE_DADOS_COLADOS)

    return TableSourceLineage(table_name=table_name, source_type=SOURCE_TYPE_NAO_IDENTIFICADO)


def summarize_model_sources(tables) -> ModelSourceSummary:
    """
    Recebe a lista de Table do modelo inteiro (retorno de parse_tables_folder)
    e devolve o resumo agregado: fontes distintas do BI como um todo.
    """
    servers: set[str] = set()
    sql_tables: set[str] = set()
    sql_tables_sem_schema: set[str] = set()
    excel_files: set[str] = set()
    sharepoint_sites: set[str] = set()
    web_urls: set[str] = set()
    dados_colados: list[str] = []
    nao_identificadas: list[str] = []

    for table in tables:
        expr = getattr(table, "source_expression", "")
        if not expr:
            continue  # tabela calculada, ou sem partition m — fora de escopo aqui
        lineage = extract_table_lineage(table.name, expr)
        if lineage.source_type == SOURCE_TYPE_SQL_SERVER:
            servers.add(lineage.server)
            sql_tables.update(lineage.sql_tables)
            sql_tables_sem_schema.update(lineage.sql_tables_sem_schema)
        elif lineage.source_type == SOURCE_TYPE_EXCEL:
            excel_files.add(lineage.file_name or "(nome de arquivo não identificado)")
        elif lineage.source_type == SOURCE_TYPE_SHAREPOINT:
            sharepoint_sites.add(lineage.sharepoint_site or "(site não identificado)")
        elif lineage.source_type == SOURCE_TYPE_WEB:
            web_urls.add(lineage.web_url or "(URL não identificada)")
        elif lineage.source_type == SOURCE_TYPE_DADOS_COLADOS:
            dados_colados.append(table.name)
        else:
            nao_identificadas.append(table.name)

    return ModelSourceSummary(
        sql_servers=sorted(servers),
        sql_tables=sorted(sql_tables),
        sql_tables_sem_schema=sorted(sql_tables_sem_schema),
        excel_files=sorted(excel_files),
        sharepoint_sites=sorted(sharepoint_sites),
        web_urls=sorted(web_urls),
        tabelas_dados_colados=sorted(dados_colados),
        tables_nao_identificadas=sorted(nao_identificadas),
    )