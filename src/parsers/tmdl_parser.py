"""
Parser de arquivos .tmdl (definição de tabelas do Power BI).
Extrai tabela, colunas e medidas para a estrutura Inventory.
"""

from pathlib import Path

from models.inventory import Table, Column, Measure
from parsers.tmdl_names import unquote_tmdl_name, split_declaration


def parse_tmdl_file(filepath: Path) -> Table:
    """Lê um único arquivo .tmdl e retorna um objeto Table preenchido."""

    table = None
    current_column = None
    current_measure = None

    # Estado da partition atual — usado pra decidir como capturar o bloco
    # "source". Tabela calculada ("X = calculated") guarda uma query DAX;
    # tabela importada ("X = m") guarda código Power Query/M, que pode
    # conter SQL cru embutido em Sql.Database(...,[Query="..."]). São
    # sintaxes diferentes, capturadas em campos diferentes do Table.
    current_partition_is_calculated = False
    current_partition_is_m = False

    # Estado de captura do bloco "source" de tabela calculada (DAX),
    # sempre delimitado por crases triplas nos modelos vistos até agora.
    capturing_calculated_source = False
    calculated_source_lines: list[str] = []

    # Estado de captura do bloco "source" de partition m (Power Query/M).
    # Duas variantes observadas em modelos reais: com crases triplas
    # (mesmo delimitador da tabela calculada) e "plana", sem delimitador
    # explícito — nesse caso o fim da captura é detectado por dedent
    # (indentação volta a ficar <= à da linha "source =").
    capturing_source_m_backtick = False
    capturing_source_m_plain = False
    source_m_lines: list[str] = []
    source_m_plain_indent_threshold = 0

    # Estado de captura do "source" de tabela calculada SEM crases triplas
    # ("source =" sozinho na linha, DAX nas linhas seguintes, mais indentado
    # — ex: Dim_Produtos, um UNION/SUMMARIZE com VAR/RETURN). Mesma lógica do
    # "plain" da partition m: o fim é detectado por dedent. Sem essa captura,
    # as colunas usadas pra montar a tabela calculada não contavam como uso.
    capturing_calculated_plain = False
    calculated_plain_indent_threshold = 0

    # True entre a declaração de uma coluna calculada ("column X =" ou
    # "column X = ```") e a primeira propriedade dela (linha de indent 2,
    # ex: lineageTag). Enquanto True, linhas de indent >= 3 são a fórmula DAX
    # da coluna, que pode ter várias linhas — antes só a primeira linha era
    # lida, e as referências Tabela[Coluna] do resto da fórmula se perdiam.
    in_column_expression = False

    with open(filepath, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.rstrip("\n")
            if not line.strip():
                continue  # ignora linhas em branco

            indent = len(line) - len(line.lstrip("\t"))
            content = line.strip()

            if indent <= 1:
                in_column_expression = False

            # Enquanto estamos dentro do bloco de crases triplas de uma
            # tabela calculada, a leitura normal por indentação fica em
            # pausa: só procuramos a crase de fechamento.
            if capturing_calculated_source:
                if content == "```":
                    capturing_calculated_source = False
                    if table is not None:
                        table.calculated_table_expression = "\n".join(calculated_source_lines)
                    calculated_source_lines = []
                else:
                    calculated_source_lines.append(content)
                continue

            # Mesma lógica, mas pro "source" de partition m delimitado
            # por crases triplas (ex: Fato_Pedidos).
            if capturing_source_m_backtick:
                if content == "```":
                    capturing_source_m_backtick = False
                    if table is not None:
                        table.source_expression = "\n".join(source_m_lines)
                    source_m_lines = []
                else:
                    source_m_lines.append(content)
                continue

            # "source" de partition m sem crases (formato mais comum nos
            # modelos reais). Não há delimitador de fechamento explícito:
            # continuamos capturando enquanto a indentação for maior que
            # a da linha "source =" original; ao encontrar uma linha não
            # vazia de volta nesse nível (ou mais rasa), a captura acaba
            # e a linha atual segue pro processamento normal abaixo
            # (por isso não há "continue" nesse ramo).
            if capturing_source_m_plain:
                if indent > source_m_plain_indent_threshold:
                    source_m_lines.append(content)
                    continue
                else:
                    capturing_source_m_plain = False
                    if table is not None:
                        table.source_expression = "\n".join(source_m_lines)
                    source_m_lines = []

            # "source" de tabela calculada sem crases: continua enquanto a
            # indentação for maior que a da linha "source =". A linha que
            # encerra a captura segue pro processamento normal (sem "continue").
            if capturing_calculated_plain:
                if indent > calculated_plain_indent_threshold:
                    calculated_source_lines.append(content)
                    continue
                else:
                    capturing_calculated_plain = False
                    if table is not None:
                        table.calculated_table_expression = "\n".join(calculated_source_lines)
                    calculated_source_lines = []

            # Nível 0: declaração da tabela
            if indent == 0 and content.startswith("table "):
                table = Table(name=unquote_tmdl_name(content[len("table "):]))
                current_partition_is_calculated = False
                current_partition_is_m = False
                continue

            if table is None:
                continue  # segurança: ainda não achamos "table X"

            # Nível 1: nova coluna
            if indent == 1 and content.startswith("column "):
                # O nome é guardado SEM aspas (column 'Nome do Mês' -> Nome do
                # Mês): as referências de visuais e DAX chegam sem aspas, e com
                # aspas no inventário elas nunca casavam.
                name, expr = split_declaration(content[len("column "):])
                if expr is not None:
                    # coluna calculada: "Chave = Fato_Vendas[Loja] & ..."
                    # "column X = ```" abre a fórmula em bloco: a crase em si
                    # não é DAX, as linhas seguintes (indent 3) é que são.
                    current_column = Column(name=unquote_tmdl_name(name), expression="" if expr == "```" else expr)
                    in_column_expression = True
                else:
                    # coluna normal importada
                    current_column = Column(name=unquote_tmdl_name(name))
                    in_column_expression = False
                table.columns.append(current_column)
                current_measure = None
                continue

            # Nível 1: nova medida
            if indent == 1 and content.startswith("measure "):
                rest = content[len("measure "):]
                if "=" in rest:
                    name, expr = rest.split("=", 1)
                else:
                    name, expr = rest, ""
                current_measure = Measure(name=name.strip(), expression=expr.strip())
                table.measures.append(current_measure)
                current_column = None
                continue

            # Nível 1: início da partition -> fim dos blocos de coluna/medida.
            # "partition X = calculated" (tabela toda vira uma query DAX) é
            # diferente de "partition X = m" (Power Query/M, capturada em
            # source_expression via current_partition_is_m mais abaixo).
            if indent == 1 and content.startswith("partition "):
                current_column = None
                current_measure = None
                if "=" in content:
                    partition_mode = content.split("=", 1)[1].strip()
                else:
                    partition_mode = ""
                current_partition_is_calculated = partition_mode == "calculated"
                current_partition_is_m = partition_mode == "m"
                continue

            # Nível >= 2: atributos da coluna atual
            if indent >= 2 and current_column is not None:
                if in_column_expression and indent >= 3:
                    if content != "```":
                        current_column.expression = (current_column.expression + "\n" + content).strip("\n")
                    continue
                in_column_expression = False  # 1ª propriedade (indent 2) encerra a fórmula
                if content.startswith("dataType:"):
                    current_column.data_type = content.split(":", 1)[1].strip()
                elif content.startswith("sourceColumn:"):
                    current_column.source_column = content.split(":", 1)[1].strip()
                elif content == "isHidden":
                    current_column.is_hidden = True
                continue

            # Nível >= 2: continuação da expressão DAX da medida atual
            if indent >= 2 and current_measure is not None:
                current_measure.expression += "\n" + content
                continue

            # Nível >= 2: início do bloco "source". O tratamento depende
            # do modo da partition atual (calculated x m) e de qual das
            # duas variantes de delimitador está sendo usada.
            if indent >= 2 and content.startswith("source"):
                is_backtick_open = content.startswith("source =") and content.endswith("```")
                is_plain_open = content.strip() == "source ="

                if current_partition_is_calculated and is_backtick_open:
                    capturing_calculated_source = True
                    calculated_source_lines = []
                    continue

                if current_partition_is_calculated and is_plain_open:
                    capturing_calculated_plain = True
                    calculated_plain_indent_threshold = indent
                    calculated_source_lines = []
                    continue

                # Terceira variante de tabela calculada: DAX na MESMA linha do
                # "source =" (ex: tabela de medidas, source = Row("Column",
                # BLANK())). Usa a mesma captura por dedent, já começando com
                # o texto da linha — se houver continuação mais indentada, entra junto.
                if current_partition_is_calculated and content.startswith("source ="):
                    capturing_calculated_plain = True
                    calculated_plain_indent_threshold = indent
                    calculated_source_lines = [content.split("=", 1)[1].strip()]
                    continue

                if current_partition_is_m and is_backtick_open:
                    capturing_source_m_backtick = True
                    source_m_lines = []
                    continue

                if current_partition_is_m and is_plain_open:
                    capturing_source_m_plain = True
                    source_m_plain_indent_threshold = indent
                    source_m_lines = []
                    continue

    # Arquivo terminou com uma captura "plain" ainda aberta (partition sem
    # nenhuma linha depois do "source", ex: sem a annotation final). Sem
    # esse descarregamento a expressão se perdia e a tabela parecia não ter
    # origem identificável.
    if capturing_calculated_plain and table is not None:
        table.calculated_table_expression = "\n".join(calculated_source_lines)
    if capturing_source_m_plain and table is not None:
        table.source_expression = "\n".join(source_m_lines)

    return table


def parse_tables_folder(tables_folder: Path) -> list[Table]:
    """Lê todos os .tmdl dentro de definition/tables/ e retorna uma lista de Table."""
    tables = []
    for tmdl_file in tables_folder.glob("*.tmdl"):
        tables.append(parse_tmdl_file(tmdl_file))
    return tables