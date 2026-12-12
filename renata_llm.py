# ---------------------------------------------------------------------------
# RENATA V2.2.4 — adaptador de modelo de linguagem (arquitetura híbrida).
#
# Direção do marketing (11/12/2026): o modelo INTERPRETA, o código VALIDA,
# o estado REGISTRA, as regras comerciais DECIDEM. Refinamento do Adilson
# (11/12 ~18:17): "o caminho é plugar um modelo de linguagem nela" — o
# adaptador existe de verdade na implementação e é testável, NÃO apenas
# avaliado em relatório.
#
# MODELO ESCOLHIDO (decisão do marketing 11/12/2026 ~19:24, APROVADA pelo
# Adilson 11/12/2026 ~19:26): OpenAI GPT-6 Luna (gpt-6-luna). GPT-5-nano e
# GPT-5-mini desligam em 11/12/2026 (nano → gpt-6-luna; mini →
# gpt-6.1-terra); GPT-4o-mini desliga em 14/01/2027. O Luna é um modelo de
# raciocínio: rejeita `max_tokens` (exige `max_completion_tokens`) e
# `temperature: 0` (só aceita o padrão 1, a menos que
# `reasoning_effort="none"`). O adaptador trata isso em
# OpenAICompatProvider.completar().
#
# CONFIGURAÇÃO EXIGIDA PELO MARKETING (11/12/2026 ~19:24): endpoint
# /v1/chat/completions; resposta JSON Schema estruturado
# (RENATA_LLM_JSON_SCHEMA=true, padrão); raciocínio inicial "none" ou
# "low" (RENATA_LLM_REASONING_EFFORT, padrão "none" — testar os dois);
# shadow mode na Fase 1 (RENATA_LLM_FASE=observacao, padrão); store: false
# (RENATA_LLM_STORE=false, padrão); NENHUM acesso a ferramentas — a
# chamada de interpretação NUNCA envia `tools` (nota técnica verificada:
# no Luna, o Chat Completions só aceita function calling com
# reasoning_effort=none; como não usamos tools, isso não nos atinge);
# só o contexto necessário (montar_prompt); falha da API → contingência
# segura com as regras determinísticas (interpretar_llm devolve None).
#
# CHAVE E FATURAMENTO: passos do Adilson, na conta OpenAI dele — NÃO
# criar conta, NÃO criar chave, NÃO cadastrar pagamento aqui. Quando ele
# tiver a chave, ela vai para RENATA_LLM_API_KEY no Render (ele cola lá
# ou o brow coloca por ele na hora, nunca pelo chat). Até a chave
# existir, a Fase 1 (shadow mode) roda com o FakeProvider nos testes.
#
# REGRAS DURAS:
# - DESABILITADO por padrão (RENATA_LLM_ENABLED=true para ligar). Sem chave
#   de API não há chamada real — chave/provedor/custo são decisão do
#   Adilson após o relatório pré-deploy. Nenhuma conta criada aqui, nenhum
#   gasto, nenhum serviço pago contratado.
# - O modelo NUNCA substitui a extração determinística: ele só preenche
#   LACUNAS (campos que o extrator não resolveu). Toda proposta do modelo
#   passa por validação estrita (vocabulário, formato, faixa) — campo
#   inválido é descartado; JSON inválido, timeout ou erro de rede → None
#   e o fluxo determinístico continua sozinho.
# - O modelo NUNCA decide valores, disponibilidade ou contratação.
# - Provedor OpenAI-compatível (endpoint /chat/completions) via `requests`
#   (única dependência do projeto). Modelo configurável por variável de
#   ambiente — trocar de provedor/modelo não exige mudar código.
# ---------------------------------------------------------------------------
# RENATA V2.3 — interpretação com prioridade do Luna (desenvolvimento
# autorizado pelo Adilson em 11/12/2026 às 21:34; Fase 2 NÃO autorizada:
# em produção a fase continua "observacao" — shadow com auditoria
# completa — e a prioridade só vale nas fases "controlada"/"homologacao").
# Evidência da 1ª conversa real (11/12/2026 22:28): nos 2 pontos
# críticos (data inventada de "conheci vcs sábado"; "de 2h d atarde" →
# 02:00 em vez de 14:00) o Luna estava certo e o determinístico errou.
# A V2.3 inverte a hierarquia: o Luna interpreta primeiro (JSON com
# evidência), o código valida centralmente (evidência, permissões,
# consistência, segurança, regras comerciais) e o determinístico vira
# validador/fallback — nunca sobrescreve interpretação validada do Luna.
# Auditoria completa: TODOS os resultados de chamada são registrados
# (novos dados, sem novos dados, vazia, falha, timeout, erro de
# validação, falha de armazenamento) — fim da falha silenciosa que
# escondeu a quebra de linha antes da chave de API (causa raiz do
# shadow vazio) e o registro ausente da correção de data.
# ---------------------------------------------------------------------------
import json
import os
import re
import unicodedata

import requests

# RENATA V2.2.4 — modelo padrão: GPT-6 Luna (gpt-6-luna), aprovado pelo
# Adilson em 11/12/2026 ~19:26. GPT-4o-mini (padrão anterior) desliga em
# 14/01/2027; GPT-5-nano/mini desligam em 11/12/2026.
MODELO_PADRAO = "gpt-6-luna"
# Modelos de raciocínio da OpenAI (família GPT-6): exigem
# max_completion_tokens no lugar de max_tokens e não aceitam
# temperature != 1 (a menos que reasoning_effort="none").
_MODELOS_RACIOCINIO = ("gpt-6", "gpt-5")

# Campos que o modelo pode propor (mesmo vocabulário do extrator).
_CAMPOS_LLM = {
    "tipo_evento", "data", "horario", "horario_aproximado", "duracao",
    "duracao_acima", "cidade", "bairro", "local", "endereco", "publico",
    "publico_maximo", "ambiente", "som_no_local", "estilos",
    "integrantes", "instrumentos_adicionais", "a_definir",
    "confirmacao_anaforica", "em_casa", "local_tipo", "observacao",
    # V2.2.4 — novos campos: preferência de formação ("compacta"/"completa",
    # sem presumir nº de integrantes) e região/referência do local
    # (ex.: "Muro Alto" — região, não estabelecimento).
    "formacao_preferencia", "local_regiao",
    # V2.2.5 — ocasião em texto livre (a ocasião informada é preservada
    # e a categoria comercial validada) e tipo de espaço.
    "ocasiao_informada", "categoria_comercial", "ambiente_tipo",
    # V2.3 — evidência textual por campo (trecho da mensagem/contexto que
    # sustenta a interpretação) e correção explícita sinalizada pelo
    # modelo (o cliente corrigiu um dado já conhecido).
    "evidencias", "correcao_explicita",
    # Ajuste fino V2.3 — preferência ≠ formação confirmada; pergunta
    # de som ≠ afirmação; intenção alta ≠ contratação.
    "formacao_preferencia_solicitada", "formacao_fora_do_padrao",
    "formacao_requer_alinhamento_alex", "preferencia_economica",
    "intencao_contratacao_alta", "pergunta_som",
    # V2.3.1 — intenções do cliente no vocabulário do Luna (parecer do
    # marketing 12/12/2026, item 5): sem esses campos o modelo não tinha
    # como expressar "desisto"/"quero um humano"/pergunta de preço e a
    # proposta caía em erro_validacao opaco (2 casos reais no shadow:
    # "de 2027" e "que ia burra, desisto"). Na mescla, intenção só entra
    # por OR (True vence; False nunca apaga o determinístico).
    "desiste", "pede_humano", "pergunta_preco",
    # V2.3.3+ — gênero do cliente p/ vocativo ("minha amiga"/"meu
    # amigo"): só com evidência textual (autodeclaração ou nome dito);
    # sem evidência, o campo é omitido e o vocativo fica neutro.
    "genero",
    # V2.3.4 — ponto de referência geográfico separado do local.
    "ponto_referencia",
}

