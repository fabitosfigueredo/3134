# Monitor de Regularidade Operacional — Linha 3134

Ferramenta independente que coleta as posições dos ônibus da linha 3134 (Interbalo) pela API Olho Vivo da SPTrans, constrói um histórico próprio e mede:

- as **passagens** pelo ponto da Rua Vila Prudente, 27 (oposto);
- os **intervalos** entre ônibus (média, mediana, P90, máximo e coeficiente de variação);
- os **agrupamentos** (bus bunching) e os **períodos sem atendimento**;
- a **concentração de veículos** no Terminal Metrô Tamanduateí.

Os resultados aparecem num painel em Streamlit e saem num relatório em Excel.

> As passagens são **estimadas** pela localização dos ônibus. Elas não são registros oficiais da SPTrans, e o relatório deixa isso explícito.

---

## 1. Instalação (uma vez)

Requer Python 3.12 ou mais recente.

```bash
cd linha3134
python -m venv .venv
# Windows:  .venv\Scripts\activate      Linux/Mac:  source .venv/bin/activate
pip install -r requirements.txt
```

### Credenciais: APILIB (padrão)

O projeto acessa o Olho Vivo pela **vitrine de APIs da Prefeitura (APILIB)**, onde sua aplicação já está inscrita na "OlhoVivo - v2.1".

1. Copie `.env.exemplo` para `.env` e preencha `APILIB_CONSUMER_KEY` e `APILIB_CONSUMER_SECRET`. Use as chaves da aba **Chaves de Produção**, não as de Sandbox.
2. Na APILIB, abra a API **OlhoVivo - v2.1** e copie a **URL do gateway de produção** e a **URL do token**. Cole as duas em `[apilib]` no `config.toml` (`base_url` e `token_url`).

O projeto troca a chave e o segredo por um access token (OAuth2 *client credentials*) e renova o token sozinho antes de ele expirar.

Se o gateway aceitar o token mas o Olho Vivo responder *"Authorization has been denied"*, o `descobrir.py` avisa. Nesse caso, coloque `login_olhovivo = true` e adicione `SPTRANS_TOKEN` no `.env`.

**Alternativa:** para acessar direto pela SPTrans, use `modo = "sptrans"` em `[api]` e preencha só `SPTRANS_TOKEN`.

Sua inscrição está no nível **Bronze**, que tem limite de requisições. O coletor faz 2 chamadas a cada 30 s, bem abaixo de qualquer limite usual. Se aparecer HTTP 429 na aba *Qualidade dos dados*, aumente `intervalo_s`.

## 2. Ver o painel antes de coletar (opcional)

```bash
python demo.py
streamlit run dashboard.py -- --banco dados/demo.sqlite
```

Esse banco tem dados **simulados**: frota circulando, retenções no terminal e uma queda de coleta. Serve só para você conhecer as telas.

## 3. Etapa 1: validação cadastral

```bash
python descobrir.py
```

O script consulta `Linha/Buscar` e cadastra o código oficial de **cada sentido** (os dois códigos são diferentes). Também lista as paradas da linha com "Vila Prudente" e "Tamanduateí" no nome, testa a coleta de posições e salva um relatório em `dados/descoberta_*.txt`.

Em seguida, defina as coordenadas do ponto de controle:

```bash
python descobrir.py --definir-ponto parada:CODIGO        # se o ponto aparecer na lista
python descobrir.py --definir-ponto -23.58xxx,-46.57xxx  # ou com a coordenada do Google Maps
```

Para pegar a coordenada no Google Maps, clique com o botão direito exatamente no ponto de ônibus e clique nos números que aparecem.

Faça o mesmo para o terminal com `--definir-terminal`. Já existe uma coordenada aproximada no `config.toml`, mas vale validar.

## 4. Etapa 2: coleta contínua

```bash
python coletar.py            # deixe rodando (Ctrl+C para parar)
python coletar.py --uma-vez  # teste rápido
```

- Consulta `Posicao/Linha` de cada sentido a cada 30 s (o intervalo pode ser mudado no `config.toml`).
- Grava **todas** as posições sem sobrescrever nada. Guarda o horário UTC original e o horário de São Paulo, além do JSON bruto da resposta para auditoria.
- Registra falhas de rede, respostas vazias, erros de autenticação e o tempo de resposta. Se a sessão expirar, autentica de novo sozinho.

**Para deixar rodando o dia todo no Windows:** abra o Agendador de Tarefas e crie uma tarefa "Ao fazer logon" que execute `caminho\.venv\Scripts\python.exe coletar.py`, com a pasta do projeto como "Iniciar em". O computador precisa ficar ligado e conectado. Para semanas de coleta, um mini-PC ou uma VPS barata funciona melhor.

