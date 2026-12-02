"""
Cruza o inventário de colunas importadas (via TMDL) com o uso real
em visuais, filtros, medidas DAX e relacionamentos.
"""

import re
from dataclasses import dataclass

from models.inventory import Table, FieldUsage


# Regex para achar referências "Tabela[Coluna]" ou "'Tabela Com Espaço'[Coluna]"
# dentro do texto de uma expressão DAX.
DAX_COLUMN_REF_PATTERN = re.compile(r"(?:'([^']+)'|([A-Za-z0-9_]+))\[([^\]]+)\]")

# "[Coluna]" SEM prefixo de tabela (nada de identificador nem aspa logo antes
# do colchete). Dentro de uma COLUNA CALCULADA, o DAX resolve isso como uma
# coluna da própria tabela — ex: "Ano Mes = [Ano] & [Mes]".
UNQUALIFIED_REF_PATTERN = re.compile(r"(?<![\w'])\[([^\]]+)\]")


@dataclass
class ColumnVerdict:
    table: str
    column: str
    is_calculated: bool
    used_in_visual: bool
    used_in_filter: bool
    used_in_measure: bool
    used_in_relationship: bool = False
    exception_reason: str | None = None
    uncertain_reason: str | None = None  # Semana 8: cobertura defensiva
    # de padrões que o parser sabe que não consegue confirmar (ex: UNION sem
    # SELECTCOLUMNS). Diferente de exception_reason: exceção é uma decisão
    # humana registrada em YAML dizendo "sei que não é usada e tá ok assim".
    # uncertain_reason é a ferramenta dizendo "não tenho confiança suficiente
    # pra afirmar usada ou não usada" — não deve ser tratado como candidata
    # a remoção nem contar pra severidade da tabela.

    @property
    def is_unused(self) -> bool:
        return not (
            self.used_in_visual
            or self.used_in_filter
            or self.used_in_measure
            or self.used_in_relationship
        )

    @property
    def verdict(self) -> str:
        """Estado de três vias exibido no relatório. 'não confirmado' só se
        aplica quando is_unused é True — uma coluna com uso confirmado em
        qualquer dimensão nunca é incerta, mesmo que algum detector tenha
        marcado uncertain_reason (uso já resolve a dúvida)."""
        if not self.is_unused:
            return "em uso"
        if self.uncertain_reason:
            return "não confirmado"
        return "não utilizada"

    @property
    def is_flagged(self) -> bool:
        """Não utilizada, sem exceção cadastrada E sem incerteza registrada
        — é isso que deve virar alerta no relatório final e contar pra
        severidade da tabela. 'não confirmado' fica de fora de propósito:
        ainda não sabemos se é uso morto real ou gap de detecção, então não
        deve empurrar a tabela pra cima no ranking de severidade nem ser
        contado como candidato a remoção."""
        return self.is_unused and self.exception_reason is None and self.uncertain_reason is None


def iter_dax_column_refs(text: str):
    """Pares (tabela, coluna) de cada Tabela[Coluna] / 'Tabela'[Coluna] no
    texto DAX. Usado aqui e no cleaner — fonte única da leitura do regex."""
    for match in DAX_COLUMN_REF_PATTERN.finditer(text):
        yield match.group(1) or match.group(2), match.group(3)


def _add_refs_from_text(dax_refs: set[tuple[str, str]], text: str) -> None:
    """Acumula em dax_refs os pares (tabela, coluna) citados no texto DAX."""
    dax_refs.update(iter_dax_column_refs(text))


def build_dax_usage_set(tables: list[Table]) -> set[tuple[str, str]]:
    """
    Varre todas as expressões DAX do modelo e retorna um conjunto de pares
    (tabela, coluna) referenciados em algum lugar do DAX — isso inclui:
    - medidas (como já era);
    - colunas calculadas (ex: "Chave = Fato_Vendas[Loja] & ...",
      ou "Valor = RELATED(Dim_Produto[Custo]) * ...") — uma coluna que só é
      usada dentro da fórmula de OUTRA coluna calculada não pode ser
      marcada como não utilizada;
    - tabelas calculadas via "partition X = calculated" (ex: UNION de
      várias tabelas com SELECTCOLUMNS) — as tabelas/colunas de origem
      usadas para montar a tabela calculada contam como em uso.

    Dentro de COLUNA CALCULADA, "[Coluna]" sem prefixo também conta: o DAX o
    resolve como coluna da própria tabela (caso real: uma tabela calendário em que
    três colunas usam [Mes] assim). Em medidas e tabelas calculadas, "[X]"
    sem prefixo continua ignorado — ali ele normalmente é uma medida.

    O mesmo regex serve pra tudo porque o padrão de referência
    "Tabela[Coluna]" é o mesmo nesses três lugares — não precisa de um
    parser DAX completo nem de montar grafo de dependência: basta cada
    fórmula ser varrida, não importa se ela em si "está em uso".

    Limitação conhecida: tabela calculada que usa UNION direto de tabelas
    inteiras sem SELECTCOLUMNS (ex: UNION('TabelaA', 'TabelaB')) não teria
    nenhuma referência no formato "Tabela[Coluna]" pra esse regex pegar.
    Não observado nos modelos reais até agora (que usam SELECTCOLUMNS),
    mas fica registrado como gap em aberto se aparecer esse padrão.
    """
    dax_refs: set[tuple[str, str]] = set()
    for table in tables:
        for measure in table.measures:
            _add_refs_from_text(dax_refs, measure.expression)

        # Nomes das colunas da tabela, sem diferenciar maiúsculas (o DAX não
        # diferencia), pra resolver "[Coluna]" sem prefixo dentro das colunas
        # calculadas desta mesma tabela.
        same_table = {c.name.casefold(): c.name for c in table.columns}
        for column in table.columns:
            if column.expression:
                _add_refs_from_text(dax_refs, column.expression)
                for name in UNQUALIFIED_REF_PATTERN.findall(column.expression):
                    real = same_table.get(name.casefold())
                    if real is not None and real != column.name:
                        dax_refs.add((table.name, real))

        if table.calculated_table_expression:
            _add_refs_from_text(dax_refs, table.calculated_table_expression)

    return dax_refs


def cross_reference(
    tables: list[Table],
    usages: list[FieldUsage],
    relationship_refs: set[tuple[str, str]] | None = None,
) -> list[ColumnVerdict]:
    """
    Para cada coluna importada, verifica se ela é usada em visual, filtro,
    medida DAX (ou coluna/tabela calculada, via build_dax_usage_set) ou
    relacionamento.
    """
    relationship_refs = relationship_refs or set()

    visual_refs = {(u.table, u.column) for u in usages if u.usage_type == "visual"}
    filter_refs = {(u.table, u.column) for u in usages if u.usage_type == "filter"}
    dax_refs = build_dax_usage_set(tables)

    verdicts = []
    for table in tables:
        for column in table.columns:
            key = (table.name, column.name)
            is_calculated = column.source_column == ""
            verdicts.append(ColumnVerdict(
                table=table.name,
                column=column.name,
                is_calculated=is_calculated,
                used_in_visual=key in visual_refs,
                used_in_filter=key in filter_refs,
                used_in_measure=key in dax_refs,
                used_in_relationship=key in relationship_refs,  
            ))
    return verdicts