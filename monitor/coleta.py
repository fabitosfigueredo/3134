"""Coleta periódica das posições (Posicao/Linha) e registro de falhas."""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone

import requests

from .api import ClienteOlhoVivo, ErroAutenticacao
from .config import FUSO_SP
from .db import comprimir

log = logging.getLogger("coleta")
FMT = "%Y-%m-%d %H:%M:%S"


def utc_para_local(ta: str | None) -> str | None:
    """Converte o 'ta' da API (ISO 8601 UTC, ex. 2026-12-02T13:05:11Z) para horário de SP."""
    if not ta:
        return None
    try:
        dt = datetime.fromisoformat(ta.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(FUSO_SP).strftime(FMT)


def descrever_sentido(item: dict) -> str:
    """sl=1: terminal principal → secundário; sl=2: secundário → principal (conforme a API)."""
    tp, ts = item.get("tp", ""), item.get("ts", "")
    return f"{tp} → {ts}" if item.get("sl") == 1 else f"{ts} → {tp}"


def salvar_linhas(conn: sqlite3.Connection, itens: list[dict], tipos_aceitos: list[int],
                  letreiro: str) -> list[dict]:
    agora = datetime.now(FUSO_SP).strftime(FMT)
    escolhidas = []
    for it in itens:
        if str(it.get("lt")) != str(letreiro):
            continue
        ativa = (not tipos_aceitos) or (it.get("tl") in tipos_aceitos)
        conn.execute(
            """INSERT OR REPLACE INTO linhas (codigo_linha, letreiro, tipo_linha, sentido, circular,
                   terminal_principal, terminal_secundario, descricao_sentido, ativa, consultado_em, json_original)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (it["cl"], f"{it.get('lt')}-{it.get('tl')}", it.get("tl"), it.get("sl"), int(bool(it.get("lc"))),
             it.get("tp"), it.get("ts"), descrever_sentido(it), int(ativa), agora,
             json.dumps(it, ensure_ascii=False)))
        if ativa:
            escolhidas.append(it)
    conn.commit()
    return escolhidas


def linhas_ativas(conn: sqlite3.Connection) -> list[tuple[int, int]]:
    return conn.execute("SELECT codigo_linha, sentido FROM linhas WHERE ativa = 1").fetchall()


def coletar_rodada(cliente: ClienteOlhoVivo, conn: sqlite3.Connection,
                   linhas: list[tuple[int, int]], guardar_bruta: bool = True) -> dict:
    """Uma rodada: consulta Posicao/Linha para cada código (sentido) e grava tudo."""
    agora_utc = datetime.now(timezone.utc)
    rodada = int(agora_utc.timestamp())
    resumo = {"rodada": rodada, "veiculos": 0, "falhas": 0}

    for codigo, sentido in linhas:
        momento_utc = datetime.now(timezone.utc)
        reg = dict(rodada=rodada,
                   data_hora_coleta_utc=momento_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   data_hora_coleta=momento_utc.astimezone(FUSO_SP).strftime(FMT),
                   recurso="Posicao/Linha", codigo_linha=codigo, sentido=sentido,
                   status=None, http_status=None, tempo_resposta_ms=None,
                   qtd_veiculos=0, hr_api=None, mensagem=None, resposta_bruta=None)
        veiculos = []
        try:
            r = cliente.posicao_linha(codigo)
            reg.update(http_status=r.status_http, tempo_resposta_ms=round(r.tempo_ms, 1))
            if guardar_bruta:
                reg["resposta_bruta"] = comprimir(r.texto)
            if r.status_http != 200:
                reg.update(status="erro_http", mensagem=r.texto[:300])
            elif not isinstance(r.dados, dict):
                reg.update(status="erro_formato", mensagem=r.texto[:300])
            else:
                veiculos = r.dados.get("vs") or []
                reg.update(hr_api=r.dados.get("hr"), qtd_veiculos=len(veiculos),
                           status="ok" if veiculos else "vazio")
        except ErroAutenticacao as e:
            reg.update(status="erro_auth", mensagem=str(e)[:300])
        except requests.RequestException as e:
            reg.update(status="falha_rede", mensagem=f"{type(e).__name__}: {e}"[:300])
        except Exception as e:  # nunca derrubar o coletor
            reg.update(status="erro_formato", mensagem=f"{type(e).__name__}: {e}"[:300])

        cur = conn.execute(
            """INSERT INTO coletas (rodada, data_hora_coleta_utc, data_hora_coleta, recurso, codigo_linha,
                   sentido, status, http_status, tempo_resposta_ms, qtd_veiculos, hr_api, mensagem, resposta_bruta)
               VALUES (:rodada,:data_hora_coleta_utc,:data_hora_coleta,:recurso,:codigo_linha,:sentido,:status,
                   :http_status,:tempo_resposta_ms,:qtd_veiculos,:hr_api,:mensagem,:resposta_bruta)""", reg)
        id_coleta = cur.lastrowid

        linhas_pos = []
        for v in veiculos:
            ta = v.get("ta")
            linhas_pos.append((id_coleta, rodada, reg["data_hora_coleta"], ta, utc_para_local(ta),
                               codigo, sentido, str(v.get("p")), v.get("py"), v.get("px"),
                               int(bool(v.get("a"))), "Posicao/Linha"))
        conn.executemany(
            """INSERT INTO posicoes (id_coleta, rodada, data_hora_coleta, data_hora_posicao_utc,
                   data_hora_posicao, codigo_linha, sentido, prefixo, latitude, longitude, acessivel, origem_dado)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", linhas_pos)
        conn.commit()

        resumo["veiculos"] += len(veiculos)
        if reg["status"] not in ("ok", "vazio"):
            resumo["falhas"] += 1
            log.warning("cl=%s sentido=%s: %s %s", codigo, sentido, reg["status"], reg["mensagem"] or "")
    return resumo
