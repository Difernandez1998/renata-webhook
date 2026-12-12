"""Busca de locais no Google Maps (Places API New — Text Search) — Renata V2.1.

Uso pela Renata: quando o cliente escreve o nome do local do evento
(ex.: "balrom recepcoes", com erro de digitacao ou abreviacao), a Renata
chama buscar_local() para descobrir que lugar e esse e confirmar com o
cliente antes de seguir.

REGRA PERMANENTE: o Maps NAO e dependencia obrigatoria. Qualquer falha
(sem chave, desabilitado, erro de rede/HTTP, JSON invalido, teto diario
atingido, nenhum resultado) faz buscar_local() retornar [] silenciosamente
— o atendimento segue sem travar e o local fica pendente para a producao
confirmar depois. NUNCA repetir a mesma pergunta por causa de falha do Maps.

Configuracao por variaveis de ambiente (no Render: Environment):
  GOOGLE_PLACES_API_KEY        chave da Places API (New) do Google Cloud.
  GOOGLE_PLACES_ENABLED        padrao "true"; "false"/"0" desabilita (retorna []).
  PLACES_MAX_RESULTS           padrao 3 (quantos lugares devolver, no maximo).
  PLACES_MAX_REQUESTS_PER_DAY  padrao 100 (teto diario de consultas).

A chave NUNCA e logada (nem parcial) nem incluida em mensagens.
"""

import logging
import os
import unicodedata
from datetime import date

import requests

logger = logging.getLogger("renata.lugares")

URL_TEXT_SEARCH = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = "places.displayName,places.formattedAddress,places.addressComponents,places.id"
TIMEOUT_SEGUNDOS = 15

_PADRAO_MAX_RESULTS = 3
_PADRAO_MAX_REQUESTS_PER_DAY = 100

# Contador do teto diario — em memoria, com reset por dia (data local).
# LIMITACAO CONHECIDA: o contador se perde a cada reinicio do processo
# (deploy no Render, restart). E um teto de protecao contra uso acidental,
# nao um controle de cota exato do Google.
_contador = {"dia": None, "usadas": 0}


def _ler_inteiro_env(nome, padrao, minimo=1, maximo=None):
    try:
        valor = int(os.environ.get(nome, padrao))
    except (TypeError, ValueError):
        return padrao
    if valor < minimo:
        return minimo
    if maximo is not None and valor > maximo:
        return maximo
    return valor


def _zerar_contador():
    """Uso interno/testes: zera o contador do teto diario."""
    _contador["dia"] = None
    _contador["usadas"] = 0


def _teto_atingido():
    """True se o teto diario ja foi atingido (e registra); False caso contrario.

    Incrementa o contador a cada consulta real a API. Reseta quando muda o dia.
    """
    hoje = date.today().isoformat()
    if _contador["dia"] != hoje:
        _contador["dia"] = hoje
        _contador["usadas"] = 0
    limite = _ler_inteiro_env(
        "PLACES_MAX_REQUESTS_PER_DAY", _PADRAO_MAX_REQUESTS_PER_DAY
    )
    if _contador["usadas"] >= limite:
        logger.warning(
            "Google Places: teto diario de %d consultas atingido; "
            "busca ignorada (atendimento segue sem o Maps).",
            limite,
        )
        return True
    _contador["usadas"] += 1
    return False


def _extrair_componente(componentes, tipos_desejados):
    """Primeiro nome longo cujo types contenha algum dos tipos desejados.

    A Places API (New) devolve `longText`/`shortText`; a API antiga usava
    `longName`/`shortName`. Aceitar os dois formatos.
    """
    for componente in componentes or []:
        tipos = componente.get("types") or []
        if any(tipo in tipos for tipo in tipos_desejados):
            nome = (componente.get("longText")
                    or componente.get("longName")
                    or componente.get("shortText")
                    or componente.get("shortName"))
            if nome:
                return nome
    return None


