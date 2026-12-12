#!/usr/bin/env python3
"""
Renata — Webhook da API oficial do WhatsApp (Cloud API, Meta) via Coexistência.
================================================================================
Recebe as mensagens do WhatsApp Business (81) 99818-8297 em tempo real via
webhook da Meta, processa com a lógica da Renata (renata.py) e responde pela
API oficial. NÃO usa biblioteca não oficial (Baileys, whatsapp-web.js etc.).

Como funciona:
  Cliente -> WhatsApp -> Meta Cloud API -> POST /webhook (este servidor)
  -> Renata.processar() -> resposta(s) -> POST Graph API /messages -> cliente

Segurança / modos:
  - DRY_RUN=True (padrão): processa tudo, mas NÃO envia nada pela API.
    As respostas que seriam enviadas vão para o log (dry_run.log).
    Ative DRY_RUN=False só com autorização expressa do Adilson.
  - MODO_TESTE=True (padrão): só responde aos números da allowlist de
    teste (env RENATA_TESTE_ALLOWLIST). Qualquer outro remetente é
    ignorado (logado com número mascarado). Fail closed: allowlist
    ausente/vazia/inválida/placeholder = ninguém é atendido.
    Ative MODO_TESTE=False só com autorização expressa do Adilson.
  - Assinatura X-Hub-Signature-256 validada (HMAC-SHA256 com o app secret)
    sempre que o app_secret estiver configurado.
  - Marca d'água de ativação: mensagens anteriores à ativação são ignoradas
    (proteção das conversas existentes no vínculo).

Configuração: api/config.json (modo 600, nunca vai para o chat) ou variáveis
de ambiente RENATA_* (têm precedência). Ver config.exemplo.json.

Uso:
  python3 webhook.py [--config api/config.json] [--port 8793]

Requisitos: Python 3.10+ e o pacote `requests` (já instalado).

Novidades V2 (11/12/2026 — endurecimento, sem mudar os modos):
  - Ordenação por contato: lock por remetente (o mesmo contato nunca se
    sobrepõe; contatos diferentes seguem em paralelo).
  - Retentativas com espera progressiva (1s/2s/4s) em erro transitório.
  - Alerta de token inválido (arquivo .alerta_token + /health).
  - Recusa de processar com estado_dir indisponível (estado_ok).
  - /health e /metrics com versão, uptime e contadores.
  - Kill-switch (env RENATA_KILL_SWITCH ou arquivo .kill) e /painel.
"""

import hashlib
import hmac
import json
import logging
import os
import queue
import re
import signal
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import requests

# --- caminho do projeto (renata.py fica no diretório pai) -------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))          # .../api
PROJETO_DIR = os.path.dirname(BASE_DIR)                        # .../automacao-whatsapp-renata
sys.path.insert(0, PROJETO_DIR)
from renata import Renata  # noqa: E402

# --- valores padrão ---------------------------------------------------------
PADRAO = {
    "verify_token": None,          # gerado em config.json (string secreta)
    "app_secret": None,            # App Secret do app Meta (App Settings > Basic)
    "access_token": None,          # token permanente do System User (WhatsApp)
    "phone_number_id": None,       # ID do número Business no WhatsApp Manager
    "business_number": "5581998188297",  # wa_id do próprio número (ignorar ecos)
    "graph_version": "v22.0",
    "host": "127.0.0.1",
    "port": 8793,
    "dry_run": True,               # True = não envia nada pela API
    "modo_teste": True,            # True = só responde ao allowlist
    "teste_allowlist": [],  # fail closed: allowlist real vem da env RENATA_TESTE_ALLOWLIST; vazia = ninguém atendido
    "estado_dir": os.path.join(BASE_DIR, "estado"),
    "audio_dir": os.path.join(BASE_DIR, "audio"),
    "log_dir": os.path.join(BASE_DIR, "logs"),
    "followup_intervalo_min": 10,  # checagem de follow-ups (só registra; ver nota)
    # RENATA V2.3 — agrupamento de mensagens (P0): janela de 3s juntando
    # mensagens consecutivas do cliente antes de processar (corrige a
    # pergunta duplicada de "forro e braga"+"brega"). 0 desliga.
    "agrupamento_segundos": 3,
    # V2.3.4: teto acumulado do agrupamento — mensagens rápidas em
    # sequência não seguram a resposta além de 10s.
    "agrupamento_max_segundos": 10,
    # V2.3.3 — números administrativos (pessoal do Adilson), separados
    # da allowlist comercial. Fail closed: vazio = nenhum comando.
    "admin_numeros": [],
}

# Mensagem de fallback para áudio (sem transcrição disponível nesta versão).
# A transcrição (Whisper) é um passo futuro; ver transcrever_audio().
# Texto APROVADO pelo marketing (11/12/2026) — o mesmo de
# renata.py::MSG_AUDIO_TEXTO / msg_midia("audio").
MSG_AUDIO_TEXTO = (
    "Recebi teu áudio! 😊 Ainda não consigo ouvir por aqui, me conta "
    "por escrito?"
)

# Limite de caracteres por mensagem de texto no WhatsApp.
LIMITE_TEXTO = 4096

# Versão do webhook (exposta em /health, /metrics e /painel).
VERSAO = "2.4.0-v2.4"

# Páginas públicas exigidas pela Meta para publicar o app (Política de
# Privacidade e Exclusão de Dados). Servidas pelo próprio webhook em
# /privacidade e /exclusao-de-dados.
PAGINA_PRIVACIDADE = '''<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Política de Privacidade — Renata | Banda Di Fernandez</title>
<style>body{font-family:system-ui,Arial,sans-serif;max-width:720px;margin:40px auto;padding:0 20px;line-height:1.6;color:#222}h1{font-size:1.5em}h2{font-size:1.15em;margin-top:1.4em}</style>
</head>
<body>
<h1>Política de Privacidade — Renata (Assistente Virtual da Banda Di Fernandez)</h1>
<p><strong>Última atualização:</strong> 10 de dezembro de 2026.</p>
<p>A Renata é a assistente virtual de atendimento da <strong>Banda Di Fernandez</strong> (Camaragibe/PE), que atende pelo WhatsApp Business <strong>(81) 99818-8297</strong>. Esta política explica quais dados coletamos quando você conversa com a Renata e como eles são usados, conforme a Lei Geral de Proteção de Dados (Lei nº 13.709/2018 — LGPD).</p>
<h2>1. Dados que coletamos</h2>
<p>Quando você envia uma mensagem para o WhatsApp da banda, coletamos: seu número de telefone, seu nome (quando informado ou exibido no WhatsApp) e o conteúdo das mensagens que você envia (texto e áudio), incluindo as informações do evento que você deseja contratar (data, local, tipo de evento e demais detalhes).</p>
<h2>2. Para que usamos os dados</h2>
<p>Usamos esses dados para: responder à sua solicitação de orçamento, verificar a disponibilidade da banda, preparar a proposta do seu evento e encaminhar sua solicitação à produção da banda, que continua o atendimento e a negociação.</p>
<h2>3. Compartilhamento</h2>
<p>Não vendemos seus dados. Eles são compartilhados apenas com a Meta/WhatsApp, como parte do funcionamento do serviço de mensagens, e com a equipe de produção da Banda Di Fernandez, para dar continuidade ao seu atendimento.</p>
<h2>4. Retenção</h2>
<p>Mantemos os dados da conversa enquanto sua solicitação estiver ativa e pelo período necessário aos registros comerciais da banda. Você pode pedir a exclusão a qualquer momento (veja a página de <a href="/exclusao-de-dados">Exclusão de Dados</a>).</p>
<h2>5. Seus direitos</h2>
<p>Nos termos da LGPD, você pode solicitar acesso, correção ou exclusão dos seus dados, bem como informações sobre como eles são tratados.</p>
<h2>6. Contato</h2>
<p>Para qualquer questão sobre esta política ou sobre seus dados, fale com a gente pelo WhatsApp <strong>(81) 99818-8297</strong>.</p>
</body>
</html>'''

