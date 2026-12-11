# ---------------------------------------------------------------------------
# RENATA V2.2.3 — adaptador de modelo de linguagem (arquitetura híbrida).
#
# Direção do marketing (11/12/2026): o modelo INTERPRETA, o código VALIDA,
# o estado REGISTRA, as regras comerciais DECIDEM. Refinamento do Adilson
# (11/12 ~18:17): "o caminho é plugar um modelo de linguagem nela" — o
# adaptador existe de verdade na implementação e é testável, NÃO apenas
# avaliado em relatório.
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

# Campos que o modelo pode propor (mesmo vocabulário do extrator).
_CAMPOS_LLM = {
    "tipo_evento", "data", "horario", "horario_aproximado", "duracao",
    "duracao_acima", "cidade", "bairro", "local", "endereco", "publico",
    "publico_maximo", "ambiente", "som_no_local", "estilos",
    "integrantes", "instrumentos_adicionais", "a_definir",
    "confirmacao_anaforica", "em_casa", "local_tipo", "observacao",
}

_TIPOS_VALIDOS = {
    "aniversario", "casamento", "confraternizacao", "corporativo",
    "formatura", "quinze_anos", "reveillon", "sao_joao", "prefeitura",
    "bar",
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
    "sao_joao, prefeitura, bar), data (DD/MM/AAAA), horario (HH:MM, 24h), "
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
    "local_tipo (residencia/estabelecimento/a_confirmar). Regras: nunca "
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
        "model": os.environ.get("RENATA_LLM_MODEL", "gpt-4o-mini"),
        "base_url": os.environ.get(
            "RENATA_LLM_BASE_URL", "https://api.openai.com/v1"),
        "timeout": float(os.environ.get("RENATA_LLM_TIMEOUT", "5")),
        "max_tokens": int(os.environ.get("RENATA_LLM_MAX_TOKENS", "400")),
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
        resp = requests.post(
            url,
            headers={
                "Authorization": "Bearer %s" % self.config["api_key"],
                "Content-Type": "application/json",
            },
            json={
                "model": self.config["model"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "max_tokens": self.config["max_tokens"],
                "temperature": 0,
            },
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
        elif campo in ("cidade", "bairro", "local", "endereco", "observacao"):
            if isinstance(valor, str) and valor.strip():
                valido[campo] = valor.strip()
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
