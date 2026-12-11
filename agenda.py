"""Consulta SOMENTE LEITURA ao Google Agenda de shows (AGENDA DF) — Renata V2.1.

Substitui a consulta antiga de renata.py, que chamava
``/opt/hatch/bin/hatch_gws_cli`` via subprocess — comando que so existe na
maquina do Brow e NAO existe no servidor Render, onde a Renata roda. Esta
implementacao fala DIRETO com a Google Calendar API, sem subprocess e sem
depender de nenhuma CLI instalada no servidor.

Credenciais (Render -> Environment; NUNCA no codigo):
    GOOGLE_CALENDAR_CREDENTIALS  string JSON da Service Account exclusiva
                                 da Renata (chave .json gerada no Google
                                 Cloud). Sem ela, a consulta retorna
                                 ([], False) silenciosamente.
    GOOGLE_CALENDAR_ID           calendarId da agenda (padrao:
                                 'carinalho@gmail.com' — AGENDA DF).
    GOOGLE_CALENDAR_ENABLED      padrao 'true'; 'false' / '0' /
                                 'desabilitado' desliga a consulta.

A Service Account precisa ter a agenda 'AGENDA DF' compartilhada com o
e-mail dela, com permissao SOMENTE LEITURA. A Renata consulta, mas NUNCA
reserva data nem confirma contratacao (isso e do Alex/Adilson) — por isso
este modulo nao implementa events.insert/update/delete.

Regra comercial permanente: NUNCA considerar o dia inteiro indisponivel
(2 shows no mesmo dia sao possiveis); avaliar data, horario, duracao,
local, montagem/desmontagem e deslocamento. NUNCA confundir falha de
consulta com disponibilidade.
"""

import json
import logging
import os
import re
from datetime import datetime, timedelta
from urllib.parse import quote

log = logging.getLogger(__name__)

# Google Agenda "AGENDA DF" (validada 10/12/2026) — mesmo id de renata.py.
CALENDAR_ID_PADRAO = "carinalho@gmail.com"
ESCOPO_LEITURA = ["https://www.googleapis.com/auth/calendar.readonly"]
URL_EVENTOS = "https://www.googleapis.com/calendar/v3/calendars/%s/events"
TIMEOUT_SEGUNDOS = 20

# Folga minima entre o fim de um compromisso e o inicio do proximo (horas),
# para montagem/desmontagem e deslocamento. Abaixo disso, a decisao e da
# producao (PENDENTE_PRODUCAO), nunca automatica.
BUFFER_HORAS = 2.0

VALORES_DESABILITADO = {"false", "0", "desabilitado", "disabled", "no", "off",
                        "nao", "não"}

# Situacoes de avaliar_disponibilidade().
SEM_CONFLITO_IDENTIFICADO = "SEM_CONFLITO_IDENTIFICADO"
POSSIVEL_CONFLITO_LOGISTICO = "POSSIVEL_CONFLITO_LOGISTICO"
HORARIO_OCUPADO = "HORARIO_OCUPADO"
DADOS_INSUFICIENTES = "DADOS_INSUFICIENTES"
AGENDA_INDISPONIVEL = "AGENDA_INDISPONIVEL"
PENDENTE_PRODUCAO = "PENDENTE_PRODUCAO"


# ---------------------------------------------------------------------------
# Utilidades internas
# ---------------------------------------------------------------------------
def _agenda_habilitada():
    """GOOGLE_CALENDAR_ENABLED: padrao 'true'."""
    valor = os.environ.get("GOOGLE_CALENDAR_ENABLED", "true")
    return valor.strip().lower() not in VALORES_DESABILITADO


def _parse_data(data):
    """'DD/MM/AAAA' -> datetime do dia as 00:00, ou None se invalida."""
    try:
        return datetime.strptime(data.strip(), "%d/%m/%Y")
    except (AttributeError, ValueError):
        return None


