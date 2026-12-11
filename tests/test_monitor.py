"""Testes: python -m pytest -q"""
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from monitor import analise, db, terminal  # noqa: E402
from monitor.coleta import coletar_rodada, salvar_linhas, utc_para_local  # noqa: E402
from monitor.api import Resposta  # noqa: E402
from monitor.passagens import detectar_passagens  # noqa: E402

LAT0, LON0 = -23.5843, -46.5760
FAIXAS = [{"nome": "Pico da manhã", "inicio": "05:00", "fim": "09:00"},
          {"nome": "Noturno", "inicio": "20:00", "fim": "05:00"}]


def trajeto(prefixo, sentido, inicio, passos, dlat=-0.0004, lat_ini=LAT0 + 0.0024, intervalo_s=30):
    """Ônibus andando em linha reta (norte→sul) passando pelo ponto."""
    t0 = pd.Timestamp(inicio)
    return [{"prefixo": prefixo, "sentido": sentido, "codigo_linha": 100 + sentido,
             "latitude": lat_ini + i * dlat, "longitude": LON0,
             "data_hora_posicao": t0 + pd.Timedelta(seconds=i * intervalo_s),
             "data_hora_posicao_utc": (t0 + pd.Timedelta(seconds=i * intervalo_s)).isoformat()} for i in range(passos)]


def test_conversao_utc_para_sp():
    assert utc_para_local("2026-12-02T13:05:11Z") == "2026-12-02 10:05:11"


def test_passagem_unica_sem_contagem_dupla():
    pos = pd.DataFrame(trajeto("1001", 1, "2026-12-02 07:10:00", 13, dlat=-0.0004))
    p = detectar_passagens(pos, LAT0, LON0, 120)
    assert len(p) == 1
    assert p.iloc[0]["confianca"] == "alta"
    assert abs((p.iloc[0]["hora_passagem"] - pd.Timestamp("2026-12-02 07:13:00")).total_seconds()) <= 30


def test_passagem_interpolada_quando_pula_o_raio():
    # transmissões a cada 60 s com saltos de ~330 m: nenhuma cai dentro do raio de 80 m
    pos = pd.DataFrame(trajeto("1002", 1, "2026-12-02 07:00:00", 10, dlat=-0.003, lat_ini=LAT0 + 0.0135, intervalo_s=60))
    p = detectar_passagens(pos, LAT0, LON0, 80)
    assert len(p) == 1
    assert p.iloc[0]["tipo_deteccao"] == "interpolada"
    assert p.iloc[0]["confianca"] == "media"


def test_posicoes_repetidas_nao_duplicam():
    linhas = trajeto("1003", 1, "2026-12-02 07:00:00", 13)
    pos = pd.DataFrame(linhas + linhas)  # mesma 'ta' vista em duas coletas
    assert len(detectar_passagens(pos, LAT0, LON0, 120)) == 1


def test_exemplo_da_especificacao_agrupamento():
    """3 ônibus em 4 min (07:10, 07:12, 07:14) e o seguinte 28 min depois (07:42)."""
    horas = ["07:10", "07:12", "07:14", "07:42"]
    pas = pd.DataFrame({"hora_passagem": pd.to_datetime([f"2026-12-02 {h}" for h in horas]),
                        "prefixo": ["P1", "P2", "P3", "P4"], "sentido": 1, "confianca": "alta"})
    itv = analise.calcular_intervalos(pas, pd.DataFrame(), FAIXAS)
    assert itv["intervalo_min"].tolist()[1:] == [2, 2, 28]
    ev = analise.agrupamentos(itv, janela_min=3)
    assert len(ev) == 1
    e = ev.iloc[0]
    assert e["qtd_onibus"] == 3 and e["prefixos"] == "P1, P2, P3"
    assert e["duracao_grupo_min"] == 4 and e["tempo_ate_proxima_min"] == 28
    bur = analise.periodos_sem_atendimento(itv, 20)
    assert len(bur) == 1 and bur.iloc[0]["situacao"] == "confirmado"


