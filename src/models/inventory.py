"""
Estruturas de dados que representam o inventário de um modelo Power BI.
Preenchidas pelos parsers (tmdl_parser e report_parser).
"""

from dataclasses import dataclass, field


@dataclass
class Column:
    name: str
    data_type: str = ""
    source_column: str = ""
    is_hidden: bool = False
    # Fórmula DAX da coluna, só preenchida quando é uma coluna
    # calculada (ex: "Chave = Fato_Vendas[Loja] & Fato_Vendas[SKU]").
    # Colunas importadas normais mantêm "" — is_calculated continua sendo
    # decidido por source_column == "", esse campo não muda essa regra.
    expression: str = ""


@dataclass
class Measure:
    name: str
    expression: str = ""
    is_hidden: bool = False


@dataclass
class Table:
    name: str
    columns: list[Column] = field(default_factory=list)
    measures: list[Measure] = field(default_factory=list)
    # Query DAX completa da tabela, só preenchida quando a tabela
    # inteira é calculada (partition "X = calculated", ex: UNION de várias
    # tabelas via SELECTCOLUMNS). Tabelas importadas normais mantêm "".
    calculated_table_expression: str = ""
    # Texto cru do "source" de uma partition Power Query/M (partition
    # "X = m"), incluindo o SQL embutido em Sql.Database(...,[Query="..."])
    # quando existir. Usado pela linhagem de origem (sql_lineage) e pela
    # limpeza (passo de remoção de colunas na consulta M). Tabelas
    # calculadas mantêm "" aqui (usam calculated_table_expression).
    source_expression: str = ""


@dataclass
class FieldUsage:
    table: str
    column: str
    usage_type: str      
    page_id: str
    visual_id: str
    visual_type: str = ""