def _formatar_datahora(valor):
    """Normaliza inicio/fim da API para o formato usado em renata.py.

    '2026-12-12T15:30:00-03:00' -> '12/12/2026 15:30'
    '2026-12-12' (evento de dia inteiro) -> '12/12/2026'
    Qualquer outra coisa volta como veio (sem quebrar).
    """
    if not valor:
        return "?"
    try:
        dt = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
        if "T" in str(valor):
            return dt.strftime("%d/%m/%Y %H:%M")
        return dt.strftime("%d/%m/%Y")
    except ValueError:
        return str(valor)


def _parse_datahora_evento(valor):
    """Parse do campo inicio/fim no formato {titulo, inicio, fim, local}.

    Aceita 'DD/MM/AAAA HH:MM', 'DD/MM/AAAA' (dia inteiro, sem hora) e ISO
    'AAAA-MM-DDTHH:MM:SS-03:00'. Retorna (datetime, tem_hora) ou (None, False).
    """
    if not valor or valor == "?":
        return None, False
    texto = str(valor).strip()
    try:
        if "T" in texto:
            return datetime.fromisoformat(texto.replace("Z", "+00:00")), True
        if " " in texto:
            return datetime.strptime(texto, "%d/%m/%Y %H:%M"), True
        return datetime.strptime(texto, "%d/%m/%Y"), False
    except ValueError:
        return None, False


def _parse_horario(horario):
    """'15h30', '15:30', '15h', '15' -> (hora, minuto) ou None."""
    if horario is None:
        return None
    texto = str(horario).strip().lower().replace("às", "").replace("as", "").strip()
    m = re.match(r"^(\d{1,2})\s*(?:[:h]\s*(\d{1,2}))?\s*(?:min)?$", texto)
    if not m:
        return None
    hora, minuto = int(m.group(1)), int(m.group(2) or 0)
    if hora > 23 or minuto > 59:
        return None
    return hora, minuto


def _parse_duracao(duracao_horas):
    """2, 2.5, '2', '2h', '2h30', '1,5', '90min' -> horas (float) ou None."""
    if duracao_horas is None:
        return None
    if isinstance(duracao_horas, (int, float)):
        return float(duracao_horas) if duracao_horas > 0 else None
    texto = str(duracao_horas).strip().lower().replace(",", ".")
    m = re.match(r"^(\d+(?:\.\d+)?)\s*h\s*(\d+)?\s*(?:min)?$", texto)
    if m:
        horas = float(m.group(1)) + (int(m.group(2)) / 60.0 if m.group(2) else 0)
        return horas if horas > 0 else None
    m = re.match(r"^(\d+(?:\.\d+)?)\s*min$", texto)
    if m:
        return float(m.group(1)) / 60.0
    m = re.match(r"^(\d+(?:\.\d+)?)$", texto)
    if m:
        return float(m.group(1)) if float(m.group(1)) > 0 else None
    return None


