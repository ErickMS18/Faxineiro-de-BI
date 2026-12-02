"""
Histórico do BI lido do PRÓPRIO clone (a pasta que o GitHub Desktop mantém):
última alteração (data, autor, mensagem), branch aberta, quando o clone foi
sincronizado pela última vez e quantas alterações deste BI já estão no
GitHub mas ainda não foram baixadas (o "Pull origin" esquecido).

SÓ LEITURA, como todo o resto da ferramenta na pasta GitHub:
- só comandos que leem (rev-parse, log, rev-list) — nada de `git status`,
  que pode regravar o índice dentro do .git;
- GIT_OPTIONAL_LOCKS=0: o git não cria arquivos de trava;
- sem janela de terminal piscando no .exe (DETACHED_PROCESS, ver _run_git).

Nunca levanta exceção: se o histórico não puder ser lido (git não
encontrado, pasta que não é clone, git travado), devolve GitHistory com
ok=False e o motivo em texto — a auditoria segue normalmente.
"""

from __future__ import annotations
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from discovery import ModelInfo

GIT_TIMEOUT_S = 20
SEP = "\x1f"  # separador dos campos no --format do git log (nunca aparece em mensagem de commit)


@dataclass
class GitHistory:
    ok: bool
    reason: str = ""                    # por que não deu pra ler (só quando ok=False)
    last_date: datetime | None = None   # data da última alteração do BI (commit, com fuso)
    author: str = ""                    # nome configurado no git de quem fez a alteração
    message: str = ""                   # primeira linha da mensagem do commit
    branch: str = ""                    # branch aberta no clone (é ela que a auditoria leu)
    last_sync: datetime | None = None   # última sincronização com o GitHub (fetch); None = nunca
    not_pulled: int | None = None       # alterações deste BI no GitHub ainda não baixadas
    # (contadas até a última sincronização); None = branch sem par no GitHub


def _version_key(path: Path) -> tuple[int, ...]:
    """app-3.6.11 -> (3, 6, 11). Ordenar como texto poria 3.6.9 depois de 3.6.11."""
    m = re.search(r"app-([\d.]+)", str(path))
    return tuple(int(n) for n in m.group(1).split(".") if n) if m else ()


def find_git() -> Path | None:
    """
    git.exe que vem com o GitHub Desktop (a versão mais nova instalada — a
    pasta app-X.Y.Z muda a cada atualização e a antiga é apagada). Se não
    houver GitHub Desktop, tenta um git instalado no sistema (PATH).

    Prefere o binário de verdade (ucrt64, ou mingw64 nas versões antigas) ao
    cmd\\git.exe: este é só um lançador que abre o outro, e custa ~400 ms por
    chamada contra ~140 ms (medido na máquina de desenvolvimento).
    """
    local = os.environ.get("LOCALAPPDATA")
    if local:
        apps = list(Path(local, "GitHubDesktop").glob("app-*/resources/app/git"))
        for git_dir in sorted(apps, key=_version_key, reverse=True):
            for sub in ("ucrt64/bin/git.exe", "mingw64/bin/git.exe", "cmd/git.exe"):
                if (git_dir / sub).is_file():
                    return git_dir / sub
    no_path = shutil.which("git")
    return Path(no_path) if no_path else None


class _GitError(Exception):
    pass


def _run_git(git: Path, cwd: Path, *args: str) -> str:
    """Roda um comando de LEITURA do git e devolve a saída (texto)."""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        proc = subprocess.run(
            [str(git), *args],
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,  # no .exe sem console, sem isso o subprocess pode falhar
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=GIT_TIMEOUT_S,
            # Sem console nenhum pro git: não pisca janela no .exe e é o jeito
            # mais rápido medido sem console (~340 ms; CREATE_NO_WINDOW ~570 ms;
            # sem flag ~2 s e uma janela preta a cada chamada).
            creationflags=subprocess.DETACHED_PROCESS if sys.platform == "win32" else 0,
        )
    except subprocess.TimeoutExpired:
        raise _GitError(f"o Git demorou mais de {GIT_TIMEOUT_S} s para responder")
    if proc.returncode != 0:
        erro = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise _GitError(erro[0] if erro else f"o Git terminou com código {proc.returncode}")
    return proc.stdout.decode("utf-8", errors="replace").strip()


def _bi_paths(model: ModelInfo, cwd: Path) -> list[str]:
    """Pastas/arquivo do BI relativos à pasta do .pbip (o caminho do git log)."""
    caminhos = [model.semantic_model_folder]
    if model.has_report:
        caminhos.append(model.report_folder)
    if model.pbip_file is not None:
        caminhos.append(model.pbip_file)
    return [os.path.relpath(p, cwd) for p in caminhos]


def read_git_history(model: ModelInfo) -> GitHistory:
    """Histórico do BI no clone local. Nunca levanta exceção (ver docstring do módulo)."""
    git = find_git()
    if git is None:
        return GitHistory(ok=False, reason="o Git não foi encontrado nesta máquina "
                                           "(o Faxineiro usa o que vem com o GitHub Desktop).")
    cwd = (model.pbip_file.parent if model.pbip_file is not None
           else model.semantic_model_folder.parent)
    try:
        try:
            # uma chamada só: pasta .git (pra achar o FETCH_HEAD) + branch aberta
            git_dir_txt, branch = (_run_git(git, cwd, "rev-parse", "--absolute-git-dir",
                                            "--abbrev-ref", "HEAD").splitlines() + ["", ""])[:2]
        except _GitError as e:
            if "not a git repository" in str(e).lower():
                return GitHistory(ok=False, reason=f"a pasta do BI não é um clone do Git ({cwd}).")
            raise

        caminhos = _bi_paths(model, cwd)
        ultimo = _run_git(git, cwd, "log", "-1", f"--format=%cI{SEP}%an{SEP}%s", "--", *caminhos)
        if not ultimo:
            return GitHistory(ok=False, branch=branch,
                              reason="o Git não tem nenhuma alteração registrada para este BI "
                                     "(arquivos ainda não versionados?).")
        data, autor, mensagem = (ultimo.split(SEP) + ["", ""])[:3]

        fetch_head = Path(git_dir_txt) / "FETCH_HEAD"
        last_sync = datetime.fromtimestamp(fetch_head.stat().st_mtime) if fetch_head.exists() else None

        try:
            not_pulled = int(_run_git(git, cwd, "rev-list", "--count", "HEAD..@{u}", "--", *caminhos))
        except (_GitError, ValueError):
            not_pulled = None  # branch só local, sem correspondente no GitHub

        return GitHistory(
            ok=True,
            last_date=datetime.fromisoformat(data),
            author=autor,
            message=mensagem,
            branch=branch,
            last_sync=last_sync,
            not_pulled=not_pulled,
        )
    except _GitError as e:
        return GitHistory(ok=False, reason=f"o Git não conseguiu ler o histórico: {e}")
    except Exception as e:  # rede de segurança: histórico nunca derruba a auditoria
        return GitHistory(ok=False, reason=f"erro inesperado ao ler o histórico: {type(e).__name__}: {e}")
