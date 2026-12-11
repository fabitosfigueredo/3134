"""Cliente da API Olho Vivo v2.1 (SPTrans)."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import requests


class OlhoVivoErro(Exception):
    pass


class ErroAutenticacao(OlhoVivoErro):
    pass


@dataclass
class Resposta:
    recurso: str
    status_http: int
    tempo_ms: float
    dados: Any
    texto: str


class ClienteOlhoVivo:
    """Dois modos de autenticação:

    * "apilib"  — Olho Vivo pela vitrine de APIs da Prefeitura (APILIB / WSO2).
                  OAuth2 client_credentials com consumer key + consumer secret; o access token
                  vai como "Authorization: Bearer" e é renovado sozinho antes de expirar.
    * "sptrans" — acesso direto em api.olhovivo.sptrans.com.br com o token da SPTrans
                  (POST /Login/Autenticar + cookie de sessão).
    """

    def __init__(self, base_url: str, timeout_s: float = 15, *, modo: str = "apilib",
                 token: str | None = None, consumer_key: str | None = None,
                 consumer_secret: str | None = None, token_url: str | None = None,
                 login_olhovivo: bool = False, reautenticar_a_cada_min: float = 60):
        self.modo = modo
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout_s
        self.token = token
        self.consumer_key, self.consumer_secret, self.token_url = consumer_key, consumer_secret, token_url
        self.login_olhovivo = login_olhovivo     # só no modo apilib, se o gateway exigir o login da SPTrans
        self.reautenticar_s = reautenticar_a_cada_min * 60
        self.sessao = requests.Session()
        self.sessao.headers["User-Agent"] = "monitor-linha3134/1.0"
        self._autenticado_em: float | None = None
        self._expira_em: float | None = None

    # ------------------------------------------------------------ autenticação
    def autenticar(self) -> Resposta:
        if self.modo == "apilib":
            r = self._token_apilib()
            if self.login_olhovivo:
                self._login_sptrans()
            return r
        return self._login_sptrans()

    def _token_apilib(self) -> Resposta:
        t0 = time.perf_counter()
        r = requests.post(self.token_url, data={"grant_type": "client_credentials"},
                          auth=(self.consumer_key, self.consumer_secret), timeout=self.timeout)
        ms = (time.perf_counter() - t0) * 1000
        try:
            dados = r.json()
        except ValueError:
            dados = {}
        tok = dados.get("access_token") if isinstance(dados, dict) else None
        if r.status_code != 200 or not tok:
            self._autenticado_em = None
            raise ErroAutenticacao(
                f"APILIB recusou as credenciais (HTTP {r.status_code}, resposta={r.text[:120]!r}). "
                "Confira APILIB_CONSUMER_KEY/SECRET (chaves de PRODUÇÃO) e o token_url.")
        self.sessao.headers["Authorization"] = f"Bearer {tok}"
        validade = float(dados.get("expires_in") or 3600)
        self._autenticado_em = time.monotonic()
        # renova 2 min antes; validade -1/0 (token sem expiração) cai no reautenticar_a_cada_min
        self._expira_em = self._autenticado_em + validade - 120 if validade > 120 else None
        return Resposta("token (APILIB)", r.status_code, ms, True, "")

    def _login_sptrans(self) -> Resposta:
        t0 = time.perf_counter()
        r = self.sessao.post(f"{self.base_url}/Login/Autenticar",
                             params={"token": self.token}, timeout=self.timeout)
        ms = (time.perf_counter() - t0) * 1000
        ok = r.status_code == 200 and r.text.strip().lower() == "true"
        if not ok:
            self._autenticado_em = None
            raise ErroAutenticacao(
                f"Login/Autenticar recusado (HTTP {r.status_code}, resposta={r.text[:80]!r})")
        if self.modo == "sptrans":
            self._autenticado_em = time.monotonic()
        return Resposta("Login/Autenticar", r.status_code, ms, True, r.text)

    def _precisa_autenticar(self) -> bool:
        if self._autenticado_em is None:
            return True
        agora = time.monotonic()
        if self._expira_em is not None and agora >= self._expira_em:
            return True
        return agora - self._autenticado_em > self.reautenticar_s

    # ------------------------------------------------------------ chamada base
    def _get(self, recurso: str, params: dict | None = None) -> Resposta:
        if self._precisa_autenticar():
            self.autenticar()
        for tentativa in (1, 2):
            t0 = time.perf_counter()
            r = self.sessao.get(f"{self.base_url}/{recurso}", params=params, timeout=self.timeout)
            ms = (time.perf_counter() - t0) * 1000
            if r.status_code == 401 and tentativa == 1:
                self.autenticar()  # sessão expirou: autentica de novo e repete uma vez
                continue
            if r.status_code == 401:
                dica = (" — o gateway aceitou o token, mas o Olho Vivo pediu login: ative [apilib] login_olhovivo = true "
                        "e coloque SPTRANS_TOKEN no .env") if (self.modo == "apilib" and "denied" in r.text.lower()) else ""
                raise ErroAutenticacao(f"{recurso}: HTTP 401 mesmo após reautenticar ({r.text[:120]!r}){dica}")
            dados = None
            if r.status_code == 200 and r.text.strip():
                try:
                    dados = r.json()
                except ValueError:
                    dados = None
            return Resposta(recurso, r.status_code, ms, dados, r.text)
        raise OlhoVivoErro("inalcançável")

    # ------------------------------------------------------------ recursos
    def buscar_linha(self, termos: str) -> Resposta:
        return self._get("Linha/Buscar", {"termosBusca": termos})

    def buscar_linha_sentido(self, termos: str, sentido: int) -> Resposta:
        return self._get("Linha/BuscarLinhaSentido", {"termosBusca": termos, "sentido": sentido})

    def buscar_paradas(self, termos: str) -> Resposta:
        return self._get("Parada/Buscar", {"termosBusca": termos})

    def paradas_por_linha(self, codigo_linha: int) -> Resposta:
        return self._get("Parada/BuscarParadasPorLinha", {"codigoLinha": codigo_linha})

    def posicao_linha(self, codigo_linha: int) -> Resposta:
        return self._get("Posicao/Linha", {"codigoLinha": codigo_linha})

    def posicao(self) -> Resposta:
        return self._get("Posicao")

    def previsao(self, codigo_parada: int, codigo_linha: int) -> Resposta:
        return self._get("Previsao", {"codigoParada": codigo_parada, "codigoLinha": codigo_linha})

    def previsao_parada(self, codigo_parada: int) -> Resposta:
        return self._get("Previsao/Parada", {"codigoParada": codigo_parada})


def criar_cliente(cfg: dict) -> ClienteOlhoVivo:
    """Monta o cliente a partir do config.toml + credenciais do .env / variáveis de ambiente."""
    from .config import obter_segredo
    api = cfg["api"]
    modo = api.get("modo", "apilib")
    reaut = cfg["coleta"].get("reautenticar_a_cada_min", 60)
    if modo == "apilib":
        a = cfg["apilib"]
        if not a.get("token_url") or not a.get("base_url"):
            raise SystemExit(
                "Preencha [apilib] token_url e base_url no config.toml.\n"
                "Onde achar: na APILIB, abra a API 'OlhoVivo - v2.1' → aba de visão geral/detalhes: "
                "lá aparecem a URL do gateway (produção) e a URL do token.")
        return ClienteOlhoVivo(a["base_url"], api["timeout_s"], modo="apilib",
                               consumer_key=obter_segredo("APILIB_CONSUMER_KEY"),
                               consumer_secret=obter_segredo("APILIB_CONSUMER_SECRET"),
                               token_url=a["token_url"], login_olhovivo=a.get("login_olhovivo", False),
                               token=obter_segredo("SPTRANS_TOKEN") if a.get("login_olhovivo") else None,
                               reautenticar_a_cada_min=reaut)
    return ClienteOlhoVivo(api["base_url"], api["timeout_s"], modo="sptrans",
                           token=obter_segredo("SPTRANS_TOKEN"), reautenticar_a_cada_min=reaut)
