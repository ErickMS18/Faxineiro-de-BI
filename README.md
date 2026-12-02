# 🧹 Faxineiro Automatizado de BI

Ferramenta desktop em Python que audita modelos **Power BI** salvos no formato **PBIP/TMDL** e encontra **colunas que não são usadas** em lugar nenhum do relatório. Ela gera um relatório Excel para revisão e uma **cópia limpa** do modelo, sem essas colunas, pronta para abrir no Power BI Desktop.

Feita para analistas de BI **não técnicos**: escolha a área, escolha o modelo, clique em **Rodar auditoria**.

---

## Por que existe

Modelos Power BI acumulam colunas importadas "por via das dúvidas" que nenhum visual, filtro, medida ou relacionamento usa. Elas ocupam memória, deixam a atualização mais lenta e pesam na capacidade contratada. Quando há dezenas ou centenas de modelos, revisar cada um à mão é inviável.

## O que ela faz

- **Auditoria de colunas.** Para cada coluna do modelo, verifica se ela é usada em:
  - visuais (inclusive formatação condicional e parâmetros de campo);
  - filtros de visual, de página e de relatório (inclusive Top N e drill-through);
  - medidas, colunas calculadas e tabelas calculadas (DAX);
  - relacionamentos.
- **Cópia limpa.** Gera uma cópia do modelo sem as colunas sem uso, em passadas sucessivas (a remoção de uma coluna pode deixar outra sem uso, em cascata). Nas colunas importadas, acrescenta à consulta Power Query um passo `Table.RemoveColumns` para que elas não voltem ao clicar em **Atualizar**.
- **Travas de segurança.** Na dúvida, a coluna fica, e o motivo é registrado. Alguns exemplos:
  - colunas usadas para ordenação (`sortByColumn`) ou como nível de hierarquia;
  - colunas de grupo (`__PBI_SemanticLinks`);
  - tabelas copiadas inteiras por uma tabela calculada;
  - colunas citadas em RLS, perspectivas ou bookmarks;
  - consultas Power Query num formato que a ferramenta não sabe ajustar.
- **Verificação de integridade.** No fim, a cópia é conferida por um varredor independente. Se algum filtro ou visual ainda citar uma coluna removida, a cópia é **descartada**, não entregue. Um filtro quebrado não dá erro no Power BI Desktop: ele simplesmente para de filtrar.
- **Diagnóstico de Auto Date/Time.** Diz se dá para desligar a data/hora automática sem quebrar o relatório, ou lista exatamente quais visuais e fórmulas quebrariam.
- **Fontes de dados.** Faz um resumo das origens do modelo: tabelas do SQL Server (`banco.schema.tabela`, ignorando CTEs), planilhas Excel, SharePoint, APIs web e dados colados.
- **Histórico no Git.** Mostra a última alteração, a branch e se há alterações no GitHub que ainda não foram baixadas (só leitura).
- **Visão da carteira.** Varre todos os modelos da máquina de uma vez e ordena por potencial de limpeza.
- **Severidade por tabela.** Ranking por quartis, recalculado a cada execução.

## Princípios

- **O modelo original nunca é alterado.** A auditoria só lê. A limpeza escreve **apenas numa cópia**, em pasta separada, e confere a "impressão digital" (tamanho e data) dos arquivos originais antes e depois.
- **A decisão final é humana.** O relatório explica cada veredito e cada coluna mantida; o analista confere antes de usar a cópia.
- **Exceções explícitas.** Colunas ou tabelas que devem ficar mesmo sem uso são cadastradas pelo analista, numa tela própria. A ferramenta nunca cria exceção sozinha.

## Como funciona

```
 .pbip ─► .Report ─► definition.pbir ─► .SemanticModel
                │                             │
     report_parser (PBIR e legado)     tmdl_parser · relationships_parser
                │                             │
                └──────────► cross_reference ◄┘
                                   │
                       exceptions_handler (YAML)
                                   │
                ┌──────────────────┼──────────────────┐
           severity           cleaner (cópia)    sql_lineage · auto_date · git_history
                └──────────────────┼──────────────────┘
                             export_report (XLSX)
```

| Módulo | Papel |
|---|---|
| `discovery.py` | Localiza os modelos seguindo as referências do próprio PBIP (`.pbip` → `.Report` → `definition.pbir` → `.SemanticModel`). |
| `parsers/tmdl_parser.py` | Lê tabelas, colunas, medidas, partições e expressões DAX/M dos arquivos `.tmdl`. |
| `parsers/report_parser.py` | Campos usados no relatório, nos formatos PBIR e `report.json` legado. |
| `parsers/relationships_parser.py` | Colunas usadas em relacionamentos. |
| `parsers/sql_lineage.py` | Origem dos dados a partir das consultas Power Query/SQL. |
| `cross_reference.py` | Veredito por coluna: em uso ou não utilizada. |
| `exceptions_handler.py` | Lê e grava as exceções (YAML). |
| `severity.py` · `auto_date.py` | Ranking de severidade e diagnóstico de Auto Date/Time. |
| `cleaner.py` | Gera a cópia limpa, com as travas e a verificação de integridade. |
| `export_report.py` | Relatório XLSX (abas **Resumo** e **Detalhe**). |
| `portfolio.py` | Visão da carteira (todos os modelos). |
| `git_history.py` | Histórico do modelo lido do clone Git (somente leitura). |
| `gui/` | Interface Tkinter, com animação em pixel art nas telas de espera. |

## Requisitos

- Windows (a ferramenta foi desenvolvida e testada no Windows, que é onde roda o Power BI Desktop)
- Python 3.14 (versão usada no desenvolvimento e nos testes)
- Modelos salvos como **Projeto do Power BI (.pbip)**
- Opcional: Git (o do GitHub Desktop é detectado automaticamente) para o bloco de histórico

## Como rodar

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python src\gui\app.py
```

Por padrão, a ferramenta procura os modelos em `Documentos\GitHub\{área}\{modelo}.pbip`. Na primeira tela, dá para escolher outra pasta.

### Gerar o executável

A partir da raiz do projeto:

```powershell
python -m PyInstaller --onefile --windowed --name Faxineiro --paths=src --clean src\gui\app.py
```

O `.exe` fica em `dist\`. Ao rodar, ele cria ao lado de si as pastas de saída:

```
relatorios\   relatórios XLSX da auditoria e da carteira
BIs_Limpos\   cópias limpas ({área}\{modelo}_{data})
config\       exceções por modelo e preferências do usuário
```

## Limitações conhecidas

- A limpeza remove **colunas**, não tabelas inteiras. Uma tabela totalmente sem uso aparece no relatório para avaliação manual.
- Uma tabela calculada que usa `UNION()` direto de tabelas inteiras, sem `SELECTCOLUMNS`, não é analisada coluna a coluna. A trava de segurança mantém as colunas dessas tabelas.
- A ferramenta só enxerga o que está no PBIP. Relatórios publicados no Power BI Service e ligados ao mesmo modelo não são considerados. Confira antes de publicar uma cópia limpa.
- A análise de DAX e de SQL é feita por padrões de texto, não por um parser completo. Casos fora do padrão caem nas travas, ou seja, a coluna é mantida.

## Autor

Erick M. de Souza