_TIPOS_VALIDOS = {
    "aniversario", "casamento", "confraternizacao", "corporativo",
    "formatura", "quinze_anos", "reveillon", "sao_joao", "prefeitura",
    "bar",
    # V2.2.5 — ocasião livre: o modelo propõe "outros" e a ocasião
    # informada vai em ocasiao_informada (ex.: "Despedida de solteira").
    "outros",
}
_ESTILOS_VALIDOS = {
    "sertanejo", "forro", "brega", "axe", "pagode", "rock", "mpb",
    "samba", "gospel", "eletronica",
}
_A_DEFINIR_VALIDOS = {
    "data", "horario", "duracao", "local", "cidade", "bairro", "publico",
    "som_no_local", "ambiente", "estilos", "integrantes", "local_tipo",
}
_LOCAL_TIPO_VALIDOS = {"residencia", "estabelecimento", "a_confirmar"}

SYSTEM_PROMPT = (
    "Você interpreta mensagens de clientes que querem contratar um show da "
    "Banda Di Fernandez. Responda SOMENTE com um objeto JSON (sem texto "
    "fora dele), com os campos que conseguir identificar com segurança na "
    "mensagem. Campos possíveis: tipo_evento (aniversario, casamento, "
    "confraternizacao, corporativo, formatura, quinze_anos, reveillon, "
    "sao_joao, prefeitura, bar, outros — 'outros' quando a ocasião não "
    "está na lista, ex.: despedida de solteira; nesse caso preencha "
    "também ocasiao_informada com a ocasião como o cliente disse e "
    "categoria_comercial com 'Evento particular'), ocasiao_informada "
    "(texto da ocasião quando tipo_evento é 'outros'), "
    "categoria_comercial ('Evento particular' quando tipo_evento é "
    "'outros'), ambiente_tipo (tipo de espaço: salão de festas, sítio, "
    "buffet, etc., quando o cliente descreve o espaço), data "
    "(DD/MM/AAAA; um ano solto como 'de 2027' completa o ano da data "
    "em discussão no contexto, sem inventar dia/mês), horario "
    "(HH:MM, 24h), "
    "horario_aproximado (true/false), duracao (ex.: '2 hora(s)', "
    "'90 minutos'), cidade, bairro, local, endereco, publico (número "
    "inteiro de convidados), publico_maximo (true quando o número é um "
    "máximo, ex.: 'no máximo 35'), ambiente (fechado/aberto), "
    "som_no_local (sim/nao), estilos (lista: sertanejo, forro, brega, "
    "axe, pagode, rock, mpb, samba, gospel, eletronica), integrantes "
    "(número), instrumentos_adicionais (lista), a_definir (lista de "
    "campos que o cliente disse ainda não saber), confirmacao_anaforica "
    "(true quando a mensagem só confirma algo dito antes, ex.: 'isso "
    "mesmo'), em_casa (true quando o evento é na casa do cliente), "
    "local_tipo (residencia/estabelecimento/a_confirmar), "
    "formacao_preferencia (compacta/completa — preferência do cliente "
    "pela formação, sem presumir número de integrantes; 'o mínimo "
    "possível' e 'banda reduzida' são compacta), local_regiao (região ou "
    "ponto de referência do evento, ex.: 'Muro Alto' — não é o "
    "estabelecimento do show), evidencias (objeto campo → trecho exato "
    "da mensagem que sustenta cada campo preenchido), "
    "correcao_explicita (true quando o cliente está corrigindo um dado "
    "já informado antes, ex.: 'na verdade é dia 02/01'). Regras: nunca "
    "invente valores, datas ou locais; todo campo precisa de origem "
    "identificável na mensagem (declarado ou confirmado pelo cliente); "
    "número de horário/término nunca vira público nem integrantes "
    "('terminar umas 10' é término, não 10 pessoas); público só com "
    "evidência de pessoas/convidados; nunca transforme um horário em "
    "público nem um número de horário em duração; se não tiver certeza, "
    "omita o campo. Referência ao passado NÃO é dado do evento: "
    "'conheci vocês sábado no evento que fizeram' não informa a data do "
    "novo evento. Período do dia conta: '2h da tarde' é 14:00, '8 da "
    "noite' é 20:00. Preencha só informação NOVA ou correção explícita "
    "desta mensagem — não repita como novo o que já está no estado "
    "conhecido. Se houver mensagem citada, uma confirmação curta "
    "('é essa mesma', 'isso mesmo') confirma o conteúdo citado. "
    "Preferência não é formação confirmada: 'só voz e violão' é "
    "formacao_preferencia_solicitada='voz e violão' + "
    "formacao_fora_do_padrao=true, nunca compacta nem integrantes; "
    "'o mais barato possível'/'mais em conta' é "
    "preferencia_economica=true, sem transformar em formação "
    "específica. Pergunta sobre som ('tem que levar som?') é "
    "pergunta_som=true, nunca som_no_local. 'Quero fechar, me manda "
    "o contrato' é intencao_contratacao_alta=true, nunca contratação "
    "confirmada nem disponibilidade. Confirmação anafórica só vale "
    "com pergunta/confirmação pendente ou mensagem citada "
    "correspondente; sem alvo, não altere dados. Intenções: "
    "desiste=true quando o cliente desiste de forma inequívoca "
    "('desisto', 'não quero mais', 'deixa pra lá') — frustração ou "
    "reclamação sem desistência NÃO é desiste; pede_humano=true "
    "quando pede para falar com uma pessoa/produtor; "
    "pergunta_preco=true quando pergunta valor/preço/orçamento "
    "(nunca informe valores). Gênero do cliente: preencha "
    "genero='feminino' ou 'masculino' SOMENTE com evidência textual "
    "na mensagem — autodeclaração ('sou a noiva', 'sou o noivo', "
    "'sou a Maria', 'obrigada', 'obrigado', 'tô animada') ou nome "
    "claramente feminino/masculino dito pelo cliente; sem evidência, "
    "omita genero (nunca adivinhe pelo assunto do evento). "
    "Ponto de referência NÃO é local nem tipo de espaço: 'ao lado do "
    "condomínio parque verde', 'em frente à igreja', 'próximo ao "
    "shopping', 'atrás do mercado', 'na esquina da farmácia' vão em "
    "ponto_referencia (texto como o cliente disse), nunca em local, "
    "ambiente_tipo ou tipo_evento. Particularidade da ocasião é "
    "preservada: 'vai ser 60 anos' é tipo_evento='aniversario' E "
    "ocasiao_informada='Aniversário de 60 anos'. Intervalo dito pelo "
    "cliente ('das 22h às 23h') é horario='22:00' + duracao='1 "
    "hora(s)'; se depois ele disser uma duração incompatível com o "
    "intervalo, proponha só a duracao nova — o código confirma com o "
    "cliente antes de trocar o término. Todos os estilos citados "
    "entram em estilos (forró E mpb = os dois)."
)


def config_llm():
    """Lê a configuração do adaptador das variáveis de ambiente.

    V2.3 — strip() em todos os valores textuais: a causa raiz do shadow
    vazio (11/12/2026) foi a RENATA_LLM_API_KEY gravada com uma quebra
    de linha antes do valor — o header virava 'Bearer \\n<chave>' e a
    biblioteca HTTP rejeitava antes de a requisição sair. Valor colado
    com espaço/Enter nas pontas nunca mais derruba a chamada em
    silêncio."""
    def _txt(nome, padrao=""):
        return (os.environ.get(nome, padrao) or "").strip()

    return {
        "enabled": _txt("RENATA_LLM_ENABLED").lower() == "true",
        "provider": _txt("RENATA_LLM_PROVIDER", "openai"),
        "api_key": _txt("RENATA_LLM_API_KEY"),
        # V2.2.4 — modelo padrão: GPT-6 Luna (gpt-6-luna), aprovado pelo
        # Adilson em 11/12/2026 ~19:26.
        "model": _txt("RENATA_LLM_MODEL", MODELO_PADRAO),
        "base_url": _txt("RENATA_LLM_BASE_URL",
                         "https://api.openai.com/v1"),
        "timeout": float(os.environ.get("RENATA_LLM_TIMEOUT", "5")),
        "max_tokens": int(os.environ.get("RENATA_LLM_MAX_TOKENS", "400")),
        # V2.2.4 — fase do modelo (marketing, 3 fases): "observacao"
        # (shadow mode — interpreta sem modificar a conversa),
        # "controlada" (ativação controlada, só números autorizados) e
        # "homologacao" (homologação definitiva). Padrão: observacao.
        # V2.4 — "condutora": a Luna conduz a conversa (decisão +
        # mensagem estruturadas, código autoriza); só modo
        # teste/allowlist. Rollback = voltar esta variável.
        "fase": _txt("RENATA_LLM_FASE", "observacao").lower(),
        # V2.2.4 — raciocínio do Luna ("none" ou "low" — testar os dois;
        # padrão "none"). Só é enviado para modelos de raciocínio.
        "reasoning_effort": _txt(
            "RENATA_LLM_REASONING_EFFORT", "none").lower(),
        # V2.2.4 — store: false (marketing): a OpenAI não deve armazenar
        # as chamadas. Só é enviado para o endpoint da OpenAI.
        "store": _txt("RENATA_LLM_STORE", "false").lower() == "true",
        # V2.2.4 — resposta JSON Schema estruturado (marketing). Só é
        # enviado para o endpoint da OpenAI.
        "json_schema": _txt(
            "RENATA_LLM_JSON_SCHEMA", "true").lower() == "true",
        # V2.4 — Luna condutora: teto de tokens da decisão estruturada
        # (maior que o da interpretação: decisão + mensagem).
        "condutora_max_tokens": int(os.environ.get(
            "RENATA_LLM_CONDUTORA_MAX_TOKENS", "700")),
    }


