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
import json
import os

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
    "buffet, etc., quando o cliente descreve o espaço), data (DD/MM/AAAA), horario (HH:MM, 24h), "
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
    "estabelecimento do show). Regras: nunca "
    "invente valores, datas ou locais; nunca transforme um horário em "
    "público nem um número de horário em duração; se não tiver certeza, "
    "omita o campo."
)


def config_llm():
    """Lê a configuração do adaptador das variáveis de ambiente."""
    return {
        "enabled": os.environ.get("RENATA_LLM_ENABLED", "").lower() == "true",
        "provider": os.environ.get("RENATA_LLM_PROVIDER", "openai"),
        "api_key": os.environ.get("RENATA_LLM_API_KEY", ""),
        # V2.2.4 — modelo padrão: GPT-6 Luna (gpt-6-luna), aprovado pelo
        # Adilson em 11/12/2026 ~19:26.
        "model": os.environ.get("RENATA_LLM_MODEL", MODELO_PADRAO),
        "base_url": os.environ.get(
            "RENATA_LLM_BASE_URL", "https://api.openai.com/v1"),
        "timeout": float(os.environ.get("RENATA_LLM_TIMEOUT", "5")),
        "max_tokens": int(os.environ.get("RENATA_LLM_MAX_TOKENS", "400")),
        # V2.2.4 — fase do modelo (marketing, 3 fases): "observacao"
        # (shadow mode — interpreta sem modificar a conversa),
        # "controlada" (ativação controlada, só números autorizados) e
        # "homologacao" (homologação definitiva). Padrão: observacao.
        "fase": os.environ.get("RENATA_LLM_FASE", "observacao").lower(),
        # V2.2.4 — raciocínio do Luna ("none" ou "low" — testar os dois;
        # padrão "none"). Só é enviado para modelos de raciocínio.
        "reasoning_effort": os.environ.get(
            "RENATA_LLM_REASONING_EFFORT", "none").lower(),
        # V2.2.4 — store: false (marketing): a OpenAI não deve armazenar
        # as chamadas. Só é enviado para o endpoint da OpenAI.
        "store": os.environ.get("RENATA_LLM_STORE", "false").lower() == "true",
        # V2.2.4 — resposta JSON Schema estruturado (marketing). Só é
        # enviado para o endpoint da OpenAI.
        "json_schema": os.environ.get(
            "RENATA_LLM_JSON_SCHEMA", "true").lower() == "true",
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
            },
        },
    },
}


def montar_prompt(texto, contexto):
    """Monta o prompt do usuário a partir da mensagem e do contexto
    (última pergunta, histórico recente, campos ainda pendentes)."""
    linhas = ["Mensagem do cliente: %s" % texto]
    ultima = (contexto or {}).get("ultima_pergunta")
    if ultima:
        linhas.append("Última pergunta feita ao cliente: %s" % ultima)
    historico = (contexto or {}).get("historico") or []
    if historico:
        linhas.append("Histórico recente:")
        for m in historico[-6:]:
            linhas.append("- %s: %s" % (m.get("de", "?"), m.get("texto", "")))
    faltantes = (contexto or {}).get("campos_faltantes") or []
    if faltantes:
        linhas.append("Campos ainda sem informação: %s" % ", ".join(faltantes))
    return "\n".join(linhas)


class OpenAICompatProvider:
    """Provedor OpenAI-compatível (endpoint /chat/completions)."""

    def __init__(self, config=None):
        self.config = config or config_llm()

    def completar(self, system_prompt, user_prompt):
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
            payload["max_completion_tokens"] = self.config["max_tokens"]
            effort = (self.config.get("reasoning_effort") or "none").lower()
            if effort not in ("none", "low", "medium", "high"):
                effort = "none"
            payload["reasoning_effort"] = effort
        else:
            payload["max_tokens"] = self.config["max_tokens"]
            payload["temperature"] = 0
        if _eh_endpoint_openai(self.config["base_url"]):
            # V2.2.4 — configuração exigida pelo marketing: store: false
            # (não armazenar as chamadas) e resposta JSON Schema
            # estruturado.
            payload["store"] = bool(self.config.get("store", False))
            if self.config.get("json_schema", True):
                payload["response_format"] = LLM_JSON_SCHEMA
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

    def completar(self, system_prompt, user_prompt):
        self.chamadas.append({"system": system_prompt, "user": user_prompt})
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
                       "confirmacao_anaforica", "em_casa"):
            if isinstance(valor, bool):
                valido[campo] = valor
        elif campo == "duracao":
            if isinstance(valor, str) and (
                    "hora(s)" in valor or "minutos" in valor):
                valido[campo] = valor
        elif campo == "duracao_acima":
            if isinstance(valor, bool):
                valido[campo] = valor
        elif campo in ("cidade", "bairro", "local", "endereco", "observacao",
                       "local_regiao", "ocasiao_informada",
                       "categoria_comercial", "ambiente_tipo"):
            if isinstance(valor, str) and valor.strip():
                valido[campo] = valor.strip()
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


def interpretar_llm(texto, contexto=None, provider=None, config=None):
    """Interpreta a mensagem com o modelo de linguagem e devolve a proposta
    VALIDADA (dict, possivelmente vazio) ou None quando o adaptador está
    desligado ou a chamada falhou. Nunca levanta exceção."""
    cfg = config or config_llm()
    if not cfg.get("enabled"):
        return None
    if provider is None:
        if not cfg.get("api_key"):
            return None
        provider = OpenAICompatProvider(cfg)
    try:
        resposta = provider.completar(
            SYSTEM_PROMPT, montar_prompt(texto, contexto))
        proposta = json.loads(resposta)
    except Exception:
        return None
    return validar_proposta_llm(proposta)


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
