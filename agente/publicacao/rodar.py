"""Roda as agendas ativas e espera o horário dos próximos posts.

O agendador do GitHub só chama o publicador a cada 40 a 120 minutos. Por isso,
quando há post nas próximas 3 horas, a execução fica esperando e publica na hora.
A cada 2 minutos ela atualiza o repositório, então veto e troca de agenda valem.

Uso: python3 agente/publicacao/rodar.py [--seco]
  --seco  simula uma única vez, sem publicar, sem esperar e sem usar o git.
Quem publica continua sendo o publicar.py, com todas as regras dele.
"""
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta

from publicar import ARQ_PUBLICADOS, BRT, PUB, data, ler_json, log

ESPERA_MAXIMA = timedelta(hours=3)
PASSO = 120  # segundos entre uma conferência e outra


def git(*args):
    return subprocess.run(["git", *args], cwd=PUB).returncode == 0


def agendas():
    linhas = (PUB / "agendas-ativas.txt").read_text(encoding="utf-8-sig").splitlines()
    return [l.strip() for l in linhas if l.strip() and not l.strip().startswith("#")]


def salvar_publicados():
    """Grava o registro no repositório. É ele que impede post repetido."""
    git("add", "publicados.json")
    if not git("diff", "--cached", "--quiet"):
        git("commit", "-q", "-m", "Registro de publicação")
    for _ in range(5):
        if git("pull", "-q", "--rebase") and git("push", "-q"):
            return True
        time.sleep(15)
    return False


def proximo_horario(desde):
    """Primeiro horário, depois de `desde`, de um item ainda não publicado."""
    publicados = ler_json(ARQ_PUBLICADOS, {})
    horarios = []
    for nome in agendas():
        try:
            agenda = json.loads((PUB / nome).read_text(encoding="utf-8-sig"))
            veto_ate = data(agenda["veto_ate"])
            for item in agenda["itens"]:
                quando = max(data(item["quando"]), veto_ate)
                if item["id"] not in publicados and quando > desde:
                    horarios.append(quando)
        except Exception as e:
            print(f"::warning::{nome}: não deu para ler a agenda ({e})", flush=True)
    return min(horarios, default=None)


def main():
    seco = "--seco" in sys.argv
    limite = datetime.now(BRT) + ESPERA_MAXIMA
    while True:
        inicio = datetime.now(BRT)
        for nome in agendas():
            log(f"== {nome}")
            comando = [sys.executable, str(PUB / "publicar.py"), nome] + (["--seco"] if seco else [])
            if subprocess.run(comando).returncode:
                print(f"::warning::{nome} terminou com erro", flush=True)
        if not seco and not salvar_publicados():
            print("::error::não foi possível salvar publicados.json", flush=True)
            return 1
        proximo = proximo_horario(inicio)
        if seco or proximo is None or proximo > limite:
            log(f"Fim. Próximo post: {proximo:%d/%m %H:%M}" if proximo else "Fim. Nenhum post na fila.")
            return 0
        espera = max(0, min((proximo - datetime.now(BRT)).total_seconds() + 5, PASSO))
        log(f"Esperando o post das {proximo:%H:%M}...")
        time.sleep(espera)
        if not seco:
            git("pull", "-q", "--rebase")


if __name__ == "__main__":
    sys.exit(main())
