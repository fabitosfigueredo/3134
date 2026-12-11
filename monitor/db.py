"""Armazenamento histórico em SQLite (somente inserção: nada é sobrescrito)."""
from __future__ import annotations

import json
import sqlite3
import zlib
from pathlib import Path

import pandas as pd

ESQUEMA = """
CREATE TABLE IF NOT EXISTS linhas (
    codigo_linha        INTEGER PRIMARY KEY,
    letreiro            TEXT,
    tipo_linha          INTEGER,
    sentido             INTEGER,
    circular            INTEGER,
    terminal_principal  TEXT,
    terminal_secundario TEXT,
    descricao_sentido   TEXT,
    ativa               INTEGER DEFAULT 1,
    consultado_em       TEXT,
    json_original       TEXT
);

CREATE TABLE IF NOT EXISTS paradas_linha (
    codigo_linha  INTEGER,
    codigo_parada INTEGER,
    nome          TEXT,
    endereco      TEXT,
    latitude      REAL,
    longitude     REAL,
    consultado_em TEXT,
    PRIMARY KEY (codigo_linha, codigo_parada)
);

-- Uma linha por chamada à API (inclusive falhas). "rodada" agrupa as chamadas de um mesmo ciclo.
CREATE TABLE IF NOT EXISTS coletas (
    id_coleta            INTEGER PRIMARY KEY AUTOINCREMENT,
    rodada               INTEGER,
    data_hora_coleta_utc TEXT NOT NULL,
    data_hora_coleta     TEXT NOT NULL,      -- horário local de São Paulo
    recurso              TEXT,
    codigo_linha         INTEGER,
    sentido              INTEGER,
    status               TEXT,               -- ok | vazio | erro_http | erro_auth | falha_rede | erro_formato
    http_status          INTEGER,
    tempo_resposta_ms    REAL,
    qtd_veiculos         INTEGER,
    hr_api               TEXT,
    mensagem             TEXT,
    resposta_bruta       BLOB                -- JSON original comprimido (zlib)
);

CREATE TABLE IF NOT EXISTS posicoes (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    id_coleta             INTEGER REFERENCES coletas(id_coleta),
    rodada                INTEGER,
    data_hora_coleta      TEXT,
    data_hora_posicao_utc TEXT,   -- valor original "ta" informado pela API
    data_hora_posicao     TEXT,   -- convertido para o horário de São Paulo
    codigo_linha          INTEGER,
    sentido               INTEGER,
    prefixo               TEXT,
    latitude              REAL,
    longitude             REAL,
    acessivel             INTEGER,
    origem_dado           TEXT
);

CREATE TABLE IF NOT EXISTS ocorrencias_campo (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    data_hora     TEXT,
    local         TEXT,
    qtd_veiculos  INTEGER,
    prefixos      TEXT,
    descricao     TEXT,
    fotos         TEXT,   -- lista JSON de caminhos
    registrado_em TEXT
);

-- Parâmetros gravados no banco (ex.: coordenadas do ponto validadas na Etapa 1)
CREATE TABLE IF NOT EXISTS parametros (
    chave TEXT PRIMARY KEY,
    valor TEXT
);

CREATE INDEX IF NOT EXISTS ix_pos_hora    ON posicoes(data_hora_posicao);
CREATE INDEX IF NOT EXISTS ix_pos_coleta  ON posicoes(data_hora_coleta);
CREATE INDEX IF NOT EXISTS ix_pos_prefixo ON posicoes(prefixo, data_hora_posicao_utc);
CREATE INDEX IF NOT EXISTS ix_col_hora    ON coletas(data_hora_coleta);
"""


def conectar(caminho: str | Path) -> sqlite3.Connection:
    Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: o agendador roda a coleta em outra thread (uma por vez, max_instances=1)
    conn = sqlite3.connect(caminho, timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")   # permite o dashboard ler enquanto o coletor grava
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(ESQUEMA)
    return conn


def comprimir(texto: str | None) -> bytes | None:
    return zlib.compress(texto.encode("utf-8")) if texto else None


def descomprimir(blob: bytes | None) -> str | None:
    return zlib.decompress(blob).decode("utf-8") if blob else None


# ---------------------------------------------------------------- parâmetros
def ler_parametros(conn: sqlite3.Connection) -> dict:
    return {k: json.loads(v) for k, v in conn.execute("SELECT chave, valor FROM parametros")}


def gravar_parametro(conn: sqlite3.Connection, chave: str, valor) -> None:
    conn.execute("INSERT OR REPLACE INTO parametros (chave, valor) VALUES (?, ?)",
                 (chave, json.dumps(valor, ensure_ascii=False)))
    conn.commit()


# ---------------------------------------------------------------- leituras para análise
def ler_linhas(conn) -> pd.DataFrame:
    return pd.read_sql("SELECT * FROM linhas", conn)


def ler_posicoes(conn, inicio: str, fim: str) -> pd.DataFrame:
    """Posições com data_hora_coleta (local) em [inicio, fim)."""
    df = pd.read_sql(
        """SELECT id, id_coleta, rodada, data_hora_coleta, data_hora_posicao_utc, data_hora_posicao,
                  codigo_linha, sentido, prefixo, latitude, longitude, acessivel, origem_dado
           FROM posicoes WHERE data_hora_coleta >= ? AND data_hora_coleta < ?""",
        conn, params=(inicio, fim))
    for c in ("data_hora_coleta", "data_hora_posicao"):
        df[c] = pd.to_datetime(df[c])
    return df


def ler_coletas(conn, inicio: str, fim: str) -> pd.DataFrame:
    df = pd.read_sql(
        """SELECT id_coleta, rodada, data_hora_coleta, recurso, codigo_linha, sentido, status,
                  http_status, tempo_resposta_ms, qtd_veiculos, hr_api, mensagem
           FROM coletas WHERE data_hora_coleta >= ? AND data_hora_coleta < ?""",
        conn, params=(inicio, fim))
    df["data_hora_coleta"] = pd.to_datetime(df["data_hora_coleta"])
    return df


def ler_ocorrencias(conn) -> pd.DataFrame:
    return pd.read_sql("SELECT * FROM ocorrencias_campo ORDER BY data_hora DESC", conn)


def intervalo_disponivel(conn) -> tuple[str | None, str | None]:
    return conn.execute("SELECT MIN(data_hora_coleta), MAX(data_hora_coleta) FROM coletas").fetchone()
