"""Coletor contínuo (Etapa 2). Deixe rodando: python coletar.py
Interrompa com Ctrl+C. Rode antes `python descobrir.py` para cadastrar os códigos da linha."""
from __future__ import annotations

import argparse
import logging
import signal
import sys

from apscheduler.schedulers.blocking import BlockingScheduler

from monitor import db
from monitor.api import ErroAutenticacao, criar_cliente
from monitor.coleta import coletar_rodada, linhas_ativas
from monitor.config import carregar_config


def main():
    ap = argparse.ArgumentParser(description="Coleta periódica de posições — linha 3134")
    ap.add_argument("--config", help="caminho do config.toml")
    ap.add_argument("--uma-vez", action="store_true", help="faz uma única rodada e sai (teste)")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout)])
    log = logging.getLogger("coletor")
    cfg = carregar_config(args.config)
    conn = db.conectar(cfg["coleta"]["banco"])
    linhas = linhas_ativas(conn)
    if not linhas:
        sys.exit("Nenhum código de linha cadastrado. Rode primeiro: python descobrir.py")
    log.info("Monitorando códigos (cl, sentido): %s", linhas)

    cliente = criar_cliente(cfg)
    try:
        cliente.autenticar()
    except ErroAutenticacao as e:
        sys.exit(f"Falha na autenticação: {e}")
    except Exception as e:
        log.warning("Autenticação inicial falhou (%s); o coletor tentará de novo a cada rodada.", e)

    guardar = cfg["coleta"]["guardar_resposta_bruta"]

    def tarefa():
        r = coletar_rodada(cliente, conn, linhas, guardar)
        log.info("rodada %s: %d veículos, %d falhas", r["rodada"], r["veiculos"], r["falhas"])

    if args.uma_vez:
        tarefa()
        return

    sched = BlockingScheduler(timezone="America/Sao_Paulo")
    sched.add_job(tarefa, "interval", seconds=cfg["coleta"]["intervalo_s"], max_instances=1, coalesce=True, misfire_grace_time=10)
    signal.signal(signal.SIGTERM, lambda *_: sched.shutdown(wait=False))
    tarefa()
    log.info("Coletando a cada %ss. Ctrl+C para parar.", cfg["coleta"]["intervalo_s"])
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Coletor encerrado.")


if __name__ == "__main__":
    main()