def _normalizar_lugar(lugar):
    """Converte um item de `places` da API em dict {nome, endereco, cidade,
    bairro, place_id}. Retorna None se nao tiver nome nem endereco."""
    nome = ((lugar.get("displayName") or {}).get("text") or "").strip()
    endereco = (lugar.get("formattedAddress") or "").strip()
    if not nome and not endereco:
        return None
    componentes = lugar.get("addressComponents") or []
    cidade = _extrair_componente(componentes, ("locality",))
    if not cidade:
        cidade = _extrair_componente(
            componentes, ("administrative_area_level_2",))
    bairro = _extrair_componente(
        componentes, ("sublocality", "sublocality_level_1")
    )
    # V2.3.2 — UF do resultado (trava geográfica): sem ela, um
    # candidato de outro estado (Muro Alto Eventos em Quatro Barras-PR
    # para cliente de Ipojuca-PE, caso real 12/12/2026) era apresentado
    # como confirmação simples. shortText é a sigla ("PR", "PE").
    uf = None
    for componente in componentes:
        if "administrative_area_level_1" in (componente.get("types") or []):
            uf = (componente.get("shortText")
                  or componente.get("shortName") or "").strip().upper() \
                or None
            break
    return {
        "nome": nome,
        "endereco": endereco,
        "cidade": cidade,
        "bairro": bairro,
        "uf": uf,
        "place_id": lugar.get("id") or None,
    }


def buscar_local(texto, http_post=None):
    """Busca o local que o cliente escreveu no Google Maps (Text Search).

    Retorna lista (no maximo PLACES_MAX_RESULTS, padrao 3) de dicts
    {nome, endereco, cidade, bairro, place_id}.

    Sem chave, desabilitado, sem texto, erro de rede/HTTP/JSON ou teto
    diario atingido: retorna [] silenciosamente, sem levantar excecao.
    O parametro http_post existe para testes (fake com a mesma assinatura
    de requests.post).
    """
    resultados, _motivo = buscar_local_com_motivo(texto, http_post=http_post)
    return resultados


def buscar_local_com_motivo(texto, http_post=None):
    """Como buscar_local, mas retorna (resultados, motivo): motivo é None
    quando a busca aconteceu, ou um enum quando não pesquisou/falhou
    ("texto_vazio", "desabilitado", "sem_chave", "teto_diario",
    "erro_rede", "erro_http", "json_invalido", "sem_resultados").
    V2.2.3 — o motivo é o dado mais valioso do log: nos testes ao vivo a
    busca nunca aconteceu e não havia como distinguir "nunca chamado" de
    "chamado e falhou". A chave NUNCA aparece no motivo nem nos logs."""
    if not texto or not str(texto).strip():
        return [], "texto_vazio"
    if os.environ.get("GOOGLE_PLACES_ENABLED", "true").strip().lower() in (
        "false",
        "0",
        "no",
        "off",
    ):
        return [], "desabilitado"
    chave = os.environ.get("GOOGLE_PLACES_API_KEY", "").strip()
    if not chave:
        return [], "sem_chave"
    if _teto_atingido():
        return [], "teto_diario"

    max_resultados = _ler_inteiro_env(
        "PLACES_MAX_RESULTS", _PADRAO_MAX_RESULTS, minimo=1, maximo=20
    )
    post = http_post or requests.post
    try:
        resposta = post(
            URL_TEXT_SEARCH,
            json={
                "textQuery": str(texto).strip(),
                "languageCode": "pt-BR",
                "regionCode": "BR",
                "pageSize": max_resultados,
            },
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": chave,
                "X-Goog-FieldMask": FIELD_MASK,
            },
            timeout=TIMEOUT_SEGUNDOS,
        )
    except Exception as exc:  # noqa: BLE001 - qualquer erro de rede -> []
        logger.warning("Google Places: erro de rede ao buscar local: %s", exc)
        return [], "erro_rede"
    try:
        if getattr(resposta, "status_code", None) != 200:
            logger.warning(
                "Google Places: HTTP %s ao buscar local; atendimento segue sem o Maps.",
                getattr(resposta, "status_code", "?"),
            )
            return [], "erro_http"
        dados = resposta.json()
    except Exception as exc:  # noqa: BLE001 - JSON invalido -> []
        logger.warning("Google Places: resposta invalida da API: %s", exc)
        return [], "json_invalido"

    resultados = []
    for lugar in (dados or {}).get("places") or []:
        normalizado = _normalizar_lugar(lugar)
        if normalizado is not None:
            resultados.append(normalizado)
        if len(resultados) >= max_resultados:
            break
    if not resultados:
        return [], "sem_resultados"
    return resultados, None