def test_intervalo_que_atravessa_lacuna_nao_entra_nos_indicadores():
    pas = pd.DataFrame({"hora_passagem": pd.to_datetime(["2026-12-02 07:00", "2026-12-02 07:40"]),
                        "prefixo": ["A", "B"], "sentido": 1, "confianca": "alta"})
    lac = pd.DataFrame([{"sentido": 1, "inicio": pd.Timestamp("2026-12-02 07:10"),
                         "fim": pd.Timestamp("2026-12-02 07:25"), "duracao_min": 15}])
    itv = analise.calcular_intervalos(pas, lac, FAIXAS)
    assert bool(itv.iloc[1]["lacuna_coleta"]) and not bool(itv.iloc[1]["confiavel"])
    assert analise.indicadores(itv)["n_intervalos"] == 0
    assert analise.periodos_sem_atendimento(itv, 20).iloc[0]["situacao"].startswith("inconclusivo")


def test_sentidos_sao_separados():
    pas = pd.DataFrame({"hora_passagem": pd.to_datetime(["2026-12-02 07:00", "2026-12-02 07:01"]),
                        "prefixo": ["A", "B"], "sentido": [1, 2], "confianca": "alta"})
    itv = analise.calcular_intervalos(pas, pd.DataFrame(), FAIXAS)
    assert itv["intervalo_min"].isna().all()
    assert analise.agrupamentos(itv, 3).empty


def test_faixa_que_atravessa_meia_noite():
    assert analise.faixa_de(pd.Timestamp("2026-12-02 23:30"), FAIXAS) == "Noturno"
    assert analise.faixa_de(pd.Timestamp("2026-12-02 03:00"), FAIXAS) == "Noturno"
    assert analise.faixa_de(pd.Timestamp("2026-12-02 06:00"), FAIXAS) == "Pico da manhã"


def test_terminal_concentracao_e_estadias():
    t0 = pd.Timestamp("2026-12-02 18:00")
    linhas = []
    for k in range(20):  # 20 rodadas de 30 s
        for j in range(6):
            dentro = k < 10 or j < 2           # 4 ônibus saem após 5 min
            linhas.append({"rodada": k, "prefixo": f"V{j}", "sentido": 2,
                           "data_hora_coleta": t0 + pd.Timedelta(seconds=30 * k),
                           "data_hora_posicao": t0 + pd.Timedelta(seconds=30 * k),
                           "latitude": -23.5932 if dentro else -23.6100, "longitude": -46.5893})
    pres = terminal.presenca_por_rodada(pd.DataFrame(linhas), -23.5932, -46.5893, 200, 10)
    serie = terminal.serie_concentracao(pres)
    assert serie["no_terminal"].max() == 6
    epi = terminal.episodios_concentracao(serie, 4)
    assert len(epi) == 1 and epi.iloc[0]["max_simultaneos"] == 6
    est = terminal.estadias(pres)
    saiu = est[est["saida_observada"]]
    assert len(saiu) == 4 and (saiu["permanencia_min"] == 5.0).all()


class ClienteFalso:
    def posicao_linha(self, cl):
        if cl == 2:
            raise __import__("requests").ConnectionError("sem rede")
        return Resposta("Posicao/Linha", 200, 50.0,
                        {"hr": "10:00", "vs": [{"p": 32045, "a": True, "ta": "2026-12-02T13:00:00Z", "py": -23.58, "px": -46.57}]},
                        '{"hr":"10:00"}')


def test_coleta_registra_sucesso_e_falha(tmp_path):
    conn = db.conectar(tmp_path / "t.sqlite")
    salvar_linhas(conn, [{"cl": 1, "lt": "3134", "tl": 10, "sl": 1, "tp": "A", "ts": "B", "lc": False},
                         {"cl": 2, "lt": "3134", "tl": 10, "sl": 2, "tp": "A", "ts": "B", "lc": False},
                         {"cl": 9, "lt": "3134", "tl": 21, "sl": 1, "tp": "A", "ts": "B", "lc": False}], [10], "3134")
    assert conn.execute("SELECT COUNT(*) FROM linhas WHERE ativa=1").fetchone()[0] == 2
    r = coletar_rodada(ClienteFalso(), conn, [(1, 1), (2, 2)])
    assert r["veiculos"] == 1 and r["falhas"] == 1
    st = dict(conn.execute("SELECT codigo_linha, status FROM coletas").fetchall())
    assert st == {1: "ok", 2: "falha_rede"}
    row = conn.execute("SELECT prefixo, data_hora_posicao_utc, data_hora_posicao, acessivel FROM posicoes").fetchone()
    assert row == ("32045", "2026-12-02T13:00:00Z", "2026-12-02 10:00:00", 1)
