"""
Parser de relationships.tmdl — extrai os pares (tabela, coluna) usados
como chave de relacionamento no modelo.
"""

import re
from pathlib import Path

from parsers.tmdl_names import split_table_column

# Linhas "fromColumn: Tabela.Coluna" / "toColumn: Tabela.Coluna". A divisão
# em (tabela, coluna) sem aspas fica com split_table_column (tmdl_names).
COLUMN_REF_PATTERN = re.compile(r"^(fromColumn|toColumn):\s*(.+)$")


def parse_relationships_file(filepath: Path) -> set[tuple[str, str]]:
    """
    Lê relationships.tmdl e retorna o conjunto de pares (tabela, coluna)
    usados como chave de relacionamento (origem ou destino).
    """
    refs = set()

    if not filepath.exists():
        return refs

    with open(filepath, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            match = COLUMN_REF_PATTERN.match(line)
            if match:
                ref = match.group(2)
                table, column = split_table_column(ref)
                refs.add((table, column))

    return refs