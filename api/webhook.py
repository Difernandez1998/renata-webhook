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
  - MODO_TESTE=True (padrão): só responde à conta de teste configurada
    (RENATA_TESTE_ALLOWLIST ou config.json). Qualquer outro remetente é ignorado (logado).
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
    "teste_allowlist": [],  # configure via RENATA_TESTE_ALLOWLIST (env) ou config.json
    "estado_dir": os.path.join(BASE_DIR, "estado"),
    "audio_dir": os.path.join(BASE_DIR, "audio"),
    "log_dir": os.path.join(BASE_DIR, "logs"),
    "followup_intervalo_min": 10,  # checagem de follow-ups (só registra; ver nota)
}

# Mensagem de fallback para áudio (sem transcrição disponível nesta versão).
# A transcrição (Whisper) é um passo futuro; ver transcrever_audio().
MSG_AUDIO_TEXTO = (
    "Recebi seu áudio! 😊 Para eu conseguir te atender rapidinho por aqui, "
    "você pode me mandar as informações por escrito? Assim eu já organizo "
    "tudo para a nossa produção. 🙂"
)

# Limite de caracteres por mensagem de texto no WhatsApp.
LIMITE_TEXTO = 4096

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
    "RENATA_TESTE_ALLOWLIST": "teste_allowlist",
}


# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------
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
                valor = valor.strip().lower() in ("1", "true", "sim", "yes")
            elif chave == "port":
                valor = int(valor)
            cfg[chave] = valor
    # Lista de allowlist pode vir como string separada por vírgula.
    if isinstance(cfg.get("teste_allowlist"), str):
        cfg["teste_allowlist"] = [n.strip() for n in cfg["teste_allowlist"].split(",") if n.strip()]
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
    """Envia mensagens de texto pela Cloud API. Em dry_run, só registra."""

    def __init__(self, cfg, log):
        self.cfg = cfg
        self.log = log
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

    def _enviar_uma_parte(self, destinatario, texto):
        if self.cfg["dry_run"]:
            linha = "[DRY_RUN] para %s: %s" % (destinatario, texto.replace("\n", " | ")[:300])
            self.log.info(linha)
            with open(self.dry_log, "a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (datetime.now().isoformat(), linha))
            return "dry-run-%d" % int(time.time() * 1000)
        if not self.cfg.get("access_token") or not self.cfg.get("phone_number_id"):
            self.log.error("Sem access_token/phone_number_id — mensagem NÃO enviada para %s", destinatario)
            return None
        corpo = {
            "messaging_product": "whatsapp",
            "to": destinatario,
            "type": "text",
            "text": {"body": texto, "preview_url": True},
        }
        try:
            resp = self.sessao.post(
                self._url(),
                headers={"Authorization": "Bearer %s" % self.cfg["access_token"]},
                json=corpo, timeout=30)
        except requests.RequestException as exc:
            self.log.error("Falha de rede ao enviar para %s: %s", destinatario, exc)
            return None
        if resp.status_code in (200, 201):
            mid = (resp.json().get("messages") or [{}])[0].get("id")
            self.log.info("Enviado para %s (id %s)", destinatario, mid)
            return mid
        self.log.error("Meta recusou o envio para %s (HTTP %s): %s",
                       destinatario, resp.status_code, resp.text[:500])
        # 131047 / 131030 = fora da janela de 24h: só template resolve.
        if "131047" in resp.text or "131030" in resp.text:
            self.log.warning("Fora da janela de 24h — essa resposta precisa de "
                             "template aprovado, não de texto livre.")
        return None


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
        self.cfg = cfg
        self.log = log
        self.enviador = Enviador(cfg, log)
        self.renata = Renata(diretorio_estado=cfg["estado_dir"], agenda=None)
        self.fila = queue.Queue()
        self._dedupe_path = os.path.join(cfg["estado_dir"], ".processados_webhook.json")
        self._dedupe = self._carregar_dedupe()
        self._parar = threading.Event()
        self._thread = threading.Thread(target=self._trabalhar, daemon=True,
                                        name="renata-worker")
        self._thread.start()
        self._marcar_ativacao()
        # Thread de follow-ups: só REGISTRA os devidos (não envia texto livre
        # fora da janela de 24h — isso exige template aprovado; ver README).
        self._thread_fu = threading.Thread(target=self._loop_followups, daemon=True,
                                           name="renata-followups")
        self._thread_fu.start()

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
        self.fila.put(evento)

    def parar(self):
        self._parar.set()
        self.fila.put(None)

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
        # Ecos do aplicativo (Coexistência espelha o que o Alex manda pelo app):
        # não são mensagens de cliente — ignorar.
        for eco in evento.get("smb_message_echoes", []) or []:
            self.log.info("Eco do aplicativo ignorado (id %s).", eco.get("id"))
        mensagens = evento.get("messages", []) or []
        for msg in mensagens:
            self._processar_mensagem(msg)

    def _processar_mensagem(self, msg):
        remetente = msg.get("from", "")
        mid = msg.get("id", "")
        tipo = msg.get("type", "")
        ts = msg.get("timestamp")
        agora = (datetime.fromtimestamp(int(ts), tz=timezone.utc)
                 .astimezone().replace(tzinfo=None) if ts else datetime.now())

        # Ignora mensagens do próprio número (ecos / mensagens da empresa).
        if remetente == self.cfg["business_number"]:
            self.log.info("Mensagem própria ignorada (%s).", mid)
            return
        # Dedupe (reenvio da Meta).
        if mid in self._dedupe:
            self.log.info("Mensagem duplicada ignorada (%s).", mid)
            return
        self._dedupe[mid] = time.time()
        self._salvar_dedupe()

        # Modo de teste: só a conta pessoal do Adilson.
        if self.cfg["modo_teste"] and remetente not in self.cfg["teste_allowlist"]:
            self.log.info("Fora do allowlist de teste, ignorado: %s (%s).", remetente, mid)
            return

        if tipo == "text":
            texto = (msg.get("text") or {}).get("body", "")
            self.log.info("Texto de %s: %s", remetente, texto[:200])
            resultado = self.renata.processar(remetente, mid, texto, agora=agora)
            self._enviar_resultado(remetente, resultado)
        elif tipo == "audio":
            media_id = (msg.get("audio") or {}).get("id")
            caminho = baixar_midia(self.cfg, self.log, media_id, mid) if media_id else None
            transcricao = transcrever_audio(caminho) if caminho else None
            if transcricao:
                self.log.info("Áudio transcrito de %s: %s", remetente, transcricao[:200])
                resultado = self.renata.processar(remetente, mid, transcricao, agora=agora)
                self._enviar_resultado(remetente, resultado)
            else:
                # Sem transcrição: pede o conteúdo por escrito (não inventa).
                self.log.info("Áudio de %s sem transcrição (id %s) — fallback por texto.",
                              remetente, mid)
                self.enviador.enviar_texto(remetente, MSG_AUDIO_TEXTO)
        else:
            # Imagem, vídeo, documento, figurinha, localização etc.: o fluxo
            # da Renata é por texto; registra e não responde (não inventa).
            self.log.info("Tipo '%s' de %s ignorado (id %s) — fluxo é por texto.",
                          tipo, remetente, mid)

    def _enviar_resultado(self, remetente, resultado):
        acao = resultado.get("acao")
        mensagens = resultado.get("mensagens") or []
        self.log.info("Renata -> %s: ação=%s, %d mensagem(ns).",
                      remetente, acao, len(mensagens))
        for texto in mensagens:
            self.enviador.enviar_texto(remetente, texto)
        # A ficha interna completa fica registrada no estado (nunca no chat).
        estado = resultado.get("estado") or {}
        if estado.get("ficha"):
            self.log.info("Ficha interna registrada para %s (status %s).",
                          remetente, estado.get("status"))

    # -- follow-ups (só registra; envio exige template aprovado) ------------
    def _loop_followups(self):
        intervalo = max(1, int(self.cfg.get("followup_intervalo_min", 10))) * 60
        while not self._parar.is_set():
            try:
                devidos = self.renata.verificar_followups(datetime.now())
                for item in devidos:
                    self.log.warning(
                        "Follow-up devido para %s (%s) — NÃO enviado: fora da "
                        "janela de 24h, exige template aprovado: %s",
                        item.get("contato"), item.get("followup"),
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
                self._responder(200, json.dumps({
                    "status": "ok",
                    "dry_run": cfg["dry_run"],
                    "modo_teste": cfg["modo_teste"],
                    "ativacao_em": (nucleo.renata.ativacao_em.isoformat()
                                    if nucleo.renata.ativacao_em else None),
                }, ensure_ascii=False), "application/json")
            elif url.path == "/":
                self._responder(200, "Renata — webhook da API do WhatsApp (Cloud API). OK.")
            else:
                self._responder(404, "Not found")

        def do_POST(self):
            url = urlparse(self.path)
            if url.path != "/webhook":
                self._responder(404, "Not found")
                return
            tamanho = int(self.headers.get("Content-Length") or 0)
            corpo = self.rfile.read(tamanho) if tamanho else b""
            assinatura = self.headers.get("X-Hub-Signature-256", "")
            if not validar_assinatura(cfg.get("app_secret"), corpo, assinatura):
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
            for entry in payload.get("entry", []) or []:
                for change in entry.get("changes", []) or []:
                    if change.get("field") != "messages":
                        continue
                    valor = change.get("value", {}) or {}
                    if valor.get("statuses"):
                        log.info("Status de entrega recebido (%d) — só registro.",
                                 len(valor["statuses"]))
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
    log.info("Renata — webhook Cloud API | dry_run=%s | modo_teste=%s",
             cfg["dry_run"], cfg["modo_teste"])
    if cfg["dry_run"]:
        log.warning("DRY_RUN ativo: nenhuma mensagem será enviada pela API.")
    if cfg["modo_teste"]:
        log.info("MODO_TESTE ativo: só responde a %s", cfg["teste_allowlist"])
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