def mensagem_confirmacao_local(resultado):
    """Mensagem de confirmacao para um local encontrado por buscar_local().

    Ex.: 'Encontrei um espaco que pode ser esse! 😊 Ballroom Recepcoes —
    Av. ..., Recife/PE. E nesse local que sera o seu evento?'
    Sem nome/endereco retorna None.
    """
    if not resultado:
        return None
    nome = (resultado.get("nome") or "").strip()
    endereco = (resultado.get("endereco") or "").strip()
    if not nome or not endereco:
        return None
    return (
        "Encontrei um espaço que pode ser esse! 😊 %s — %s. "
        "É nesse local que será o seu evento?" % (nome, endereco)
    )


def _normalizar_texto(texto):
    """Minusculas, sem acentos e sem pontuacao — para comparar respostas."""
    if not texto:
        return ""
    sem_acento = "".join(
        c
        for c in unicodedata.normalize("NFD", str(texto).lower())
        if unicodedata.category(c) != "Mn"
    )
    sem_pontuacao = "".join(
        c if c.isalnum() or c.isspace() else " " for c in sem_acento
    )
    return " ".join(sem_pontuacao.split())


def interpretar_resposta_confirmacao(texto):
    """Interpreta a resposta do cliente a confirmacao do local.

    Retorna 'sim', 'nao' ou None (nao deu para saber).
    """
    normalizado = _normalizar_texto(texto)
    if not normalizado:
        return None
    # 'nao' primeiro: "nao e esse" contem "e esse" (que seria 'sim').
    palavras = normalizado.split()
    if "nao" in palavras:
        return "nao"
    for padrao in ("outro", "errado"):
        if padrao in palavras:
            return "nao"
    padroes_sim = (
        "sim",
        "e esse mesmo",
        "e esse",
        "isso mesmo",
        # V2.2.5 — "esse mesmo" SEM o "e" (Teste 1 ao vivo, 11/12/2026):
        # o cliente confirmou o Di Branco com "esse mesmo!" e o código
        # real não reconheceu — só "e esse mesmo" estava na lista. Sem
        # o reconhecimento, o candidato foi descartado, o local ficou
        # sem validação e cada mensagem seguinte gerou uma busca nova
        # no Maps (Visconde, IRAQ). Também "aqui mesmo" / "vai ser aqui
        # mesmo" (o cliente confirmando o lugar que já está na tela).
        "esse mesmo",
        "esse ai",
        "esse aí",
        "esse é",
        "é esse",
        "esse",
        "vai ser aqui mesmo",
        "aqui mesmo",
        # V2.2.4 — "Isso" pelado (resposta à pergunta de confirmação do
        # local) É um sim: no teste 3 ao vivo (11/12/2026, Kamily) o
        # "Isso" não foi reconhecido, o candidato (Praia de Muro Alto)
        # foi descartado e a busca seguinte apresentou a cidade
        # (Ipojuca) como se fosse o espaço. O fake dos testes já tratava
        # "isso" como sim — o código real, não.
        "isso",
        "isso ai",
        "isso aí",
        "correto",
        "exato",
        "perfeito",
        "pode ser",
        "e la",
    )
    for padrao in padroes_sim:
        if padrao == "sim":
            if "sim" in normalizado.split():
                return "sim"
        elif padrao in normalizado:
            return "sim"
    return None