PAGINA_EXCLUSAO_DADOS = '''<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Exclusão de Dados — Renata | Banda Di Fernandez</title>
<style>body{font-family:system-ui,Arial,sans-serif;max-width:720px;margin:40px auto;padding:0 20px;line-height:1.6;color:#222}h1{font-size:1.5em}h2{font-size:1.15em;margin-top:1.4em}</style>
</head>
<body>
<h1>Exclusão de Dados — Renata (Assistente Virtual da Banda Di Fernandez)</h1>
<p>Se você conversou com a Renata pelo WhatsApp da Banda Di Fernandez e quer que seus dados sejam excluídos, siga as instruções abaixo.</p>
<h2>Como solicitar a exclusão</h2>
<p>Envie uma mensagem para o WhatsApp <strong>(81) 99818-8297</strong> com o texto <strong>“Excluir meus dados”</strong>. Você também pode pedir a exclusão durante qualquer conversa com a Renata.</p>
<h2>O que acontece depois</h2>
<p>Após receber sua solicitação, excluiremos os dados da sua conversa e o registro da sua solicitação em até 15 dias, e confirmaremos a exclusão por mensagem. Dados que precisem ser mantidos por obrigação legal ou fiscal (por exemplo, registros de eventos já contratados) serão mantidos apenas pelo prazo exigido em lei.</p>
<h2>Política de Privacidade</h2>
<p>Para saber quais dados coletamos e como os usamos, veja a <a href="/privacidade">Política de Privacidade</a>.</p>
</body>
</html>'''

# Nomes de variáveis de ambiente (têm precedência sobre o config.json).
ENV_MAP = {
    "RENATA_VERIFY_TOKEN": "verify_token",
    "RENATA_APP_SECRET": "app_secret",
    "RENATA_ACCESS_TOKEN": "access_token",
    "RENATA_PHONE_NUMBER_ID": "phone_number_id",
    "RENATA_BUSINESS_NUMBER": "business_number",
    "RENATA_GRAPH_VERSION": "graph_version",
    "RENATA_HOST": "host",
    "RENATA_PORT": "port",
    "RENATA_DRY_RUN": "dry_run",
    "RENATA_MODO_TESTE": "modo_teste",
    # CORREÇÃO (11/12/2026): o allowlist de teste VEM da variável de
    # ambiente no Render (RENATA_TESTE_ALLOWLIST, já configurada lá com
    # os dois números de teste) — sem esta entrada, a variável era
    # ignorada e o allowlist caía no padrão do código. O valor chega
    # como string separada por vírgula e é convertido em lista abaixo.
    "RENATA_TESTE_ALLOWLIST": "teste_allowlist",
    # RENATA V2.2 (persistência real, 11/12/2026): o diretório de estado
    # (SQLite renata.db, .ativacao, dedupe, .kill) pode ser apontado para
    # o disco persistente — ex.: RENATA_ESTADO_DIR=/data/estado. Sem
    # ela, o estado vive em api/estado (disco efêmero do plano gratuito)
    # e é apagado a cada reinício/sono/deploy. O caminho do SQLite em si
    # pode ser sobrescrito por RENATA_DB_PATH (lido por renata.py).
    "RENATA_ESTADO_DIR": "estado_dir",
    "RENATA_AGRUPAMENTO_SEGUNDOS": "agrupamento_segundos",
    "RENATA_ADMIN_NUMEROS": "admin_numeros",
}


# ---------------------------------------------------------------------------
# Configuração — FAIL CLOSED (ressalva do marketing 12/12/2026, item 3.1):
# configuração ausente, vazia, inválida ou placeholder NUNCA libera
# atendimento irrestrito. modo_teste/dry_run só desligam com valor
# falso EXPLÍCITO e reconhecido; qualquer outra coisa (vazio, lixo,
# ausente) mantém a proteção ligada. Allowlist: cada entrada é
# normalizada para dígitos; placeholder, número repetido ou formato
# inválido invalida a lista INTEIRA (ninguém é atendido) — nunca
# "atende todo mundo" por erro de configuração.
# ---------------------------------------------------------------------------
_PLACEHOLDERS_ALLOWLIST = {"5500000000000"}
_FALSOS_EXPLICITOS = {"0", "false", "nao", "não", "no", "off"}


def _bool_fail_closed(valor):
    """True (proteção ligada) salvo falso explícito reconhecido."""
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, str):
        return valor.strip().lower() not in _FALSOS_EXPLICITOS
    return True


def _sanitizar_allowlist(valor):
    """Normaliza e valida a allowlist. Devolve lista de wa_id (só
    dígitos) ou [] — vazia significa NINGUÉM atendido em modo teste.
    Uma única entrada inválida/placeholder invalida a lista inteira."""
    if isinstance(valor, str):
        itens = [n.strip() for n in valor.split(",") if n.strip()]
    elif isinstance(valor, (list, tuple)):
        itens = [str(n).strip() for n in valor if str(n).strip()]
    else:
        return []
    normalizados = []
    for item in itens:
        digitos = re.sub(r"\D", "", item)
        if (not re.fullmatch(r"\d{10,15}", digitos)
                or digitos in _PLACEHOLDERS_ALLOWLIST
                or len(set(digitos)) == 1):
            return []
        normalizados.append(digitos)
    return list(dict.fromkeys(normalizados))


def _mascarar_numero(numero):
    """Número para log sem expor o telefone inteiro (só últimos 4)."""
    digitos = re.sub(r"\D", "", str(numero or ""))
    return "***%s" % digitos[-4:] if len(digitos) >= 4 else "***"


def _autorizado(cfg, remetente):
    """True só se o remetente (normalizado p/ dígitos) está na
    allowlist sanitizada. Allowlist vazia = ninguém autorizado."""
    digitos = re.sub(r"\D", "", str(remetente or ""))
    return bool(digitos) and digitos in (cfg.get("teste_allowlist") or [])


def carregar_config(caminho=None):
    cfg = dict(PADRAO)
    caminho = caminho or os.path.join(BASE_DIR, "config.json")
    if os.path.isfile(caminho):
        with open(caminho, encoding="utf-8") as fh:
            dados = json.load(fh)
        for chave, valor in dados.items():
            if chave in cfg:
                cfg[chave] = valor
    for env, chave in ENV_MAP.items():
        if env in os.environ:
            valor = os.environ[env]
            if chave in ("dry_run", "modo_teste"):
                valor = _bool_fail_closed(valor)
            elif chave == "port":
                valor = int(valor)
            elif chave == "agrupamento_segundos":
                valor = float(valor)
            cfg[chave] = valor
    # Fail closed também para valores vindos do config.json.
    cfg["dry_run"] = _bool_fail_closed(cfg.get("dry_run"))
    cfg["modo_teste"] = _bool_fail_closed(cfg.get("modo_teste"))
    cfg["teste_allowlist"] = _sanitizar_allowlist(cfg.get("teste_allowlist"))
    cfg["admin_numeros"] = _sanitizar_allowlist(cfg.get("admin_numeros"))
    return cfg


def configurar_log(log_dir):
    os.makedirs(log_dir, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(os.path.join(log_dir, "webhook.log"), encoding="utf-8"),
        ],
    )
    return logging.getLogger("renata-webhook")