# ---------------------------------------------------------------------------
# Consulta a agenda (somente leitura)
# ---------------------------------------------------------------------------
def consultar_agenda_google(data, calendar_id=None, http_session=None):
    """Consulta os eventos de um dia na Google Agenda de shows.

    data: 'DD/MM/AAAA'. Retorna (eventos, agenda_ok).
    eventos: lista de dicts {titulo, inicio, fim, local} — mesmo formato
    que a funcao atual em renata.py retorna.
    agenda_ok=False em QUALQUER falha, sem levantar excecao, sem
    subprocess, sem depender de hatch_gws_cli.

    http_session (opcional, para testes): objeto com .get(url, params=...,
    timeout=...) que devolve resposta com .status_code e .json(). Quando
    informado, dispensa google-auth e credenciais.
    """
    if not _agenda_habilitada():
        return [], False

    dia = _parse_data(data)
    if dia is None:
        return [], False

    cal_id = calendar_id or os.environ.get(
        "GOOGLE_CALENDAR_ID", CALENDAR_ID_PADRAO)
    tmin = dia.strftime("%Y-%m-%dT00:00:00-03:00")
    tmax = (dia + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00-03:00")
    params = {"timeMin": tmin, "timeMax": tmax, "singleEvents": True,
              "orderBy": "startTime"}

    sessao = http_session
    if sessao is None:
        credenciais_json = os.environ.get("GOOGLE_CALENDAR_CREDENTIALS", "")
        if not credenciais_json.strip():
            return [], False
        try:
            info = json.loads(credenciais_json)
        except (ValueError, TypeError):
            return [], False
        if not isinstance(info, dict):
            return [], False
        try:
            # Import guardado: sem google-auth instalado, nao quebra.
            from google.oauth2 import service_account
            from google.auth.transport.requests import AuthorizedSession
        except Exception:  # noqa: BLE001 - qualquer falha de import
            return [], False
        try:
            credenciais = service_account.Credentials.from_service_account_info(
                info, scopes=ESCOPO_LEITURA)
            sessao = AuthorizedSession(credenciais)
        except Exception:  # noqa: BLE001 - credencial invalida etc.
            # NUNCA logar nem incluir a credencial na mensagem de erro.
            log.warning("Google Agenda: credencial da service account invalida.")
            return [], False

    url = URL_EVENTOS % quote(cal_id, safe="")
    try:
        resposta = sessao.get(url, params=params, timeout=TIMEOUT_SEGUNDOS)
    except Exception:  # noqa: BLE001 - rede, timeout, DNS...
        log.warning("Google Agenda: falha ao consultar a API (rede/timeout).")
        return [], False
    if getattr(resposta, "status_code", None) != 200:
        log.warning("Google Agenda: API respondeu HTTP %s.",
                    getattr(resposta, "status_code", "?"))
        return [], False
    try:
        dados = resposta.json()
    except Exception:  # noqa: BLE001 - corpo nao-JSON
        return [], False

    eventos = []
    for item in dados.get("items", []) or []:
        inicio_raw = (item.get("start") or {}).get("dateTime") \
            or (item.get("start") or {}).get("date")
        fim_raw = (item.get("end") or {}).get("dateTime") \
            or (item.get("end") or {}).get("date")
        eventos.append({
            "titulo": item.get("summary") or "Compromisso",
            "inicio": _formatar_datahora(inicio_raw),
            "fim": _formatar_datahora(fim_raw),
            "local": item.get("location") or "local não informado",
        })
    return eventos, True


# ---------------------------------------------------------------------------
# Avaliacao de disponibilidade (nunca confirma nem reserva)
# ---------------------------------------------------------------------------
def avaliar_disponibilidade(data, eventos, agenda_ok, horario=None,
                            duracao_horas=None):
    """Avalia a data contra os eventos da agenda.

    Retorna dict {situacao, mensagem, eventos, conflito}. Nenhuma mensagem
    soa como confirmacao de disponibilidade ou reserva — a decisao final
    e sempre da producao (Alex/Adilson).
    """
    eventos = list(eventos or [])

    if not agenda_ok:
        return {
            "situacao": AGENDA_INDISPONIVEL,
            "mensagem": (
                "Não consegui consultar a agenda agora — nossa produção "
                "avalia a disponibilidade junto com a proposta. Vamos "
                "continuar com as informações do seu evento?"),
            "eventos": [],
            "conflito": None,
        }

    if not eventos:
        return {
            "situacao": SEM_CONFLITO_IDENTIFICADO,
            "mensagem": (
                "Inicialmente, não identifiquei nenhum compromisso nessa "
                "data. Vamos continuar com as informações do seu evento?"),
            "eventos": [],
            "conflito": None,
        }

    desc = "; ".join(
        "%s (%s–%s, %s)" % (e.get("titulo", "?"), e.get("inicio", "?"),
                            e.get("fim", "?"),
                            e.get("local", "local não informado"))
        for e in eventos)

    # Sem horario/duracao do novo evento nao da para avaliar sobreposicao:
    # nao declarar indisponivel; coletar os dados e deixar para a producao.
    hora_min = _parse_horario(horario) if horario is not None else None
    duracao = _parse_duracao(duracao_horas) if duracao_horas is not None else None
    if horario is None or duracao_horas is None:
        return {
            "situacao": POSSIVEL_CONFLITO_LOGISTICO,
            "mensagem": (
                "Temos um compromisso registrado nessa data, mas dependendo "
                "do horário e do local, pode ser possível encaixar mais uma "
                "apresentação. Que horas você imagina começar o show, e "
                "quanto tempo de duração? Nossa produção avalia essa "
                "possibilidade junto com a proposta."),
            "eventos": eventos,
            "conflito": desc,
        }

    dia = _parse_data(data)
    if dia is None or hora_min is None or duracao is None:
        return {
            "situacao": DADOS_INSUFICIENTES,
            "mensagem": (
                "Não consegui avaliar essa data com as informações "
                "informadas. Pode me confirmar a data, o horário de início "
                "e a duração do show? Nossa produção avalia a "
                "disponibilidade junto com a proposta."),
            "eventos": eventos,
            "conflito": None,
        }

    novo_inicio = dia.replace(hour=hora_min[0], minute=hora_min[1])
    novo_fim = novo_inicio + timedelta(hours=duracao)

    sem_hora = False
    ocupado = None
    menor_folga = None
    for e in eventos:
        ini, tem_hora_ini = _parse_datahora_evento(e.get("inicio"))
        fim, _ = _parse_datahora_evento(e.get("fim"))
        if ini is None or fim is None:
            return {
                "situacao": DADOS_INSUFICIENTES,
                "mensagem": (
                    "Não consegui avaliar essa data com as informações "
                    "registradas na agenda. Nossa produção avalia a "
                    "disponibilidade junto com a proposta — vamos continuar "
                    "com as informações do seu evento?"),
                "eventos": eventos,
                "conflito": desc,
            }
        if not tem_hora_ini:
            # Evento de dia inteiro: horas desconhecidas — nao da para
            # afirmar sobreposicao nem liberar; decide a producao.
            sem_hora = True
            continue
        if novo_inicio < fim and novo_fim > ini:
            ocupado = e
            break
        # Folga entre os compromissos (montagem/desmontagem/deslocamento).
        if novo_fim <= ini:
            folga = (ini - novo_fim).total_seconds() / 3600.0
        elif fim <= novo_inicio:
            folga = (novo_inicio - fim).total_seconds() / 3600.0
        else:
            folga = None
        if folga is not None and (menor_folga is None or folga < menor_folga):
            menor_folga = folga

    if ocupado is not None:
        return {
            "situacao": HORARIO_OCUPADO,
            "mensagem": (
                "Nesse horário já temos um compromisso registrado (%s, "
                "%s–%s). Pode ser outro horário nesse mesmo dia, ou outra "
                "data? Nossa produção avalia as possibilidades junto com "
                "a proposta." % (
                    ocupado.get("titulo", "?"), ocupado.get("inicio", "?"),
                    ocupado.get("fim", "?"))),
            "eventos": eventos,
            "conflito": desc,
        }

    if sem_hora or (menor_folga is not None and menor_folga < BUFFER_HORAS):
        return {
            "situacao": PENDENTE_PRODUCAO,
            "mensagem": (
                "Temos um compromisso registrado nessa data e o intervalo "
                "entre os horários é curto para montagem e deslocamento. "
                "Nossa produção avalia se é possível encaixar mais uma "
                "apresentação — vamos continuar com as informações do seu "
                "evento?"),
            "eventos": eventos,
            "conflito": desc,
        }

    return {
        "situacao": SEM_CONFLITO_IDENTIFICADO,
        "mensagem": (
            "Inicialmente, não identifiquei conflito de horário nessa data "
            "— há um compromisso registrado, mas em outro horário. Vamos "
            "continuar com as informações do seu evento?"),
        "eventos": eventos,
        "conflito": None,
    }
