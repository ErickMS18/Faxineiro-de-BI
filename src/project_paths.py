"""
Caminhos do PRÓPRIO projeto Faxineiro (exceções, relatórios, cópias
limpas) — nunca da pasta do BI escolhido (proposital).

ATENÇÃO — pegadinha real de empacotamento: dentro de um .exe gerado pelo
PyInstaller (--onefile), __file__ NÃO aponta pra onde o .exe está no
disco — aponta pra uma pasta temporária de extração (ex: %TEMP%\\_MEIxxxxxx
no Windows), que é APAGADA quando o app fecha. Usar __file__ pra calcular
onde salvar relatorios/config faria os relatórios desaparecerem ao fechar
o programa. Por isso: quando rodando congelado (sys.frozen), usa
sys.executable (o caminho real do .exe) em vez de __file__. Confirmado
empiricamente com um binário de teste — não é suposição.
"""

import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent  # src/ -> raiz

EXCEPTIONS_DIR = PROJECT_ROOT / "config" / "exceptions"
RESULTS_DIR = PROJECT_ROOT / "relatorios"
CLEAN_DIR = PROJECT_ROOT / "BIs_Limpos"


def exceptions_file_for(model_name: str) -> Path:
    """YAML de exceções de um modelo (o nome é o do .pbip)."""
    return EXCEPTIONS_DIR / f"{model_name}.yaml"
