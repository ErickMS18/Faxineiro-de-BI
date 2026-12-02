<p align="center"><img src="assets/cover.png" alt="Faxineiro de BI: unused-column auditor for Power BI" width="900"></p>

# Faxineiro de BI

**English** · [Português](README.pt-BR.md)

![python](https://img.shields.io/badge/python-3.14-blue)
![platform](https://img.shields.io/badge/platform-Windows-lightgrey)
![power bi](https://img.shields.io/badge/Power%20BI-PBIP%20%2F%20TMDL-F2C811)

A Python desktop tool that audits **Power BI** models saved as **PBIP/TMDL** and finds the **columns that are not used anywhere** in the report. It produces an Excel report for review and a **clean copy** of the model without those columns, ready to open in Power BI Desktop.

It is built for **non-technical** BI analysts: pick the area, pick the model, click **Run audit**.

*"Faxineiro" is Portuguese for "cleaner". I built it during my Data internship, after talking with the BI analysts about how much time model reviews were taking.*

---

## Results

Audit of 8 production models from 8 business areas:

| | Columns | Share |
|---|---:|---:|
| Used by a visual, filter, DAX expression or relationship | 587 | 37% |
| Unused, in auto date/time tables | 527 | 33% |
| Unused, in the model's own tables | 476 | 30% |
| **Total audited** | **1,590** | |

- **63% of the imported columns had no use** that the tool could find.
- Checking 20 columns by hand takes 3–6 minutes, and a model often has more than 100. The tool audits a model in about **10–15 seconds**.
- Tested against every model in the company's BI portfolio.

## Why it exists

Power BI models pile up columns imported "just in case" that no visual, filter, measure or relationship uses. They take memory, slow down refreshes and eat into the paid capacity. With dozens or hundreds of models, reviewing each one by hand is not realistic.

## What it does

- **Column audit.** For every column in the model, it checks whether it is used in:
  - visuals (including conditional formatting and field parameters);
  - visual, page and report filters (including Top N and drill-through);
  - measures, calculated columns and calculated tables (DAX);
  - relationships.
- **Clean copy.** Builds a copy of the model without the unused columns, in successive passes (removing one column can leave another one unused, in cascade). For imported columns, it appends a `Table.RemoveColumns` step to the Power Query query so they do not come back on **Refresh**.
- **Safety locks.** When in doubt, the column stays, and the reason is recorded. Some examples:
  - columns used for sorting (`sortByColumn`) or as a hierarchy level;
  - group columns (`__PBI_SemanticLinks`);
  - tables copied whole by a calculated table;
  - columns referenced in RLS, perspectives or bookmarks;
  - Power Query queries in a shape the tool does not know how to edit.
- **Integrity check.** At the end, the copy is checked by an independent scanner. If any filter or visual still references a removed column, the copy is **discarded**, not delivered. A broken filter does not raise an error in Power BI Desktop: it just stops filtering.
- **Auto date/time diagnosis.** Tells whether auto date/time can be turned off without breaking the report, or lists exactly which visuals and formulas would break.
- **Data sources.** Summarizes where the model's data comes from: SQL Server tables (`database.schema.table`, ignoring CTEs), Excel files, SharePoint, web APIs and pasted data.
- **Git history.** Shows the last change, the branch and whether there are changes on GitHub that have not been pulled yet (read-only).
- **Portfolio view.** Scans every model on the machine at once and ranks them by cleanup potential.
- **Severity per table.** Quartile-based ranking, recalculated on every run.

## Principles

- **The original model is never changed.** The audit only reads. Cleanup writes **only to a copy**, in a separate folder, and checks the "fingerprint" (size and date) of the original files before and after.
- **The final decision is human.** The report explains every verdict and every column that was kept; the analyst reviews it before using the copy.
- **Explicit exceptions.** Columns or tables that must stay even when unused are registered by the analyst, on a dedicated screen. The tool never creates an exception on its own.

## How it works

```
 .pbip ─► .Report ─► definition.pbir ─► .SemanticModel
                │                             │
     report_parser (PBIR and legacy)   tmdl_parser · relationships_parser
                │                             │
                └──────────► cross_reference ◄┘
                                   │
                       exceptions_handler (YAML)
                                   │
                ┌──────────────────┼──────────────────┐
           severity           cleaner (copy)     sql_lineage · auto_date · git_history
                └──────────────────┼──────────────────┘
                             export_report (XLSX)
```

| Module | Role |
|---|---|
| `discovery.py` | Finds the models by following the PBIP's own references (`.pbip` → `.Report` → `definition.pbir` → `.SemanticModel`). |
| `parsers/tmdl_parser.py` | Reads tables, columns, measures, partitions and DAX/M expressions from the `.tmdl` files. |
| `parsers/report_parser.py` | Fields used in the report, in both PBIR and legacy `report.json` formats. |
| `parsers/relationships_parser.py` | Columns used in relationships. |
| `parsers/sql_lineage.py` | Data lineage from the Power Query/SQL queries. |
| `cross_reference.py` | Per-column verdict: in use or unused. |
| `exceptions_handler.py` | Reads and writes exceptions (YAML). |
| `severity.py` · `auto_date.py` | Severity ranking and auto date/time diagnosis. |
| `cleaner.py` | Builds the clean copy, with the safety locks and the integrity check. |
| `export_report.py` | XLSX report (**Summary** and **Detail** sheets). |
| `portfolio.py` | Portfolio view (all models). |
| `git_history.py` | Model history read from the Git clone (read-only). |
| `gui/` | Tkinter interface, with a pixel-art animation on the loading screens. |

## Requirements

- Windows (developed and tested on Windows, which is where Power BI Desktop runs)
- Python 3.14 (version used for development and testing)
- Models saved as a **Power BI Project (.pbip)**
- Optional: Git (the one bundled with GitHub Desktop is detected automatically) for the history panel

## Getting started

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python src\gui\app.py
```

By default, the tool looks for models in `Documents\GitHub\{area}\{model}.pbip`. You can pick another folder on the first screen.

### Build the executable

From the project root:

```powershell
python -m PyInstaller --onefile --windowed --name Faxineiro --paths=src --clean src\gui\app.py
```

The `.exe` goes to `dist\`. When it runs, it creates its output folders next to itself:

```
relatorios\   XLSX reports for audits and the portfolio view
BIs_Limpos\   clean copies ({area}\{model}_{date})
config\       per-model exceptions and user preferences
```

> The interface and the generated reports are in Portuguese, the language of the team that uses the tool.

## Known limitations

- Cleanup removes **columns**, not whole tables. A table with no use at all shows up in the report for manual review.
- A calculated table that uses `UNION()` directly on whole tables, without `SELECTCOLUMNS`, is not analyzed column by column. The safety lock keeps those tables' columns.
- The tool only sees what is in the PBIP. Reports published to the Power BI Service and connected to the same model are not taken into account. Check before publishing a clean copy.
- DAX and SQL are analyzed with text patterns, not a full parser. Anything outside the known patterns falls into the safety locks, so the column is kept.

## Roadmap

- Read models straight from GitHub, without a local clone.
- Assisted cleanup with per-column approval by the analyst.
- A web version, split into modules.

## Author

**Erick M. de Souza** · [LinkedIn](https://www.linkedin.com/in/erick-maestri-de-souza)
