"""
Normalização de nomes do TMDL.

No TMDL, nomes com espaço ou caractere especial vêm entre aspas simples
(ex: column 'Nome do Mês', table 'Fato Vendas'), e uma aspa simples dentro
do nome é escrita em dobro (''). Já as referências que vêm dos visuais
(report_parser) e do DAX (Tabela[Coluna]) chegam SEM aspas. Pra todos os
módulos compararem a mesma coisa, o inventário guarda sempre o nome sem aspas.
"""


def unquote_tmdl_name(name: str) -> str:
    """'Nome do Mês' -> Nome do Mês ; 'O''Brien' -> O'Brien ; Nome -> Nome."""
    name = name.strip()
    if len(name) >= 2 and name[0] == "'" and name[-1] == "'":
        return name[1:-1].replace("''", "'")
    return name


def split_declaration(rest: str) -> tuple[str, str | None]:
    """
    Separa o texto depois de "column "/"table " em (nome cru, expressão).
    A expressão é None quando não há "=" depois do nome. Respeita aspas: um
    "=" DENTRO de um nome entre aspas não é o separador.
    """
    rest = rest.strip()
    if rest.startswith("'"):
        i = 1
        while i < len(rest):
            if rest[i] == "'":
                if i + 1 < len(rest) and rest[i + 1] == "'":
                    i += 2  # aspa escapada dentro do nome
                    continue
                i += 1
                break
            i += 1
        name_part, tail = rest[:i], rest[i:].strip()
        if tail.startswith("="):
            return name_part, tail[1:].strip()
        return name_part, None
    if "=" in rest:
        name, expr = rest.split("=", 1)
        return name.strip(), expr.strip()
    return rest, None


def split_table_column(ref: str) -> tuple[str, str]:
    """
    Divide "Tabela.Coluna" (cada lado pode ou não vir entre aspas) no ponto
    que está FORA das aspas — um nome entre aspas pode conter ponto
    (ex: 'Calendário'.'Sem. 1'). Devolve os dois lados já sem aspas.
    """
    ref = ref.strip()
    in_quote = False
    i = 0
    while i < len(ref):
        ch = ref[i]
        if ch == "'":
            if in_quote and i + 1 < len(ref) and ref[i + 1] == "'":
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "." and not in_quote:
            return unquote_tmdl_name(ref[:i]), unquote_tmdl_name(ref[i + 1:])
        i += 1
    table, _, column = ref.rpartition(".")  # sem ponto fora de aspas: comportamento antigo
    return unquote_tmdl_name(table), unquote_tmdl_name(column)