def _eh_modelo_raciocinio(modelo):
    """True quando o modelo é de raciocínio (família GPT-6/GPT-5): exige
    max_completion_tokens e não aceita temperature diferente de 1."""
    return str(modelo or "").lower().startswith(_MODELOS_RACIOCINIO)


def _eh_endpoint_openai(base_url):
    """True quando o endpoint é o da OpenAI (parâmetros próprios dela:
    store e response_format com JSON Schema)."""
    return "api.openai.com" in str(base_url or "")


# V2.2.4 — JSON Schema da proposta de interpretação (resposta estruturada
# exigida pelo marketing). strict: false — o esquema orienta o modelo;
# a validação estrita continua em validar_proposta_llm(). Todos os
# campos são opcionais (o modelo só preenche o que identificar com
# segurança); additionalProperties: false impede campos fora do
# vocabulário.
LLM_JSON_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "interpretacao_renata",
        "strict": False,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "tipo_evento": {"type": "string", "enum": sorted(_TIPOS_VALIDOS)},
                "data": {"type": "string"},
                "horario": {"type": "string"},
                "horario_aproximado": {"type": "boolean"},
                "duracao": {"type": "string"},
                "duracao_acima": {"type": "boolean"},
                "cidade": {"type": "string"},
                "bairro": {"type": "string"},
                "local": {"type": "string"},
                "endereco": {"type": "string"},
                "publico": {"type": "integer"},
                "publico_maximo": {"type": "boolean"},
                "ambiente": {"type": "string", "enum": ["fechado", "aberto"]},
                "som_no_local": {"type": "string", "enum": ["sim", "nao"]},
                "estilos": {"type": "array",
                            "items": {"type": "string",
                                      "enum": sorted(_ESTILOS_VALIDOS)}},
                "integrantes": {"type": "integer"},
                "instrumentos_adicionais": {"type": "array",
                                            "items": {"type": "string"}},
                "a_definir": {"type": "array",
                              "items": {"type": "string",
                                        "enum": sorted(_A_DEFINIR_VALIDOS)}},
                "confirmacao_anaforica": {"type": "boolean"},
                "em_casa": {"type": "boolean"},
                "local_tipo": {"type": "string",
                               "enum": sorted(_LOCAL_TIPO_VALIDOS)},
                "observacao": {"type": "string"},
                "formacao_preferencia": {"type": "string",
                                         "enum": ["compacta", "completa"]},
                "local_regiao": {"type": "string"},
                # V2.3 — campos que já existiam no vocabulário mas
                # faltavam no esquema + evidência/correção explícita.
                "ocasiao_informada": {"type": "string"},
                "categoria_comercial": {"type": "string"},
                "ambiente_tipo": {"type": "string"},
                "evidencias": {"type": "object",
                               "additionalProperties": {"type": "string"}},
                "correcao_explicita": {"type": "boolean"},
                "formacao_preferencia_solicitada": {"type": "string"},
                "formacao_fora_do_padrao": {"type": "boolean"},
                "formacao_requer_alinhamento_alex": {"type": "boolean"},
                "preferencia_economica": {"type": "boolean"},
                "intencao_contratacao_alta": {"type": "boolean"},
                "pergunta_som": {"type": "boolean"},
                # V2.3.1 — intenções (ver _CAMPOS_LLM).
                "desiste": {"type": "boolean"},
                "pede_humano": {"type": "boolean"},
                "pergunta_preco": {"type": "boolean"},
                # V2.3.3+ — gênero só com evidência textual; sem
                # evidência, omitir (nunca adivinhar).
                "genero": {"type": "string",
                           "enum": ["feminino", "masculino"]},
                "ponto_referencia": {"type": "string"},
            },
        },
    },
}


def montar_prompt(texto, contexto):
    """Monta o prompt do usuário a partir da mensagem e do contexto
    (última pergunta, histórico recente, campos ainda pendentes).

    V2.3 — o contexto passa a incluir: a mensagem CITADA pelo cliente
    (contexto de citação do WhatsApp — 'é essa mesma' confirma o
    conteúdo citado), o histórico com as mensagens da Renata E do
    cliente (antes só cliente — o Luna não sabia o que a Renata tinha
    perguntado/apresentado) e o estado já conhecido (para o modelo
    distinguir informação nova × correção explícita × repetição de
    contexto, sem devolver snapshot como se fosse dado novo)."""
    contexto = contexto or {}
    linhas = ["Mensagem do cliente: %s" % texto]
    citacao = contexto.get("mensagem_citada")
    if citacao:
        linhas.append("Mensagem citada pelo cliente (a que ele está "
                      "respondendo): %s" % citacao)
    ultima = contexto.get("ultima_pergunta")
    if ultima:
        linhas.append("Última pergunta feita ao cliente: %s" % ultima)
    historico = contexto.get("historico") or []
    if historico:
        linhas.append("Histórico recente:")
        for m in historico[-8:]:
            quem = {"cliente": "cliente", "renata": "Renata"}.get(
                m.get("de"), m.get("de", "?"))
            linhas.append("- %s: %s" % (quem, m.get("texto", "")))
    conhecido = contexto.get("estado_conhecido") or {}
    if conhecido:
        linhas.append("Estado já conhecido do evento (não repita como "
                      "novo; só corrija se o cliente corrigir): %s"
                      % json.dumps(conhecido, ensure_ascii=False))
    faltantes = contexto.get("campos_faltantes") or []
    if faltantes:
        linhas.append("Campos ainda sem informação: %s" % ", ".join(faltantes))
    return "\n".join(linhas)