# ---------------------------------------------------------------------------
# Envio pela Cloud API (oficial)
# ---------------------------------------------------------------------------
class Enviador:
    """Envia mensagens de texto pela Cloud API. Em dry_run, só registra.

    Retentativas (V2): erro transitório (HTTP 5xx ou falha de rede/timeout)
    é retentado até 3 vezes, com espera progressiva de 1s, 2s e 4s. Erros
    4xx definitivos (ex.: 400, 131047 fora da janela) NÃO são retentados.
    Erro de token (código 100/190 ou HTTP 401/403) NÃO é retentado: além
    de logar, dispara o alerta de token (on_token_invalido).
    """

    # Espera (s) antes de cada retentativa: 3 retentativas no total.
    ESPERAS_RETENTATIVA = (1, 2, 4)

    def __init__(self, cfg, log, contar=None, on_token_invalido=None):
        self.cfg = cfg
        self.log = log
        self._contar = contar or (lambda chave: None)
        self._on_token_invalido = on_token_invalido
        self.dry_log = os.path.join(cfg["log_dir"], "dry_run.log")
        self.sessao = requests.Session()
        self.sessao.headers.update({"Content-Type": "application/json"})

    def _url(self):
        return ("https://graph.facebook.com/%s/%s/messages"
                % (self.cfg["graph_version"], self.cfg["phone_number_id"]))

    def enviar_texto(self, destinatario, texto):
        """Envia um texto (divide em partes se passar de 4096 caracteres).
        Retorna a lista de ids de mensagem da Meta (ou ids falsos em dry_run)."""
        partes = _dividir_texto(texto)
        ids = []
        for parte in partes:
            ids.append(self._enviar_uma_parte(destinatario, parte))
            time.sleep(0.4)  # ritmo humano + respeita o limite de 20 msg/s
        return ids

    @staticmethod
    def _eh_erro_token(resp):
        """True quando a resposta indica token/credencial inválido:
        HTTP 401/403 ou código de erro 100/190 da Graph API."""
        if resp.status_code in (401, 403):
            return True
        try:
            codigo = (resp.json().get("error") or {}).get("code")
        except ValueError:
            return False
        return codigo in (100, 190)

    def _enviar_uma_parte(self, destinatario, texto):
        if self.cfg["dry_run"]:
            linha = "[DRY_RUN] para %s: %s" % (_mascarar_numero(destinatario), texto.replace("\n", " | ")[:300])
            self.log.info(linha)
            with open(self.dry_log, "a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (datetime.now().isoformat(), linha))
            self._contar("enviadas")
            return "dry-run-%d" % int(time.time() * 1000)
        if not self.cfg.get("access_token") or not self.cfg.get("phone_number_id"):
            self.log.error("Sem access_token/phone_number_id — mensagem NÃO enviada para %s", _mascarar_numero(destinatario))
            self._contar("erros_envio")
            return None
        corpo = {
            "messaging_product": "whatsapp",
            "to": destinatario,
            "type": "text",
            "text": {"body": texto, "preview_url": True},
        }
        max_tentativas = 1 + len(self.ESPERAS_RETENTATIVA)  # 1ª tentativa + 3 retentativas
        for tentativa in range(1, max_tentativas + 1):
            try:
                resp = self.sessao.post(
                    self._url(),
                    headers={"Authorization": "Bearer %s" % self.cfg["access_token"]},
                    json=corpo, timeout=30)
            except requests.RequestException as exc:
                self.log.warning("Envio para %s: tentativa %d/%d falhou "
                                 "(rede: %s).", _mascarar_numero(destinatario), tentativa,
                                 max_tentativas, exc)
                if tentativa < max_tentativas:
                    time.sleep(self.ESPERAS_RETENTATIVA[tentativa - 1])
                    continue
                self.log.error("Envio para %s desistiu após %d tentativas (rede).",
                               _mascarar_numero(destinatario), max_tentativas)
                self._contar("erros_envio")
                return None
            if resp.status_code in (200, 201):
                mid = (resp.json().get("messages") or [{}])[0].get("id")
                self.log.info("Enviado para %s (id %s)", _mascarar_numero(destinatario), mid)
                self._contar("enviadas")
                return mid
            if self._eh_erro_token(resp):
                erro = "HTTP %s: %s" % (resp.status_code, resp.text[:300])
                self.log.error("Token inválido ao enviar para %s (%s) — sem "
                               "retentativa; alerta de token registrado.",
                               _mascarar_numero(destinatario), erro)
                if self._on_token_invalido:
                    self._on_token_invalido(erro)
                self._contar("erros_envio")
                return None
            if resp.status_code >= 500:
                self.log.warning("Envio para %s: tentativa %d/%d falhou "
                                 "(HTTP %s transitório).", _mascarar_numero(destinatario),
                                 tentativa, max_tentativas, resp.status_code)
                if tentativa < max_tentativas:
                    time.sleep(self.ESPERAS_RETENTATIVA[tentativa - 1])
                    continue
                self.log.error("Envio para %s desistiu após %d tentativas "
                               "(HTTP %s).", _mascarar_numero(destinatario), max_tentativas,
                               resp.status_code)
                self._contar("erros_envio")
                return None
            # Erro 4xx definitivo: não retentar.
            self.log.error("Meta recusou o envio para %s (HTTP %s): %s",
                           _mascarar_numero(destinatario), resp.status_code, resp.text[:500])
            # 131047 / 131030 = fora da janela de 24h: só template resolve.
            if "131047" in resp.text or "131030" in resp.text:
                self.log.warning("Fora da janela de 24h — essa resposta precisa de "
                                 "template aprovado, não de texto livre.")
            self._contar("erros_envio")
            return None
        return None  # inalcançável


def _dividir_texto(texto):
    """Divide um texto longo em partes <= LIMITE_TEXTO, quebrando em linhas."""
    if len(texto) <= LIMITE_TEXTO:
        return [texto]
    partes, atual = [], ""
    for linha in texto.split("\n"):
        if len(atual) + len(linha) + 1 > LIMITE_TEXTO:
            partes.append(atual)
            atual = linha
        else:
            atual = atual + "\n" + linha if atual else linha
    if atual:
        partes.append(atual)
    return partes


# ---------------------------------------------------------------------------
# Mídia (áudio) — download via Graph API
# ---------------------------------------------------------------------------
def baixar_midia(cfg, log, media_id, message_id):
    """Baixa um arquivo de mídia da Meta e salva em audio_dir.
    Retorna o caminho salvo ou None (dry_run ou falha)."""
    if cfg["dry_run"] or not cfg.get("access_token"):
        log.info("Áudio %s: download adiado (dry_run ou sem token).", message_id)
        return None
    try:
        r = requests.get(
            "https://graph.facebook.com/%s/%s" % (cfg["graph_version"], media_id),
            headers={"Authorization": "Bearer %s" % cfg["access_token"]},
            timeout=30)
        r.raise_for_status()
        url = r.json().get("url")
        if not url:
            return None
        r2 = requests.get(url, headers={"Authorization": "Bearer %s" % cfg["access_token"]},
                          timeout=60)
        r2.raise_for_status()
        os.makedirs(cfg["audio_dir"], exist_ok=True)
        caminho = os.path.join(cfg["audio_dir"], "%s.ogg" % message_id)
        with open(caminho, "wb") as fh:
            fh.write(r2.content)
        log.info("Áudio salvo: %s (%d bytes)", caminho, len(r2.content))
        return caminho
    except requests.RequestException as exc:
        log.error("Falha ao baixar mídia %s: %s", media_id, exc)
        return None


def transcrever_audio(caminho):
    """PONTO DE INTEGRAÇÃO FUTURO — transcrição de áudio (ex.: Whisper).
    Hoje retorna None (sem serviço de transcrição configurado). Quando houver
    um transcritor, implementar aqui e usar o texto no lugar do fallback."""
    return None


# ---------------------------------------------------------------------------
# Núcleo: recebe um evento do webhook e processa com a Renata
# ---------------------------------------------------------------------------
class Nucleo:
    def __init__(self, cfg, log):
        # Fail closed (ressalva do marketing 12/12/2026): mesmo que a
        # cfg venha de outro caminho que não carregar_config, as
        # proteções são normalizadas aqui — allowlist inválida vira
        # vazia (ninguém atendido) e modo_teste/dry_run só desligam
        # com falso explícito.
        cfg = dict(cfg)
        cfg["modo_teste"] = _bool_fail_closed(cfg.get("modo_teste"))
        cfg["dry_run"] = _bool_fail_closed(cfg.get("dry_run"))
        cfg["teste_allowlist"] = _sanitizar_allowlist(
            cfg.get("teste_allowlist"))
        cfg["admin_numeros"] = _sanitizar_allowlist(
            cfg.get("admin_numeros"))
        self.cfg = cfg
        self.log = log
        self._inicio = time.monotonic()  # para o uptime do /health
        self._contadores = {
            "recebidas": 0, "processadas": 0, "enviadas": 0,
            "ignoradas": 0, "duplicadas": 0, "erros_envio": 0,
            "erros_assinatura": 0, "ecos": 0,
        }
        self._contadores_lock = threading.Lock()
        # Locks por contato (Tarefa 1): um lock por remetente; contatos
        # diferentes seguem em paralelo.
        self._locks_contatos = {}
        self._locks_guard = threading.Lock()
        # Flag de token inválido (Tarefa 3): None ou {"timestamp": ..., "erro": ...}.
        self.alerta_token = None
        self._alerta_token_path = os.path.join(cfg["estado_dir"], ".alerta_token")
        self._carregar_alerta_token()
        # Saúde do diretório de estado (Tarefa 4): sem ele, nada é processado.
        self.estado_ok = self._verificar_estado_dir()
        if not self.estado_ok:
            self.log.error("estado_dir '%s' indisponível (não existe e não "
                           "pôde ser criado, ou não é gravável) — o Nucleo "
                           "NÃO vai processar mensagens até o estado voltar.",
                           cfg["estado_dir"])
        self.enviador = Enviador(cfg, log, contar=self._contar,
                                 on_token_invalido=self.registrar_alerta_token)
        # CORREÇÃO GAP-6 (11/12/2026): se o estado_dir for inválido (ex.: um
        # arquivo), a Renata levantava FileExistsError aqui e o Nucleo nem
        # subia — o estado_ok=False existia para recusar o processamento
        # com elegância, mas o construtor quebrava antes. Sem Renata, o
        # Nucleo sobe degradado (estado_ok=False, recusa processar).
        self.renata = None
        if self.estado_ok:
            try:
                self.renata = Renata(diretorio_estado=cfg["estado_dir"],
                                     agenda=None)
            except Exception as exc:
                self.log.error("Não consegui criar a Renata (estado_dir=%s): "
                               "%s", cfg["estado_dir"], exc)
                self.estado_ok = False
        # RENATA V2.3 — agrupamento por contato + mapa wamid->texto das
        # mensagens enviadas (resolver a mensagem citada, msg["context"]).
        self._buffers = {}
        self._timers = {}
        self._buffer_inicio = {}  # V2.3.4: início da janela (teto 10s)
        self._buffer_lock = threading.Lock()
        self._enviadas = {}
        self._admin_citacoes = {}  # wamid do aviso -> codigo DF-###
        self.fila = queue.Queue()
        self._dedupe_path = os.path.join(cfg["estado_dir"], ".processados_webhook.json")
        self._dedupe = self._carregar_dedupe()
        self._parar = threading.Event()
        self._thread = threading.Thread(target=self._trabalhar, daemon=True,
                                        name="renata-worker")
        self._thread.start()
        if self.estado_ok:
            self._marcar_ativacao()
        else:
            self.log.error("Marca d'água de ativação NÃO definida "
                           "(estado indisponível).")
        # Thread de follow-ups: só REGISTRA os devidos (não envia texto livre
        # fora da janela de 24h — isso exige template aprovado; ver README).
        self._thread_fu = threading.Thread(target=self._loop_followups, daemon=True,
                                           name="renata-followups")
        self._thread_fu.start()

    # -- contadores (Tarefa 5) ----------------------------------------------
    def _contar(self, chave):
        with self._contadores_lock:
            self._contadores[chave] = self._contadores.get(chave, 0) + 1

    # -- saúde do diretório de estado (Tarefa 4) ----------------------------
    def _verificar_estado_dir(self):
        caminho = self.cfg["estado_dir"]
        try:
            os.makedirs(caminho, exist_ok=True)
            prova = os.path.join(caminho, ".teste_escrita")
            with open(prova, "w", encoding="utf-8") as fh:
                fh.write("ok")
            os.remove(prova)
            return True
        except OSError as exc:
            self.log.error("estado_dir '%s' indisponível: %s", caminho, exc)
            return False

    # -- alerta de token inválido (Tarefa 3) --------------------------------
    def _carregar_alerta_token(self):
        """Restaura o alerta de token de uma execução anterior, se houver."""
        try:
            if os.path.isfile(self._alerta_token_path):
                with open(self._alerta_token_path, encoding="utf-8") as fh:
                    self.alerta_token = json.load(fh)
        except (ValueError, OSError) as exc:
            self.log.warning("Não consegui ler o alerta de token anterior: %s", exc)
            self.alerta_token = None

    def registrar_alerta_token(self, erro):
        """Grava o flag de token inválido (memória + arquivo)."""
        registro = {"timestamp": datetime.now().isoformat(),
                    "erro": str(erro)[:500]}
        self.alerta_token = registro
        try:
            os.makedirs(self.cfg["estado_dir"], exist_ok=True)
            with open(self._alerta_token_path, "w", encoding="utf-8") as fh:
                json.dump(registro, fh, ensure_ascii=False)
        except OSError as exc:
            self.log.warning("Não consegui gravar o alerta de token: %s", exc)
        self.log.error("ALERTA DE TOKEN registrado em %s — envios com este "
                       "token vão falhar até a credencial ser corrigida.",
                       registro["timestamp"])

    # -- interruptor de emergência (Tarefa 6) -------------------------------
    def kill_switch_ativo(self):
        """Ligado por variável de ambiente RENATA_KILL_SWITCH=1/true ou pelo
        arquivo estado_dir/.kill (criado/removido pelo painel)."""
        env = os.environ.get("RENATA_KILL_SWITCH", "").strip().lower()
        if env in ("1", "true", "sim", "yes"):
            return True
        return os.path.isfile(os.path.join(self.cfg["estado_dir"], ".kill"))

    def definir_kill_switch(self, ligado):
        """Liga/desliga o kill-switch via arquivo .kill. Retorna o estado real."""
        caminho = os.path.join(self.cfg["estado_dir"], ".kill")
        try:
            if ligado:
                with open(caminho, "w", encoding="utf-8") as fh:
                    fh.write("ligado em %s (via painel)\n" % datetime.now().isoformat())
                self.log.warning("Kill-switch LIGADO (arquivo .kill criado).")
            else:
                if os.path.isfile(caminho):
                    os.remove(caminho)
                self.log.warning("Kill-switch DESLIGADO (arquivo .kill removido).")
        except OSError as exc:
            self.log.error("Não consegui %s o kill-switch: %s",
                           "ligar" if ligado else "desligar", exc)
        return self.kill_switch_ativo()

    # -- saúde e métricas (Tarefa 5) ----------------------------------------
    def saude(self):
        """JSON do /health e do /metrics."""
        with self._contadores_lock:
            contadores = dict(self._contadores)
        return {
            "status": "ok" if self.estado_ok else "erro_estado",
            "versao": VERSAO,
            "dry_run": self.cfg["dry_run"],
            "modo_teste": self.cfg["modo_teste"],
            # Só a QUANTIDADE de números autorizados (nunca os
            # números): permite conferir a allowlist efetiva em
            # produção sem expô-la (ressalva do marketing 12/12/2026).
            "allowlist_tamanho": len(self.cfg.get("teste_allowlist")
                                     or []),
            "admin_tamanho": len(self.cfg.get("admin_numeros") or []),
            "ativacao_em": (self.renata.ativacao_em.isoformat()
                            if self.renata and self.renata.ativacao_em else None),
            "uptime_segundos": int(time.monotonic() - self._inicio),
            "contadores": contadores,
            "estado_ok": self.estado_ok,
            "alerta_token": ((self.alerta_token or {}).get("timestamp")
                             if self.alerta_token else None),
            "kill_switch": self.kill_switch_ativo(),
            # RENATA V2.2 — persistência real: db_path é o caminho efetivo
            # do SQLite; db_configurado é True quando o operador apontou
            # o estado para fora do padrão (RENATA_DB_PATH ou
            # RENATA_ESTADO_DIR — ex.: disco persistente /data). Sem
            # disco persistente, o banco vive no disco efêmero e a memória
            # se perde no reinício (ver RELATORIO-V2.2.md).
            "db_path": getattr(self.renata, "db_path", None),
            "db_configurado": bool(
                os.environ.get("RENATA_DB_PATH")
                or os.environ.get("RENATA_ESTADO_DIR")),
            # RENATA V2.3 — contadores de chamadas ao Luna (total, ok,
            # vazia, falha) + fase: fim da falha silenciosa também no
            # monitoramento.
            "llm": (self.renata.contadores_llm()
                    if self.renata is not None else
                    {"total": 0, "ok": 0, "vazia": 0, "falha": 0}),
            "llm_fase": ((getattr(self.renata, "llm_config", None)
                          or {}).get("fase") if self.renata else None),
        }

    # -- lock por contato (Tarefa 1) ----------------------------------------
    def _lock_contato(self, remetente):
        """Lock exclusivo por remetente. Contatos diferentes continuam em
        paralelo; o mesmo contato nunca se sobrepõe."""
        with self._locks_guard:
            lock = self._locks_contatos.get(remetente)
            if lock is None:
                lock = threading.Lock()
                self._locks_contatos[remetente] = lock
            return lock

    # -- marca d'água de ativação (proteção das conversas existentes) -------
    def _marcar_ativacao(self):
        caminho = os.path.join(self.cfg["estado_dir"], ".ativacao")
        os.makedirs(self.cfg["estado_dir"], exist_ok=True)
        if os.path.isfile(caminho):
            with open(caminho, encoding="utf-8") as fh:
                ts = fh.read().strip()
            self.renata.ativacao_em = datetime.fromisoformat(ts)
            self.log.info("Marca d'água de ativação: %s", ts)
        else:
            # Margem de 5s: o timestamp da mensagem vem em segundos inteiros e
            # pode cair uma fração de segundo antes da marca d'água (que tem
            # microssegundos) — sem a margem, a primeira mensagem legítima
            # seria descartada como "pré-ativação". A margem não enfraquece a
            # proteção: as mensagens antigas têm minutos/horas, não segundos.
            agora = datetime.now() - timedelta(seconds=5)
            self.renata.marcar_ativacao(agora)
            with open(caminho, "w", encoding="utf-8") as fh:
                fh.write(agora.isoformat())
            self.log.info("Marca d'água de ativação definida: %s", agora.isoformat())

    # -- dedupe de eventos (Meta reenvia por até 7 dias) --------------------
    def _carregar_dedupe(self):
        if os.path.isfile(self._dedupe_path):
            try:
                with open(self._dedupe_path, encoding="utf-8") as fh:
                    return json.load(fh)
            except (ValueError, OSError):
                return {}
        return {}

    def _salvar_dedupe(self):
        try:
            # Mantém só os 2000 mais recentes.
            if len(self._dedupe) > 2000:
                chaves = sorted(self._dedupe, key=self._dedupe.get)[-2000:]
                self._dedupe = {k: self._dedupe[k] for k in chaves}
            with open(self._dedupe_path, "w", encoding="utf-8") as fh:
                json.dump(self._dedupe, fh)
        except OSError as exc:
            self.log.warning("Não consegui salvar o dedupe: %s", exc)

    def enfileirar(self, evento):
        self._contar("recebidas")
        self.fila.put(evento)

    def parar(self):
        with self._buffer_lock:
            timers = list(self._timers.values())
            self._timers.clear()
            pendentes = list(self._buffers.keys())
        for t in timers:
            t.cancel()
        for remetente in pendentes:
            self._descarregar_buffer(remetente)
        self._parar.set()
        self.fila.put(None)

    # -- agrupamento de mensagens (V2.3, P0) -------------------------------
    def _agrupar_texto(self, remetente, mid, texto, agora, citacao):
        """V2.3.4 P0 (caso Samuel): janela reiniciável de 3s com teto
        acumulado de 10s — mensagens consecutivas viram UMA só antes
        de processar; processamento ordenado por conversa (lock)."""
        janela = float(self.cfg.get("agrupamento_segundos") or 0)
        if janela <= 0:
            resultado = self.renata.processar(
                remetente, mid, texto, agora=agora, citacao=citacao)
            self._enviar_resultado(remetente, resultado)
            self._contar_resultado(resultado)
            return
        teto = float(self.cfg.get("agrupamento_max_segundos") or 10)
        with self._buffer_lock:
            agora_mono = time.monotonic()
            inicio = self._buffer_inicio.setdefault(remetente, agora_mono)
            self._buffers.setdefault(remetente, []).append(
                {"mid": mid, "texto": texto, "agora": agora,
                 "citacao": citacao})
            antigo = self._timers.pop(remetente, None)
            if antigo is not None:
                antigo.cancel()
            espera = min(janela, max(0.0, teto - (agora_mono - inicio)))
            timer = threading.Timer(espera, self._descarregar_buffer,
                                    args=(remetente,))
            timer.daemon = True
            self._timers[remetente] = timer
            timer.start()

    def _descarregar_buffer(self, remetente):
        # Lock da conversa ANTES de drenar: um timer que dispara
        # durante a geração espera aqui e depois vê o buffer já
        # consumido pela revalidação (sem processar 2x).
        lock = self._lock_contato(remetente)
        with lock:
            with self._buffer_lock:
                itens = self._buffers.pop(remetente, [])
                self._timers.pop(remetente, None)
                self._buffer_inicio.pop(remetente, None)
            if not itens or self.renata is None:
                return
            # V2.3.4: reavaliação imediatamente antes do envio — se
            # chegou mensagem nova DURANTE a geração, a resposta
            # preparada pode estar obsoleta (pergunta já respondida):
            # cancela e reprocessa consolidado. Controle humano tem
            # prioridade sobre qualquer mensagem preparada.
            for _tentativa in range(3):
                texto = "\n".join(i["texto"] for i in itens)
                citacao = None
                for i in itens:
                    if i.get("citacao"):
                        citacao = i["citacao"]
                resultado = self.renata.processar(
                    remetente, itens[-1]["mid"], texto,
                    agora=itens[-1]["agora"], citacao=citacao)
                with self._buffer_lock:
                    novos = self._buffers.pop(remetente, [])
                    timer = self._timers.pop(remetente, None)
                    self._buffer_inicio.pop(remetente, None)
                if timer is not None:
                    timer.cancel()
                if novos and resultado.get("mensagens") \
                        and _tentativa < 2:
                    if self.renata.controle_humano_ativo(remetente):
                        itens = novos  # humano assumiu: silêncio
                        continue
                    self.log.info(
                        "Agrupamento: %d mensagem(ns) nova(s) durante "
                        "a geração — resposta obsoleta cancelada e "
                        "reprocessada consolidada.", len(novos))
                    itens = itens + novos
                    continue
                if novos:
                    # Esgotou revalidações: envia o atual e processa
                    # os novos em seguida, na ordem da conversa.
                    self._enviar_resultado(remetente, resultado)
                    self._contar_resultado(resultado)
                    itens = novos
                    continue
                self._enviar_resultado(remetente, resultado)
                self._contar_resultado(resultado)
                break

    # -- loop principal ------------------------------------------------------
    def _trabalhar(self):
        while not self._parar.is_set():
            try:
                evento = self.fila.get(timeout=1)
            except queue.Empty:
                continue
            if evento is None:
                break
            try:
                self._processar_evento(evento)
            except Exception as exc:  # nunca derrubar o worker
                self.log.exception("Erro ao processar evento: %s", exc)
            finally:
                self.fila.task_done()

    def _processar_evento(self, evento):
        """evento: dict do campo `messages` de um change da Meta."""
        # V2.3.3 — assinatura válida de verdade (app_secret presente e
        # HMAC conferido no handler). Sem isso, comando administrativo
        # é recusado (fail closed), mesmo vindo do número certo.
        self._assinatura_valida = bool(evento.get("_assinatura_valida"))
        # Ecos do aplicativo (Coexistência espelha o que o Alex manda pelo app):
        # não são mensagens de cliente — são a tomada de controle humana.
        for eco in evento.get("smb_message_echoes", []) or []:
            destino = eco.get("to") or eco.get("recipient_id")
            # Log sem conteúdo e com número mascarado (comprovação ao
            # vivo: este log + tabela ecos + auditoria).
            self.log.info("Eco do aplicativo recebido (id %s, tipo %s, "
                          "para %s) — controle humano.",
                          eco.get("id"), eco.get("type"),
                          _mascarar_numero(destino))
            self._contar("ecos")
            if destino and self.renata is not None:
                # Cancela envios automáticos ainda pendentes (buffer de
                # agrupamento) para esse contato.
                with self._buffer_lock:
                    self._buffers.pop(destino, None)
                    self._buffer_inicio.pop(destino, None)
                    timer = self._timers.pop(destino, None)
                if timer is not None:
                    timer.cancel()
                try:
                    self.renata.registrar_atividade_humana(
                        destino, eco_id=eco.get("id"),
                        tipo=eco.get("type"))
                except Exception as exc:
                    self.log.warning("Eco: falha ao registrar humano: %s",
                                     exc)
        mensagens = evento.get("messages", []) or []
        for msg in mensagens:
            self._processar_mensagem(msg)

    def _eh_admin(self, remetente):
        digitos = re.sub(r"\D", "", str(remetente or ""))
        return bool(digitos) and digitos in (
            self.cfg.get("admin_numeros") or [])

    def _processar_comando_admin(self, msg, texto):
        """Rota administrativa V2.3.3: sintaxe reservada (/comando).
        Exige número administrativo autorizado E assinatura válida.
        Não autorizado = silêncio total (aviso nunca aparece pro
        cliente; nem confirma que o comando existe)."""
        remetente = msg.get("from", "")
        mid = msg.get("id", "")
        if not getattr(self, "_assinatura_valida", False):
            self.log.warning("Comando administrativo recusado: assinatura "
                             "não comprovada (%s de %s).", mid,
                             _mascarar_numero(remetente))
            self._contar("ignoradas")
            return
        if not self._eh_admin(remetente):
            self.log.warning("Comando administrativo de número não "
                             "autorizado recusado (%s de %s).", mid,
                             _mascarar_numero(remetente))
            self._contar("ignoradas")
            return
        codigo_citado = None
        citado_id = (msg.get("context") or {}).get("id")
        if citado_id:
            codigo_citado = self._admin_citacoes.get(citado_id)
        resultado = self.renata.processar_comando_admin(
            remetente, mid, texto, codigo_citado=codigo_citado)
        self.log.info("Comando admin de %s: %s -> %s",
                      _mascarar_numero(remetente), texto[:60],
                      resultado.get("acao"))
        for resposta in resultado.get("mensagens") or []:
            ids = self.enviador.enviar_texto(remetente, resposta) or []
            # Vincula a resposta ao código citado (resposta por citação).
            m = re.search(r"\b(DF-\d+)\b", resposta)
            if m:
                for mid_enviado in ids:
                    if mid_enviado:
                        self._admin_citacoes[mid_enviado] = m.group(1)
        self._contar("processadas")

    def _processar_mensagem(self, msg):
        remetente = msg.get("from", "")
        mid = msg.get("id", "")
        # Kill-switch (Tarefa 6): precedência sobre tudo, exceto a validação
        # de assinatura (que já aconteceu no handler). Registra e não
        # processa — e NÃO marca o dedupe, para a mensagem poder ser
        # processada se a Meta reenviá-la depois de desligado.
        if self.kill_switch_ativo():
            self.log.warning("kill-switch ativo — mensagem registrada, não "
                             "processada (%s de %s).", mid, _mascarar_numero(remetente))
            self._contar("ignoradas")
            return
        # Estado indisponível (Tarefa 4): recusar em vez de atender com
        # estado vazio e perder o histórico.
        if not self.estado_ok:
            self.log.error("estado_dir indisponível — mensagem NÃO processada "
                           "(%s de %s).", mid, _mascarar_numero(remetente))
            self._contar("ignoradas")
            return
        lock = self._lock_contato(remetente)
        if not lock.acquire(blocking=False):
            self.log.info("Mensagem de %s aguardando o lock do contato (%s).",
                          _mascarar_numero(remetente), mid)
            lock.acquire()
        try:
            self._processar_mensagem_trancada(msg)
        finally:
            lock.release()

    def _processar_mensagem_trancada(self, msg):
        """Corpo do processamento — sempre sob o lock do contato."""
        remetente = msg.get("from", "")
        mid = msg.get("id", "")
        tipo = msg.get("type", "")
        ts = msg.get("timestamp")
        agora = (datetime.fromtimestamp(int(ts), tz=timezone.utc)
                 .astimezone().replace(tzinfo=None) if ts else datetime.now())

        # Ignora mensagens do próprio número (ecos / mensagens da empresa).
        if remetente == self.cfg["business_number"]:
            self.log.info("Mensagem própria ignorada (%s).", mid)
            self._contar("ignoradas")
            return
        # Dedupe (reenvio da Meta).
        if mid in self._dedupe:
            self.log.info("Mensagem duplicada ignorada (%s).", mid)
            self._contar("duplicadas")
            return
        self._dedupe[mid] = time.time()
        self._salvar_dedupe()

        # V2.3.3 — comando administrativo (sintaxe reservada): rota
        # própria, antes da allowlist comercial. O número pessoal do
        # Adilson também testa como cliente; só texto começando com
        # "/" entra aqui.
        if tipo == "text":
            texto_admin = (msg.get("text") or {}).get("body", "")
            if texto_admin.strip().startswith("/"):
                self._processar_comando_admin(msg, texto_admin)
                return
        # Modo de teste: só números da allowlist (fail closed).
        if self.cfg["modo_teste"] and not _autorizado(self.cfg, remetente):
            self.log.info("Fora do allowlist de teste, ignorado: %s (%s).",
                          _mascarar_numero(remetente), mid)
            self._contar("ignoradas")
            return

        if tipo == "text":
            texto = (msg.get("text") or {}).get("body", "")
            self.log.info("Texto de %s: %s", _mascarar_numero(remetente), texto[:200])
            # RENATA V2.3 — contexto de citação: a Meta manda o id da
            # mensagem citada; o texto é resolvido do mapa de enviadas.
            citacao = None
            contexto = msg.get("context") or {}
            citado_id = contexto.get("id")
            if citado_id:
                citacao = {"id": citado_id,
                           "texto": self._enviadas.get(citado_id)}
            self._agrupar_texto(remetente, mid, texto, agora, citacao)
            return
        # Não-texto: descarrega o buffer de texto antes (ordem da conversa).
        with self._buffer_lock:
            tem_buffer = remetente in self._buffers
        if tem_buffer:
            # Já estamos sob o lock do contato: descarrega inline.
            with self._buffer_lock:
                itens = self._buffers.pop(remetente, [])
                timer = self._timers.pop(remetente, None)
            if timer is not None:
                timer.cancel()
            if itens:
                texto_buf = "\n".join(i["texto"] for i in itens)
                cit_buf = None
                for i in itens:
                    if i.get("citacao"):
                        cit_buf = i["citacao"]
                resultado = self.renata.processar(
                    remetente, itens[-1]["mid"], texto_buf,
                    agora=itens[-1]["agora"], citacao=cit_buf)
                self._enviar_resultado(remetente, resultado)
                self._contar_resultado(resultado)
        if tipo == "audio":
            media_id = (msg.get("audio") or {}).get("id")
            caminho = baixar_midia(self.cfg, self.log, media_id, mid) if media_id else None
            transcricao = transcrever_audio(caminho) if caminho else None
            if transcricao:
                self.log.info("Áudio transcrito de %s: %s", _mascarar_numero(remetente), transcricao[:200])
                resultado = self.renata.processar(remetente, mid, transcricao, agora=agora)
                self._enviar_resultado(remetente, resultado)
                self._contar_resultado(resultado)
            else:
                # Sem transcrição: pede o conteúdo por escrito (não inventa).
                self.log.info("Áudio de %s sem transcrição (id %s) — fallback por texto.",
                              _mascarar_numero(remetente), mid)
                self.enviador.enviar_texto(remetente, MSG_AUDIO_TEXTO)
                self._contar("processadas")
        else:
            # Imagem, vídeo, documento, figurinha, localização etc.: o fluxo
            # da Renata é por texto; registra e não responde (não inventa).
            self.log.info("Tipo '%s' de %s ignorado (id %s) — fluxo é por texto.",
                          tipo, _mascarar_numero(remetente), mid)
            self._contar("ignoradas")

    def _contar_resultado(self, resultado):
        """Classifica o desfecho de uma mensagem processada pela Renata:
        ações de ignore/suspensão contam como ignoradas; o resto, como
        processadas."""
        acao = resultado.get("acao") or ""
        if acao.startswith(("ignorar", "suspenso")):
            self._contar("ignoradas")
        else:
            self._contar("processadas")

    def _enviar_resultado(self, remetente, resultado):
        acao = resultado.get("acao")
        mensagens = resultado.get("mensagens") or []
        # V2.3.1 — defesa em profundidade (checklist do marketing
        # 12/12): allowlist e kill switch revalidados ANTES do envio,
        # não só antes do processamento.
        if mensagens and self.kill_switch_ativo():
            self.log.warning("kill-switch ativo — envio suprimido para "
                             "%s.", _mascarar_numero(remetente))
            self._contar("ignoradas")
            return
        if mensagens and self.renata is not None \
                and self.renata.controle_humano_ativo(remetente):
            self.log.warning("Controle humano ativo — envio automático "
                             "suprimido para %s.",
                             _mascarar_numero(remetente))
            self._contar("ignoradas")
            return
        if mensagens and self.cfg["modo_teste"] \
                and not _autorizado(self.cfg, remetente):
            self.log.warning("Fora do allowlist — envio suprimido para "
                             "%s.", _mascarar_numero(remetente))
            self._contar("ignoradas")
            return
        self.log.info("Renata -> %s: ação=%s, %d mensagem(ns).",
                      _mascarar_numero(remetente), acao, len(mensagens))
        for texto in mensagens:
            ids = self.enviador.enviar_texto(remetente, texto) or []
            for mid_enviado in ids:
                if mid_enviado:
                    self._enviadas[mid_enviado] = texto
            if len(self._enviadas) > 500:
                for chave in list(self._enviadas)[:250]:
                    del self._enviadas[chave]
            # RENATA V2.3 — falha de envio do handoff/resumo: registra
            # pendência e NUNCA reativa a Renata automaticamente.
            if acao == "encaminhar_produtor" and (
                    not ids or any(i is None for i in ids)):
                try:
                    self.renata.registrar_falha_envio(
                        remetente, "handoff/resumo")
                except Exception:
                    pass
        # A ficha interna completa fica registrada no estado (nunca no chat).
        estado = resultado.get("estado") or {}
        if estado.get("ficha"):
            self.log.info("Ficha interna registrada para %s (status %s).",
                          _mascarar_numero(remetente), estado.get("status"))

    # -- follow-ups (só registra; envio exige template aprovado) ------------
    def _loop_followups(self):
        intervalo = max(1, int(self.cfg.get("followup_intervalo_min", 10))) * 60
        while not self._parar.is_set():
            try:
                # Sem Renata (estado indisponível — GAP-6): nada a checar.
                devidos = (self.renata.verificar_followups(datetime.now())
                           if self.renata is not None else [])
                for item in devidos:
                    self.log.warning(
                        "Follow-up devido para %s (%s) — NÃO enviado: fora da "
                        "janela de 24h, exige template aprovado: %s",
                        _mascarar_numero(item.get("contato")), item.get("followup"),
                        (item.get("mensagem") or "")[:120])
            except Exception as exc:
                self.log.exception("Erro na checagem de follow-ups: %s", exc)
            self._parar.wait(intervalo)


# ---------------------------------------------------------------------------
# Servidor HTTP
# ---------------------------------------------------------------------------
def validar_assinatura(app_secret, corpo, assinatura):
    """Valida X-Hub-Signature-256 (HMAC-SHA256 com o app secret)."""
    if not app_secret:
        return True  # sem app secret configurado: aceita (fase de setup)
    if not assinatura or not assinatura.startswith("sha256="):
        return False
    esperado = hmac.new(app_secret.encode("utf-8"), corpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + esperado, assinatura)


# ---------------------------------------------------------------------------
# Painel de controle (Tarefa 6)
# ---------------------------------------------------------------------------
# PENDENTE (segurança): o painel NÃO exige autenticação nesta versão — uso
# interno, na mesma rede do servidor. Antes de expor o painel publicamente,
# adicionar autenticação (ex.: token em header/cookie conferido contra um
# segredo em config.json ou variável de ambiente).
def gerar_painel(nucleo):
    """Página HTML simples com status e contadores (sem token/secret e sem
    números de telefone reais — só contagens e status)."""
    s = nucleo.saude()
    linhas = "".join(
        "<tr><td>%s</td><td>%d</td></tr>" % (chave, valor)
        for chave, valor in sorted(s["contadores"].items()))
    kill = s["kill_switch"]
    alerta = s["alerta_token"] or "nenhum"
    return """<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Painel — Renata</title>
<style>body{font-family:system-ui,Arial,sans-serif;max-width:640px;margin:40px auto;padding:0 20px;line-height:1.6;color:#222}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 10px;text-align:left}button{font-size:1em;padding:8px 16px;cursor:pointer}.ligado{color:#b00020;font-weight:bold}.desligado{color:#0a7d2c;font-weight:bold}</style>
</head>
<body>
<h1>Renata — painel de controle</h1>
<p>Status: <strong>%(status)s</strong> &nbsp;|&nbsp; Versão: %(versao)s &nbsp;|&nbsp; Uptime: %(uptime)d s</p>
<p>dry_run: %(dry_run)s &nbsp;|&nbsp; modo_teste: %(modo_teste)s</p>
<p>Ativação em: %(ativacao)s</p>
<p>Estado OK: %(estado_ok)s &nbsp;|&nbsp; Alerta de token: %(alerta)s</p>
<p>Kill-switch: <span class="%(kill_classe)s">%(kill_texto)s</span></p>
<button id="btn-kill" onclick="alternarKill()">%(botao)s</button>
<h2>Contadores</h2>
<table><tr><th>Contador</th><th>Valor</th></tr>%(linhas)s</table>
<p><a href="/health">/health (JSON)</a> &nbsp;|&nbsp; <a href="/metrics">/metrics (JSON)</a></p>
<script>
var killAtivo = %(kill_js)s;
function alternarKill() {
  fetch("/painel/kill", {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ligado: !killAtivo})})
  .then(function(r) { return r.json(); })
  .then(function(d) { killAtivo = d.kill_switch; location.reload(); })
  .catch(function(e) { alert("Falha ao alternar o kill-switch: " + e); });
}
</script>
</body>
</html>""" % {
        "status": s["status"],
        "versao": s["versao"],
        "uptime": s["uptime_segundos"],
        "dry_run": s["dry_run"],
        "modo_teste": s["modo_teste"],
        "ativacao": s["ativacao_em"] or "—",
        "estado_ok": s["estado_ok"],
        "alerta": alerta,
        "kill_classe": "ligado" if kill else "desligado",
        "kill_texto": "LIGADO — mensagens não são processadas" if kill else "desligado",
        "botao": "Desligar kill-switch" if kill else "Ligar kill-switch",
        "kill_js": "true" if kill else "false",
        "linhas": linhas,
    }


CAMPOS_WEBHOOK_ACEITOS = ("messages", "smb_message_echoes")


def extrair_eventos(payload, cfg, log):
    """Extrai os eventos enfileiráveis de um payload da Meta.

    A Meta entrega cada tipo de evento num `change` próprio, com
    `field` distinto: mensagens de cliente em "messages" e ecos do
    aplicativo (Coexistência) em "smb_message_echoes", com a lista em
    value.smb_message_echoes. Descartar qualquer field != "messages"
    joga os ecos fora antes da fila — foi o bug de 12/12/2026
    (contador de ecos zerado com mensagens manuais enviadas).
    Campos desconhecidos são logados (observabilidade), nunca
    processados às cegas."""
    eventos = []
    for entry in payload.get("entry", []) or []:
        for change in entry.get("changes", []) or []:
            campo = change.get("field")
            if campo not in CAMPOS_WEBHOOK_ACEITOS:
                log.info("Change de webhook ignorado (field=%s).", campo)
                continue
            valor = change.get("value", {}) or {}
            # Só é "assinatura válida" com app_secret configurado e
            # HMAC conferido no handler.
            valor["_assinatura_valida"] = bool(cfg.get("app_secret"))
            if valor.get("statuses"):
                log.info("Status de entrega recebido (%d) — só registro.",
                         len(valor["statuses"]))
            eventos.append(valor)
    return eventos


def criar_handler(nucleo, cfg, log):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass  # o logging já é feito pelo logger

        def _responder(self, codigo, corpo, tipo="text/plain; charset=utf-8"):
            dados = corpo.encode("utf-8") if isinstance(corpo, str) else corpo
            self.send_response(codigo)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/webhook":
                params = parse_qs(url.query)
                modo = (params.get("hub.mode") or [""])[0]
                token = (params.get("hub.verify_token") or [""])[0]
                desafio = (params.get("hub.challenge") or [""])[0]
                if (modo == "subscribe" and desafio
                        and cfg.get("verify_token") and token == cfg["verify_token"]):
                    log.info("Verificação do webhook aceita (hub.challenge).")
                    self._responder(200, desafio)
                else:
                    log.warning("Verificação do webhook recusada (token inválido).")
                    self._responder(403, "Forbidden")
            elif url.path == "/privacidade":
                self._responder(200, PAGINA_PRIVACIDADE,
                                "text/html; charset=utf-8")
            elif url.path == "/exclusao-de-dados":
                self._responder(200, PAGINA_EXCLUSAO_DADOS,
                                "text/html; charset=utf-8")
            elif url.path == "/health":
                self._responder(200, json.dumps(nucleo.saude(), ensure_ascii=False),
                                "application/json")
            elif url.path == "/metrics":
                # Alias do /health (mesmo JSON).
                self._responder(200, json.dumps(nucleo.saude(), ensure_ascii=False),
                                "application/json")
            elif url.path == "/painel":
                self._responder(200, gerar_painel(nucleo),
                                "text/html; charset=utf-8")
            elif url.path == "/":
                self._responder(200, "Renata — webhook da API do WhatsApp (Cloud API). OK.")
            else:
                self._responder(404, "Not found")

        def do_POST(self):
            url = urlparse(self.path)
            if url.path == "/painel/kill":
                # Liga/desliga o kill-switch. Corpo: {"ligado": true/false}.
                tamanho = int(self.headers.get("Content-Length") or 0)
                corpo = self.rfile.read(tamanho) if tamanho else b""
                try:
                    dados = json.loads(corpo.decode("utf-8") or "{}")
                    ligado = bool(dados["ligado"])
                except (ValueError, KeyError, TypeError):
                    self._responder(400, 'Bad request: esperado {"ligado": true/false}')
                    return
                novo = nucleo.definir_kill_switch(ligado)
                self._responder(200, json.dumps({"kill_switch": novo}),
                                "application/json")
                return
            if url.path != "/webhook":
                self._responder(404, "Not found")
                return
            tamanho = int(self.headers.get("Content-Length") or 0)
            corpo = self.rfile.read(tamanho) if tamanho else b""
            assinatura = self.headers.get("X-Hub-Signature-256", "")
            if not validar_assinatura(cfg.get("app_secret"), corpo, assinatura):
                nucleo._contar("erros_assinatura")
                log.warning("POST /webhook com assinatura inválida — recusado.")
                self._responder(403, "Forbidden")
                return
            try:
                payload = json.loads(corpo.decode("utf-8") or "{}")
            except ValueError:
                self._responder(400, "Bad request")
                return
            # Responde rápido (a Meta reenvia se demorar) e processa em fila.
            self._responder(200, "EVENT_RECEIVED")
            for valor in extrair_eventos(payload, cfg, log):
                nucleo.enfileirar(valor)

    return Handler


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Renata — webhook da Cloud API (WhatsApp).")
    ap.add_argument("--config", default=os.path.join(BASE_DIR, "config.json"))
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args()

    cfg = carregar_config(args.config)
    if args.port:
        cfg["port"] = args.port
    log = configurar_log(cfg["log_dir"])

    log.info("=" * 70)
    log.info("Renata — webhook Cloud API %s | dry_run=%s | modo_teste=%s",
             VERSAO, cfg["dry_run"], cfg["modo_teste"])
    if cfg["dry_run"]:
        log.warning("DRY_RUN ativo: nenhuma mensagem será enviada pela API.")
    if cfg["modo_teste"]:
        log.info("MODO_TESTE ativo: %d número(s) autorizado(s) na "
                 "allowlist (números não logados).",
                 len(cfg["teste_allowlist"]))
    if not cfg.get("verify_token"):
        log.error("Sem verify_token configurado — a verificação da Meta vai falhar.")
    if not cfg.get("access_token") or not cfg.get("phone_number_id"):
        log.warning("Sem access_token/phone_number_id — envio pela API desativado "
                    "até a configuração (a verificação GET continua funcionando).")

    nucleo = Nucleo(cfg, log)
    handler = criar_handler(nucleo, cfg, log)
    servidor = ThreadingHTTPServer((cfg["host"], int(cfg["port"])), handler)
    log.info("Ouvindo em http://%s:%s/webhook", cfg["host"], cfg["port"])
    log.info("Health: http://%s:%s/health", cfg["host"], cfg["port"])

    def _parar(sig, frame):
        # shutdown() NÃO pode ser chamado dentro do handler de sinal: ele
        # trava esperando o serve_forever() (que roda na mesma thread)
        # terminar — e o serve_forever() só termina depois que o handler
        # retorna. Por isso o shutdown roda numa thread separada.
        log.info("Encerrando...")
        nucleo.parar()
        threading.Thread(target=servidor.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _parar)
    signal.signal(signal.SIGTERM, _parar)
    try:
        servidor.serve_forever()
    finally:
        servidor.server_close()


if __name__ == "__main__":
    main()