## 5. Etapas 3 a 5: painel e relatório

```bash
streamlit run dashboard.py
```

| Aba | O que mostra |
|---|---|
| Visão geral | Veículos agora, no terminal, intervalo médio e maior intervalo, agrupamentos, ônibus por hora |
| Mapa | Posição atual dos ônibus com prefixo e sentido, área do ponto e área do terminal |
| Passagens e intervalos | Gráfico dos intervalos (agrupados em vermelho, buracos em laranja) e histórico de passagens |
| Agrupamentos | Índice para as janelas de 2, 3, 5 e 10 min, cada ocorrência com prefixos e o tempo até o próximo ônibus, mapa dia × hora, se é pontual ou recorrente, e os períodos sem atendimento junto com quantos ônibus estavam parados no terminal no mesmo momento |
| Faixas horárias | Indicadores por pico da manhã, entre-pico, pico da tarde e noturno, e comparação com a programação (CSV) |
| Terminal | Ônibus simultâneos ao longo do tempo, episódios de concentração e estadias de cada veículo |
| Qualidade dos dados | Falhas, lacunas de coleta, cadência real do GPS e tempo de resposta da API |
| Ocorrências de campo | Formulário para registrar o que você viu (com fotos), cruzado com o que a API mostrava naquele momento |
| Relatório | Excel com resumo, metodologia e todas as evidências do período |

Todos os parâmetros (raios, janelas, limiares e faixas) ficam no `config.toml` e também podem ser ajustados na barra lateral do painel.

### Comparação com a programação oficial

Quando você conseguir a programação da linha (pela SPTrans, pela Lei de Acesso à Informação ou pelo GTFS público), monte um CSV como o `programacao_exemplo.csv` e envie na aba *Faixas horárias*:

```
sentido,tipo_dia,inicio,fim,intervalo_programado_min
todos,util,05:00,09:00,8
```

O painel calcula, para cada faixa, a mediana observada, a porcentagem de intervalos acima de 1,5 vez o programado e a porcentagem abaixo da metade do programado.

---

## Como as passagens são identificadas

1. **Observada:** uma posição transmitida cai dentro do raio do ponto (120 m por padrão). Confiança **alta**.
2. **Interpolada:** nenhuma transmissão caiu dentro do raio, mas o trajeto entre duas transmissões seguidas cruza o raio. O horário é interpolado. Confiança **média** se as duas transmissões estão a até 2 min uma da outra, **baixa** se estão mais espaçadas.
3. Detecções do mesmo ônibus no mesmo sentido em até 10 min contam como **uma única passagem**, para não contar duas vezes um ônibus parado no ponto.
4. O sentido vem do código oficial da linha (`cl`) em que a API colocou o veículo.

Ficam **fora dos indicadores**:
- intervalos que atravessam uma **lacuna de coleta** (pode ter passado um ônibus que não vimos);
- intervalos que envolvem uma passagem de baixa confiança.

Esses intervalos aparecem como "inconclusivos", e não como buracos confirmados.

## Cuidados de interpretação (seção 14 da especificação)

- A posição é a última que o veículo transmitiu, não necessariamente onde ele está em tempo real.
- Ônibus parado no terminal **não é irregularidade por si só**: pode estar aguardando a partida programada, em intervalo regulamentar ou em manutenção.
- Nenhum limite de "irregular" está fixo no código. As janelas e limiares são parâmetros de análise. Uma conclusão firme exige a programação oficial.
- Com poucos intervalos (menos de 30 por padrão), o painel avisa que a amostra é insuficiente. A aba de recorrência só chama algo de "recorrente" se aconteceu em pelo menos 50% de, no mínimo, 3 dias observados.

## Estrutura

```
config.toml          parâmetros (sem o token)
descobrir.py         Etapa 1: linha, sentidos, paradas, coordenadas
coletar.py           Etapa 2: coleta contínua (APScheduler)
dashboard.py         painel Streamlit
demo.py              banco de demonstração com dados simulados
monitor/
  api.py             cliente da API Olho Vivo v2.1
  coleta.py          gravação de posições e falhas
  db.py              esquema SQLite (somente inserção)
  passagens.py       detecção de passagens por coordenadas
  analise.py         intervalos, indicadores, agrupamentos, faixas, recorrência, programação
  terminal.py        concentração e estadias no terminal
  pipeline.py        executa a análise de um período
  relatorio.py       relatório Excel
tests/               python -m pytest -q
```

Para migrar para PostgreSQL no futuro, basta trocar `monitor/db.py`. O resto do código lê tudo como DataFrames.