class OpenAICompatProvider:
    """Provedor OpenAI-compatível (endpoint /chat/completions)."""

    def __init__(self, config=None):
        self.config = config or config_llm()

    def completar(self, system_prompt, user_prompt, schema=None,
                  max_tokens=None):
        url = self.config["base_url"].rstrip("/") + "/chat/completions"
        modelo = self.config["model"]
        raciocinio = _eh_modelo_raciocinio(modelo)
        payload = {
            "model": modelo,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            # V2.2.4 — NENHUM acesso a ferramentas: a chamada de
            # interpretação NUNCA envia `tools` (function calling). Nota
            # técnica verificada: no Luna, o Chat Completions só aceita
            # function calling com reasoning_effort=none — como não
            # usamos tools, isso não nos atinge.
        }
        if raciocinio:
            # Modelos de raciocínio (GPT-6 Luna): max_tokens e
            # temperature: 0 são rejeitados (HTTP 400). Usa-se
            # max_completion_tokens e reasoning_effort ("none" ou "low"
            # — testar os dois; padrão "none"). Sem temperature.
            payload["max_completion_tokens"] = max_tokens or self.config["max_tokens"]
            effort = (self.config.get("reasoning_effort") or "none").lower()
            if effort not in ("none", "low", "medium", "high"):
                effort = "none"
            payload["reasoning_effort"] = effort
        else:
            payload["max_tokens"] = max_tokens or self.config["max_tokens"]
            payload["temperature"] = 0
        if _eh_endpoint_openai(self.config["base_url"]):
            # V2.2.4 — configuração exigida pelo marketing: store: false
            # (não armazenar as chamadas) e resposta JSON Schema
            # estruturado.
            payload["store"] = bool(self.config.get("store", False))
            if self.config.get("json_schema", True):
                payload["response_format"] = schema or LLM_JSON_SCHEMA
        resp = requests.post(
            url,
            headers={
                "Authorization": "Bearer %s" % self.config["api_key"],
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=self.config["timeout"],
        )
        resp.raise_for_status()
        dados = resp.json()
        return dados["choices"][0]["message"]["content"]


class FakeProvider:
    """Provedor falso para testes: devolve a resposta programada (string
    JSON ou texto inválido), sem nenhuma chamada de rede."""

    def __init__(self, resposta=None, erro=None):
        self.resposta = resposta
        self.erro = erro
        self.chamadas = []

    def completar(self, system_prompt, user_prompt, schema=None,
                  max_tokens=None):
        self.chamadas.append({"system": system_prompt, "user": user_prompt,
                              "schema": schema, "max_tokens": max_tokens})
        if self.erro is not None:
            raise self.erro
        return self.resposta


def validar_proposta_llm(proposta):
    """Validação estrita da proposta do modelo. Devolve um dict só com os
    campos válidos (ou {} quando nada presta). Nunca levanta exceção."""
    if not isinstance(proposta, dict):
        return {}
    valido = {}
    for campo, valor in proposta.items():
        if campo not in _CAMPOS_LLM:
            continue
        if campo == "tipo_evento":
            if valor in _TIPOS_VALIDOS:
                valido[campo] = valor
        elif campo == "data":
            if isinstance(valor, str) and len(valor) == 10 \
                    and valor[2] == "/" and valor[5] == "/":
                try:
                    d, m, a = (int(p) for p in valor.split("/"))
                    if 1 <= d <= 31 and 1 <= m <= 12 and 2026 <= a <= 2030:
                        valido[campo] = valor
                except ValueError:
                    pass
        elif campo == "horario":
            if isinstance(valor, str) and len(valor) == 5 and valor[2] == ":":
                try:
                    h, mi = (int(p) for p in valor.split(":"))
                    if 0 <= h <= 23 and 0 <= mi <= 59:
                        valido[campo] = valor
                except ValueError:
                    pass
        elif campo in ("horario_aproximado", "publico_maximo",
                       "confirmacao_anaforica", "em_casa",
                       "correcao_explicita", "formacao_fora_do_padrao",
                       "formacao_requer_alinhamento_alex",
                       "preferencia_economica",
                       "intencao_contratacao_alta", "pergunta_som",
                       "desiste", "pede_humano", "pergunta_preco"):
            if isinstance(valor, bool):
                valido[campo] = valor
        elif campo == "evidencias":
            # V2.3 — evidência textual por campo: só trechos curtos de
            # campos do vocabulário (a conferência contra a mensagem é
            # da validação central, em validar_central()).
            if isinstance(valor, dict):
                evid = {c: v.strip()[:200] for c, v in valor.items()
                        if c in _CAMPOS_LLM and isinstance(v, str)
                        and v.strip()}
                if evid:
                    valido[campo] = evid
        elif campo == "duracao":
            if isinstance(valor, str) and (
                    "hora(s)" in valor or "minutos" in valor):
                valido[campo] = valor
        elif campo == "duracao_acima":
            if isinstance(valor, bool):
                valido[campo] = valor
        elif campo in ("cidade", "bairro", "local", "endereco", "observacao",
                       "local_regiao", "ocasiao_informada",
                       "categoria_comercial", "ambiente_tipo",
                       "formacao_preferencia_solicitada"):
            if isinstance(valor, str) and valor.strip():
                valido[campo] = valor.strip()
        elif campo == "genero":
            # V2.3.3+ — vocabulário fechado; a evidência textual é
            # conferida na validação central (validar_central).
            if valor in ("feminino", "masculino"):
                valido[campo] = valor
        elif campo == "formacao_preferencia":
            # V2.2.4 — preferência de formação, sem presumir integrantes.
            if valor in ("compacta", "completa"):
                valido[campo] = valor
        elif campo == "publico":
            if isinstance(valor, int) and not isinstance(valor, bool) \
                    and 1 <= valor <= 10000:
                valido[campo] = valor
        elif campo == "ambiente":
            if valor in ("fechado", "aberto"):
                valido[campo] = valor
        elif campo == "som_no_local":
            if valor in ("sim", "nao"):
                valido[campo] = valor
        elif campo == "estilos":
            if isinstance(valor, list):
                filtrados = [e for e in valor if e in _ESTILOS_VALIDOS]
                if filtrados:
                    valido[campo] = filtrados
        elif campo == "integrantes":
            if isinstance(valor, int) and not isinstance(valor, bool) \
                    and 1 <= valor <= 20:
                valido[campo] = valor
        elif campo == "instrumentos_adicionais":
            if isinstance(valor, list) and valor and all(
                    isinstance(i, str) and i.strip() for i in valor):
                valido[campo] = [i.strip() for i in valor]
        elif campo == "a_definir":
            if isinstance(valor, list):
                filtrados = [c for c in valor if c in _A_DEFINIR_VALIDOS]
                if filtrados:
                    valido[campo] = filtrados
        elif campo == "local_tipo":
            if valor in _LOCAL_TIPO_VALIDOS:
                valido[campo] = valor
    return valido


# ---------------------------------------------------------------------------
# RENATA V2.3 — chamada auditada, validação central e prioridade do Luna
# ---------------------------------------------------------------------------
import time as _time
from datetime import datetime as _datetime

# Status de auditoria de TODA chamada ao Luna (marketing, 11/12/2026
# ~22:51: registrar novos dados, sem novos dados, resposta vazia, falha
# de comunicação, timeout, erro de validação e falha de armazenamento —
# esta última é registrada por quem grava o log, em renata.py).
STATUS_LLM = (
    "novos_dados", "sem_novos_dados", "vazia", "falha_comunicacao",
    "timeout", "erro_validacao", "falha_armazenamento",
    "desligado", "sem_chave",
    # V2.3.1 — intenção válida sem alteração de campos (desistência,
    # pedido de humano, pergunta de preço): não é falha do modelo
    # nem dado novo (parecer do marketing 12/12/2026, item 3).
    "intencao",
)

# Campos de intenção: sinalizam o que o cliente quer, sem dado do evento.
_CAMPOS_INTENCAO_LLM = {
    "desiste", "pede_humano", "pergunta_preco", "pergunta_som",
    "intencao_contratacao_alta",
}

# Campos que são só metadado da interpretação (não são dado do evento).
_CAMPOS_META_LLM = {"evidencias", "observacao", "correcao_explicita"}


def _norm(texto):
    """Minúsculas sem acento, para conferência de evidência textual."""
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _detalhe_erro_seguro(exc, cfg):
    """Descrição do erro SEM vazar segredo: a exceção de header inválido
    ecoa a chave ('Bearer \\n<chave>') — nunca registrar str(exc) cru.
    Só tipo da exceção + status HTTP, quando houver."""
    detalhe = type(exc).__name__
    resp = getattr(exc, "response", None)
    if resp is not None and getattr(resp, "status_code", None):
        detalhe += " HTTP %s" % resp.status_code
    return detalhe


def interpretar_llm_auditado(texto, contexto=None, provider=None,
                             config=None):
    """Interpreta com o Luna e devolve SEMPRE um registro auditável:
    {proposta (dict validado ou None), status, detalhe, latencia_ms}.
    Nunca levanta exceção e nunca falha em silêncio — quem chama grava
    o registro em log_llm_shadow qualquer que seja o desfecho."""
    cfg = config or config_llm()
    inicio = _time.monotonic()
    resultado = {"proposta": None, "status": None, "detalhe": None,
                 "latencia_ms": None}

    def _fechar(status, proposta=None, detalhe=None):
        resultado["status"] = status
        resultado["proposta"] = proposta
        resultado["detalhe"] = detalhe
        resultado["latencia_ms"] = int((_time.monotonic() - inicio) * 1000)
        return resultado

    if not cfg.get("enabled"):
        return _fechar("desligado")
    if provider is None:
        # strip defensivo também aqui: config montada à mão (testes,
        # outro chamador) pode trazer a chave com quebra de linha.
        chave = str(cfg.get("api_key") or "").strip()
        if not chave:
            return _fechar("sem_chave")
        cfg = dict(cfg, api_key=chave)
        provider = OpenAICompatProvider(cfg)
    try:
        resposta = provider.completar(
            SYSTEM_PROMPT, montar_prompt(texto, contexto))
    except Exception as exc:
        nome = type(exc).__name__
        status = ("timeout" if "timeout" in nome.lower()
                  else "falha_comunicacao")
        return _fechar(status, detalhe=_detalhe_erro_seguro(exc, cfg))
    try:
        bruta = json.loads(resposta) if isinstance(resposta, str) \
            else resposta
    except Exception:
        return _fechar("erro_validacao", detalhe="resposta_nao_json")
    if not isinstance(bruta, dict):
        return _fechar("erro_validacao", detalhe="resposta_nao_objeto")
    if not bruta:
        return _fechar("vazia", proposta={})
    proposta = validar_proposta_llm(bruta)
    if not proposta:
        # V2.3.1 (item 5 do parecer) — diagnóstico sem opacidade:
        # proposta só com metadado (evidências/observação inválidas ou
        # vazias) NÃO é erro de validação, é "sem novos dados" — o
        # modelo não propôs dado nenhum. Campo de dado desconhecido
        # ou com valor inválido é erro_validacao COM os nomes dos
        # campos rejeitados no detalhe (só nomes, nunca valores), para
        # distinguir problema de schema × validador × interpretação.
        rejeitados = sorted(c for c in bruta
                            if c not in _CAMPOS_META_LLM)
        if not rejeitados:
            return _fechar("sem_novos_dados", proposta={},
                           detalhe="somente_metadados")
        return _fechar("erro_validacao",
                       detalhe="campos_invalidos:"
                       + ",".join(rejeitados[:10]))
    dados = {c: v for c, v in proposta.items()
             if c not in _CAMPOS_META_LLM and v not in (None, False, [])}
    if not dados:
        return _fechar("sem_novos_dados", proposta=proposta)
    if set(dados) <= _CAMPOS_INTENCAO_LLM:
        # Intenção sem alteração de campos: resultado válido e
        # distinto de falha (ex.: "que ia burra, desisto").
        return _fechar("intencao", proposta=proposta)
    return _fechar("novos_dados", proposta=proposta)


def interpretar_llm(texto, contexto=None, provider=None, config=None):
    """Compatibilidade (comparar_shadow e suítes antigas): devolve a
    proposta validada ou None. A auditoria completa vive em
    interpretar_llm_auditado()."""
    res = interpretar_llm_auditado(texto, contexto=contexto,
                                   provider=provider, config=config)
    if res["status"] in ("novos_dados", "sem_novos_dados", "vazia",
                         "intencao"):
        return res["proposta"]
    return None


# Campos cuja aceitação exige suporte textual na mensagem atual (ou na
# citada): sem evidência, o campo é rejeitado — o Luna não inventa.
_CAMPOS_EVIDENCIA = {
    "data", "horario", "local", "cidade", "bairro", "endereco",
    "local_regiao", "publico", "integrantes", "duracao", "estilos",
    "instrumentos_adicionais", "ocasiao_informada", "ambiente_tipo",
}
_STOPWORDS = {"de", "do", "da", "dos", "das", "em", "no", "na", "o", "a",
              "os", "as", "e", "com", "para", "um", "uma"}


def _tokens(texto):
    return re.findall(r"[a-z0-9]+", _norm(texto))


def _suporte_textual(campo, valor, texto_atual, citacao, contexto=None):
    """True quando a mensagem atual (ou a citada) sustenta o valor
    proposto. É a barreira anti-invenção da validação central.
    V2.3.2 (parecer do marketing 12/12/2026): todo campo precisa de
    origem identificável — número solto não sustenta campo numérico
    sem evidência semântica do que ele conta (pessoas, integrantes,
    horas de duração). Resposta à pergunta do próprio campo também é
    origem (contexto)."""
    corpus = _norm(texto_atual) + " " + _norm(citacao)
    tokens = set(_tokens(corpus))
    if campo == "data":
        d, m, _a = (int(p) for p in valor.split("/"))
        if re.search(r"\b0?%d\s*/\s*0?%d\b" % (d, m), corpus):
            return True
        meses = ["janeiro", "fevereiro", "marco", "abril", "maio",
                 "junho", "julho", "agosto", "setembro", "outubro",
                 "novembro", "dezembro"]
        if str(d) in tokens and meses[m - 1] in tokens:
            return True
        # "dia 20 do 12": dia e mês numéricos na mensagem.
        if str(d) in tokens and str(m) in tokens:
            return True
        # Dia da semana nomeado ("sábado que vem" → data calculada).
        return bool(tokens & {"segunda", "terca", "quarta", "quinta",
                              "sexta", "sabado", "domingo", "amanha",
                              "hoje"})
    if campo == "horario":
        h = int(valor.split(":")[0])
        if "meio" in tokens and "dia" in tokens and h == 12:
            return True
        if "meia" in tokens and "noite" in tokens and h == 0:
            return True
        # "2h da tarde" sustenta 14:00 (número 2); "8 da noite" sustenta
        # 20:00 (número 8); "20h" sustenta 20:00 (número 20). O número
        # pode vir colado ao "h" ("1h fa tarde" -> 13:00, caso real
        # 11/12: sem isso o Luna era rejeitado e o determinístico
        # 01:00 vencia — parecer do marketing 12/12, item 2).
        numeros = set(re.findall(r"\d+", corpus))
        return str(h) in numeros or str(h - 12) in numeros \
            or str(h + 12) in numeros
    _perguntas_ctx = set()
    if contexto:
        if contexto.get("ultima_pergunta"):
            _perguntas_ctx.add(contexto["ultima_pergunta"])
        _perguntas_ctx.update(contexto.get("perguntas_combinadas") or [])
    if campo == "publico":
        # "terminar umas 10" NÃO sustenta público 10 (caso real
        # 12/12/2026): exige evidência de pessoas/convidados ou ser
        # resposta à pergunta de público.
        if str(valor) not in set(re.findall(r"\d+", corpus)):
            return False
        return bool(tokens & {"pessoas", "convidados", "gente",
                              "publico", "galera"}) \
            or "publico" in _perguntas_ctx
    if campo == "integrantes":
        if str(valor) in set(re.findall(r"\d+", corpus)) and (
                tokens & {"integrantes", "integrante", "musicos",
                          "musico", "banda", "formacao", "trio",
                          "quarteto"}
                or "integrantes" in _perguntas_ctx):
            return True
        # "banda reduzida/compacta/mínimo possível" sustenta 3;
        # "banda completa" sustenta a preferência (sem nº exato, o
        # código não presume integrantes a partir dela). "trio"/
        # "quarteto" sustentam 3/4 (mesma evidência que o fallback
        # determinístico aceita — nenhuma camada mais permissiva).
        if valor == 3 and "trio" in tokens:
            return True
        if valor == 4 and "quarteto" in tokens:
            return True
        # Mesmas classes de evidência de preferência reduzida que o
        # fallback determinístico reconhece (nenhuma camada mais
        # permissiva que a outra).
        if valor == 3 and re.search(
                r"\bnao quero tanta gente\b|\bmenor formacao\b",
                corpus):
            return True
        return valor == 3 and bool(tokens & {
            "compacta", "compacto", "compactada", "compactado",
            "reduzida", "reduzido", "minimo", "minima", "reeuzida",
            "enxuta", "enxuto", "enxutinha"})
    if campo == "duracao":
        m = re.search(r"(\d+)", str(valor))
        if not m:
            return False
        # Cálculo objetivo também é origem: início+término ditos
        # ("começar umas 8 e terminar umas 10" sustenta 2h) ou
        # intervalo explícito ("de 10 da manhã até meio dia" = 2h).
        if re.search(r"\b(comec\w*|inicia\w*)\b", corpus) and \
                re.search(r"\b(termin\w*|acab\w*)\b", corpus):
            return True
        if re.search(r"\b(de|das|do)\s+\d{1,2}h?\b[^.!?]{0,30}"
                     r"\b(ate|as|ao)\s+(\d{1,2}h?|meio dia|meia noite)\b",
                     corpus):
            return True
        if m.group(1) not in set(re.findall(r"\d+", corpus)):
            return False
        # Variante ortográfica de "horas" ("2 goras", teste ao vivo
        # 11/12) é a mesma evidência que o fallback aceita.
        _variante_hora = any(
            re.fullmatch(r"[a-z]oras?", tok) and tok not in (
                "agora", "embora")
            for tok in tokens)
        # V2.3.4: "1h30"/"2h" colado também sustenta duração (caso
        # Maycon — a barreira derrubava o "1h30" e o conflito com o
        # intervalo nunca era perguntado).
        if re.search(r"\b\d{1,2}h(?:\d{2})?\b", corpus):
            return True
        return bool(tokens & {"hora", "horas", "h", "show", "duracao",
                              "horinhas", "horinha"}) \
            or _variante_hora \
            or "duracao" in _perguntas_ctx \
            or "horario" in _perguntas_ctx
    if campo in ("estilos", "instrumentos_adicionais"):
        # Diminutivo/gíria sustenta o estilo ("forrozin", "breguinha").
        def _sustenta(v):
            raiz = _norm(v)[:4]
            return any(tok.startswith(raiz) for tok in tokens)
        return all(_sustenta(v) for v in valor)
    # Texto livre (local, cidade, bairro, endereço, região, ocasião,
    # tipo de espaço): ao menos uma palavra significativa do valor
    # aparece na mensagem/citação.
    palavras = [w for w in _tokens(valor)
                if len(w) > 2 and w not in _STOPWORDS]
    return bool(palavras) and any(w in tokens for w in palavras)


def _fora_padrao_texto(texto):
    t = _norm(texto)
    if re.search(r"\b(so|apenas|somente)\s+(voz e violao|violao|voz)\b|"
                 r"\bvoz e violao\s+(so|apenas|somente)\b|"
                 r"\bquero\s+(so\s+)?voz e violao\b", t):
        return "voz e violão"
    m = re.search(r"\b([12])\s*(integrantes?|musicos?)\b", t)
    if m:
        return "%s integrante%s" % (m.group(1),
                                    "s" if m.group(1) == "2" else "")
    return None


def _economica_texto(texto):
    return bool(re.search(
        r"\bmais\s+(barato|barata|em conta|economico|economica)\b|"
        r"\bmenor\s+(preco|valor|custo)\b", _norm(texto)))


def _pergunta_som_texto_llm(texto):
    t = _norm(texto)
    if "som" not in t:
        return False
    return bool(re.search(
        r"\b(tem|precisa|precisamos|preciso|vai precisar)\b[^?.!]{0,30}"
        r"\b(levar|trazer)\b[^?.!]{0,20}\bsom\b|"
        r"\b(voces|vcs|a banda)\s+(levam|trazem|fornecem|tem)\b[^.!]{0,30}"
        r"\bsom\b[^.!]*\?|"
        r"\bsom\b[^?.!]{0,25}\bincluso\b|"
        r"\bquem\s+(leva|traz|fornece)\b[^?.!]{0,20}\bsom\b|"
        r"\b(voces|vcs)\s+(levam|trazem|fornecem)\s*\?", t))


def _afirmacao_som_texto_llm(texto):
    t = _norm(texto)
    return bool(re.search(
        r"nao tem (estrutura de )?som|\bsem som\b|nao temos som|"
        r"(o local|la|o espaco|a casa|o salao)\s+(ja\s+)?tem "
        r"(estrutura de )?som|"
        r"\b(ja tem|temos|a gente tem)\s+(estrutura de )?som\b|"
        r"\btem (estrutura de )?som (no local|la|aqui)\b", t))


def _intencao_alta_texto_llm(texto):
    t = _norm(texto)
    return bool(re.search(
        r"\b(manda|mande|envia|envie|passa|passe)\b[^.!?]{0,25}\bcontrato\b|"
        r"\bquero\s+(fechar|contratar|assinar)\b[^.!?]{0,35}"
        r"\b(contrato|agora|ja)\b|"
        r"\b(fechar|assinar)\s+(o\s+)?contrato\b|"
        r"^\s*quero fechar\s*[.!?]*$", t))


def _data_passada_texto(texto):
    t = _norm(texto)
    if re.search(r"\b(mudou|mudei|troquei|corrigindo|na verdade|"
                 r"passou para|remarcou|nova data|quero outro|"
                 r"quero outra|agora e|agora vai ser)\b", t):
        return False
    return bool(re.search(
        r"\b(foi|era|aconteceu|teve|fizeram|tocaram|conheci|conhecia|"
        r"assisti|semana passada|ano passado|ontem|anteontem|passado|"
        r"passada)\b", t))


def _genero_evidencia_texto(genero, texto, citacao=""):
    """Evidência textual mínima p/ o gênero proposto pelo Luna:
    autodeclaração compatível ou nome dito com terminação inequívoca
    compatível ("sou a Maria", "meu nome é Pedro"). O determinístico
    (renata.py) tem a lista curada completa; aqui a barreira é
    conservadora — na dúvida, rejeita e o vocativo fica neutro."""
    corpus = _norm(texto) + " " + _norm(citacao)
    if genero == "feminino":
        if re.search(r"\bsou a (noiva|debutante|mae|mamae|responsavel|"
                     r"organizadora|contratante|formanda|anfitria|dona|"
                     r"proprietaria)\b|\bobrigada\b|"
                     r"\b(estou|to|tou|fiquei|sou) (animada|"
                     r"interessada|empolgada|preocupada|ansiosa|"
                     r"curiosa|gravida|casada|solteira|noiva)\b",
                     corpus):
            return True
        m = re.search(r"\b(?:sou a|meu nome e|me chamo) ([a-z]{3,})\b",
                      corpus)
        return bool(m and m.group(1).endswith("a"))
    if genero == "masculino":
        if re.search(r"\bsou o (noivo|pai|papai|responsavel|"
                     r"organizador|contratante|formando|anfitriao|dono|"
                     r"proprietario)\b|\bobrigado\b|"
                     r"\b(estou|to|tou|fiquei|sou) (animado|"
                     r"interessado|empolgado|preocupado|ansioso|"
                     r"curioso|casado|solteiro|noivo)\b", corpus):
            return True
        m = re.search(r"\b(?:sou o|meu nome e|me chamo) ([a-z]{3,})\b",
                      corpus)
        return bool(m and m.group(1).endswith("o"))
    return False


def validar_central(proposta, texto, contexto=None, estado=None,
                    referencia=None):
    """Validação central da proposta do Luna (V2.3): evidência,
    snapshot × correção e consistência. Devolve
    (aceita, rejeitados {campo: motivo}, repeticoes [campo]).

    - Repetição de contexto: valor igual ao estado conhecido não é dado
      novo nem correção — é ignorado (snapshot nunca sobrescreve).
    - Correção: valor diferente do estado só entra com evidência na
      mensagem atual/citada (correcao_explicita do modelo não basta
      sozinha para campo crítico).
    - Invenção: campo crítico sem suporte textual é rejeitado.
    - Data no passado é rejeitada (referência = agora)."""
    contexto = contexto or {}
    estado = estado or {}
    citacao = contexto.get("mensagem_citada") or ""
    proposta = dict(proposta or {})
    evidencias = proposta.get("evidencias") or {}
    aceita, rejeitados, repeticoes = {}, {}, []
    # Ajuste fino V2.3 — barreiras semânticas do código, mesmo se o
    # Luna inferir a classe errada.
    fora = _fora_padrao_texto(texto)
    if fora:
        proposta["formacao_preferencia_solicitada"] = fora
        proposta["formacao_fora_do_padrao"] = True
        proposta["formacao_requer_alinhamento_alex"] = True
        proposta.pop("formacao_preferencia", None)
        if not re.search(r"\b[12]\s*(integrantes?|musicos?)\b",
                         _norm(texto)):
            proposta.pop("integrantes", None)
        if proposta.get("instrumentos_adicionais"):
            proposta["instrumentos_adicionais"] = [
                i for i in proposta["instrumentos_adicionais"]
                if _norm(i) not in ("violao", "voz")]
            if not proposta["instrumentos_adicionais"]:
                proposta.pop("instrumentos_adicionais", None)
    if _economica_texto(texto):
        proposta["preferencia_economica"] = True
        proposta.setdefault("formacao_preferencia_solicitada",
                            "opção mais econômica possível")
        proposta["formacao_requer_alinhamento_alex"] = True
        if not re.search(r"\b(compacta|compactada|trio|completa|"
                         r"3\s*musicos)\b", _norm(texto)):
            proposta.pop("formacao_preferencia", None)
            proposta.pop("integrantes", None)
    if _pergunta_som_texto_llm(texto):
        proposta["pergunta_som"] = True
        if not _afirmacao_som_texto_llm(texto):
            if "som_no_local" in proposta:
                rejeitados["som_no_local"] = "pergunta_nao_afirmacao"
            proposta.pop("som_no_local", None)
    if _intencao_alta_texto_llm(texto):
        proposta["intencao_contratacao_alta"] = True
    elif proposta.get("intencao_contratacao_alta"):
        rejeitados["intencao_contratacao_alta"] = "sem_evidencia_textual"
        proposta.pop("intencao_contratacao_alta", None)
    if proposta.get("genero"):
        # V2.3.3+ — gênero nunca é adivinhado: só entra com evidência
        # textual na mensagem/citação (autodeclaração ou nome dito que
        # sustente o gênero proposto). Sem evidência, rejeita e o
        # vocativo fica neutro.
        if _genero_evidencia_texto(proposta["genero"], texto, citacao):
            pass
        else:
            rejeitados["genero"] = "sem_evidencia_textual"
            proposta.pop("genero", None)
    if proposta.get("data") and _data_passada_texto(texto):
        rejeitados["data"] = "referencia_passado"
        proposta.pop("data", None)
    if proposta.get("confirmacao_anaforica"):
        turno = contexto.get("turno")
        turno_pergunta = contexto.get("ultima_pergunta_turno")
        pergunta_recente = bool(
            contexto.get("ultima_pergunta")
            or contexto.get("perguntas_combinadas"))
        if turno is not None and turno_pergunta is not None:
            pergunta_recente = pergunta_recente and \
                turno_pergunta == turno - 1
        tem_alvo = bool(
            citacao or pergunta_recente
            or contexto.get("local_candidato")
            or contexto.get("data_parcial")
            or contexto.get("confirmacao_pendente")
            or estado.get("local_candidato")
            or estado.get("data_parcial"))
        if not tem_alvo:
            rejeitados["confirmacao_anaforica"] = "confirmacao_sem_alvo"
            proposta.pop("confirmacao_anaforica", None)
            for campo in list(proposta):
                if campo in _CAMPOS_META_LLM or campo in (
                        "a_definir", "pergunta_som",
                        "intencao_contratacao_alta"):
                    continue
                # Dado explicitamente dito nesta mensagem continua
                # válido; dado só recuperado do histórico, não.
                if campo in _CAMPOS_EVIDENCIA and _suporte_textual(
                        campo, proposta[campo], texto, "",
                        contexto=contexto):
                    continue
                rejeitados[campo] = "confirmacao_sem_alvo"
                proposta.pop(campo, None)
    def _complemento_ano(campo, valor):
        # V2.3.1 — "de 2027" completa a data em discussão (mesmo
        # dia/mês do estado, ano dito na mensagem atual).
        return (campo == "data" and estado.get("data")
                and str(valor)[:5] == str(estado["data"])[:5]
                and str(valor)[6:] in _norm(texto))

    for campo, valor in (proposta or {}).items():
        if campo in _CAMPOS_META_LLM:
            continue
        atual = estado.get(campo)
        if campo == "estilos" and isinstance(valor, list):
            # Vocabulário do estado usa acento ("forró"); o do modelo,
            # não ("forro") — normaliza para não duplicar no resumo.
            valor = [{"forro": "forró", "axe": "axé"}.get(v, v)
                     for v in valor]
            if atual and set(atual) >= set(valor):
                repeticoes.append(campo)
                continue
        if atual not in (None, [], "") and atual == valor:
            repeticoes.append(campo)
            continue
        if campo in _CAMPOS_EVIDENCIA and not _suporte_textual(
                campo, valor, texto, citacao, contexto=contexto):
            if not _complemento_ano(campo, valor):
                rejeitados[campo] = "sem_evidencia_textual"
                continue
        # Evidência declarada pelo modelo precisa conferir com o texto
        # (mensagem atual, citação ou histórico recente do cliente).
        trecho = evidencias.get(campo)
        if trecho and campo in _CAMPOS_EVIDENCIA:
            historico = " ".join(
                m.get("texto", "") for m in (contexto.get("historico")
                                             or []))
            corpus = _norm(texto) + " " + _norm(citacao) + " " \
                + _norm(historico)
            if _norm(trecho) not in corpus \
                    and not _complemento_ano(campo, valor):
                rejeitados[campo] = "evidencia_nao_confere"
                continue
        if campo == "data" and referencia is not None:
            try:
                d = _datetime.strptime(valor, "%d/%m/%Y")
                if d.date() < referencia.date():
                    rejeitados[campo] = "data_no_passado"
                    continue
            except (ValueError, AttributeError):
                rejeitados[campo] = "data_invalida"
                continue
        aceita[campo] = valor
    return aceita, rejeitados, repeticoes


# Campos de segurança/comerciais que continuam do código determinístico
# mesmo com o Luna interpretando (proteção de valores, fronteiras).
_CAMPOS_CODIGO = (
    "pergunta_preco", "pede_humano", "desiste", "pede_desconto",
    "pede_info_confidencial", "confirma_contratacao", "ja_falei",
    "duracao_acima", "duracao_fora_do_padrao", "som_solicitado",
    "publico_indefinido", "referencia_historico", "data_indefinida",
    "indefinido", "campo_estados", "local_texto_original",
    "tipo_ambiguo", "tipos_possiveis", "periodo", "data_parcial",
    "pergunta_som", "intencao_contratacao_alta",
    "formacao_preferencia_solicitada", "formacao_fora_do_padrao",
    "formacao_requer_alinhamento_alex", "preferencia_economica",
    "referencia_passado",
)
# Grupos em que o determinístico NÃO preenche lacuna quando o Luna já
# interpretou algo do grupo (evita reintroduzir o erro que o Luna
# corrigiu — ex.: Luna diz local_regiao, determinístico diz cidade).
_GRUPOS_SEM_LACUNA = (
    {"local", "cidade", "bairro", "endereco", "local_regiao"},
    {"tipo_evento", "ocasiao_informada", "categoria_comercial"},
    {"estilos"},
    {"integrantes", "formacao_preferencia", "instrumentos_adicionais",
     "formacao_preferencia_solicitada"},
)


def _data_contexto_evento(texto, info_det=None, proposta=None,
                          contexto=None, estado=None):
    """Evidência contextual de que a data explícita é a do evento
    sendo qualificado — não uma referência narrativa ao passado."""
    info_det = info_det or {}
    proposta = proposta or {}
    contexto = contexto or {}
    estado = estado or {}
    if info_det.get("referencia_passado") or _data_passada_texto(texto):
        return False
    perguntas = [contexto.get("ultima_pergunta")] + list(
        contexto.get("perguntas_combinadas") or [])
    if "data" in perguntas:
        return True
    t = _norm(texto)
    if re.search(r"\b(mudou|mudei|troquei|corrigindo|na verdade|"
                 r"passou para|remarcou|nova data|agora e|"
                 r"agora vai ser)\b", t):
        return True
    if info_det.get("tipo_evento") or proposta.get("tipo_evento") \
            or info_det.get("ocasiao_informada") \
            or proposta.get("ocasiao_informada"):
        return True
    if re.search(r"\b(disponibilidade|orcamento|quero|contratar|show|"
                 r"evento|vai ser|sera|marcado|festa|aniversario|"
                 r"casamento|formatura|confra|confraternizacao|"
                 r"dia|data)\b", t):
        return True
    # Data explícita praticamente sozinha, no meio da qualificação,
    # é resposta de data — não narrativa.
    return len(_tokens(texto)) <= 4


def _lacuna_forte(campo, valor, texto, info_det=None, proposta=None,
                  contexto=None, estado=None):
    """Lacuna do determinístico só preenche com evidência forte e
    explícita no texto (nunca inferência fraca): data numérica DD/MM,
    horário HH:MM ou >=12h ou com período do dia nomeado."""
    t = _norm(texto)
    if campo == "data":
        # Bateria shadow (11/12/2026 23:10): o Luna é conservador
        # demais com datas explícitas ("dia 20 de dezembro" -> só
        # a_definir; "dia 14/03" sem extrair). A validação complementa
        # padrão CLARO de data sem sobrescrever o Luna — e nunca
        # inventa de referência vaga ("conheci vcs sábado",
        # "sábado que vem" não casam com nenhum padrão abaixo).
        explicita = bool(
            re.search(r"\b\d{1,2}\s*/\s*\d{1,2}\b", t)
            or re.search(r"\b\d{1,2}\s+de\s+("
                         r"janeiro|fevereiro|marco|abril|maio|junho|julho|"
                         r"agosto|setembro|outubro|novembro|dezembro)\b", t)
            or re.search(r"\bdia\s+\d{1,2}\s+do\s+\d{1,2}\b", t))
        return explicita and _data_contexto_evento(
            texto, info_det=info_det, proposta=proposta,
            contexto=contexto, estado=estado)
    if campo == "horario":
        if re.search(r"\b\d{1,2}:\d{2}\b", t):
            return True
        h = int(str(valor).split(":")[0])
        if h >= 12 and re.search(r"\b%d\s*h\b" % h, t):
            return True
        return bool(re.search(
            r"\b(tarde|noite|manha|atarde)\b", t)) and \
            bool(re.search(r"\b\d{1,2}\s*h\b", t))
    return True


def mesclar_prioridade(info_det, proposta_aceita, texto,
                       contexto=None, estado=None):
    """Mescla V2.3: o Luna (validado) tem prioridade; o determinístico
    fornece as proteções de código e preenche lacunas com evidência
    forte. Devolve (info, campos_do_luna, campos_fallback)."""
    info = {}
    for campo in _CAMPOS_CODIGO:
        if info_det.get(campo) is not None:
            info[campo] = info_det[campo]
    # a_definir: união (Luna + determinístico).
    a_definir = list(dict.fromkeys(
        list(proposta_aceita.get("a_definir") or [])
        + list(info_det.get("a_definir") or [])))
    if a_definir:
        info["a_definir"] = a_definir
    proposta_aceita = dict(proposta_aceita or {})
    # Divergência relevante de data: não escolher em silêncio nem
    # consultar agenda — o fluxo esclarece com o cliente antes.
    divergencia_data = None
    if proposta_aceita.get("data") and info_det.get("data") \
            and proposta_aceita["data"] != info_det["data"] \
            and _data_contexto_evento(
                texto, info_det=info_det, proposta=proposta_aceita,
                contexto=contexto, estado=estado):
        divergencia_data = {
            "luna": proposta_aceita.pop("data"),
            "complemento": info_det["data"],
        }
    campos_luna = []
    for campo, valor in proposta_aceita.items():
        if campo == "a_definir":
            continue
        # V2.3.1 — intenções de segurança só entram por OR: o Luna pode
        # sinalizar desistência/pedido de humano/preço que o
        # determinístico não viu, mas um False do modelo NUNCA apaga a
        # detecção determinística (proteção do código).
        if campo in ("desiste", "pede_humano", "pergunta_preco") \
                and not valor:
            continue
        info[campo] = valor
        campos_luna.append(campo)
    # tempo_ambiguo só sobrevive se o Luna não resolveu horário/duração.
    if info_det.get("tempo_ambiguo") and not info.get("horario") \
            and not info.get("duracao"):
        info["tempo_ambiguo"] = info_det["tempo_ambiguo"]
    campos_fallback = []
    for campo, valor in (info_det or {}).items():
        if valor is None or campo in info or campo in _CAMPOS_CODIGO \
                or campo in ("a_definir", "tempo_ambiguo"):
            continue
        if any(campo in grupo
               and any(c in proposta_aceita for c in grupo)
               for grupo in _GRUPOS_SEM_LACUNA):
            continue
        if divergencia_data and campo == "data":
            continue
        if not _lacuna_forte(campo, valor, texto, info_det=info_det,
                             proposta=proposta_aceita,
                             contexto=contexto, estado=estado):
            continue
        # Ressalva do marketing 12/12/2026 (fallback conservador):
        # lacuna numérica sensível do determinístico passa pela MESMA
        # barreira de evidência do Luna — o fallback nunca grava com
        # permissão maior que o modelo.
        if campo in ("publico", "integrantes", "duracao") and \
                not _suporte_textual(
                    campo, valor, texto,
                    (contexto or {}).get("mensagem_citada") or "",
                    contexto=contexto):
            continue
        info[campo] = valor
        campos_fallback.append(campo)
    if divergencia_data:
        info.pop("data", None)
        info["data_divergente"] = divergencia_data
        info["esclarecimento_data"] = True
        info["a_definir"] = list(dict.fromkeys(
            list(info.get("a_definir") or []) + ["data"]))
    # Barreiras semânticas também na mescla (defesa em profundidade).
    if info.get("formacao_fora_do_padrao") or _fora_padrao_texto(texto):
        info["formacao_fora_do_padrao"] = True
        info.setdefault("formacao_preferencia_solicitada",
                        _fora_padrao_texto(texto))
        info["formacao_requer_alinhamento_alex"] = True
        info.pop("formacao_preferencia", None)
        if not re.search(r"\b[12]\s*(integrantes?|musicos?)\b",
                         _norm(texto)):
            info.pop("integrantes", None)
        if info.get("instrumentos_adicionais"):
            info["instrumentos_adicionais"] = [
                i for i in info["instrumentos_adicionais"]
                if _norm(i) not in ("violao", "voz")]
            if not info["instrumentos_adicionais"]:
                info.pop("instrumentos_adicionais", None)
    if info.get("preferencia_economica") or _economica_texto(texto):
        info["preferencia_economica"] = True
        info.setdefault("formacao_preferencia_solicitada",
                        "opção mais econômica possível")
        info["formacao_requer_alinhamento_alex"] = True
        if not re.search(r"\b(compacta|compactada|trio|completa|"
                         r"3\s*musicos)\b", _norm(texto)):
            info.pop("formacao_preferencia", None)
            info.pop("integrantes", None)
    if info.get("pergunta_som") or _pergunta_som_texto_llm(texto):
        info["pergunta_som"] = True
        if not _afirmacao_som_texto_llm(texto):
            info.pop("som_no_local", None)
            info.pop("som_solicitado", None)
    if _intencao_alta_texto_llm(texto):
        info["intencao_contratacao_alta"] = True
    elif info.get("intencao_contratacao_alta"):
        info.pop("intencao_contratacao_alta", None)
    # Campo resolvido (Luna ou lacuna forte) sai do a_definir: ex.
    # Luna marcou data a_definir mas "20 de dezembro" é explícito.
    if info.get("a_definir"):
        info["a_definir"] = [c for c in info["a_definir"]
                             if c not in info]
        if not info["a_definir"]:
            del info["a_definir"]
    return info, campos_luna, campos_fallback


def mesclar_llm(info, proposta_llm):
    """Mescla a proposta validada do modelo no `info` determinístico: o
    modelo só preenche LACUNAS — nunca sobrescreve um campo que o extrator
    já resolveu. Devolve (info, campos_preenchidos)."""
    if not proposta_llm:
        return info, []
    preenchidos = []
    for campo, valor in proposta_llm.items():
        if campo == "observacao":
            continue
        if info.get(campo) is None:
            info[campo] = valor
            preenchidos.append(campo)
    return info, preenchidos
